"""The exact version and the place of each host, and the steps that install it."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from xchg.hostrecord import LiveHost, Version
from xchg.jsonvalue import Rejected, exact, load, obj, text
from xchglive.runhost import RUN_HOSTS
from xchglive.version import EveryPin, Named

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from xchg.jsonvalue import Json
    from xchglive.runhost import RunHost
    from xchglive.version import Asked

_PASSED = (
    "PATH",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "NODE_EXTRA_CA_CERTS",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)
"""What npm gets from the caller: how to reach the registry. A proxy URL can hold a password."""
_NEEDS_SCRIPT = LiveHost.CLAUDE
"""The one host that needs the install script of a package. It puts the binary of the platform in its place."""

_LEAST_NPM = Version("11.21.3")
"""It refuses a Git dependency when asked. A setting is no proof: an old npm shows one that it ignores."""


@dataclass(frozen=True, slots=True)
class Pin:
    package: str
    version: Version


@dataclass(frozen=True, slots=True)
class Release:
    """One version of one host, and the directory into which npm installs it."""

    pin: Pin
    folder: Path

    @property
    def modules(self) -> Path:
        return self.folder / "node_modules"

    def binary(self, host: RunHost) -> Path:
        return self.modules / ".bin" / host.value


@dataclass(frozen=True, slots=True)
class Install:
    """Everything that one call of npm installs into one directory."""

    folder: Path
    pins: Mapping[RunHost, Pin]


@dataclass(frozen=True, slots=True)
class Downloaded:
    """An install whose packages are there, so that the next step needs no network."""

    install: Install


class Step(StrEnum):
    """What `--install` does."""

    ALL = "all"
    DOWNLOAD = "download"
    """Get the packages. It needs the registry, and it runs no script of a package."""
    PREPARE = "prepare"
    """Run the one install script, then ask each binary for its version. It needs no network."""


def read_versions(path: Path) -> dict[RunHost, Pin]:
    """Read `versions.json`, which pins one exact version of every host that runs the cases."""
    raw = exact(
        obj(load(path.read_bytes(), path.name), path.name),
        {host.value for host in RUN_HOSTS},
        path.name,
    )
    return {host: _pin(raw.get(host.value), f"{path.name}.{host}") for host in RUN_HOSTS}


def _pin(value: Json, where: str) -> Pin:
    raw = exact(obj(value, where), {"package", "version"}, where)
    try:
        version = Version(text(raw.get("version"), f"{where}.version"))
    except Rejected as error:
        raise Rejected("INVALID_SHAPE", f"{where}.version must be one exact version") from error
    return Pin(text(raw.get("package"), f"{where}.package"), version)


def select(pins: Mapping[RunHost, Pin], asked: Asked, root: Path) -> dict[RunHost, Release]:
    """The hosts of a run: each pinned one, or only the ones that the caller asked for.

    The pinned versions share `root`. Another version has a directory of its own below it, so no
    install replaces another one.
    """
    match asked:
        case EveryPin():
            wanted = pins
        case Named(versions):
            wanted = {host: replace(pins[host], version=v) for host, v in versions.items()}
    return {
        host: Release(pin, root if pin == pins[host] else root / host.value / pin.version.text)
        for host, pin in wanted.items()
    }


def installs(releases: Mapping[RunHost, Release]) -> tuple[Install, ...]:
    folders = dict.fromkeys(release.folder for release in releases.values())
    return tuple(
        Install(folder, {h: r.pin for h, r in releases.items() if r.folder == folder})
        for folder in folders
    )


def command(npm: str, pins: Mapping[RunHost, Pin], target: Path) -> list[str]:
    options = [
        "--ignore-scripts",
        # npm prepares a Git dependency in its repository, and a file there can name a program to run.
        "--allow-git=none",
        "--save-exact",
        "--no-audit",
        "--no-fund",
        "--no-update-notifier",
    ]
    packages = [f"{pin.package}@{pin.version}" for pin in pins.values()]
    return [npm, "install", "--prefix", str(target), *options, *packages]


def registry_environment(caller: Mapping[str, str], home: Path) -> dict[str, str]:
    """For the download, which runs no script of a package."""
    return {name: caller[name] for name in _PASSED if name in caller} | {"HOME": str(home)}


def script_environment(caller: Mapping[str, str], home: Path) -> dict[str, str]:
    """For the one install script, which needs no network and gets no proxy."""
    return {"PATH": caller["PATH"], "HOME": str(home)}


def download(npm: str, install: Install, caller: Mapping[str, str]) -> Downloaded:
    check_npm(npm, caller)
    install.folder.mkdir(parents=True, exist_ok=True)
    with _home() as home:
        environment = registry_environment(caller, home)
        _npm(command(npm, install.pins, install.folder), environment, install.folder)
    return Downloaded(install)


def tool(name: str) -> str:
    found = shutil.which(name)
    if found is None:
        raise Rejected("TOOL_MISSING", f"{name} is not on PATH; install Node.js, which has it")
    return found


def check_npm(npm: str, caller: Mapping[str, str]) -> None:
    """An older npm takes an option that it does not know, and goes on without it."""
    with _home() as home:
        ended = subprocess.run(
            [npm, "--version"],
            env=registry_environment(caller, home),
            cwd=home,
            stdout=subprocess.PIPE,
            check=False,
        )
    shown = ended.stdout.decode(errors="replace").strip()
    try:
        old = ended.returncode != 0 or Version(shown) < _LEAST_NPM
    except Rejected:
        old = True
    if old:
        raise Rejected(
            "NPM_TOO_OLD", f"npm must refuse a Git dependency; use npm {_LEAST_NPM} or later"
        )


def find_download(install: Install) -> Downloaded:
    """Check that an earlier run downloaded this install, at these versions."""
    for host, pin in install.pins.items():
        path = install.folder / "node_modules" / pin.package / "package.json"
        try:
            found = obj(load(path.read_bytes(), path.name), path.name).get("version")
        except OSError:
            found = None
        if found != pin.version.text:
            raise Rejected(
                "NOT_DOWNLOADED",
                f"{host} {pin.version} is not in {install.folder}; use `--install download` first",
            )
    return Downloaded(install)


def prepare(npm: str, downloaded: Downloaded, caller: Mapping[str, str]) -> None:
    """Run the install script of Claude. An install without Claude has nothing to prepare."""
    install = downloaded.install
    if _NEEDS_SCRIPT not in install.pins:
        return
    package = install.pins[_NEEDS_SCRIPT].package
    with _home() as home:
        rebuild = [npm, "rebuild", "--prefix", str(install.folder), "--offline", package]
        _npm(rebuild, script_environment(caller, home), install.folder)


@contextmanager
def _home() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="xchg-live-npm-") as folder:
        yield Path(folder)


def _npm(arguments: list[str], environment: dict[str, str], folder: Path) -> None:
    ended = subprocess.run(arguments, env=environment, cwd=folder, check=False)
    if ended.returncode:
        raise Rejected("INSTALL_FAILED", f"npm {arguments[1]}: exit {ended.returncode}")
