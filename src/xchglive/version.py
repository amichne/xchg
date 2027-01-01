"""The exact version of a host, and the command-line text that names one."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from xchg.jsonvalue import Rejected
from xchglive.observation import LiveHost

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

_NUMBER = "(?:0|[1-9][0-9]*)"
_WORD = "[0-9]*[A-Za-z][0-9A-Za-z]*"
_PART = f"(?:{_NUMBER}|{_WORD})"
_EXACT = re.compile(rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}(?:-{_PART}(?:\.{_PART})*)?")
"""The forms of the three packages: `0.180.0`, `0.181.0-alpha.9`, `1.0.130-23`.

No part holds a hyphen, so `0.180.0-linux-x64` is refused: Codex publishes the binary of one platform
under it, without the command `codex`. npm publishes no version with a `+`.
"""


@dataclass(frozen=True, slots=True)
class Version:
    """One released version. It is never a range or a tag, and it is safe as a directory name."""

    text: str

    def __post_init__(self) -> None:
        if not _EXACT.fullmatch(self.text):
            raise Rejected(
                "VERSION_NOT_EXACT",
                f"{self.text!r} is not one exact version, such as 0.181.0 or 0.181.0-alpha.9",
            )

    @override
    def __str__(self) -> str:
        return self.text


@dataclass(frozen=True, slots=True)
class EveryPin:
    """The caller names no host, so each one runs at its pin, where a case has a side of it."""


@dataclass(frozen=True, slots=True)
class Named:
    """The hosts that the caller names. Each one must have a side, or the run says nothing of it."""

    versions: Mapping[LiveHost, Version]


type Asked = EveryPin | Named


def parse_hosts(arguments: Iterable[str]) -> Asked:
    """Read each `HOST=VERSION` of the command line. Nothing asks the registry about a version."""
    found: dict[LiveHost, Version] = {}
    for argument in arguments:
        name, _, version = argument.partition("=")
        if name not in set(LiveHost):
            raise Rejected("HOST_UNKNOWN", f"{name!r} is not one of {', '.join(LiveHost)}")
        host = LiveHost(name)
        if host in found:
            raise Rejected("HOST_REPEATED", f"{host} can have one version in a run")
        found[host] = Version(version)
    return Named(found) if found else EveryPin()
