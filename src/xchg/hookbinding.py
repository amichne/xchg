"""One hook registration without a host: what starts a command, and the command.

Each event is its own type, so a field that only one event has cannot be stated on another.
Each type checks its own fields when it constructs, so no caller holds an illegal value.
`decode` and `encode` are the only JSON codec. `nativehooks` reads and writes host files.
"""

from __future__ import annotations

import re
from dataclasses import InitVar, dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, ClassVar, override

from xchg.jsonvalue import Rejected, array, encodable, exact, member, obj, string

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xchg.jsonvalue import Json, JsonObject

TYPE = "HOOK_BINDINGS"
SCHEMA_VERSION = 1

ROOT = "${XCHG_PLUGIN_ROOT}"
"""The plugin's directory in a command, in place of every host's own variable."""
REFERENCE = re.compile(
    r"\$(?:\{[^{}$]*(?<![A-Za-z0-9_]))?(?:CLAUDE_|XCHG_)?PLUGIN_ROOT(?![A-Za-z0-9_])"
)
"""A use of any root variable. One that is left beside `ROOT` has a value on some hosts only."""
STATUS = re.compile(r"[^\x00-\x1f\x7f-\x9f\u2028\u2029]+")
MAX_SECONDS = 2**31 - 1


class Event(StrEnum):
    SESSION_START = "SESSION_START"
    PROMPT_SUBMIT = "PROMPT_SUBMIT"
    PRE_TOOL = "PRE_TOOL"
    STOP = "STOP"


class SessionSource(StrEnum):
    """Why a session starts."""

    STARTUP = "STARTUP"
    RESUME = "RESUME"
    CLEAR = "CLEAR"
    COMPACT = "COMPACT"


class Tool(StrEnum):
    """What the tool call that a hook precedes does."""

    FILE_EDIT = "FILE_EDIT"
    SHELL = "SHELL"


def names_one_root(text: str) -> bool:
    """Whether `ROOT` is the only root variable that a command uses."""
    return REFERENCE.search(text.replace(ROOT, " ")) is None


def _exactly(value: object, kind: type[object], where: str) -> None:
    """Refuse another run-time type. `isinstance` would accept `True` as whole seconds."""
    if type(value) is not kind:
        raise Rejected("INVALID_SHAPE", f"{where} must be of type {kind.__name__}")


def _writable(value: str, where: str) -> None:
    _exactly(value, str, where)
    if not encodable(value):
        raise Rejected("INVALID_SHAPE", f"{where} holds half of a surrogate pair")


@dataclass(frozen=True, slots=True)
class Command:
    text: str
    where: InitVar[str]

    def __post_init__(self, where: str) -> None:
        _writable(self.text, where)
        if not self.text or not names_one_root(self.text):
            raise Rejected(
                "INVALID_SHAPE", f"{where} must be a command whose only root variable is {ROOT}"
            )


@dataclass(frozen=True, slots=True)
class Seconds:
    count: int
    where: InitVar[str]

    def __post_init__(self, where: str) -> None:
        _exactly(self.count, int, where)
        if not 1 <= self.count <= MAX_SECONDS:
            raise Rejected("INVALID_SHAPE", f"{where} must be from 1 to {MAX_SECONDS} seconds")


@dataclass(frozen=True, slots=True)
class Status:
    """What a host shows while the command runs."""

    text: str
    where: InitVar[str]

    def __post_init__(self, where: str) -> None:
        _writable(self.text, where)
        if not STATUS.fullmatch(self.text):
            raise Rejected("INVALID_SHAPE", f"{where} must be one line of text")


@dataclass(frozen=True, slots=True)
class SessionSources:
    """At least one source. All of them mean every source."""

    members: frozenset[SessionSource]
    where: InitVar[str]

    def __post_init__(self, where: str) -> None:
        _exactly(self.members, frozenset, where)
        if not self.members:
            raise Rejected("INVALID_SHAPE", f"{where} must name a source")
        for source in self.members:
            _exactly(source, SessionSource, where)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Registration:
    event: ClassVar[Event]
    command: Command
    timeout: Seconds | None
    status: Status | None

    def __post_init__(self) -> None:
        _exactly(self.command, Command, f"{self.event} command")
        if self.timeout is not None:
            _exactly(self.timeout, Seconds, f"{self.event} timeout")
        if self.status is not None:
            _exactly(self.status, Status, f"{self.event} status")


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionStart(_Registration):
    event: ClassVar[Event] = Event.SESSION_START
    sources: SessionSources

    @override
    def __post_init__(self) -> None:
        _Registration.__post_init__(self)
        _exactly(self.sources, SessionSources, f"{self.event} sources")


@dataclass(frozen=True, slots=True, kw_only=True)
class PromptSubmit(_Registration):
    event: ClassVar[Event] = Event.PROMPT_SUBMIT


@dataclass(frozen=True, slots=True, kw_only=True)
class PreTool(_Registration):
    event: ClassVar[Event] = Event.PRE_TOOL
    tool: Tool

    @override
    def __post_init__(self) -> None:
        _Registration.__post_init__(self)
        _exactly(self.tool, Tool, f"{self.event} tool")


@dataclass(frozen=True, slots=True, kw_only=True)
class Stop(_Registration):
    event: ClassVar[Event] = Event.STOP


type Binding = SessionStart | PromptSubmit | PreTool | Stop


def decode(value: Json, where: str) -> tuple[Binding, ...]:
    raw = exact(obj(value, where), {"type", "schemaVersion", "bindings"}, where)
    version = raw.get("schemaVersion")
    if raw.get("type") != TYPE or type(version) is not int or version != SCHEMA_VERSION:
        raise Rejected(
            "UNSUPPORTED_HOOK_BINDINGS", f"{where} is not {TYPE} schemaVersion {SCHEMA_VERSION}"
        )
    listed = f"{where}.bindings"
    return tuple(
        _decoded(item, f"{listed}[{i}]")
        for i, item in enumerate(array(raw.get("bindings"), listed))
    )


def encode(bindings: Sequence[Binding]) -> JsonObject:
    return {
        "type": TYPE,
        "schemaVersion": SCHEMA_VERSION,
        "bindings": [_encoded(binding) for binding in bindings],
    }


_SHARED = {"event", "command", "timeout", "status"}


def _decoded(value: Json, where: str) -> Binding:
    raw = obj(value, where)
    match member(Event, raw.get("event"), f"{where}.event"):
        case Event.SESSION_START:
            _ = exact(raw, _SHARED | {"sources"}, where)
            return SessionStart(
                sources=_sources(raw.get("sources"), f"{where}.sources"),
                command=_command(raw, where),
                timeout=_timeout(raw, where),
                status=_status(raw, where),
            )
        case Event.PROMPT_SUBMIT:
            _ = exact(raw, _SHARED, where)
            return PromptSubmit(
                command=_command(raw, where),
                timeout=_timeout(raw, where),
                status=_status(raw, where),
            )
        case Event.PRE_TOOL:
            _ = exact(raw, _SHARED | {"tool"}, where)
            return PreTool(
                tool=member(Tool, raw.get("tool"), f"{where}.tool"),
                command=_command(raw, where),
                timeout=_timeout(raw, where),
                status=_status(raw, where),
            )
        case Event.STOP:
            _ = exact(raw, _SHARED, where)
            return Stop(
                command=_command(raw, where),
                timeout=_timeout(raw, where),
                status=_status(raw, where),
            )


def _sources(value: Json, where: str) -> SessionSources:
    listed = [member(SessionSource, item, f"{where}[]") for item in array(value, where)]
    sources = SessionSources(frozenset(listed), where)
    if listed != in_order(sources):
        raise Rejected("INVALID_SHAPE", f"{where} must list each source once and in order")
    return sources


def in_order(sources: SessionSources) -> list[SessionSource]:
    return [source for source in SessionSource if source in sources.members]


def _command(raw: JsonObject, where: str) -> Command:
    at = f"{where}.command"
    return Command(string(raw.get("command"), at), at)


def _timeout(raw: JsonObject, where: str) -> Seconds | None:
    value, at = raw.get("timeout"), f"{where}.timeout"
    if value is None:
        return None
    if type(value) is not int:
        raise Rejected("INVALID_SHAPE", f"{at} must be whole seconds")
    return Seconds(value, at)


def _status(raw: JsonObject, where: str) -> Status | None:
    value, at = raw.get("status"), f"{where}.status"
    return None if value is None else Status(string(value, at), at)


def _encoded(binding: Binding) -> JsonObject:
    result: JsonObject = {"event": binding.event.value}
    match binding:
        case SessionStart():
            result["sources"] = [source.value for source in in_order(binding.sources)]
        case PreTool():
            result["tool"] = binding.tool.value
        case PromptSubmit() | Stop():
            pass
    result["command"] = binding.command.text
    if binding.timeout is not None:
        result["timeout"] = binding.timeout.count
    if binding.status is not None:
        result["status"] = binding.status.text
    return result
