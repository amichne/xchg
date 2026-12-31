"""One hook registration without a host: what starts a command, and the command.

Each event is its own type, so a field that only one event has cannot be stated on another.
Each type checks its own fields when it constructs, so no caller holds an illegal value.
`decode` and `encode` are the only JSON codec. `nativehooks` reads and writes host files.
"""

from __future__ import annotations

import re
from dataclasses import InitVar, dataclass
from enum import Enum, StrEnum
from typing import TYPE_CHECKING, ClassVar, override

from xchg.jsonvalue import Rejected, array, encodable, exact, member, obj, string

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xchg.jsonvalue import Json, JsonObject

TYPE = "HOOK_BINDINGS"
SCHEMA_VERSION = 3

NEUTRAL_NAME = "XCHG_PLUGIN_ROOT"
"""The variable for the plugin's directory in a command, in place of every host's own one."""
ROOT_NAME = "PLUGIN_ROOT"
"""The part that the names of all root variables share."""
QUOTING = re.compile(r"""[\\'"\n]""")
"""A character that a shell can delete while it reads a word.

It deletes a backslash with the newline after it before it finds the words, and then each quote
and backslash that quotes. So text without these characters holds every name that the shell
reads, however the command splits it.
"""
CHARACTER = "[A-Za-z0-9_./-]"
"""A character that every shell reads as itself, in double quotes and outside them."""


class Root(Enum):
    """How a command writes the root variable: what stands before its name, and after it.

    A shell reads both spellings the same. A command keeps the one that its author wrote.
    """

    BRACED = ("${", "}")
    UNBRACED = ("$", "")

    def of(self, name: str) -> str:
        before, after = self.value
        return before + name + after

    @property
    def neutral(self) -> str:
        return self.of(NEUTRAL_NAME)


class Part(Enum):
    """What varies at a place in a word, as the pattern of its legal texts."""

    ANY = f"{CHARACTER}*"
    SOME = f"{CHARACTER}+"
    ROOT = "(?:" + "|".join(re.escape(root.neutral) for root in Root) + ")"


class Word(Enum):
    """Each word of a command that uses the root variable, as its parts in order.

    One space separates two words. These are all the forms in which such a command is legal, so
    nothing in it can assign the variable, quote it as text, or start another command. A form
    that is missing here is refused, even when a shell would expand the variable in it.
    """

    PLAIN = (Part.SOME,)
    BARE_ROOT = (Part.ROOT,)
    BARE_PATH = (Part.ROOT, "/", Part.ANY)
    QUOTED_ROOT = ('"', Part.ROOT, '"')
    QUOTED_PATH = ('"', Part.ROOT, "/", Part.ANY, '"')

    @property
    def pattern(self) -> str:
        return "".join(
            part.value if isinstance(part, Part) else re.escape(part) for part in self.value
        )


_WORD = "(?:" + "|".join(word.pattern for word in Word) + ")"
ROOTED = re.compile(f"{_WORD}(?: {_WORD})*")
"""A whole command in which a shell surely puts the plugin's directory in place of a `Root`."""
_ROOTS = re.compile(Part.ROOT.value)
_GAP = r"""(?:\\\n|[\\'"])*"""
"""What a shell can delete between two characters of one name. A bare newline ends a name."""
_QUOTED = re.compile(r"""\\.|"(?:[^"\\]|\\.)*"|'[^']*'""", re.DOTALL)
"""A quoted character, or a whole quotation. A single quote in double quotes starts none."""
_NESTING = re.compile(r"""[\n`]|\$[('"]|\$\{[^}]*['"]""")
"""What can start a place with quotes of its own, or one in which a quote is only text.

Those are another line, such as one of a here-document, a command substitution, a `$'` string,
and the default of an expansion.
"""
STATUS = re.compile(r"[^\x00-\x1f\x7f-\x9f\u2028\u2029]+")
MAX_SECONDS = 2**31 - 1


class Event(StrEnum):
    SESSION_START = "SESSION_START"
    PROMPT_SUBMIT = "PROMPT_SUBMIT"
    PRE_TOOL = "PRE_TOOL"
    STOP = "STOP"


class SessionSource(StrEnum):
    """Each reason for a session's start that a host names today. A host can add one later."""

    STARTUP = "STARTUP"
    RESUME = "RESUME"
    CLEAR = "CLEAR"
    COMPACT = "COMPACT"
    FORK = "FORK"


class Tool(StrEnum):
    """What the tool call that a hook precedes does."""

    FILE_EDIT = "FILE_EDIT"
    SHELL = "SHELL"


class Payload(StrEnum):
    """How the JSON that a command receives spells its fields.

    A field with a name of one word can have the same name in both, as `cwd` has on Copilot. A
    field with a longer name has another one in each, so a command that reads `session_id` finds
    nothing under `CAMEL_CASE`. Its author wrote it for one of the two, so a binding states which.
    """

    SNAKE_CASE = "SNAKE_CASE"
    """As in `session_id`."""
    CAMEL_CASE = "CAMEL_CASE"
    """As in `sessionId`."""


def names_root(text: str) -> bool:
    """Whether a shell can read the name of a root variable in a command."""
    return ROOT_NAME in QUOTING.sub("", text)


def expands_root(text: str) -> bool:
    """Whether a command names a root variable only where a shell surely expands a `Root`.

    A command that names none has nothing to expand. One that names it in another way, as
    `printenv PLUGIN_ROOT` does, means something else on another host.
    """
    if not names_root(text):
        return True
    return ROOTED.fullmatch(text) is not None and not names_root(_ROOTS.sub(" ", text))


class Extent(StrEnum):
    """Which names a documented spelling of an environment variable stands for."""

    NAME = "NAME"
    """The one that it spells."""
    PREFIX = "PREFIX"
    """Each one that starts with it."""


VARIABLE = re.compile("[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True, slots=True)
class HostVariable:
    """An environment variable that a host sets for the command of a hook, or a family of them."""

    spelling: str
    extent: Extent
    where: InitVar[str]

    def __post_init__(self, where: str) -> None:
        _exactly(self.spelling, str, where)
        _exactly(self.extent, Extent, where)
        if not VARIABLE.fullmatch(self.spelling):
            raise Rejected("INVALID_SHAPE", f"{where} must be the name of a variable")

    def includes(self, name: str) -> bool:
        match self.extent:
            case Extent.NAME:
                return name == self.spelling
            case Extent.PREFIX:
                return name.startswith(self.spelling)

    def named_in(self, command: str) -> frozenset[str]:
        """Each name of this variable that a command holds as a whole word.

        The word counts wherever it stands, as in `$NAME`, `${NAME:-x}`, and `printenv NAME`,
        because no list of the ways to read a variable is complete. In single quotes it is text.
        """
        spelled = _GAP.join(self.spelling)
        match self.extent:
            case Extent.NAME:
                word = spelled
            case Extent.PREFIX:
                word = f"{spelled}(?:{_GAP}[A-Za-z0-9_])*"
        whole = f"(?<![A-Za-z0-9_]){word}(?![A-Za-z0-9_])"
        found = re.finditer(whole, _without_text(command))
        return frozenset(QUOTING.sub("", match[0]) for match in found)


def _without_text(command: str) -> str:
    """A command with nothing in its single quotes, or as it is where quotes can nest."""
    if _NESTING.search(command):
        return command
    return _QUOTED.sub(lambda found: "''" if found[0].startswith("'") else found[0], command)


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
        if not self.text or not expands_root(self.text):
            raise Rejected(
                "INVALID_SHAPE",
                f"{where} must be a command without a root variable, "
                f"or with {Root.BRACED.neutral} in plain words",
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


class SourcesType(StrEnum):
    EVERY = "EVERY"
    ONLY = "ONLY"


@dataclass(frozen=True, slots=True)
class EverySource:
    """No filter: every reason that a host has now, and each one that it adds later."""


@dataclass(frozen=True, slots=True)
class OnlySources:
    """At least one source by name. Even a list of every `SessionSource` is not `EverySource`."""

    members: frozenset[SessionSource]
    where: InitVar[str]

    def __post_init__(self, where: str) -> None:
        _exactly(self.members, frozenset, where)
        if not self.members:
            raise Rejected("INVALID_SHAPE", f"{where} must name a source")
        for source in self.members:
            _exactly(source, SessionSource, where)


type SessionSources = EverySource | OnlySources


@dataclass(frozen=True, slots=True, kw_only=True)
class _Registration:
    event: ClassVar[Event]
    payload: Payload
    command: Command
    timeout: Seconds | None
    status: Status | None

    def __post_init__(self) -> None:
        _exactly(self.payload, Payload, f"{self.event} payload")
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
        if type(self.sources) is not EverySource:
            _exactly(self.sources, OnlySources, f"{self.event} sources")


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


_SHARED = {"event", "payload", "command", "timeout", "status"}


def _decoded(value: Json, where: str) -> Binding:
    raw = obj(value, where)
    match member(Event, raw.get("event"), f"{where}.event"):
        case Event.SESSION_START:
            _ = exact(raw, _SHARED | {"sources"}, where)
            return SessionStart(
                sources=decode_sources(raw.get("sources"), f"{where}.sources"),
                payload=_payload(raw, where),
                command=_command(raw, where),
                timeout=_timeout(raw, where),
                status=_status(raw, where),
            )
        case Event.PROMPT_SUBMIT:
            _ = exact(raw, _SHARED, where)
            return PromptSubmit(
                payload=_payload(raw, where),
                command=_command(raw, where),
                timeout=_timeout(raw, where),
                status=_status(raw, where),
            )
        case Event.PRE_TOOL:
            _ = exact(raw, _SHARED | {"tool"}, where)
            return PreTool(
                tool=member(Tool, raw.get("tool"), f"{where}.tool"),
                payload=_payload(raw, where),
                command=_command(raw, where),
                timeout=_timeout(raw, where),
                status=_status(raw, where),
            )
        case Event.STOP:
            _ = exact(raw, _SHARED, where)
            return Stop(
                payload=_payload(raw, where),
                command=_command(raw, where),
                timeout=_timeout(raw, where),
                status=_status(raw, where),
            )


def decode_sources(value: Json, where: str) -> SessionSources:
    raw = obj(value, where)
    match member(SourcesType, raw.get("type"), f"{where}.type"):
        case SourcesType.EVERY:
            _ = exact(raw, {"type"}, where)
            return EverySource()
        case SourcesType.ONLY:
            _ = exact(raw, {"type", "names"}, where)
            return _only(raw.get("names"), f"{where}.names")


def _only(value: Json, where: str) -> OnlySources:
    listed = [member(SessionSource, item, f"{where}[]") for item in array(value, where)]
    sources = OnlySources(frozenset(listed), where)
    if listed != in_order(sources):
        raise Rejected("INVALID_SHAPE", f"{where} must list each source once and in order")
    return sources


def in_order(sources: OnlySources) -> list[SessionSource]:
    return [source for source in SessionSource if source in sources.members]


def _payload(raw: JsonObject, where: str) -> Payload:
    return member(Payload, raw.get("payload"), f"{where}.payload")


def _command(raw: JsonObject, where: str) -> Command:
    at = f"{where}.command"
    return Command(string(raw.get("command"), at), at)


def _timeout(raw: JsonObject, where: str) -> Seconds | None:
    """The stated timeout. Null is not an absent field, so it rejects."""
    if "timeout" not in raw:
        return None
    value, at = raw["timeout"], f"{where}.timeout"
    if type(value) is not int:
        raise Rejected("INVALID_SHAPE", f"{at} must be whole seconds")
    return Seconds(value, at)


def _status(raw: JsonObject, where: str) -> Status | None:
    """The stated status. Null is not an absent field, so it rejects."""
    if "status" not in raw:
        return None
    at = f"{where}.status"
    return Status(string(raw["status"], at), at)


def _encoded_sources(sources: SessionSources) -> JsonObject:
    match sources:
        case EverySource():
            return {"type": SourcesType.EVERY.value}
        case OnlySources():
            names: list[Json] = [source.value for source in in_order(sources)]
            return {"type": SourcesType.ONLY.value, "names": names}


def _encoded(binding: Binding) -> JsonObject:
    result: JsonObject = {"event": binding.event.value, "payload": binding.payload.value}
    match binding:
        case SessionStart():
            result["sources"] = _encoded_sources(binding.sources)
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
