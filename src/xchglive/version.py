"""The command-line text that names the exact version of a host."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from xchg.hostrecord import Version
from xchg.jsonvalue import Rejected
from xchglive.runhost import RUN_HOSTS, parse_run_host

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from xchglive.runhost import RunHost


@dataclass(frozen=True, slots=True)
class EveryPin:
    """The caller names no host, so each one runs at its pin, where a case has a side of it."""


@dataclass(frozen=True, slots=True)
class Named:
    """The hosts that the caller names. Each one must have a side, or the run says nothing of it."""

    versions: Mapping[RunHost, Version]


type Asked = EveryPin | Named


def parse_hosts(arguments: Iterable[str]) -> Asked:
    """Read each `HOST=VERSION` of the command line. Nothing asks the registry about a version."""
    found: dict[RunHost, Version] = {}
    for argument in arguments:
        name, _, version = argument.partition("=")
        host = parse_run_host(name)
        if host is None:
            raise Rejected("HOST_UNKNOWN", f"{name!r} is not one of {', '.join(RUN_HOSTS)}")
        if host in found:
            raise Rejected("HOST_REPEATED", f"{host} can have one version in a run")
        found[host] = Version(version)
    return Named(found) if found else EveryPin()
