"""Each host that `bin/live` starts, with and without a place in the host record."""

from __future__ import annotations

from enum import StrEnum

from xchg.hostrecord import LiveHost


class UnrecordedHost(StrEnum):
    """A host that runs the cases and has no row in the host record.

    The record says what a version proves about hook files, and the verdict reads those files from a
    projected tree. A Pi package has none: the extension of xchg runs its hooks. So a run on Pi
    holds the conversion and the extension to the origin host, and no feature of the record follows.
    """

    PI = "pi"


type RunHost = LiveHost | UnrecordedHost

RUN_HOSTS: tuple[RunHost, ...] = (*LiveHost, *UnrecordedHost)


def parse_run_host(name: str) -> RunHost | None:
    return next((host for host in RUN_HOSTS if host.value == name), None)
