"""What a host ran in one session, parsed from the lines that its hooks wrote."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, override

from xchg.hookbinding import Event
from xchg.jsonvalue import Rejected, load, obj, text
from xchg.nativehooks import HookHost, names

if TYPE_CHECKING:
    from xchg.jsonvalue import JsonObject

LOG_VARIABLE = "XCHG_LIVE_LOG"
"""Each hook of a live case appends one line to the file that this variable names."""


class LiveHost(StrEnum):
    """A host with a driver. Amp and Pi have none yet."""

    CLAUDE = "claude"
    CODEX = "codex"
    COPILOT = "copilot"


@dataclass(frozen=True, slots=True, order=True)
class Run:
    """One start of one hook command."""

    event: Event
    marker: str
    """The text that the command of the hook entry passes, so it tells which entry ran."""

    @override
    def __str__(self) -> str:
        return f"{self.event} {self.marker}"


@dataclass(frozen=True, slots=True)
class Observation:
    """Every hook run of one session, without an order.

    A hook that runs twice counts twice, because a host that reads one file in two ways does
    something else than one that reads it once.
    """

    runs: tuple[Run, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "runs", tuple(sorted(self.runs)))

    def without(self, other: Observation) -> tuple[Run, ...]:
        """The runs that the other observation does not have."""
        return tuple(sorted((Counter(self.runs) - Counter(other.runs)).elements()))

    @override
    def __str__(self) -> str:
        return ", ".join(map(str, self.runs)) or "no hook"


def parse_log(host: LiveHost, data: bytes) -> Observation:
    """Read `marker<TAB>payload` lines. The event comes from the payload, so from the host."""
    if data and not data.endswith(b"\n"):
        raise Rejected("UNREADABLE_LOG", f"The last line of the {host} log has no end")
    return Observation(tuple(_run(host, line) for line in data.split(b"\n")[:-1]))


def _run(host: LiveHost, line: bytes) -> Run:
    marker, tab, payload = line.partition(b"\t")
    if not tab or not marker:
        raise Rejected("UNREADABLE_LOG", f"A line of the {host} log is not a marker and a payload")
    where = f"{host} hook payload"
    return Run(_event(host, obj(load(payload, where), where)), marker.decode(errors="replace"))


def _event(host: LiveHost, payload: JsonObject) -> Event:
    if "hook_event_name" in payload:
        native = text(payload["hook_event_name"], "hook_event_name")
        found = names(HookHost(host.value)).event_of(native)
        if found is not None:
            return found.event
        raise Rejected(
            "UNKNOWN_EVENT", f"{host} ran a hook for {native}, which xchg does not model"
        )
    match host:
        case LiveHost.COPILOT:
            return _event_by_fields(payload)
        case LiveHost.CLAUDE | LiveHost.CODEX:
            raise Rejected("UNKNOWN_EVENT", f"A {host} payload does not name its event")


def _event_by_fields(payload: JsonObject) -> Event:
    """A camelCase payload of Copilot names no event, so the fields of each one tell it.

    The payloads of these four were measured. A subagent's stop was not: GitHub documents it with
    an `agentName` beside the `stopReason`, so a payload with that name is no stop of the session.
    """
    fields = frozenset(payload)
    for event, present, absent in (
        (Event.SESSION_START, {"source"}, set[str]()),
        (Event.PROMPT_SUBMIT, {"prompt"}, set[str]()),
        (Event.PRE_TOOL, {"toolName", "toolArgs"}, {"toolResult"}),
        (Event.STOP, {"stopReason"}, {"agentName"}),
    ):
        if fields >= present and not fields & absent:
            return event
    raise Rejected("UNKNOWN_EVENT", f"No modeled Copilot event has the fields {sorted(fields)}")
