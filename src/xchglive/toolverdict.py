"""What the runs of a tool-hook case say together: nothing at all without both controls."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from xchglive.driver import (
    AccountNeeded,
    BinaryMissing,
    Failed,
    ForeignKey,
    Refused,
    TimedOut,
    Unfinished,
    UnreadableLog,
    WrongVersion,
)
from xchglive.toolhook import (
    Control,
    HookSilent,
    NoDenial,
    ToolEnd,
    ToolHeld,
    ToolNotCalled,
    ToolRan,
)

if TYPE_CHECKING:
    from xchglive.driver import Stop, ToolOutcome
    from xchglive.toolhook import Failure


@dataclass(frozen=True, slots=True)
class NoEnd:
    """The run does not tell what the hooks did to the tool call."""

    outcome: HookSilent | ToolNotCalled | NoDenial | Stop

    @override
    def __str__(self) -> str:
        return str(self.outcome)


def end_of(outcome: ToolOutcome) -> ToolEnd | NoEnd:
    match outcome:
        case ToolRan():
            return ToolEnd.TOOL_RAN
        case ToolHeld():
            return ToolEnd.TOOL_HELD
        case (
            HookSilent()
            | ToolNotCalled()
            | NoDenial()
            | BinaryMissing()
            | WrongVersion()
            | Refused()
            | AccountNeeded()
            | ForeignKey()
            | TimedOut()
            | Failed()
            | Unfinished()
            | UnreadableLog()
        ):
            return NoEnd(outcome)


@dataclass(frozen=True, slots=True)
class ControlHolds:
    """The control ended as it must."""


@dataclass(frozen=True, slots=True)
class ControlFailed:
    control: Control
    seen: ToolEnd | NoEnd

    @override
    def __str__(self) -> str:
        return f"CONTROL_FAILED {self.control}: {self.seen}, so the case proves nothing"


def check_control(control: Control, outcome: ToolOutcome) -> ControlHolds | ControlFailed:
    match control:
        case Control.TOOL_RUNS:
            needed = ToolEnd.TOOL_RAN
        case Control.TOOL_IS_HELD:
            needed = ToolEnd.TOOL_HELD
    seen = end_of(outcome)
    return ControlHolds() if seen == needed else ControlFailed(control, seen)


@dataclass(frozen=True, slots=True)
class AsExpected:
    """Both runs ended as the case says."""

    failure: Failure


@dataclass(frozen=True, slots=True)
class OtherEnd:
    """Both runs ended alike, in another way than the case says."""

    failure: Failure
    seen: ToolEnd

    @override
    def __str__(self) -> str:
        return (
            f"OTHER_END {self.failure.kind}: {self.seen}, and the case says {self.failure.expected}"
        )


@dataclass(frozen=True, slots=True)
class UnstableEnd:
    """Two runs ended in two ways, so neither one is a result."""

    failure: Failure
    ends: tuple[ToolEnd, ToolEnd]

    @override
    def __str__(self) -> str:
        return f"UNSTABLE {self.failure.kind}: {self.ends[0]}, then {self.ends[1]}"


@dataclass(frozen=True, slots=True)
class NotSeen:
    """A run gave no end."""

    failure: Failure
    why: NoEnd

    @override
    def __str__(self) -> str:
        return f"NOT_SEEN {self.failure.kind}: {self.why}"


type FailureVerdict = AsExpected | OtherEnd | UnstableEnd | NotSeen


def check_failure(failure: Failure, first: ToolOutcome, second: ToolOutcome) -> FailureVerdict:
    match end_of(first), end_of(second):
        case (NoEnd() as why, _) | (ToolEnd(), NoEnd() as why):
            return NotSeen(failure, why)
        case ToolEnd() as one, ToolEnd() as other:
            if one is not other:
                return UnstableEnd(failure, (one, other))
            return AsExpected(failure) if one is failure.expected else OtherEnd(failure, one)
