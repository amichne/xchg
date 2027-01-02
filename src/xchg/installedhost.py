"""Asks the host that the caller has on `PATH` for its version.

xchg starts a host only here, and only for `--host-version HOST=installed`. It runs `HOST --version` and
nothing else.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from xchg.hostrecord import Version
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from xchg.hostrecord import LiveHost

WORD = "installed"
SECONDS = 30
_SHOWN = 300
_VERSION = re.compile(r"\d+\.\d+\.\d+(?:[-+.0-9A-Za-z]*[0-9A-Za-z])?")
"""The whole word that starts as a version, without the full stop of a sentence after it."""
_PASSED = (
    "HOME",
    "TMPDIR",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
)
"""Beside `PATH`, what a version manager needs to find the host. No credential and no proxy is in these."""


def versions_in(output: str) -> tuple[str, ...]:
    """Each text that looks like a version, as often as the output has it."""
    return tuple(_VERSION.findall(output))


def installed_version(host: LiveHost) -> Version:
    """The one version that the command of the host names."""
    path = _path()
    found = shutil.which(host, path=path)
    if found is None:
        raise _unknown(f"{host} is in no absolute folder of PATH")
    asked = f"{found} --version"
    code, output = _call(found, asked, path)
    shown = output[:_SHOWN]
    if code:
        raise _unknown(f"{asked} ended with exit code {code}: {shown}")
    match versions_in(output):
        case []:
            raise _unknown(f"{asked} names no version: {shown}")
        case [text]:
            try:
                return Version(text)
            except Rejected as error:
                raise _unknown(f"{asked}: {error.message}") from error
        case several:
            raise _unknown(f"{asked} names more than one version: {', '.join(several)[:_SHOWN]}")


def _path() -> str:
    """The folders that do not depend on the working directory, which can be the marketplace."""
    folders = os.environ.get("PATH", "").split(os.pathsep)
    return os.pathsep.join(folder for folder in folders if Path(folder).is_absolute())


def _call(found: str, asked: str, path: str) -> tuple[int, str]:
    """Run it outside the working directory, where a version manager could read a file of a marketplace."""
    environment = {name: os.environ[name] for name in _PASSED if name in os.environ}
    try:
        with subprocess.Popen(
            [found, "--version"],
            cwd="/",
            env={"PATH": path, **environment},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as process:
            try:
                output, _ = process.communicate(timeout=SECONDS)
            except subprocess.TimeoutExpired:
                raise _unknown(f"{asked}: no answer after {SECONDS} seconds") from None
            finally:
                # A launcher can have a child. macOS denies the signal for a group that is gone.
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
    except OSError as error:
        raise _unknown(f"{asked} does not start: {error.strerror or 'I/O'}") from error
    return process.returncode, output.decode(errors="replace").strip()


def _unknown(message: str) -> Rejected:
    return Rejected("INSTALLED_VERSION_UNKNOWN", message)
