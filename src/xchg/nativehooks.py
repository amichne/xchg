"""Read a host's hook file as bindings, and write bindings as a host's hook file.

What a host calls each event, tool, and session source is data in `names`. Each row has its
evidence in `conformance/hooks/native-names.json`, which `cited_rows` reads, and `names` says
which kind of evidence that is. A name without a row is reported as unmodeled and never guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, StrEnum
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import urlsplit

from xchg.hookbinding import (
    MAX_SECONDS,
    NEUTRAL_NAME,
    STATUS,
    Command,
    Event,
    EverySource,
    OnlySources,
    PreTool,
    PromptSubmit,
    Root,
    Seconds,
    SessionSource,
    SessionStart,
    Status,
    Stop,
    Tool,
    decode_sources,
    expands_root,
    in_order,
)
from xchg.hookformat import Format, timeout
from xchg.jsonvalue import Rejected, array, dumps, exact, load, member, obj, string, text

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from xchg.hookbinding import Binding, SessionSources
    from xchg.jsonvalue import Json, JsonObject


class HookHost(StrEnum):
    """A host that registers hooks through a file of commands."""

    CLAUDE = "claude"
    CODEX = "codex"
    COPILOT = "copilot"


class EvidenceKind(StrEnum):
    """What a native name rests on. No kind says that a native host ran it."""

    FILE = "FILE"
    """Someone wrote the name in a file for the host."""
    DOCUMENTATION = "DOCUMENTATION"
    """The host's vendor documents the name."""


class Repository(StrEnum):
    XCHG = "xchg"
    SLOPSENTRAL = "slopsentral"
    KAST = "kast"


@dataclass(frozen=True, slots=True)
class FileEvidence:
    kind: ClassVar[EvidenceKind] = EvidenceKind.FILE
    repository: Repository
    source: str


@dataclass(frozen=True, slots=True)
class Documentation:
    kind: ClassVar[EvidenceKind] = EvidenceKind.DOCUMENTATION
    url: str
    quotation: str
    """The exact text of the page that holds the name."""
    retrieved: date


type Evidence = FileEvidence | Documentation


class NameTable(StrEnum):
    """A table of `native-names.json`."""

    ROOTS = "roots"
    EVENTS = "events"
    TOOLS = "tools"
    SOURCES = "sources"
    STATUS = "status"


class Variable(Enum):
    ROOT = "root"


class Field(Enum):
    STATUS = "status"


type Row = Tool | SessionSources | Field
"""What a neutral value needs a row for. Every host has a name for every `Event`."""
type Meaning = Variable | Event | Row
"""Each neutral value that a host can have a name for."""


class Payload(StrEnum):
    """How a host spells the fields of the JSON that it sends to a hook, as `session_id`.

    A command that reads one of the two finds no field of the other. A host can choose it by the
    spelling of the event.
    """

    SNAKE_CASE = "SNAKE_CASE"
    CAMEL_CASE = "CAMEL_CASE"


class Coverage(StrEnum):
    """How the tools that a matcher matches relate to the tools of its neutral value.

    Those are the tools of the host that change a file, or that run a shell command, as far as
    the vendor's pages name them. `parse` reports where `render` would change it.
    """

    EXACT = "EXACT"
    NARROWER = "NARROWER"
    """The matcher leaves out a tool of the value."""
    WIDER = "WIDER"
    """The matcher also matches a tool outside the value."""
    NOT_STATED = "NOT_STATED"
    """The vendor's page does not say enough to tell."""


@dataclass(frozen=True, slots=True)
class OfTool:
    """What only the matcher of a tool has."""

    event: str
    """The spelling of the event that the matcher belongs to."""
    coverage: Coverage


@dataclass(frozen=True, slots=True)
class NameRow:
    """One spelling of a host.

    `written` has one definition: a host has exactly one written row for each neutral value that
    `render` can write there, and `render` uses that row. A value that `render` refuses has no
    written row. Every other row is read-only.
    """

    meaning: Meaning
    detail: Payload | OfTool | None
    """The payload of an event, or what only the matcher of a tool has. Other rows have none."""
    native: str | None
    written: bool

    @property
    def event(self) -> str | None:
        """The spelling of the event that a matcher of a tool belongs to."""
        return self.detail.event if isinstance(self.detail, OfTool) else None

    @property
    def spelling(self) -> tuple[str | None, str | None]:
        return self.event, self.native


@dataclass(frozen=True, slots=True)
class CitedRow:
    """A row of `native-names.json`: what it states about a host, and the evidence."""

    host: HookHost
    name: NameRow
    evidence: Evidence


NAMES_TYPE = "HOOK_NATIVE_NAMES"
NAMES_VERSION = 2


def cited_rows(value: Json, where: str) -> dict[NameTable, tuple[CitedRow, ...]]:
    """The rows of a `native-names.json` document. Nothing else reads its evidence.

    A document whose written rows are not the ones that `render` uses rejects.
    """
    raw = exact(obj(value, where), {"type", "schemaVersion", *NameTable}, where)
    version = raw.get("schemaVersion")
    if raw.get("type") != NAMES_TYPE or type(version) is not int or version != NAMES_VERSION:
        raise Rejected(
            "UNSUPPORTED_NATIVE_NAMES", f"{where} is not {NAMES_TYPE} schemaVersion {NAMES_VERSION}"
        )
    tables = {
        table: tuple(
            _cited(table, item, f"{where}.{table}[{i}]")
            for i, item in enumerate(array(raw.get(table), f"{where}.{table}"))
        )
        for table in NameTable
    }
    for host in HookHost:
        rows = [row.name for table in tables.values() for row in table if row.host is host]
        _check_written(host, rows, where)
    return tables


def _check_written(host: HookHost, rows: Iterable[NameRow], where: str) -> None:
    """Refuse a table that breaks the definition of `NameRow.written`."""
    written: dict[Meaning, NameRow] = {}
    for row in rows:
        if row.written and written.setdefault(row.meaning, row) is not row:
            raise Rejected(
                "WRITTEN_NAME_CONFLICT",
                f"{where} has two written rows for {_shown(row.meaning)} on {host}",
            )
    rendered = {row.meaning: row for row, _ in names(host).rows() if row.written}
    for meaning in (*written, *rendered):
        stated, used = written.get(meaning), rendered.get(meaning)
        if stated is None or used is None or stated.spelling != used.spelling:
            raise Rejected(
                "WRITTEN_NAME_CONFLICT",
                f"{where} writes {_shown(meaning)} on {host} as {_spelled(stated)}, "
                f"but render writes {_spelled(used)}",
            )


def _spelled(row: NameRow | None) -> str:
    return "nothing" if row is None else repr(row.spelling)


def _shown(meaning: Meaning) -> str:
    match meaning:
        case EverySource():
            return "every session source"
        case OnlySources():
            return f"the session sources {', '.join(in_order(meaning))}"
        case Variable() | Event() | Tool() | Field():
            return meaning.name


def _cited(table: NameTable, value: Json, where: str) -> CitedRow:
    raw = obj(value, where)
    return CitedRow(
        member(HookHost, raw.get("host"), f"{where}.host"),
        _name_row(table, raw, where),
        _evidence(raw.get("evidence"), f"{where}.evidence"),
    )


def _name_row(table: NameTable, raw: JsonObject, where: str) -> NameRow:
    def fields(*names: str) -> None:
        expected = {"host", "written", "evidence", *names}
        if missing := sorted(expected - set(exact(raw, expected, where))):
            raise Rejected("INVALID_SHAPE", f"{where} has no field {missing[0]!r}")

    def named(key: str) -> str:
        return text(raw.get(key), f"{where}.{key}")

    written = raw.get("written")
    if not isinstance(written, bool):
        raise Rejected("INVALID_SHAPE", f"{where}.written must be true or false")
    match table:
        case NameTable.ROOTS:
            fields("variable")
            return NameRow(Variable.ROOT, None, named("variable"), written)
        case NameTable.EVENTS:
            fields("event", "native", "payload")
            event = member(Event, raw.get("event"), f"{where}.event")
            payload = member(Payload, raw.get("payload"), f"{where}.payload")
            return NameRow(event, payload, named("native"), written)
        case NameTable.TOOLS:
            fields("native", "tool", "matcher", "coverage")
            tool = member(Tool, raw.get("tool"), f"{where}.tool")
            coverage = member(Coverage, raw.get("coverage"), f"{where}.coverage")
            return NameRow(tool, OfTool(named("native"), coverage), named("matcher"), written)
        case NameTable.SOURCES:
            fields("sources", "matcher")
            stated = raw.get("matcher")
            matcher = None if stated is None else string(stated, f"{where}.matcher")
            sources = decode_sources(raw.get("sources"), f"{where}.sources")
            return NameRow(sources, None, matcher, written)
        case NameTable.STATUS:
            fields("field")
            return NameRow(Field.STATUS, None, named("field"), written)


def _evidence(value: Json, where: str) -> Evidence:
    raw = obj(value, where)
    match member(EvidenceKind, raw.get("type"), f"{where}.type"):
        case EvidenceKind.FILE:
            _ = exact(raw, {"type", "repository", "source"}, where)
            return FileEvidence(
                member(Repository, raw.get("repository"), f"{where}.repository"),
                text(raw.get("source"), f"{where}.source"),
            )
        case EvidenceKind.DOCUMENTATION:
            _ = exact(raw, {"type", "url", "quotation", "retrieved"}, where)
            return Documentation(
                _page(raw.get("url"), f"{where}.url"),
                text(raw.get("quotation"), f"{where}.quotation"),
                _day(raw.get("retrieved"), f"{where}.retrieved"),
            )


def _page(value: Json, where: str) -> str:
    url = text(value, where)
    try:
        parts = urlsplit(url)
    except ValueError as error:
        raise Rejected("INVALID_SHAPE", f"{where} is not a URL") from error
    if parts.scheme != "https" or not parts.netloc:
        raise Rejected("INVALID_SHAPE", f"{where} must be an https URL")
    return url


def _day(value: Json, where: str) -> date:
    stated = text(value, where)
    try:
        day = date.fromisoformat(stated)
    except ValueError as error:
        raise Rejected("INVALID_SHAPE", f"{where} is not a date") from error
    # `fromisoformat` also reads other forms, such as 20261231.
    if day.isoformat() != stated:
        raise Rejected("INVALID_SHAPE", f"{where} must have the form YYYY-MM-DD")
    return day


class NoRow(Enum):
    """No evidence states what the host calls this."""

    NO_ROW = "NO_ROW"


@dataclass(frozen=True, slots=True)
class Name[Native: str | None]:
    """What a host calls something, and the kind of evidence that states it."""

    native: Native
    evidence: EvidenceKind


@dataclass(frozen=True, slots=True)
class EventName(Name[str]):
    """A spelling of an event, and the payload that the host sends under it."""

    payload: Payload


@dataclass(frozen=True, slots=True)
class ToolName(Name[str]):
    """The matcher of a tool, and how much of the neutral value it covers."""

    coverage: Coverage


@dataclass(frozen=True, slots=True)
class Spellings[Spelling]:
    """Everything that `parse` reads as one meaning, and the one of them that `render` writes."""

    written: Spelling
    also_read: tuple[Spelling, ...] = ()

    @property
    def all(self) -> tuple[Spelling, ...]:
        return (self.written, *self.also_read)


@dataclass(frozen=True, slots=True, kw_only=True)
class WrittenTools:
    """The spelling of the event before a tool call that `render` writes, with its matchers."""

    event: EventName
    file_edit: Spellings[ToolName] | NoRow
    shell: Spellings[ToolName] | NoRow

    def tool(self, tool: Tool) -> Spellings[ToolName] | NoRow:
        match tool:
            case Tool.FILE_EDIT:
                return self.file_edit
            case Tool.SHELL:
                return self.shell


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadTools:
    """A spelling of the event that `parse` only reads, so none of its matchers is written."""

    event: EventName
    file_edit: tuple[ToolName, ...]
    shell: tuple[ToolName, ...]

    def tool(self, tool: Tool) -> tuple[ToolName, ...]:
        match tool:
            case Tool.FILE_EDIT:
                return self.file_edit
            case Tool.SHELL:
                return self.shell


@dataclass(frozen=True, slots=True)
class PreToolNames:
    """Each spelling of the event before a tool call, with the matchers that it gives a meaning.

    Copilot has two spellings of the event, and each one matches other names of the tools.
    """

    written: WrittenTools
    also_read: tuple[ReadTools, ...] = ()

    @property
    def event(self) -> Spellings[EventName]:
        return Spellings(self.written.event, tuple(names.event for names in self.also_read))

    def rewrites(self) -> Iterator[ToolRewrite]:
        targets = {tool: self._written(tool) for tool in Tool}
        for tool in Tool:
            found = self.written.tool(tool)
            if not isinstance(found, NoRow):
                for matcher in found.all:
                    read = ToolSpelling(self.written.event, matcher)
                    yield ToolRewrite(tool, read, targets[tool])
        for names in self.also_read:
            for tool in Tool:
                for matcher in names.tool(tool):
                    yield ToolRewrite(tool, ToolSpelling(names.event, matcher), targets[tool])

    def _written(self, tool: Tool) -> ToolSpelling | NoRow:
        found = self.written.tool(tool)
        return (
            found if isinstance(found, NoRow) else ToolSpelling(self.written.event, found.written)
        )


@dataclass(frozen=True, slots=True)
class SourcesRow:
    """The matchers that mean one set of session sources. None is an entry without a matcher."""

    sources: SessionSources
    matchers: Spellings[Name[str | None]]


@dataclass(frozen=True, slots=True)
class RootRewrite:
    """A spelling of the root variable that `parse` reads, and the one that `render` writes."""

    read: Name[str]
    written: Name[str]


@dataclass(frozen=True, slots=True)
class EventRewrite:
    event: Event
    read: EventName
    written: EventName


@dataclass(frozen=True, slots=True)
class ToolSpelling:
    """A matcher of a tool with the event that it belongs to. A host reads both together."""

    event: EventName
    matcher: ToolName


@dataclass(frozen=True, slots=True)
class ToolRewrite:
    tool: Tool
    read: ToolSpelling
    written: ToolSpelling | NoRow


@dataclass(frozen=True, slots=True)
class SourcesRewrite:
    sources: SessionSources
    read: Name[str | None]
    written: Name[str | None]


type Rewrite = RootRewrite | EventRewrite | ToolRewrite | SourcesRewrite
"""One spelling that `parse` reads, and what `render` writes for its value on the same host.

Both are the same row when the host gets its own spelling back. No field has a second name.
"""


def row_of(rewrite: Rewrite) -> tuple[NameRow, EvidenceKind]:
    """The row of the spelling that `parse` reads, and the kind of its evidence."""
    written = rewrite.read == rewrite.written
    match rewrite:
        case RootRewrite(read=name):
            return NameRow(Variable.ROOT, None, name.native, written), name.evidence
        case EventRewrite(event=event, read=name):
            return NameRow(event, name.payload, name.native, written), name.evidence
        case ToolRewrite(tool=tool, read=ToolSpelling(event=event, matcher=name)):
            detail = OfTool(event.native, name.coverage)
            return NameRow(tool, detail, name.native, written), name.evidence
        case SourcesRewrite(sources=sources, read=name):
            return NameRow(sources, None, name.native, written), name.evidence


@dataclass(frozen=True, slots=True)
class CoverageDiffers:
    """The rewritten matcher covers another part of the tools, so the hook changes its reach."""

    read: Coverage
    written: Coverage


@dataclass(frozen=True, slots=True)
class CoverageNotStated:
    """The matcher changes and neither one has a stated coverage, so its reach can change."""


@dataclass(frozen=True, slots=True)
class PayloadDiffers:
    """The host sends other field names to the rewritten hook, so its command can break."""

    read: Payload
    written: Payload


@dataclass(frozen=True, slots=True)
class NotWritten:
    """`render` refuses the value on this host."""

    row: Row


type Difference = CoverageDiffers | CoverageNotStated | PayloadDiffers | NotWritten


def differences(rewrite: Rewrite) -> tuple[Difference, ...]:
    """Each fact of the table in which a spelling differs from the one that `render` writes."""
    match rewrite:
        case RootRewrite() | SourcesRewrite():
            return ()
        case EventRewrite(read=read, written=written):
            return _payload_change(read, written)
        case ToolRewrite(tool=tool, read=read, written=written):
            match written:
                case NoRow():
                    return (NotWritten(tool),)
                case ToolSpelling():
                    return (
                        *_coverage_change(read.matcher, written.matcher),
                        *_payload_change(read.event, written.event),
                    )


def _payload_change(read: EventName, written: EventName) -> tuple[Difference, ...]:
    if read.payload is written.payload:
        return ()
    return (PayloadDiffers(read.payload, written.payload),)


def _coverage_change(read: ToolName, written: ToolName) -> tuple[Difference, ...]:
    if read == written:
        return ()
    if read.coverage is not written.coverage:
        return (CoverageDiffers(read.coverage, written.coverage),)
    match read.coverage:
        case Coverage.EXACT | Coverage.NARROWER | Coverage.WIDER:
            return ()
        case Coverage.NOT_STATED:
            return (CoverageNotStated(),)


@dataclass(frozen=True, slots=True, kw_only=True)
class Names:
    form: Format
    root: Spellings[Name[str]]
    status: Name[str] | NoRow
    session_start: Spellings[EventName]
    prompt_submit: Spellings[EventName]
    pre_tool: PreToolNames
    stop: Spellings[EventName]
    sources: tuple[SourcesRow, ...]

    def event(self, event: Event) -> Spellings[EventName]:
        match event:
            case Event.SESSION_START:
                return self.session_start
            case Event.PROMPT_SUBMIT:
                return self.prompt_submit
            case Event.PRE_TOOL:
                return self.pre_tool.event
            case Event.STOP:
                return self.stop

    def rewrites(self) -> Iterator[Rewrite]:
        """What `render` does to each spelling that `parse` reads, besides the one of a status."""
        yield from self._roots()
        yield from self._events()
        yield from self.pre_tool.rewrites()
        yield from self._sources()

    def rows(self) -> Iterator[tuple[NameRow, EvidenceKind]]:
        """Every spelling of the host, in the order of `native-names.json`."""
        yield from map(row_of, self.rewrites())
        if not isinstance(self.status, NoRow):
            yield (
                NameRow(Field.STATUS, None, self.status.native, written=True),
                self.status.evidence,
            )

    def _roots(self) -> Iterator[RootRewrite]:
        return (RootRewrite(name, self.root.written) for name in self.root.all)

    def _events(self) -> Iterator[EventRewrite]:
        for event in Event:
            spellings = self.event(event)
            yield from (EventRewrite(event, name, spellings.written) for name in spellings.all)

    def _sources(self) -> Iterator[SourcesRewrite]:
        for row in self.sources:
            written = row.matchers.written
            yield from (SourcesRewrite(row.sources, name, written) for name in row.matchers.all)

    def event_of(self, native: str) -> EventRewrite | None:
        return next((found for found in self._events() if found.read.native == native), None)

    def tool_of(self, native_event: str, matcher: str | None) -> ToolRewrite | None:
        """The tool that a matcher means under one spelling of the event."""
        spelled = (native_event, matcher)
        found = (
            rewrite
            for rewrite in self.pre_tool.rewrites()
            if (rewrite.read.event.native, rewrite.read.matcher.native) == spelled
        )
        return next(found, None)

    def sources_of(self, matcher: str | None) -> SourcesRewrite | None:
        """The sources that a native matcher means, or None when no row has it."""
        return next((found for found in self._sources() if found.read.native == matcher), None)

    def roots_in(self, command: str) -> tuple[RootRewrite, ...]:
        """Each spelling of the root variable that a command uses."""
        return tuple(
            found
            for found in self._roots()
            if any(root.of(found.read.native) in command for root in Root)
        )

    def matcher_of(self, sources: SessionSources) -> Name[str | None] | NoRow:
        """The matcher to write for a set of sources. None is an entry without a matcher."""
        written = (row.matchers.written for row in self.sources if row.sources == sources)
        return next(written, NoRow.NO_ROW)


def _only(*sources: SessionSource) -> OnlySources:
    return OnlySources(frozenset(sources), "names")


def _file[Native: str | None](native: Native) -> Name[Native]:
    return Name(native, EvidenceKind.FILE)


def _documented[Native: str | None](native: Native) -> Name[Native]:
    return Name(native, EvidenceKind.DOCUMENTATION)


def _event(name: Name[str], payload: Payload) -> EventName:
    return EventName(name.native, name.evidence, payload)


def _tool(name: Name[str], coverage: Coverage) -> ToolName:
    return ToolName(name.native, name.evidence, coverage)


_EVERY = SourcesRow(EverySource(), Spellings(_file(None), (_documented("*"), _documented(""))))
_STARTUP = _only(SessionSource.STARTUP)
_RESUME = _only(SessionSource.RESUME)
_CLEAR = _only(SessionSource.CLEAR)
_COMPACT = _only(SessionSource.COMPACT)
_FORK = _only(SessionSource.FORK)
_BEFORE_FORK = _only(
    SessionSource.STARTUP, SessionSource.RESUME, SessionSource.CLEAR, SessionSource.COMPACT
)
"""What a hook file lists that was written before hosts had `fork`."""

_CLAUDE = Names(
    form=Format.CLAUDE,
    root=Spellings(_file("CLAUDE_PLUGIN_ROOT")),
    status=_file("statusMessage"),
    session_start=Spellings(_event(_file("SessionStart"), Payload.SNAKE_CASE)),
    prompt_submit=Spellings(_event(_documented("UserPromptSubmit"), Payload.SNAKE_CASE)),
    pre_tool=PreToolNames(
        WrittenTools(
            event=_event(_documented("PreToolUse"), Payload.SNAKE_CASE),
            file_edit=Spellings(
                _tool(_documented("Edit|Write"), Coverage.NARROWER),
                (_tool(_documented("Edit, Write"), Coverage.NARROWER),),
            ),
            shell=Spellings(
                _tool(_documented("Bash"), Coverage.NARROWER),
                (_tool(_documented("^Bash$"), Coverage.NARROWER),),
            ),
        )
    ),
    stop=Spellings(_event(_documented("Stop"), Payload.SNAKE_CASE)),
    sources=(
        _EVERY,
        SourcesRow(_STARTUP, Spellings(_file("startup"))),
        SourcesRow(_RESUME, Spellings(_documented("resume"))),
        SourcesRow(_CLEAR, Spellings(_documented("clear"))),
        SourcesRow(_COMPACT, Spellings(_documented("compact"))),
        SourcesRow(_FORK, Spellings(_documented("fork"))),
    ),
)
_CODEX = Names(
    form=Format.CLAUDE,
    root=Spellings(_file("PLUGIN_ROOT"), (_documented("CLAUDE_PLUGIN_ROOT"),)),
    status=_file("statusMessage"),
    session_start=Spellings(_event(_file("SessionStart"), Payload.SNAKE_CASE)),
    prompt_submit=Spellings(_event(_file("UserPromptSubmit"), Payload.SNAKE_CASE)),
    pre_tool=PreToolNames(
        WrittenTools(
            event=_event(_file("PreToolUse"), Payload.SNAKE_CASE),
            file_edit=Spellings(
                _tool(_file("Edit|Write|MultiEdit|NotebookEdit|apply_patch"), Coverage.NOT_STATED),
                (
                    _tool(_documented("Edit|Write"), Coverage.NOT_STATED),
                    _tool(_documented("apply_patch"), Coverage.NOT_STATED),
                    _tool(_documented("^apply_patch$"), Coverage.EXACT),
                    _tool(_documented("Edit"), Coverage.NOT_STATED),
                    _tool(_documented("Write"), Coverage.NOT_STATED),
                ),
            ),
            shell=Spellings(
                _tool(_documented("Bash"), Coverage.NOT_STATED),
                (_tool(_documented("^Bash$"), Coverage.EXACT),),
            ),
        )
    ),
    stop=Spellings(_event(_file("Stop"), Payload.SNAKE_CASE)),
    sources=(
        _EVERY,
        SourcesRow(_BEFORE_FORK, Spellings(_file("^(startup|resume|clear|compact)$"))),
        SourcesRow(
            _only(*SessionSource), Spellings(_documented("startup|resume|clear|compact|fork"))
        ),
        SourcesRow(
            _only(SessionSource.STARTUP, SessionSource.RESUME),
            Spellings(_documented("startup|resume")),
        ),
        SourcesRow(_STARTUP, Spellings(_documented("startup"))),
        SourcesRow(_RESUME, Spellings(_documented("resume"))),
        SourcesRow(_CLEAR, Spellings(_documented("clear"))),
        SourcesRow(_COMPACT, Spellings(_documented("compact"), (_documented("^compact$"),))),
        SourcesRow(_FORK, Spellings(_documented("fork"))),
    ),
)
_COPILOT = Names(
    form=Format.COPILOT,
    root=Spellings(
        _file("PLUGIN_ROOT"),
        (_documented("COPILOT_PLUGIN_ROOT"), _documented("CLAUDE_PLUGIN_ROOT")),
    ),
    status=NoRow.NO_ROW,
    session_start=Spellings(
        _event(_file("sessionStart"), Payload.CAMEL_CASE),
        (_event(_documented("SessionStart"), Payload.SNAKE_CASE),),
    ),
    prompt_submit=Spellings(
        _event(_documented("userPromptSubmitted"), Payload.CAMEL_CASE),
        (_event(_documented("UserPromptSubmit"), Payload.SNAKE_CASE),),
    ),
    pre_tool=PreToolNames(
        WrittenTools(
            event=_event(_file("preToolUse"), Payload.CAMEL_CASE),
            file_edit=NoRow.NO_ROW,
            shell=Spellings(_tool(_file("bash"), Coverage.NARROWER)),
        ),
        (
            ReadTools(  # noqa: S604 - `shell` is a tool here, and nothing runs.
                event=_event(_documented("PreToolUse"), Payload.SNAKE_CASE),
                file_edit=(_tool(_documented("Edit|Write"), Coverage.EXACT),),
                shell=(_tool(_documented("Bash"), Coverage.EXACT),),
            ),
        ),
    ),
    stop=Spellings(
        _event(_documented("agentStop"), Payload.CAMEL_CASE),
        (_event(_documented("Stop"), Payload.SNAKE_CASE),),
    ),
    sources=(SourcesRow(EverySource(), Spellings(_file(None))),),
)


def names(host: HookHost) -> Names:
    match host:
        case HookHost.CLAUDE:
            return _CLAUDE
        case HookHost.CODEX:
            return _CODEX
        case HookHost.COPILOT:
            return _COPILOT


class Feature(StrEnum):
    """What a binding cannot state about a native entry."""

    UNKNOWN_EVENT = "UNKNOWN_EVENT"
    """The host's table has no row for the event."""
    MATCHER = "MATCHER"
    """The host's table has no row for the matcher, or for its absence, on this event."""
    EXTRA_FIELD = "EXTRA_FIELD"
    HOOK_TYPE = "HOOK_TYPE"
    """The hook is not a command."""
    POWERSHELL = "POWERSHELL"
    SEVERAL_COMMANDS = "SEVERAL_COMMANDS"
    NO_COMMAND = "NO_COMMAND"
    ROOT_VARIABLE = "ROOT_VARIABLE"
    """The command names a root variable outside the forms of `hookbinding.Word` for its host."""
    TIMEOUT = "TIMEOUT"
    """The timeout is not whole seconds that a binding can hold, or it is null."""
    STATUS = "STATUS"
    """The status is not one line of text, or it is null."""


@dataclass(frozen=True, slots=True)
class Unmodeled:
    """A part of a hook file that no binding states. It names the first reason only."""

    feature: Feature
    where: str


@dataclass(frozen=True, slots=True)
class Exact:
    """Each spelling is the written one, so `render` gives the entry back to its host."""

    binding: Binding


@dataclass(frozen=True, slots=True)
class SpellingOnly:
    """`render` writes another spelling, and the table states no difference between the two."""

    binding: Binding


@dataclass(frozen=True, slots=True)
class Respelled:
    """`render` refuses the entry, or writes one that can mean something else on its host."""

    binding: Binding
    differences: tuple[Difference, *tuple[Difference, ...]]


type Read = Exact | SpellingOnly | Respelled
"""An entry that a binding states, and what `render` would do to it on the same host.

A caller that takes the binding of a `Respelled` and ignores its differences drops a reported loss.
"""
type Entry = Read | Unmodeled


def parse(host: HookHost, data: bytes) -> tuple[Entry, ...]:
    """Each native entry in file order, after each field that belongs to no entry.

    A file of another shape rejects.
    """
    table, file = names(host), f"{host.value} hook file"
    raw = obj(load(data, file), file)
    fields = _file_fields(raw, table.form, file)
    entries: list[Entry] = [
        Unmodeled(Feature.EXTRA_FIELD, field) for field in raw if field not in fields
    ]
    for event, items in obj(raw.get("hooks"), f"{file}: hooks").items():
        for i, item in enumerate(array(items, f"{file}: {event}")):
            entries.append(_entry(item, event, _Place(file, f"{event}[{i}]"), table))
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class _Place:
    file: str
    spot: str

    @property
    def full(self) -> str:
        return f"{self.file}: {self.spot}"

    def under(self, part: str) -> _Place:
        return _Place(self.file, self.spot + part)


@dataclass(frozen=True, slots=True)
class _Run:
    """What a command hook runs, whatever starts it."""

    command: Command
    timeout: Seconds | None
    status: Status | None
    roots: tuple[RootRewrite, ...]


@dataclass(frozen=True, slots=True)
class _Fields:
    """The fields of one command hook in a format, besides its status."""

    command: str
    timeout: str
    others: frozenset[str]


_GROUPED = _Fields("command", "timeout", frozenset({"type"}))
_FLAT = _Fields("bash", "timeoutSec", frozenset({"type", "matcher"}))


def _file_fields(raw: JsonObject, form: Format, file: str) -> set[str]:
    match form:
        case Format.CLAUDE:
            return {"hooks"}
        case Format.COPILOT:
            version = raw.get("version")
            if type(version) is not int or version != 1:
                raise Rejected("INVALID_SHAPE", f"{file} must have version 1")
            return {"version", "hooks"}


def _entry(value: Json, event: str, place: _Place, table: Names) -> Entry:
    raw = obj(value, place.full)
    stated = raw.get("matcher")
    matcher = None if stated is None else string(stated, place.under(".matcher").full)
    match table.form:
        case Format.CLAUDE:
            run = _group(raw, place, table)
        case Format.COPILOT:
            run = _flat(raw, place, table)
    match run:
        case Unmodeled():
            return run
        case _Run():
            entry = _bound(event, matcher, run, place, table)
    # What a host does with a null matcher is unknown, so it does not read as an absent one.
    if "matcher" in raw and stated is None and not isinstance(entry, Unmodeled):
        return Unmodeled(Feature.MATCHER, place.under(".matcher").spot)
    return entry


def _group(raw: JsonObject, place: _Place, table: Names) -> _Run | Unmodeled:
    """A Claude or Codex entry: a matcher and the hooks that it starts."""
    listed = place.under(".hooks")
    runs = [
        _grouped(obj(item, listed.under(f"[{i}]").full), listed.under(f"[{i}]"), table)
        for i, item in enumerate(array(raw.get("hooks"), listed.full))
    ]
    extra = [field for field in raw if field not in {"matcher", "hooks"}]
    if extra:
        return Unmodeled(Feature.EXTRA_FIELD, place.under(f".{extra[0]}").spot)
    if not runs:
        return Unmodeled(Feature.NO_COMMAND, listed.spot)
    if len(runs) > 1:
        return Unmodeled(Feature.SEVERAL_COMMANDS, listed.spot)
    return runs[0]


def _grouped(raw: JsonObject, place: _Place, table: Names) -> _Run | Unmodeled:
    if not _is_command(raw, place):
        return Unmodeled(Feature.HOOK_TYPE, place.spot)
    return _run(raw, place, table, _GROUPED)


def _flat(raw: JsonObject, place: _Place, table: Names) -> _Run | Unmodeled:
    """A Copilot entry: one hook that also holds its matcher."""
    if not _is_command(raw, place):
        return Unmodeled(Feature.HOOK_TYPE, place.spot)
    if "powershell" in raw:
        return Unmodeled(Feature.POWERSHELL, place.under(".powershell").spot)
    return _run(raw, place, table, _FLAT)


def _is_command(raw: JsonObject, place: _Place) -> bool:
    return text(raw.get("type"), place.under(".type").full) == "command"


def _run(raw: JsonObject, place: _Place, table: Names, fields: _Fields) -> _Run | Unmodeled:
    """The parts of a command hook, or the first one that a binding cannot hold."""
    known = {fields.command, fields.timeout, *fields.others}
    status: Status | Unmodeled | None = None
    if not isinstance(table.status, NoRow):
        field = table.status.native
        known.add(field)
        status = _status(raw, place.under(f".{field}"), field)
    at = place.under(f".{fields.command}")
    stated = text(raw.get(fields.command), at.full)
    command = _command(stated, at, table)
    seconds = _seconds(raw, place.under(f".{fields.timeout}"), fields.timeout)
    extra = [field for field in raw if field not in known]
    if extra:
        return Unmodeled(Feature.EXTRA_FIELD, place.under(f".{extra[0]}").spot)
    if isinstance(command, Unmodeled):
        return command
    if isinstance(seconds, Unmodeled):
        return seconds
    if isinstance(status, Unmodeled):
        return status
    return _Run(command, seconds, status, table.roots_in(stated))


def _renamed(text: str, before: str, after: str) -> str:
    """The command with another name for the root variable, and each spelling as it was."""
    for root in Root:
        text = text.replace(root.of(before), root.of(after))
    return text


def _command(value: str, place: _Place, table: Names) -> Command | Unmodeled:
    neutral = value
    for name in table.root.all:
        neutral = _renamed(neutral, name.native, NEUTRAL_NAME)
    # The neutral variable has no value on a host, so a file that holds it does not mean the root.
    if NEUTRAL_NAME in value or not expands_root(neutral):
        return Unmodeled(Feature.ROOT_VARIABLE, place.spot)
    return Command(neutral, place.full)


def _seconds(raw: JsonObject, place: _Place, field: str) -> Seconds | Unmodeled | None:
    if field not in raw:
        return None
    value = timeout(raw[field], place.full)
    # What a host does with a null field is unknown, so it does not read as an absent one.
    if value is None or isinstance(value, float) or not 1 <= value <= MAX_SECONDS:
        return Unmodeled(Feature.TIMEOUT, place.spot)
    return Seconds(value, place.full)


def _status(raw: JsonObject, place: _Place, field: str) -> Status | Unmodeled | None:
    if field not in raw:
        return None
    # A null status is unknown in the same way as a null timeout.
    if raw[field] is None:
        return Unmodeled(Feature.STATUS, place.spot)
    value = string(raw[field], place.full)
    if not STATUS.fullmatch(value):
        return Unmodeled(Feature.STATUS, place.spot)
    return Status(value, place.full)


def _bound(event: str, matcher: str | None, run: _Run, place: _Place, table: Names) -> Entry:
    """The binding that the host's table gives an entry."""
    unmatched = Unmodeled(Feature.MATCHER, place.under(".matcher").spot)
    command, seconds, status = run.command, run.timeout, run.status
    spelled = table.event_of(event)
    if spelled is None:
        return Unmodeled(Feature.UNKNOWN_EVENT, place.spot)
    match spelled.event:
        case Event.SESSION_START:
            found = table.sources_of(matcher)
            if found is None:
                return unmatched
            binding = SessionStart(
                sources=found.sources, command=command, timeout=seconds, status=status
            )
            rewrites = (spelled, found)
        case Event.PRE_TOOL:
            found = table.tool_of(event, matcher)
            if found is None:
                return unmatched
            binding = PreTool(tool=found.tool, command=command, timeout=seconds, status=status)
            # The spelling of a tool holds the one of its event.
            rewrites = (found,)
        case Event.PROMPT_SUBMIT:
            if matcher is not None:
                return unmatched
            binding = PromptSubmit(command=command, timeout=seconds, status=status)
            rewrites = (spelled,)
        case Event.STOP:
            if matcher is not None:
                return unmatched
            binding = Stop(command=command, timeout=seconds, status=status)
            rewrites = (spelled,)
    return _read(binding, *rewrites, *run.roots)


def _read(binding: Binding, *rewrites: Rewrite) -> Read:
    """The binding of an entry, with what `render` would do to each spelling in it."""
    found = [difference for rewrite in rewrites for difference in differences(rewrite)]
    if found:
        first, *others = found
        return Respelled(binding, (first, *others))
    kept = all(rewrite.read == rewrite.written for rewrite in rewrites)
    return Exact(binding) if kept else SpellingOnly(binding)


@dataclass(frozen=True, slots=True)
class MissingRows:
    """The host's table has no name for a part of a binding."""

    host: HookHost
    rows: tuple[Row, ...]


@dataclass(frozen=True, slots=True)
class SplitEvent:
    """A host file states an event once, so it cannot hold another event inside its entries."""

    host: HookHost
    event: Event


type Refused = MissingRows | SplitEvent


@dataclass(frozen=True, slots=True)
class _Stated:
    """A binding in a host's names."""

    event: str
    matcher: str | None
    command: str
    timeout: int | None
    status: tuple[str, str] | None
    """The field and its text."""


def render(host: HookHost, bindings: Sequence[Binding]) -> bytes | Refused:
    """The host's file for the bindings, or what the host cannot state."""
    table = names(host)
    entries: dict[str, list[Json]] = {}
    rows: list[Row] = []
    split: list[Event] = []
    for binding in bindings:
        match _stated(binding, table):
            case _Stated() as stated:
                if stated.event in entries and stated.event != next(reversed(entries)):
                    split.append(binding.event)
                entries.setdefault(stated.event, []).append(_native(stated, table.form))
            case tuple() as missing:
                rows += [row for row in missing if row not in rows]
    if rows:
        return MissingRows(host, tuple(rows))
    if split:
        return SplitEvent(host, split[0])
    hooks: JsonObject = dict(entries.items())
    match table.form:
        case Format.CLAUDE:
            return dumps({"hooks": hooks})
        case Format.COPILOT:
            return dumps({"version": 1, "hooks": hooks})


def _stated(binding: Binding, table: Names) -> _Stated | tuple[Row, ...]:
    missing: list[Row] = []
    matcher: Name[str] | Name[str | None] | None = None
    match binding:
        case SessionStart():
            found = table.matcher_of(binding.sources)
            if isinstance(found, NoRow):
                missing.append(binding.sources)
            else:
                matcher = found
        case PreTool():
            found = table.pre_tool.written.tool(binding.tool)
            if isinstance(found, NoRow):
                missing.append(binding.tool)
            else:
                matcher = found.written
        case PromptSubmit() | Stop():
            pass
    status = None
    if binding.status is not None:
        if isinstance(table.status, NoRow):
            missing.append(Field.STATUS)
        else:
            status = (table.status.native, binding.status.text)
    if missing:
        return tuple(missing)
    command = _renamed(binding.command.text, NEUTRAL_NAME, table.root.written.native)
    seconds = None if binding.timeout is None else binding.timeout.count
    native = None if matcher is None else matcher.native
    event = table.event(binding.event).written.native
    return _Stated(event, native, command, seconds, status)


def _native(stated: _Stated, form: Format) -> JsonObject:
    matcher: JsonObject = {} if stated.matcher is None else {"matcher": stated.matcher}
    status: JsonObject = {} if stated.status is None else dict((stated.status,))
    match form:
        case Format.CLAUDE:
            return {**matcher, "hooks": [{**_written(stated, _GROUPED), **status}]}
        case Format.COPILOT:
            return {**_written(stated, _FLAT), **matcher, **status}


def _written(stated: _Stated, fields: _Fields) -> JsonObject:
    run: JsonObject = {"type": "command", fields.command: stated.command}
    return run if stated.timeout is None else {**run, fields.timeout: stated.timeout}
