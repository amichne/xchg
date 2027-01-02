"""The two laws of a live case, as functions of what the hosts ran."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from xchglive.livecase import FindingName, Side

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xchg.findings import Finding
    from xchg.hostrecord import Observation, Run
    from xchglive.livecase import Difference
    from xchglive.runhost import RunHost


@dataclass(frozen=True, slots=True)
class Missing:
    """The case expects a hook that the host did not run."""

    host: RunHost
    run: Run

    @override
    def __str__(self) -> str:
        return f"MISSING {self.host} did not run {self.run}"


@dataclass(frozen=True, slots=True)
class Unexpected:
    """The host ran a hook that the case does not expect."""

    host: RunHost
    run: Run

    @override
    def __str__(self) -> str:
        return f"UNEXPECTED {self.host} ran {self.run}"


@dataclass(frozen=True, slots=True)
class Unannounced:
    """The peers differ, and the case names no finding for it."""

    target: RunHost
    side: Side
    run: Run

    @override
    def __str__(self) -> str:
        return f"UNANNOUNCED {self.target}: {self.side} {self.run}, and the case names no finding"


@dataclass(frozen=True, slots=True)
class NotObserved:
    """The case names a difference that the peers do not show."""

    difference: Difference

    @override
    def __str__(self) -> str:
        return f"NOT_OBSERVED {self.difference.target}: {self.difference}"


@dataclass(frozen=True, slots=True)
class NotReported:
    """The case names a finding that xchg does not report."""

    difference: Difference

    @override
    def __str__(self) -> str:
        return f"NOT_REPORTED {self.difference.target}: {self.difference}"


type ExpectationFailure = Missing | Unexpected
type PeerFailure = Unannounced | NotObserved | NotReported


def against_expected(
    host: RunHost, expected: Observation, observed: Observation
) -> tuple[ExpectationFailure, ...]:
    """What the host runs is what the case says that it runs."""
    return (
        *(Missing(host, run) for run in expected.without(observed)),
        *(Unexpected(host, run) for run in observed.without(expected)),
    )


def against_origin(
    target: RunHost,
    origin: Observation,
    observed: Observation,
    named: Sequence[Difference],
    findings: Sequence[Finding],
) -> tuple[PeerFailure, ...]:
    """The target runs what the origin runs, apart from each difference that a finding announces."""
    shown = Counter(
        [
            *((Side.ORIGIN_ONLY, run) for run in origin.without(observed)),
            *((Side.TARGET_ONLY, run) for run in observed.without(origin)),
        ]
    )
    reported = {FindingName(f.plugin, f.code, f.subject) for f in findings}
    failures: list[PeerFailure] = []
    for difference in named:
        if difference.target is not target:
            continue
        if difference.finding not in reported:
            failures.append(NotReported(difference))
        place = (difference.side, difference.run)
        if shown[place]:
            shown[place] -= 1
        else:
            failures.append(NotObserved(difference))
    return (*failures, *(Unannounced(target, side, run) for side, run in shown.elements()))
