"""What a host ran in one session, parsed from the lines that its hooks wrote."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xchg.hookbinding import Event
from xchg.hostrecord import LiveHost, Observation, Run
from xchg.jsonvalue import Rejected, load, obj, text
from xchg.nativehooks import HookHost, names
from xchglive.runhost import UnrecordedHost

if TYPE_CHECKING:
    from xchg.jsonvalue import JsonObject
    from xchglive.runhost import RunHost

LOG_VARIABLE = "XCHG_LIVE_LOG"
"""Each hook of a live case appends one line to the file that this variable names."""


def parse_log(host: RunHost, data: bytes) -> Observation:
    """Read `marker<TAB>payload` lines. The event comes from the payload, so from the host."""
    if data and not data.endswith(b"\n"):
        raise Rejected("UNREADABLE_LOG", f"The last line of the {host} log has no end")
    return Observation(tuple(_run(host, line) for line in data.split(b"\n")[:-1]))


def _run(host: RunHost, line: bytes) -> Run:
    marker, tab, payload = line.partition(b"\t")
    if not tab or not marker:
        raise Rejected("UNREADABLE_LOG", f"A line of the {host} log is not a marker and a payload")
    where = f"{host} hook payload"
    return Run(_event(host, obj(load(payload, where), where)), marker.decode(errors="replace"))


def _event(host: RunHost, payload: JsonObject) -> Event:
    if "hook_event_name" in payload:
        native = text(payload["hook_event_name"], "hook_event_name")
        found = names(_names_of(host)).event_of(native)
        if found is not None:
            return found.event
        raise Rejected(
            "UNKNOWN_EVENT", f"{host} ran a hook for {native}, which xchg does not model"
        )
    match host:
        case LiveHost.COPILOT:
            return _event_by_fields(payload)
        case LiveHost.CLAUDE | LiveHost.CODEX | UnrecordedHost.PI:
            raise Rejected("UNKNOWN_EVENT", f"A {host} payload does not name its event")


def _names_of(host: RunHost) -> HookHost:
    """Whose event names the payload has. The extension of xchg sends the ones of Claude on Pi."""
    match host:
        case LiveHost():
            return HookHost(host.value)
        case UnrecordedHost.PI:
            return HookHost.CLAUDE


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
