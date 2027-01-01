"""The exact version of each host, and the one command that installs them."""

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from xchg.jsonvalue import Rejected, exact, load, obj, text
from xchglive.observation import LiveHost

if TYPE_CHECKING:
    from collections.abc import Mapping

    from xchg.jsonvalue import Json

_EXACT = re.compile(r"\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?")
_PASSED = (
    "PATH",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "NODE_EXTRA_CA_CERTS",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)
"""What npm gets from the caller: how to reach the registry. An install script sees no token."""


@dataclass(frozen=True, slots=True)
class Pin:
    package: str
    version: str


def read_versions(path: Path) -> dict[LiveHost, Pin]:
    """Read `versions.json`, which pins one exact version of every live host."""
    raw = exact(obj(load(path.read_bytes(), path.name), path.name), set(LiveHost), path.name)
    return {host: _pin(raw.get(host.value), f"{path.name}.{host}") for host in LiveHost}


def _pin(value: Json, where: str) -> Pin:
    raw = exact(obj(value, where), {"package", "version"}, where)
    version = text(raw.get("version"), f"{where}.version")
    if not _EXACT.fullmatch(version):
        raise Rejected("INVALID_SHAPE", f"{where}.version must be one exact version")
    return Pin(text(raw.get("package"), f"{where}.package"), version)


def command(npm: str, pins: Mapping[LiveHost, Pin], target: Path) -> list[str]:
    options = ["--save-exact", "--no-audit", "--no-fund", "--no-update-notifier"]
    packages = [f"{pin.package}@{pin.version}" for pin in pins.values()]
    return [npm, "install", "--prefix", str(target), *options, *packages]


def environment(caller: Mapping[str, str], home: Path) -> dict[str, str]:
    return {name: caller[name] for name in _PASSED if name in caller} | {"HOME": str(home)}


def install(
    npm: str, pins: Mapping[LiveHost, Pin], target: Path, caller: Mapping[str, str]
) -> None:
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="xchg-live-npm-") as home:
        ended = subprocess.run(
            command(npm, pins, target),
            env=environment(caller, Path(home)),
            cwd=target,
            check=False,
        )
    if ended.returncode:
        raise Rejected("INSTALL_FAILED", f"npm ended with exit {ended.returncode}")
