"""The command-line text that names the exact version of a host."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from xchg.hostrecord import LiveHost, Version
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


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
