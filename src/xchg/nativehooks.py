"""Read a host's hook file as bindings, and write bindings as a host's hook file.

What a host calls each event, tool, and session source is data in `names`. Each row has its
evidence in `conformance/hooks/native-names.json`, which `cited_names` reads, and `names` says
which kind of evidence that is. A list of session sources has a `ListForm` for each host in place
of a row for each set. A name without a row is reported as unmodeled and never guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from enum import Enum, StrEnum
from typing import TYPE_CHECKING, ClassVar, Final, Literal
from urllib.parse import urlsplit

from xchg import claudeshape, codexshape
from xchg.hookbinding import (
    MAX_SECONDS,
    NEUTRAL_NAME,
    STATUS,
    Command,
    Event,
    EverySource,
    Extent,
    HostVariable,
    OnlySources,
    Payload,
    PreTool,
    PromptSubmit,
    Root,
    Scope,
    Seconds,
    SessionSource,
    SessionStart,
    Status,
    Stop,
    Tool,
    decode_sources,
    expands_root,
    in_order,
    named_in,
)
from xchg.hookformat import Format, timeout
from xchg.jsonvalue import Rejected, array, dumps, exact, load, member, obj, string, text

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from xchg.hookbinding import Binding, SessionSources
    from xchg.hooktranslate import HookSide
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


type Meaning = Variable | Event | Tool | SessionSources | Field
"""Each neutral value that a host can have a name for."""


class Coverage(StrEnum):
    """How the tools that a matcher matches relate to the tools of its neutral value.

    Those are the tools of the host that change a file, or that run a shell command, as far as
    the vendor's pages name them. `parse` reports where `render` would change it, and `render`
    reports each matcher that it writes and that is not `EXACT`.
    """

    EXACT = "EXACT"
    NARROWER = "NARROWER"
    """The matcher leaves out a tool of the value."""
    WIDER = "WIDER"
    """The matcher also matches a tool outside the value."""
    NOT_STATED = "NOT_STATED"
    """The vendor's page does not say enough to tell."""


class ListForm(StrEnum):
    """How a host states several session sources in one matcher.

    An item is the written matcher of one source. An item that is no such matcher, also an empty
    one, makes the whole matcher unmodeled, because the rest would be another set.
    """

    BAR = "BAR"
    """`|` stands between two items, and nothing else does."""
    BAR_OR_COMMA = "BAR_OR_COMMA"
    """`|` or `,` stands between two items, with any number of spaces on both sides of it.

    A space before the first item or after the last one belongs to that item.
    """

    def items(self, matcher: str) -> list[str]:
        match self:
            case ListForm.BAR:
                return matcher.split("|")
            case ListForm.BAR_OR_COMMA:
                if matcher != matcher.strip(" "):
                    return [matcher]
                return [item.strip(" ") for item in matcher.replace(",", "|").split("|")]


type Inexact = Literal[Coverage.NARROWER, Coverage.WIDER, Coverage.NOT_STATED]
"""Every coverage under which a hook can miss a call of its tool, or start for another one."""


@dataclass(frozen=True, slots=True)
class OfTool:
    """What only the matcher of a tool has."""

    event: str
    """The spelling of the event that the matcher belongs to."""
    coverage: Coverage


@dataclass(frozen=True, slots=True)
class NameRow:
    """One spelling of a host.

    `written` has one definition: a host has exactly one written row for each neutral value and
    payload that `render` can write there, and `render` uses that row. A row of a root variable,
    of session sources, or of a status serves every payload that the host has. What `render`
    refuses has no written row. Every other row is read-only.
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
NAMES_VERSION = 5
SOURCE_LISTS = "sourceLists"
ENVIRONMENT = "environment"


@dataclass(frozen=True, slots=True)
class CitedVariable:
    """A variable that a host sets for hook commands, and the text that says so.

    It has no neutral value, so it is no `NameRow`, and `render` keeps it as its author wrote
    it. A file can show only that someone reads a variable, so it is no evidence here.
    """

    host: HookHost
    variable: HostVariable
    evidence: Documentation


@dataclass(frozen=True, slots=True)
class CitedList:
    """The form in which a host lists session sources, and each text that says so."""

    host: HookHost
    form: ListForm
    evidence: tuple[Documentation, *tuple[Documentation, ...]]


@dataclass(frozen=True, slots=True)
class CitedNames:
    """Everything that `native-names.json` states."""

    rows: dict[NameTable, tuple[CitedRow, ...]]
    source_lists: tuple[CitedList, ...]
    environment: tuple[CitedVariable, ...]


def cited_rows(value: Json, where: str) -> dict[NameTable, tuple[CitedRow, ...]]:
    """The rows of the document that have a neutral value."""
    return cited_names(value, where).rows


def cited_names(value: Json, where: str) -> CitedNames:
    """The content of a `native-names.json` document. Nothing else reads its evidence.

    A document whose written rows are not the ones that `render` uses rejects.
    """
    fields = {"type", "schemaVersion", *NameTable, SOURCE_LISTS, ENVIRONMENT}
    raw = exact(obj(value, where), fields, where)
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
    listed = f"{where}.{SOURCE_LISTS}"
    lists = tuple(
        _cited_list(item, f"{listed}[{i}]")
        for i, item in enumerate(array(raw.get(SOURCE_LISTS), listed))
    )
    _check_lists(lists, listed)
    listed = f"{where}.{ENVIRONMENT}"
    environment = tuple(
        _cited_variable(item, f"{listed}[{i}]")
        for i, item in enumerate(array(raw.get(ENVIRONMENT), listed))
    )
    _check_repeated(environment, listed)
    return CitedNames(tables, lists, environment)


def _check_lists(lists: tuple[CitedList, ...], where: str) -> None:
    """Refuse a second form of a host, and any form that `parse` and `render` do not use."""
    for host in HookHost:
        stated = [listed.form for listed in lists if listed.host is host]
        if len(stated) > 1:
            raise Rejected("INVALID_SHAPE", f"{where} states {host} again")
        named = names(host).named_sources
        used = [] if isinstance(named, NoRow) else [named.form]
        if stated != used:
            raise Rejected(
                "WRITTEN_NAME_CONFLICT",
                f"{where} has {_forms(stated)} for {host}, but parse and render use {_forms(used)}",
            )


def _forms(forms: list[ListForm]) -> str:
    return ", ".join(forms) or "nothing"


def _check_repeated(rows: tuple[CitedVariable, ...], where: str) -> None:
    """Refuse a second row of a host for one name, also under a prefix that includes it."""
    for i, row in enumerate(rows):
        own, spelling = row.variable, row.variable.spelling
        for earlier in rows[:i]:
            other = earlier.variable
            if earlier.host is row.host and (
                other.includes(spelling) or own.includes(other.spelling)
            ):
                raise Rejected(
                    "INVALID_SHAPE", f"{where}[{i}] states {spelling!r} of {row.host} again"
                )


def _vendor_page(value: Json, where: str) -> Documentation:
    evidence = _evidence(value, where)
    if isinstance(evidence, FileEvidence):
        raise Rejected("INVALID_SHAPE", f"{where} must be a page of the vendor")
    return evidence


def _cited_list(value: Json, where: str) -> CitedList:
    raw = exact(obj(value, where), {"host", "form", "evidence"}, where)
    listed = f"{where}.evidence"
    pages = [
        _vendor_page(item, f"{listed}[{i}]")
        for i, item in enumerate(array(raw.get("evidence"), listed))
    ]
    if not pages:
        raise Rejected("INVALID_SHAPE", f"{listed} must name a page of the vendor")
    first, *others = pages
    return CitedList(
        member(HookHost, raw.get("host"), f"{where}.host"),
        member(ListForm, raw.get("form"), f"{where}.form"),
        (first, *others),
    )


def _cited_variable(value: Json, where: str) -> CitedVariable:
    raw = exact(obj(value, where), {"host", "variable", "extent", "scope", "evidence"}, where)
    evidence = _vendor_page(raw.get("evidence"), f"{where}.evidence")
    spelling = text(raw.get("variable"), f"{where}.variable")
    extent = member(Extent, raw.get("extent"), f"{where}.extent")
    scope = member(Scope, raw.get("scope"), f"{where}.scope")
    return CitedVariable(
        member(HookHost, raw.get("host"), f"{where}.host"),
        HostVariable(spelling, extent, scope, f"{where}.variable"),
        evidence,
    )


type _Slot = tuple[Meaning, Payload | None]
"""What at most one row can be the written one of. None is a value that serves every payload."""


def _check_written(host: HookHost, rows: Iterable[NameRow], where: str) -> None:
    """Refuse a table that breaks the definition of `NameRow.written`."""
    written: dict[_Slot, NameRow] = {}
    for slot, row in _slots(host, rows, where):
        if row.written and written.setdefault(slot, row) is not row:
            raise Rejected(
                "WRITTEN_NAME_CONFLICT",
                f"{where} has two written rows for {_shown(slot)} on {host}",
            )
    own = [row for row, _ in names(host).rows()]
    rendered = {slot: row for slot, row in _slots(host, own, "names") if row.written}
    for slot in (*written, *rendered):
        stated, used = written.get(slot), rendered.get(slot)
        if stated is None or used is None or stated.spelling != used.spelling:
            raise Rejected(
                "WRITTEN_NAME_CONFLICT",
                f"{where} writes {_shown(slot)} on {host} as {_spelled(stated)}, "
                f"but render writes {_spelled(used)}",
            )


def _slots(host: HookHost, rows: Iterable[NameRow], where: str) -> Iterator[tuple[_Slot, NameRow]]:
    """Each row with its payload. A matcher of a tool has the one of its spelling of the event."""
    listed = tuple(rows)
    payloads = {
        row.native: row.detail
        for row in listed
        if row.meaning is Event.PRE_TOOL and isinstance(row.detail, Payload)
    }
    for row in listed:
        match row.detail:
            case OfTool(event=event):
                if event not in payloads:
                    raise Rejected(
                        "INVALID_SHAPE",
                        f"{where} has a matcher under {event!r}, "
                        f"which is no event before a tool call on {host}",
                    )
                yield (row.meaning, payloads[event]), row
            case Payload() | None:
                yield (row.meaning, row.detail), row


def _spelled(row: NameRow | None) -> str:
    return "nothing" if row is None else repr(row.spelling)


def _shown(slot: _Slot) -> str:
    meaning, payload = slot
    return _named(meaning) if payload is None else f"{_named(meaning)} with {payload}"


def _named(meaning: Meaning) -> str:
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
class EventNames:
    """The spelling of each event that gives a hook one payload.

    A matcher of a tool belongs to one spelling of the event before a tool call. Copilot has two
    of them, and each one matches other names of the tools.
    """

    session_start: Name[str]
    prompt_submit: Name[str]
    pre_tool: Name[str]
    stop: Name[str]
    file_edit: Spellings[ToolName] | NoRow
    shell: Spellings[ToolName] | NoRow

    def event(self, event: Event) -> Name[str]:
        match event:
            case Event.SESSION_START:
                return self.session_start
            case Event.PROMPT_SUBMIT:
                return self.prompt_submit
            case Event.PRE_TOOL:
                return self.pre_tool
            case Event.STOP:
                return self.stop

    def tool(self, tool: Tool) -> Spellings[ToolName] | NoRow:
        match tool:
            case Tool.FILE_EDIT:
                return self.file_edit
            case Tool.SHELL:
                return self.shell


@dataclass(frozen=True, slots=True)
class SourcesRow:
    """The matchers that mean one set of session sources. None is an entry without a matcher."""

    sources: SessionSources
    matchers: Spellings[Name[str | None]]


@dataclass(frozen=True, slots=True, kw_only=True)
class NamedSources:
    """The matchers of each single source, and the form in which the host lists several."""

    startup: Spellings[Name[str]]
    resume: Spellings[Name[str]]
    clear: Spellings[Name[str]]
    compact: Spellings[Name[str]]
    fork: Spellings[Name[str]]
    form: ListForm

    def source(self, source: SessionSource) -> Spellings[Name[str]]:
        match source:
            case SessionSource.STARTUP:
                return self.startup
            case SessionSource.RESUME:
                return self.resume
            case SessionSource.CLEAR:
                return self.clear
            case SessionSource.COMPACT:
                return self.compact
            case SessionSource.FORK:
                return self.fork

    def read(self, matcher: str) -> OnlySources | NoRow:
        """The sources that a list names, or `NO_ROW` when an item is not a source."""
        sources = {self.source(source).written.native: source for source in SessionSource}
        items = self.form.items(matcher)
        if not sources.keys() >= set(items):
            return NoRow.NO_ROW
        return _only(*(sources[item] for item in items))

    def write(self, sources: OnlySources) -> Name[str]:
        """The names in the order of `SessionSource`. Every form allows `|` between them."""
        first, *others = [self.source(source).written for source in in_order(sources)]
        if not others:
            return first
        return _documented("|".join(name.native for name in (first, *others)))


@dataclass(frozen=True, slots=True)
class RootRewrite:
    """A spelling of the root variable that `parse` reads, and the one that `render` writes."""

    read: Name[str]
    written: Name[str]


@dataclass(frozen=True, slots=True)
class EventRewrite:
    """A spelling of an event. A host has one for each payload, so `render` never changes it."""

    event: Event
    payload: Payload
    read: Name[str]

    @property
    def written(self) -> Name[str]:
        return self.read


@dataclass(frozen=True, slots=True)
class ToolRewrite:
    """A matcher of a tool. `render` keeps the spelling of the event that it belongs to."""

    tool: Tool
    event: Name[str]
    read: ToolName
    written: ToolName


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
        case EventRewrite(event=event, payload=payload, read=name):
            return NameRow(event, payload, name.native, written), name.evidence
        case ToolRewrite(tool=tool, event=event, read=name):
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


type Difference = CoverageDiffers | CoverageNotStated


def differences(rewrite: Rewrite) -> tuple[Difference, ...]:
    """Each fact of the table in which a spelling differs from the one that `render` writes."""
    match rewrite:
        case RootRewrite() | EventRewrite() | SourcesRewrite():
            return ()
        case ToolRewrite(read=read, written=written):
            return _coverage_change(read, written)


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


class Repeats(Enum):
    """What a host does with equal commands that one event starts. docs/evaluation.md has the runs."""

    LAST_RUNS = "LAST_RUNS"
    EACH_RUNS = "EACH_RUNS"


class RefusedValue(Enum):
    """What a value that the host refuses does to the other hooks of its file."""

    STOPS_THE_EVENT = "STOPS_THE_EVENT"
    """`claudeshape` says which values."""
    STOPS_THE_FILE = "STOPS_THE_FILE"
    """`codexshape` says which values."""
    NO_RUN = "NO_RUN"
    """No run covers the host. Only the hook with the value is lost."""


class NoCommand(Enum):
    """A hook that is no command."""

    NO_COMMAND = "NO_COMMAND"


@dataclass(frozen=True, slots=True, kw_only=True)
class Names:
    form: Format
    repeats: Repeats
    refused: RefusedValue
    root: Spellings[Name[str]]
    status: Name[str] | NoRow
    snake_case: EventNames
    camel_case: EventNames | NoRow
    sources: tuple[SourcesRow, ...]
    """The matchers that are no single source and no list. They come before `named_sources`."""
    named_sources: NamedSources | NoRow
    environment: tuple[HostVariable, ...]
    """What the vendor says that the host sets for hook commands, besides the root variables."""

    def scope_of(self, name: str) -> Scope | NoRow:
        """For which hooks the vendor says that the host sets an environment variable."""
        found = (variable.scope for variable in self.environment if variable.includes(name))
        return next(found, NoRow.NO_ROW)

    def events(self, payload: Payload) -> EventNames | NoRow:
        """The spellings of the events under which the host sends a payload."""
        match payload:
            case Payload.SNAKE_CASE:
                return self.snake_case
            case Payload.CAMEL_CASE:
                return self.camel_case

    def rewrites(self) -> Iterator[Rewrite]:
        """What `render` does to each spelling that `parse` reads, besides the one of a status.

        A list of several sources is not among them, because no row states it.
        """
        yield from self._roots()
        yield from self._events()
        yield from self._tools()
        yield from self._sources()

    def rows(self) -> Iterator[tuple[NameRow, EvidenceKind]]:
        """Every spelling of the host that has a row, in the order of `native-names.json`."""
        yield from map(row_of, self.rewrites())
        if not isinstance(self.status, NoRow):
            yield (
                NameRow(Field.STATUS, None, self.status.native, written=True),
                self.status.evidence,
            )

    def _roots(self) -> Iterator[RootRewrite]:
        return (RootRewrite(name, self.root.written) for name in self.root.all)

    def _served(self) -> tuple[tuple[Payload, EventNames], ...]:
        """Each payload that the host sends, in the order of `native-names.json`."""
        snake = (Payload.SNAKE_CASE, self.snake_case)
        if isinstance(self.camel_case, NoRow):
            return (snake,)
        return ((Payload.CAMEL_CASE, self.camel_case), snake)

    def _events(self) -> Iterator[EventRewrite]:
        for event in Event:
            for payload, spelled in self._served():
                yield EventRewrite(event, payload, spelled.event(event))

    def _tools(self) -> Iterator[ToolRewrite]:
        for _, spelled in self._served():
            for tool in Tool:
                found = spelled.tool(tool)
                if not isinstance(found, NoRow):
                    for name in found.all:
                        yield ToolRewrite(tool, spelled.pre_tool, name, found.written)

    def _sources(self) -> Iterator[SourcesRewrite]:
        for row in self.sources:
            written = row.matchers.written
            yield from (SourcesRewrite(row.sources, name, written) for name in row.matchers.all)
        if not isinstance(self.named_sources, NoRow):
            for source in SessionSource:
                found = self.named_sources.source(source)
                for name in found.all:
                    yield SourcesRewrite(_only(source), name, found.written)

    def event_of(self, native: str) -> EventRewrite | None:
        return next((found for found in self._events() if found.read.native == native), None)

    def tool_of(self, native_event: str, matcher: str | None) -> ToolRewrite | None:
        """The tool that a matcher means under one spelling of the event."""
        spelled = (native_event, matcher)
        found = (
            rewrite
            for rewrite in self._tools()
            if (rewrite.event.native, rewrite.read.native) == spelled
        )
        return next(found, None)

    def sources_of(self, matcher: str | None) -> SourcesRewrite | None:
        """The sources that a native matcher means, or None when no row and no list has it."""
        found = next((found for found in self._sources() if found.read.native == matcher), None)
        if found is not None or matcher is None or isinstance(self.named_sources, NoRow):
            return found
        match self.named_sources.read(matcher):
            case NoRow():
                return None
            case OnlySources() as sources:
                written = self._named_matcher(sources, self.named_sources)
                return SourcesRewrite(sources, _documented(matcher), written)

    def roots_in(self, command: str) -> tuple[RootRewrite, ...]:
        """Each spelling of the root variable that a command uses."""
        return tuple(
            found
            for found in self._roots()
            if any(root.of(found.read.native) in command for root in Root)
        )

    def matcher_of(self, sources: SessionSources) -> Name[str | None] | NoRow:
        """The matcher to write for a set of sources. None is an entry without a matcher."""
        match sources:
            case OnlySources() if not isinstance(self.named_sources, NoRow):
                return self._named_matcher(sources, self.named_sources)
            case EverySource() | OnlySources():
                return next(self._written_for(sources), NoRow.NO_ROW)

    def _named_matcher(self, sources: OnlySources, named: NamedSources) -> Name[str | None]:
        """The one spelling that is written for a set: the one of its row, or else the list."""
        return next(self._written_for(sources), named.write(sources))

    def _written_for(self, sources: SessionSources) -> Iterator[Name[str | None]]:
        return (row.matchers.written for row in self.sources if row.sources == sources)


def _only(*sources: SessionSource) -> OnlySources:
    return OnlySources(frozenset(sources), "names")


def _file[Native: str | None](native: Native) -> Name[Native]:
    return Name(native, EvidenceKind.FILE)


def _documented[Native: str | None](native: Native) -> Name[Native]:
    return Name(native, EvidenceKind.DOCUMENTATION)


def _tool(name: Name[str], coverage: Coverage) -> ToolName:
    return ToolName(name.native, name.evidence, coverage)


def _set_for(scope: Scope, *spellings: str) -> tuple[HostVariable, ...]:
    return tuple(HostVariable(spelling, Extent.NAME, scope, "names") for spelling in spellings)


_EVERY = SourcesRow(EverySource(), Spellings(_file(None), (_documented("*"), _documented(""))))
_BEFORE_FORK = _only(
    SessionSource.STARTUP, SessionSource.RESUME, SessionSource.CLEAR, SessionSource.COMPACT
)
"""What a hook file lists that was written before hosts had `fork`."""

_CLAUDE = Names(
    form=Format.CLAUDE,
    repeats=Repeats.LAST_RUNS,
    refused=RefusedValue.STOPS_THE_EVENT,
    root=Spellings(_file("CLAUDE_PLUGIN_ROOT")),
    status=_file("statusMessage"),
    snake_case=EventNames(
        session_start=_file("SessionStart"),
        prompt_submit=_documented("UserPromptSubmit"),
        pre_tool=_documented("PreToolUse"),
        stop=_documented("Stop"),
        file_edit=Spellings(
            _tool(_file("Edit|Write|NotebookEdit"), Coverage.EXACT),
            (
                _tool(_documented("Edit|Write"), Coverage.NARROWER),
                _tool(_documented("Edit, Write"), Coverage.NARROWER),
            ),
        ),
        shell=Spellings(
            _tool(_documented("Bash"), Coverage.NARROWER),
            (_tool(_documented("^Bash$"), Coverage.NARROWER),),
        ),
    ),
    camel_case=NoRow.NO_ROW,
    sources=(_EVERY,),
    named_sources=NamedSources(
        startup=Spellings(_file("startup")),
        resume=Spellings(_documented("resume")),
        clear=Spellings(_documented("clear")),
        compact=Spellings(_documented("compact")),
        fork=Spellings(_documented("fork")),
        form=ListForm.BAR_OR_COMMA,
    ),
    environment=(
        *_set_for(Scope.EVERY_HOOK, "CLAUDE_PROJECT_DIR"),
        *_set_for(Scope.PLUGIN_HOOKS, "CLAUDE_PLUGIN_DATA"),
        *_set_for(Scope.SESSION_START, "CLAUDE_ENV_FILE"),
        *_set_for(Scope.TOOL_CONTEXT, "CLAUDE_EFFORT"),
        *_set_for(Scope.REMOTE_WEB, "CLAUDE_CODE_REMOTE"),
        *_set_for(Scope.REMOTE_CONTROL, "CLAUDE_CODE_BRIDGE_SESSION_ID"),
        HostVariable("CLAUDE_PLUGIN_OPTION_", Extent.PREFIX, Scope.PLUGIN_HOOKS, "names"),
    ),
)
_CODEX = Names(
    form=Format.CLAUDE,
    repeats=Repeats.EACH_RUNS,
    refused=RefusedValue.STOPS_THE_FILE,
    root=Spellings(_file("PLUGIN_ROOT"), (_documented("CLAUDE_PLUGIN_ROOT"),)),
    status=_file("statusMessage"),
    snake_case=EventNames(
        session_start=_file("SessionStart"),
        prompt_submit=_file("UserPromptSubmit"),
        pre_tool=_file("PreToolUse"),
        stop=_file("Stop"),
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
    ),
    camel_case=NoRow.NO_ROW,
    sources=(
        _EVERY,
        SourcesRow(_BEFORE_FORK, Spellings(_file("^(startup|resume|clear|compact)$"))),
    ),
    named_sources=NamedSources(
        startup=Spellings(_documented("startup")),
        resume=Spellings(_documented("resume")),
        clear=Spellings(_documented("clear")),
        compact=Spellings(_documented("compact"), (_documented("^compact$"),)),
        fork=Spellings(_documented("fork")),
        form=ListForm.BAR,
    ),
    environment=_set_for(Scope.PLUGIN_HOOKS, "PLUGIN_DATA", "CLAUDE_PLUGIN_DATA"),
)
_COPILOT = Names(
    form=Format.COPILOT,
    repeats=Repeats.EACH_RUNS,
    refused=RefusedValue.NO_RUN,
    root=Spellings(
        _file("PLUGIN_ROOT"),
        (_documented("COPILOT_PLUGIN_ROOT"), _documented("CLAUDE_PLUGIN_ROOT")),
    ),
    status=NoRow.NO_ROW,
    snake_case=EventNames(
        session_start=_documented("SessionStart"),
        prompt_submit=_documented("UserPromptSubmit"),
        pre_tool=_documented("PreToolUse"),
        stop=_documented("Stop"),
        file_edit=Spellings(_tool(_documented("Edit|Write"), Coverage.EXACT)),
        shell=Spellings(_tool(_documented("Bash"), Coverage.EXACT)),
    ),
    camel_case=EventNames(
        session_start=_file("sessionStart"),
        prompt_submit=_documented("userPromptSubmitted"),
        pre_tool=_file("preToolUse"),
        stop=_documented("agentStop"),
        file_edit=NoRow.NO_ROW,
        shell=Spellings(_tool(_file("bash"), Coverage.NARROWER)),
    ),
    sources=(SourcesRow(EverySource(), Spellings(_file(None))),),
    named_sources=NoRow.NO_ROW,
    environment=(
        *_set_for(
            Scope.PLUGIN_HOOKS, "COPILOT_PLUGIN_DATA", "CLAUDE_PLUGIN_DATA", "CLAUDE_PROJECT_DIR"
        ),
        *_set_for(Scope.EVERY_HOOK, "COPILOT_HOOK_DIR", "COPILOT_HOOK_DEPTH"),
        *_set_for(
            Scope.CLOUD_AGENT,
            "GITHUB_COPILOT_API_TOKEN",
            "GITHUB_COPILOT_GIT_TOKEN",
            "COPILOT_AGENT_PROMPT",
        ),
        *(
            HostVariable(spelling, Extent.TEMPLATE, Scope.PLUGIN_HOOKS, "names")
            for spelling in ("{{project_dir}}", "{{plugin_data_dir}}")
        ),
    ),
)


def names(host: HookHost) -> Names:
    match host:
        case HookHost.CLAUDE:
            return _CLAUDE
        case HookHost.CODEX:
            return _CODEX
        case HookHost.COPILOT:
            return _COPILOT


def host_variables(command: Command) -> tuple[str, ...]:
    """Each variable or template in a command that the vendor of some host documents.

    No vendor reserves a prefix for such names, so a name without a row belongs to the user.
    """
    known = {variable for host in HookHost for variable in names(host).environment}
    return tuple(sorted(named_in(command.text, known)))


class Feature(StrEnum):
    """What a binding cannot state about a native entry."""

    UNKNOWN_EVENT = "UNKNOWN_EVENT"
    """The host's table has no row for the event."""
    MATCHER = "MATCHER"
    """The host's table has no row or list for the matcher, or for its absence, on this event."""
    EXTRA_FIELD = "EXTRA_FIELD"
    HOOK_TYPE = "HOOK_TYPE"
    """The hook is not a command."""
    POWERSHELL = "POWERSHELL"
    NO_COMMAND = "NO_COMMAND"
    REPEATED_COMMAND = "REPEATED_COMMAND"
    """A command that comes again for the same event on a host that then runs only the last one."""
    REFUSED_EVENT = "REFUSED_EVENT"
    """The host starts no hook of the event, because it refuses a value of the file."""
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


class NoTool(Enum):
    """The event starts for no tool, so the entry has no matcher with a coverage."""

    NO_TOOL = "NO_TOOL"


@dataclass(frozen=True, slots=True)
class Exact:
    """Each spelling is the written one, so `render` gives the entry back to its host."""

    binding: Binding
    coverage: Coverage | NoTool


@dataclass(frozen=True, slots=True)
class SpellingOnly:
    """`render` writes another spelling, and the table states no difference between the two."""

    binding: Binding
    coverage: Coverage | NoTool


@dataclass(frozen=True, slots=True)
class Respelled:
    """`render` writes an entry that can mean something else on its host."""

    binding: Binding
    coverage: Coverage | NoTool
    differences: tuple[Difference, *tuple[Difference, ...]]


type Read = Exact | SpellingOnly | Respelled
"""An entry that a binding states, and what `render` would do to it on the same host.

Its coverage is the one of the matcher that was read, so a caller that writes the binding for
another host can compare it with a `CoverageNote`. A caller that takes the binding of a `Respelled`
and ignores its differences drops a reported loss.
"""
type Entry = Read | Unmodeled


@dataclass(frozen=True, slots=True)
class Located:
    """What one command of an event is, and where the file has it."""

    spot: str
    """The event and the index of the native entry, with the index of the command beside others."""
    item: JsonObject
    """The native entry with this command alone."""
    entry: Entry


def parse(host: HookHost, data: bytes) -> tuple[Entry, ...]:
    """Each command of an event in file order, after each field that belongs to no event.

    A native entry with several commands gives one entry for each, because its host starts each one.
    A file of another shape rejects.
    """
    fields, entries = _read_file(host, data)
    return (*fields, *(each.entry for each in entries))


def located(host: HookHost, data: bytes) -> tuple[Located, ...]:
    """The entries of `parse` that belong to an event, in its order."""
    _, entries = _read_file(host, data)
    return entries


def _read_file(host: HookHost, data: bytes) -> tuple[tuple[Unmodeled, ...], tuple[Located, ...]]:
    table, file = names(host), f"{host.value} hook file"
    raw = obj(load(data, file), file)
    fields = _file_fields(raw, table.form, file)
    extra = tuple(Unmodeled(Feature.EXTRA_FIELD, field) for field in raw if field not in fields)
    entries: list[Located] = []
    for event, items in obj(raw.get("hooks"), f"{file}: hooks").items():
        parts: list[_Part] = []
        natives: list[JsonObject] = []
        for i, value in enumerate(array(items, f"{file}: {event}")):
            place = _Place(file, f"{event}[{i}]")
            natives.append(obj(value, place.full))
            parts += _commands(natives[-1], event, place, table)
        if _refused(table.refused, raw, natives):
            parts = [
                _without(part, Unmodeled(Feature.REFUSED_EVENT, part.native)) for part in parts
            ]
        entries += _stated_once(_unrepeated(table.repeats, parts))
    return extra, tuple(entries)


def _refused(refused: RefusedValue, file: JsonObject, natives: list[JsonObject]) -> bool:
    """Whether the host starts no hook of an event with these entries."""
    match refused:
        case RefusedValue.STOPS_THE_EVENT:
            return claudeshape.refuses_file(file) or any(map(claudeshape.refuses_entry, natives))
        case RefusedValue.STOPS_THE_FILE:
            return codexshape.refuses(file)
        case RefusedValue.NO_RUN:
            return False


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


@dataclass(frozen=True, slots=True)
class _Part:
    """One command of an event, before the other ones of the event decide about it."""

    found: Located
    native: str
    """The place of the native entry."""
    command: str
    """The place of the command."""


def _commands(raw: JsonObject, event: str, place: _Place, table: Names) -> Iterator[_Part]:
    """Each command of a native entry."""
    match table.form:
        case Format.CLAUDE:
            hooks = array(raw.get("hooks"), place.under(".hooks").full)
        case Format.COPILOT:
            hooks = [raw]
    if len(hooks) <= 1:
        found = Located(place.spot, raw, _entry(raw, event, place, table, 0))
        yield _Part(found, place.spot, place.under(".hooks[0].command").spot)
        return
    for i, hook in enumerate(hooks):
        alone: JsonObject = {**raw, "hooks": [hook]}
        spot = place.under(f".hooks[{i}]").spot
        found = Located(spot, alone, _apart(_entry(alone, event, place, table, i)))
        yield _Part(found, place.spot, f"{spot}.command")


def _unrepeated(repeats: Repeats, parts: list[_Part]) -> list[_Part]:
    """The commands of an event, with a binding for only one of those that the host runs once."""
    match repeats:
        case Repeats.LAST_RUNS:
            kept = _kept(parts)
            return [
                part
                if i in kept
                else _without(part, Unmodeled(Feature.REPEATED_COMMAND, part.command))
                for i, part in enumerate(parts)
            ]
        case Repeats.EACH_RUNS:
            return parts


def _without(part: _Part, reason: Unmodeled) -> _Part:
    """The command with this reason in place of its binding, if it has one."""
    match part.found.entry:
        case Exact() | SpellingOnly() | Respelled():
            return replace(part, found=replace(part.found, entry=reason))
        case Unmodeled():
            return part


def _kept(parts: list[_Part]) -> frozenset[int]:
    """The commands of an event that keep their binding, of which no start leads to two equal ones.

    One that more starts lead to comes first, because the others would lose some of them. Of two
    with equally many, the last one comes first, because the host runs it.
    """
    bound: list[tuple[int, int, Binding]] = []
    for i, part in enumerate(parts):
        match part.found.entry:
            case Exact(binding=one) | SpellingOnly(binding=one) | Respelled(binding=one):
                if not any(_replaces(later.found, part.found) for later in parts[i + 1 :]):
                    bound.append((len(_selected(one)), i, one))
            case Unmodeled():
                pass
    kept: dict[int, Binding] = {}
    for _, i, one in sorted(bound, key=lambda each: each[:2], reverse=True):
        command = _command_of(parts[i].found.item)
        if not any(
            command == _command_of(parts[j].found.item) and meets(one, other)
            for j, other in kept.items()
        ):
            kept[i] = one
    return frozenset(kept)


def _replaces(later: Located, one: Located) -> bool:
    """Whether the host runs a later command for each start of this one, with a binding or not."""
    return (
        isinstance(later.entry, Unmodeled)
        and _command_of(later.item) == _command_of(one.item)
        and later.item.get("matcher") == one.item.get("matcher")
    )


def _command_of(raw: JsonObject) -> tuple[Json, ...] | NoCommand:
    """What Claude compares of the command in a native entry that has only one."""
    match raw:
        case {"hooks": [{"type": "command", "command": str(command), **fields}]}:
            return command, fields.get("args"), fields.get("if")
        case _:
            return NoCommand.NO_COMMAND


def meets(one: Binding, other: Binding) -> bool:
    """Whether one event of the host can start both bindings."""
    return one.event is other.event and not _selected(one).isdisjoint(_selected(other))


def _selected(binding: Binding) -> frozenset[Event | Tool | SessionSource]:
    """What starts a binding. An event without a choice stands for itself."""
    match binding:
        case PreTool(tool=tool):
            return frozenset({tool})
        case SessionStart(sources=sources):
            match sources:
                case OnlySources(members=members):
                    return frozenset[Event | Tool | SessionSource](members)
                case EverySource():
                    # A host can add a source, so this is more than each source by name.
                    return frozenset[Event | Tool | SessionSource]({*SessionSource, binding.event})
        case PromptSubmit() | Stop():
            return frozenset({binding.event})


def _stated_once(parts: Iterable[_Part]) -> list[Located]:
    """The commands without an equal reason in one native entry, which is about all of it.

    The place of a reason about one command has the index of it.
    """
    result: list[_Part] = []
    for part in parts:
        match part.found.entry:
            case Unmodeled() as reason:
                same = (one for one in result if one.native == part.native)
                if all(one.found.entry != reason for one in same):
                    result.append(part)
            case Exact() | SpellingOnly() | Respelled():
                result.append(part)
    return [part.found for part in result]


def _apart(entry: Entry) -> Entry:
    """`render` writes an entry for each command, so it gives no entry with several ones back."""
    match entry:
        case Exact(binding=binding, coverage=coverage):
            return SpellingOnly(binding, coverage)
        case SpellingOnly() | Respelled() | Unmodeled():
            return entry


def _entry(raw: JsonObject, event: str, place: _Place, table: Names, index: int) -> Entry:
    """`index` is the one of the command in the native entry, when that is a list of commands."""
    stated = raw.get("matcher")
    matcher = None if stated is None else string(stated, place.under(".matcher").full)
    match table.form:
        case Format.CLAUDE:
            run = _group(raw, place, table, index)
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


def _group(raw: JsonObject, place: _Place, table: Names, index: int) -> _Run | Unmodeled:
    """A Claude or Codex entry: a matcher and one of the hooks that it starts, or none."""
    listed = place.under(".hooks")
    at = listed.under(f"[{index}]")
    runs = [
        _grouped(obj(item, at.full), at, table) for item in array(raw.get("hooks"), listed.full)
    ]
    extra = [field for field in raw if field not in {"matcher", "hooks"}]
    if extra:
        return Unmodeled(Feature.EXTRA_FIELD, place.under(f".{extra[0]}").spot)
    if not runs:
        return Unmodeled(Feature.NO_COMMAND, listed.spot)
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
    payload = spelled.payload
    coverage: Coverage | NoTool = NoTool.NO_TOOL
    match spelled.event:
        case Event.SESSION_START:
            found = table.sources_of(matcher)
            if found is None:
                return unmatched
            binding = SessionStart(
                sources=found.sources,
                payload=payload,
                command=command,
                timeout=seconds,
                status=status,
            )
            rewrites = (spelled, found)
        case Event.PRE_TOOL:
            found = table.tool_of(event, matcher)
            if found is None:
                return unmatched
            binding = PreTool(
                tool=found.tool, payload=payload, command=command, timeout=seconds, status=status
            )
            coverage = found.read.coverage
            rewrites = (spelled, found)
        case Event.PROMPT_SUBMIT:
            if matcher is not None:
                return unmatched
            binding = PromptSubmit(payload=payload, command=command, timeout=seconds, status=status)
            rewrites = (spelled,)
        case Event.STOP:
            if matcher is not None:
                return unmatched
            binding = Stop(payload=payload, command=command, timeout=seconds, status=status)
            rewrites = (spelled,)
    return _read(binding, coverage, *rewrites, *run.roots)


def _read(binding: Binding, coverage: Coverage | NoTool, *rewrites: Rewrite) -> Read:
    """The binding of an entry, with what `render` would do to each spelling in it."""
    found = [difference for rewrite in rewrites for difference in differences(rewrite)]
    if found:
        first, *others = found
        return Respelled(binding, coverage, (first, *others))
    kept = all(rewrite.read == rewrite.written for rewrite in rewrites)
    return Exact(binding, coverage) if kept else SpellingOnly(binding, coverage)


@dataclass(frozen=True, slots=True)
class ToolWithPayload:
    """A tool before whose call a command expects a payload."""

    tool: Tool
    payload: Payload


type Row = Payload | ToolWithPayload | SessionSources | Field
"""A part of a binding that needs a row. A host with a payload has a name for every `Event`."""


@dataclass(frozen=True, slots=True)
class MissingRows:
    """A side has no name for a part of a binding. Every such part is in `rows`.

    `Writer` names a host here, and `hooktranslate` also a target without a hook file. A `Payload`
    among the rows means that the side sends it for no event. On a host a matcher of a tool belongs
    to a spelling of an event, so a tool's own row is missing with the payload.
    """

    host: HookSide
    rows: tuple[Row, ...]


@dataclass(frozen=True, slots=True)
class SplitEvent:
    """A host file states a spelling of an event once, so its entries stand together.

    The spelling follows from the payload, so the two spellings of one event on Copilot do not
    split each other.
    """

    host: HookHost
    event: Event
    payload: Payload


@dataclass(frozen=True, slots=True)
class RepeatedCommand:
    """The file already has an equal command that one event starts too.

    With both, the host would not run the command as often as the source does: Claude runs one of
    them, and a host without a filter for session sources runs both for each start.
    """

    host: HookHost
    event: Event


type Refused = MissingRows | SplitEvent | RepeatedCommand


@dataclass(frozen=True, slots=True)
class _Matcher:
    """What an entry writes to filter its event. None is an entry without a matcher."""

    native: str | None
    covers: tuple[Tool, Coverage] | None
    """The tool that the matcher is written for, and how much of it the matcher covers."""


@dataclass(frozen=True, slots=True)
class _Trigger:
    """What starts a hook, in a host's names."""

    event: str
    matcher: _Matcher


@dataclass(frozen=True, slots=True)
class _Stated:
    """A binding in a host's names."""

    trigger: _Trigger
    command: str
    timeout: int | None
    status: tuple[str, str] | None
    """The field and its text."""


@dataclass(frozen=True, slots=True)
class CoverageNote:
    """A written matcher that does not surely match the calls of its tool and no others."""

    position: int
    """The index of the binding in the sequence that `render` got, or what `Writer.add` got."""
    tool: Tool
    coverage: Inexact


@dataclass(frozen=True, slots=True)
class Rendered:
    """A host's file, and what its hooks can miss.

    A caller that takes the data and ignores the notes drops a reported loss.
    """

    data: bytes
    notes: tuple[CoverageNote, ...]
    """One for each binding whose matcher is not `EXACT`, in the order of the bindings."""


@dataclass(frozen=True, slots=True)
class Placed:
    """The file holds the binding. A caller that ignores the notes drops a reported loss."""

    notes: tuple[CoverageNote, ...]
    """One when the matcher that was written for a tool is not `EXACT`, and else none."""


class Starts(Enum):
    """How often a file starts a binding, compared with the host that it was read from."""

    AS_READ = "AS_READ"
    MORE = "MORE"
    """It names no session source, because the host has no name for the ones that were read."""


class Writer:
    """A host's file that takes one binding at a time, in the order of the file.

    A binding that is refused leaves the file as it was, so `data` holds each `Placed` binding
    and no other.
    """

    def __init__(self, host: HookHost) -> None:
        self.host: Final = host
        self._table = names(host)
        self._entries: dict[str, list[Json]] = {}
        self._placed: list[tuple[Binding, Starts]] = []

    def add(self, position: int, binding: Binding, starts: Starts) -> Placed | Refused:
        """Put a binding after the others. A note names it by the position that the caller gives."""
        stated = _stated(binding, self._table)
        if not isinstance(stated, _Stated):
            return MissingRows(self.host, stated)
        event = stated.trigger.event
        if event in self._entries and event != next(reversed(self._entries)):
            return SplitEvent(self.host, binding.event, binding.payload)
        if self._repeats(binding, starts):
            return RepeatedCommand(self.host, binding.event)
        self._placed.append((binding, starts))
        self._entries.setdefault(event, []).append(_native(stated, self._table.form))
        return Placed(_notes(position, stated.trigger.matcher))

    def _repeats(self, binding: Binding, starts: Starts) -> bool:
        """Whether an equal command in the file would run with this one not as the source does."""
        equal = [
            started
            for one, started in self._placed
            if one.command == binding.command and meets(one, binding)
        ]
        match self._table.repeats:
            case Repeats.LAST_RUNS:
                return bool(equal)
            case Repeats.EACH_RUNS:
                return Starts.MORE in equal or (bool(equal) and starts is Starts.MORE)

    def data(self) -> bytes:
        hooks: JsonObject = dict(self._entries.items())
        match self._table.form:
            case Format.CLAUDE:
                return dumps({"hooks": hooks})
            case Format.COPILOT:
                return dumps({"version": 1, "hooks": hooks})


def render(host: HookHost, bindings: Sequence[Binding]) -> Rendered | Refused:
    """The host's file for the bindings, or what the host cannot state.

    Each event gets the spelling under which the host sends the payload of the binding. Only a
    matcher of a tool has a coverage. The table states none for an event, a set of session
    sources, or a root variable, so no note speaks of them. `render` does not know where a
    binding comes from, so a note compares the matcher with the tool and not with a matcher
    that `parse` read.
    """
    writer = Writer(host)
    rows: list[Row] = []
    others: list[SplitEvent | RepeatedCommand] = []
    notes: list[CoverageNote] = []
    for position, binding in enumerate(bindings):
        match writer.add(position, binding, Starts.AS_READ):
            case Placed(notes=found):
                notes += found
            case MissingRows(rows=missing):
                rows += [row for row in missing if row not in rows]
            case (SplitEvent() | RepeatedCommand()) as refused:
                others.append(refused)
    if rows:
        return MissingRows(host, tuple(rows))
    if others:
        return others[0]
    return Rendered(writer.data(), tuple(notes))


class NotNormal(Enum):
    """Why a hook file stays a file, because bindings would not give it back byte for byte."""

    UNREADABLE = "UNREADABLE"
    """`parse` rejects the file."""
    NO_ENTRY = "NO_ENTRY"
    """The file states no hook, and nothing else."""
    NOT_EXACT = "NOT_EXACT"
    """A part has no binding, or `render` would write another spelling of an entry."""
    OTHER_BYTES = "OTHER_BYTES"
    """`render` would write the same entries in another layout."""


def normal_form(host: HookHost, data: bytes) -> tuple[Binding, *tuple[Binding, ...]] | NotNormal:
    """The bindings of a file that `render` gives back with the same bytes, or why there are none.

    An ingest asks it for each hook file that its host registers.
    """
    try:
        entries = parse(host, data)
    except Rejected:
        return NotNormal.UNREADABLE
    bindings: list[Binding] = []
    for entry in entries:
        match entry:
            case Exact(binding=binding):
                bindings.append(binding)
            case SpellingOnly() | Respelled() | Unmodeled():
                return NotNormal.NOT_EXACT
    if not bindings:
        return NotNormal.NO_ENTRY
    match render(host, bindings):
        case Rendered(data=written) if written == data:
            first, *others = bindings
            return (first, *others)
        case Rendered() | MissingRows() | SplitEvent() | RepeatedCommand():
            return NotNormal.OTHER_BYTES


def _notes(position: int, matcher: _Matcher) -> tuple[CoverageNote, ...]:
    if matcher.covers is None:
        return ()
    tool, coverage = matcher.covers
    match coverage:
        case Coverage.EXACT:
            return ()
        case Coverage.NARROWER | Coverage.WIDER | Coverage.NOT_STATED:
            return (CoverageNote(position, tool, coverage),)


def _stated(binding: Binding, table: Names) -> _Stated | tuple[Row, ...]:
    trigger = _trigger(binding, table)
    missing: list[Row] = [] if isinstance(trigger, _Trigger) else [*trigger]
    status = None
    if binding.status is not None:
        if isinstance(table.status, NoRow):
            missing.append(Field.STATUS)
        else:
            status = (table.status.native, binding.status.text)
    if missing or not isinstance(trigger, _Trigger):
        return tuple(missing)
    command = _renamed(binding.command.text, NEUTRAL_NAME, table.root.written.native)
    seconds = None if binding.timeout is None else binding.timeout.count
    return _Stated(trigger, command, seconds, status)


def _trigger(binding: Binding, table: Names) -> _Trigger | tuple[Row, ...]:
    """The spelling of the event with its matcher, or each of the two that has no row."""
    events = table.events(binding.payload)
    matcher = _matcher(binding, events, table)
    if isinstance(events, NoRow):
        return (binding.payload,) if isinstance(matcher, _Matcher) else (binding.payload, matcher)
    if not isinstance(matcher, _Matcher):
        return (matcher,)
    return _Trigger(events.event(binding.event).native, matcher)


def _matcher(binding: Binding, events: EventNames | NoRow, table: Names) -> _Matcher | Row:
    """The matcher of a binding, or the row that it lacks."""
    match binding:
        case SessionStart(sources=sources):
            found = table.matcher_of(sources)
            return sources if isinstance(found, NoRow) else _Matcher(found.native, None)
        case PreTool(tool=tool):
            found = events if isinstance(events, NoRow) else events.tool(tool)
            if isinstance(found, NoRow):
                return ToolWithPayload(tool, binding.payload)
            written = found.written
            return _Matcher(written.native, (tool, written.coverage))
        case PromptSubmit() | Stop():
            return _Matcher(None, None)


def _native(stated: _Stated, form: Format) -> JsonObject:
    native = stated.trigger.matcher.native
    matcher: JsonObject = {} if native is None else {"matcher": native}
    status: JsonObject = {} if stated.status is None else dict((stated.status,))
    match form:
        case Format.CLAUDE:
            return {**matcher, "hooks": [{**_written(stated, _GROUPED), **status}]}
        case Format.COPILOT:
            return {**_written(stated, _FLAT), **matcher, **status}


def _written(stated: _Stated, fields: _Fields) -> JsonObject:
    run: JsonObject = {"type": "command", fields.command: stated.command}
    return run if stated.timeout is None else {**run, fields.timeout: stated.timeout}
