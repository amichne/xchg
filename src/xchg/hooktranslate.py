"""Translate one host's hook file into another host's, and account for each entry of it.

`parse` reads the entries and `Writer` writes them. This module adds the decision about each
entry, from the coverage that `parse` gave with it and the note that `Writer` gave for it. It also
decides which parts of a hook can be left out for a host that has no row for them. A projection
calls `translate_files` for the hook files of a plugin, and `findings` for each outcome.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum, StrEnum
from typing import TYPE_CHECKING

from xchg.findings import Code, Finding
from xchg.hookbinding import (
    EverySource,
    OnlySources,
    Payload,
    PreTool,
    PromptSubmit,
    Scope,
    SessionStart,
    Status,
    Stop,
    encode_sources,
    in_order,
)
from xchg.hookformat import Format
from xchg.jsonvalue import Rejected, array, load, obj, text
from xchg.nativehooks import (
    Coverage,
    Exact,
    Field,
    MissingRows,
    NoRow,
    NoTool,
    Placed,
    Respelled,
    SpellingOnly,
    SplitEvent,
    ToolWithPayload,
    Unmodeled,
    Writer,
    host_variables,
    names,
    parse,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from xchg.hookbinding import Binding, Event, SessionSources
    from xchg.jsonvalue import Json, JsonObject
    from xchg.nativehooks import CoverageNote, Entry, HookHost, Names, Read, Refused, Row


class SameTools(Enum):
    """Both matchers match every tool of the neutral value on their host, and no other."""

    SAME_TOOLS = "SAME_TOOLS"


@dataclass(frozen=True, slots=True)
class NotProven:
    """The table does not prove that the two matchers match the same tools."""

    read: Coverage
    """What the matcher in the source file covers."""
    written: Coverage
    """What the matcher in the target file covers."""


@dataclass(frozen=True, slots=True)
class NotDocumented:
    """The command names a host's variable, and the target's vendor does not say that it sets it.

    The source's vendor may not say it either. The table does not say what the command does then.
    A shell reads an unset variable as empty.
    """

    variable: str


@dataclass(frozen=True, slots=True)
class NarrowerScope:
    """The target sets the host variable of a command only for hooks that may not be this one.

    A hook file does not tell whose hooks it holds, so nothing proves that this is one of them.
    """

    variable: str
    read: Scope
    """The scope on the source host."""
    written: Scope
    """The scope on the target host."""

    def __post_init__(self) -> None:
        if self.written.covers(self.read):
            raise ValueError(f"{self.written} is no narrower scope than {self.read}")


@dataclass(frozen=True, slots=True)
class WiderScope:
    """The target sets the host variable also for hooks for which the source may not set it.

    A command that tests whether the variable is set can then do something else on the target.
    """

    variable: str
    read: Scope | NoRow
    """The scope on the source host, or `NO_ROW` when its vendor does not name the variable."""
    written: Scope
    """The scope on the target host."""

    def __post_init__(self) -> None:
        match self.read:
            case NoRow():
                return
            case Scope() as read:
                if read.covers(self.written) or not self.written.covers(read):
                    raise ValueError(f"{self.written} is no wider scope than {read}")


class SameHooks(Enum):
    """Both vendors document a variable for the same hooks."""

    SAME_HOOKS = "SAME_HOOKS"


@dataclass(frozen=True, slots=True)
class SourcesWidened:
    """The written hook runs on every session source, so it runs more often than the one read.

    The names table has no row for these sources on the target. The hook also runs on a source that
    a host adds later.
    """

    read: OnlySources
    """The only sources that start the hook on the source host."""


@dataclass(frozen=True, slots=True)
class StatusNotWritten:
    """The names table has no row for a status message on the target, so the hook has none there."""

    status: Status


type StartDifference = NotProven | SourcesWidened
"""What can start the hook at another time. A tool and a session source never start one hook."""
type VariableDifference = NotDocumented | NarrowerScope | WiderScope
type Difference = StartDifference | StatusNotWritten | VariableDifference
type Differences = (
    tuple[StartDifference, *tuple[VariableDifference, ...]]
    | tuple[StartDifference, StatusNotWritten, *tuple[VariableDifference, ...]]
    | tuple[StatusNotWritten, *tuple[VariableDifference, ...]]
    | tuple[VariableDifference, *tuple[VariableDifference, ...]]
)
"""Everything that is not proven the same, in this order: at least one part, and the start and the
status at most once each."""


def compared(read: Coverage, written: Coverage) -> SameTools | NotProven:
    """Whether two matchers surely match the same tools.

    Each coverage relates a matcher to the neutral tool on its own host. Two matchers that are
    both `NARROWER` can leave out different tools, so only two `EXACT` ones prove anything.
    """
    match read, written:
        case Coverage.EXACT, Coverage.EXACT:
            return SameTools.SAME_TOOLS
        case (Coverage.EXACT, Coverage.NARROWER | Coverage.WIDER | Coverage.NOT_STATED) | (
            Coverage.NARROWER | Coverage.WIDER | Coverage.NOT_STATED,
            Coverage.EXACT | Coverage.NARROWER | Coverage.WIDER | Coverage.NOT_STATED,
        ):
            return NotProven(read, written)


def compared_scopes(
    variable: str, read: Scope | NoRow, written: Scope | NoRow
) -> SameHooks | VariableDifference:
    """Whether two hosts are documented to set a variable for the same hooks.

    | Source | Target | Result |
    | --- | --- | --- |
    | any scope or no row | no row | `NotDocumented` |
    | no row | any scope | `WiderScope` |
    | a scope | the same scope | `SAME_HOOKS` |
    | a scope | another one that covers it | `WiderScope` |
    | a scope | another one that does not cover it | `NarrowerScope` |

    Two scopes of which neither covers the other give `NarrowerScope`, because the target can
    miss the variable for a hook that has it on the source.
    """
    match written:
        case NoRow():
            return NotDocumented(variable)
        case Scope():
            match read:
                case NoRow():
                    return WiderScope(variable, read, written)
                case Scope():
                    return _between(variable, read, written)


def _between(variable: str, read: Scope, written: Scope) -> SameHooks | VariableDifference:
    match written.covers(read), read.covers(written):
        case True, True:
            return SameHooks.SAME_HOOKS
        case True, False:
            return WiderScope(variable, read, written)
        case False, (True | False):
            return NarrowerScope(variable, read, written)


@dataclass(frozen=True, slots=True)
class Same:
    """The target file holds the entry, and the table states no difference in its meaning.

    The table does not state the default of an absent timeout, a variable without a row, or what
    the command itself does, so this proves nothing about them.
    """

    position: int
    """The index of the entry in what `parse` gives for the source file."""
    read: Read


@dataclass(frozen=True, slots=True)
class Changed:
    """The target file holds the entry, but its hook can do something else there.

    It can start for other tools or for more session sources, it can lack its status message, or a
    variable that its command names can be set for other hooks.
    """

    position: int
    read: Read
    differences: Differences

    def __post_init__(self) -> None:
        if not self.differences:
            raise ValueError("a changed entry has at least one difference")


@dataclass(frozen=True, slots=True)
class NotWritten:
    """A binding that the target host's file cannot hold, with everything that `Writer` says.

    A `SplitEvent` drops the later entry, because the order of the kept ones never changes. No
    file leads to one today: `parse` gives the entries of one event together, and two events of
    a host never have one spelling on another host. `translate_files` groups the entries of
    several files by event, so a merge leads to none either.
    """

    read: Read
    refused: Refused


@dataclass(frozen=True, slots=True)
class Dropped:
    """The target file does not hold the entry."""

    position: int
    reason: Unmodeled | NotWritten


type Kept = Same | Changed
type Outcome = Kept | Dropped


@dataclass(frozen=True, slots=True)
class Translated:
    """A file to write, with one outcome for each entry of the source file in its order.

    A caller that takes the data and ignores the outcomes drops a reported loss.
    """

    data: bytes
    outcomes: tuple[Outcome, ...]

    def __post_init__(self) -> None:
        _check_positions(self.outcomes)
        if all(isinstance(found, Dropped) for found in self.outcomes):
            raise ValueError("a translation that holds no entry has no file")


@dataclass(frozen=True, slots=True)
class NothingKept:
    """There is no file to write: every entry is dropped, or the source file has none."""

    dropped: tuple[Dropped, ...]

    def __post_init__(self) -> None:
        _check_positions(self.dropped)


type Translation = Translated | NothingKept


def _check_positions(outcomes: Sequence[Outcome]) -> None:
    """Refuse a gap or a repetition, so that no entry is left out or counted twice."""
    positions = [found.position for found in outcomes]
    if positions != list(range(len(outcomes))):
        raise ValueError(f"there must be one outcome for each entry in order, not {positions}")


class OptionalPart(Enum):
    """A part without which a hook still runs its command as written. This list is closed."""

    SOURCES = "SOURCES"
    """The hook is written for every session source."""
    STATUS = "STATUS"
    """The hook is written without its status message."""


class Needed(Enum):
    """A hook without the part is another hook, or its command cannot run as written."""

    NEEDED = "NEEDED"


def optional_part(row: Row) -> OptionalPart | Needed:
    """Whether a hook is kept without a part that the target has no row for.

    | Missing row | Result |
    | --- | --- |
    | `OnlySources` | `SOURCES` |
    | `Field.STATUS` | `STATUS` |
    | `EverySource` | `NEEDED`: nothing is wider |
    | `Payload` | `NEEDED`: the command reads the fields of that payload |
    | `ToolWithPayload` | `NEEDED`: a hook that blocks one tool would run for every tool |
    """
    match row:
        case OnlySources():
            return OptionalPart.SOURCES
        case Field.STATUS:
            return OptionalPart.STATUS
        case EverySource() | Payload() | ToolWithPayload():
            return Needed.NEEDED


class AsRead(Enum):
    """The written binding has this part as it was read."""

    AS_READ = "AS_READ"


@dataclass(frozen=True, slots=True)
class Reduced:
    """A binding to write, and each part in which it differs from the one that was read."""

    binding: Binding
    sources: SourcesWidened | AsRead
    status: StatusNotWritten | AsRead


@dataclass(frozen=True, slots=True)
class Held:
    """The file holds the binding of `reduced`. The notes are the ones of `Writer` for it."""

    reduced: Reduced
    notes: tuple[CoverageNote, ...]


def place(writer: Writer, position: int, binding: Binding) -> Held | Refused:
    """Put a binding into the file, without the optional parts that the host has no row for.

    When a needed part has no row too, the refusal names every missing part. `Writer` gets each
    binding exactly as it is to be written, and never leaves out a part itself.
    """
    reduced = Reduced(binding, AsRead.AS_READ, AsRead.AS_READ)
    match writer.add(position, binding):
        case Placed(notes=notes):
            return Held(reduced, notes)
        case SplitEvent() as refused:
            return refused
        case MissingRows(rows=rows) as refused:
            for row in rows:
                match optional_part(row):
                    case Needed.NEEDED:
                        return refused
                    case OptionalPart.SOURCES:
                        reduced = _for_every_source(reduced)
                    case OptionalPart.STATUS:
                        reduced = _without_status(reduced)
    match writer.add(position, reduced.binding):
        case Placed(notes=notes):
            return Held(reduced, notes)
        case MissingRows() | SplitEvent() as refused:
            return refused


def _for_every_source(reduced: Reduced) -> Reduced:
    match reduced.binding:
        case SessionStart(sources=OnlySources() as read) as binding:
            widened = replace(binding, sources=EverySource())
            return Reduced(widened, SourcesWidened(read), reduced.status)
        case SessionStart() | PromptSubmit() | PreTool() | Stop():
            return reduced


def _without_status(reduced: Reduced) -> Reduced:
    match reduced.binding.status:
        case Status() as status:
            silent = replace(reduced.binding, status=None)
            return Reduced(silent, reduced.sources, StatusNotWritten(status))
        case None:
            return reduced


def translate(source: HookHost, target: HookHost, data: bytes) -> Translation:
    """The target host's file for a source host's file, and what becomes of each entry.

    An entry stays without a part of `OptionalPart` that the target has no row for, and the
    difference names the part. An entry that the target cannot hold even so is dropped with its
    reason, and the others stay. Only a file that `parse` cannot read rejects.
    """
    writer = Writer(target)
    outcomes = tuple(
        _outcome(position, entry, writer, source, target)
        for position, entry in enumerate(parse(source, data))
    )
    dropped = tuple(found for found in outcomes if isinstance(found, Dropped))
    if len(dropped) == len(outcomes):
        return NothingKept(dropped)
    return Translated(writer.data(), outcomes)


def _outcome(
    position: int, entry: Entry, writer: Writer, source: HookHost, target: HookHost
) -> Outcome:
    match entry:
        case Unmodeled():
            return Dropped(position, entry)
        case Exact() | SpellingOnly() | Respelled():
            match place(writer, position, entry.binding):
                case MissingRows() | SplitEvent() as refused:
                    return Dropped(position, NotWritten(entry, refused))
                case Held(reduced=reduced, notes=notes):
                    if source is target:
                        return _kept(position, entry, reduced, _rewritten(entry, notes), ())
                    variables = _variables(entry, names(source), names(target))
                    return _kept(position, entry, reduced, _carried(entry, notes), variables)


def _kept(
    position: int,
    read: Read,
    reduced: Reduced,
    tools: SameTools | NotProven,
    variables: tuple[VariableDifference, ...],
) -> Kept:
    """The only place that decides between `Same` and `Changed`."""
    start, status = _start(reduced, tools), reduced.status
    match start, status:
        case ((NotProven() | SourcesWidened()), StatusNotWritten()):
            return Changed(position, read, (start, status, *variables))
        case ((NotProven() | SourcesWidened()), AsRead()):
            return Changed(position, read, (start, *variables))
        case SameTools(), StatusNotWritten():
            return Changed(position, read, (status, *variables))
        case SameTools(), AsRead():
            if not variables:
                return Same(position, read)
            first, *others = variables
            return Changed(position, read, (first, *others))


def _start(reduced: Reduced, tools: SameTools | NotProven) -> SameTools | StartDifference:
    """What starts the hook. Only a session start has widened sources, and it has no tool."""
    match reduced.sources:
        case SourcesWidened() as widened:
            return widened
        case AsRead():
            return tools


def _variables(read: Read, source: Names, target: Names) -> tuple[VariableDifference, ...]:
    """Each host variable of the command that the two hosts may not set for the same hooks.

    A name counts whichever host documents it.
    """
    compared_names = (
        compared_scopes(name, source.scope_of(name), target.scope_of(name))
        for name in host_variables(read.binding.command)
    )
    return tuple(found for found in compared_names if not isinstance(found, SameHooks))


def _rewritten(read: Read, notes: tuple[CoverageNote, ...]) -> SameTools | NotProven:
    """The tools on the entry's own host, where `parse` states whether `render` changes them."""
    match read:
        case Exact() | SpellingOnly():
            return SameTools.SAME_TOOLS
        case Respelled():
            return _carried(read, notes)


def _carried(read: Read, notes: tuple[CoverageNote, ...]) -> SameTools | NotProven:
    """The tools of a changed matcher, judged by what the old and the new one cover."""
    match read.coverage:
        case NoTool():
            return SameTools.SAME_TOOLS
        case Coverage() as covers:
            return compared(covers, _written(notes))


def _written(notes: tuple[CoverageNote, ...]) -> Coverage:
    """The coverage of the written matcher of a tool. `Writer` gives no note for `EXACT`."""
    return next((note.coverage for note in notes), Coverage.EXACT)


class ResultCode(StrEnum):
    WRITTEN = "WRITTEN"
    NOTHING_KEPT = "NOTHING_KEPT"


class OutcomeCode(StrEnum):
    SAME = "SAME"
    CHANGED = "CHANGED"
    DROPPED = "DROPPED"


class DifferenceCode(StrEnum):
    TOOLS_NOT_PROVEN = "TOOLS_NOT_PROVEN"
    SOURCES_WIDENED = "SOURCES_WIDENED"
    STATUS_NOT_WRITTEN = "STATUS_NOT_WRITTEN"
    VARIABLE_NOT_DOCUMENTED = "VARIABLE_NOT_DOCUMENTED"
    VARIABLE_NARROWER_SCOPE = "VARIABLE_NARROWER_SCOPE"
    VARIABLE_WIDER_SCOPE = "VARIABLE_WIDER_SCOPE"


class ReasonCode(StrEnum):
    UNMODELED = "UNMODELED"
    MISSING_ROWS = "MISSING_ROWS"
    SPLIT_EVENT = "SPLIT_EVENT"


class RowCode(StrEnum):
    PAYLOAD = "PAYLOAD"
    TOOL = "TOOL"
    SOURCES = "SOURCES"
    STATUS = "STATUS"


def encode(translation: Translation) -> JsonObject:
    """What becomes of each entry, in the form of `conformance/hooks/translations`.

    The bytes of the file are not in it. An entry is named by its position in the source file.
    """
    match translation:
        case Translated(outcomes=outcomes):
            result = ResultCode.WRITTEN
        case NothingKept(dropped=outcomes):
            result = ResultCode.NOTHING_KEPT
    return {"result": result.value, "outcomes": [_encoded(found) for found in outcomes]}


def _encoded(found: Outcome) -> JsonObject:
    match found:
        case Same(position=position):
            return {"position": position, "outcome": OutcomeCode.SAME.value}
        case Changed(position=position, differences=differences):
            return {
                "position": position,
                "outcome": OutcomeCode.CHANGED.value,
                "differences": [_encoded_difference(each) for each in differences],
            }
        case Dropped(position=position, reason=reason):
            return {
                "position": position,
                "outcome": OutcomeCode.DROPPED.value,
                "reason": _encoded_reason(reason),
            }


def _encoded_difference(difference: Difference) -> JsonObject:
    match difference:
        case NotProven(read=read, written=written):
            return {
                "type": DifferenceCode.TOOLS_NOT_PROVEN.value,
                "read": read.value,
                "written": written.value,
            }
        case SourcesWidened(read=sources):
            return {
                "type": DifferenceCode.SOURCES_WIDENED.value,
                "read": encode_sources(sources),
                "written": encode_sources(EverySource()),
            }
        case StatusNotWritten(status=status):
            return {"type": DifferenceCode.STATUS_NOT_WRITTEN.value, "status": status.text}
        case NotDocumented(variable=variable):
            return {"type": DifferenceCode.VARIABLE_NOT_DOCUMENTED.value, "variable": variable}
        case NarrowerScope(variable=variable, read=before, written=after):
            return {
                "type": DifferenceCode.VARIABLE_NARROWER_SCOPE.value,
                "variable": variable,
                "read": before.value,
                "written": after.value,
            }
        case WiderScope(variable=variable, read=before, written=after):
            return {
                "type": DifferenceCode.VARIABLE_WIDER_SCOPE.value,
                "variable": variable,
                "read": before.value,
                "written": after.value,
            }


def _encoded_reason(reason: Unmodeled | NotWritten) -> JsonObject:
    match reason:
        case Unmodeled(feature=feature, where=where):
            return {"type": ReasonCode.UNMODELED.value, "feature": feature.value, "where": where}
        case NotWritten(refused=refused):
            return _encoded_refusal(refused)


def _encoded_refusal(refused: Refused) -> JsonObject:
    match refused:
        case MissingRows(rows=rows):
            return {
                "type": ReasonCode.MISSING_ROWS.value,
                "rows": [_encoded_row(row) for row in rows],
            }
        case SplitEvent(event=event, payload=payload):
            return {
                "type": ReasonCode.SPLIT_EVENT.value,
                "event": event.value,
                "payload": payload.value,
            }


def _encoded_row(row: Row) -> JsonObject:
    match row:
        case Payload():
            return {"type": RowCode.PAYLOAD.value, "payload": row.value}
        case ToolWithPayload(tool=tool, payload=payload):
            return {"type": RowCode.TOOL.value, "tool": tool.value, "payload": payload.value}
        case EverySource() | OnlySources():
            return {"type": RowCode.SOURCES.value, "sources": encode_sources(row)}
        case Field.STATUS:
            return {"type": RowCode.STATUS.value}


@dataclass(frozen=True, slots=True)
class SourceFile:
    """A hook file of a plugin, by its path."""

    path: str
    data: bytes


@dataclass(frozen=True, slots=True)
class Accounted:
    """What becomes of one entry, and where a reader finds the entry."""

    subject: str
    """The path of the file with the event and the index, or with a field that is no event."""
    outcome: Outcome


@dataclass(frozen=True, slots=True)
class ExtraField:
    """A top-level field of a source file that belongs to no hook, so no target file has it."""

    name: str
    entry: Accounted


@dataclass(frozen=True, slots=True)
class FileOutcomes:
    """What becomes of each entry of one source file, in its order."""

    path: str
    fields: tuple[ExtraField, ...]
    """What `parse` gives before the entries of the events."""
    entries: tuple[Accounted, ...]
    roots: tuple[str, ...]
    """Each root variable that a kept command names and that the target file spells otherwise."""

    def __post_init__(self) -> None:
        _check_positions([entry.outcome for entry in self.accounted])

    @property
    def accounted(self) -> tuple[Accounted, ...]:
        """Everything that `parse` gives for the file, in its order."""
        return (*(extra.entry for extra in self.fields), *self.entries)


@dataclass(frozen=True, slots=True)
class FilesTranslated:
    """One file to write for all source files. A caller reports the outcomes of each one."""

    data: bytes
    files: tuple[FileOutcomes, ...]


@dataclass(frozen=True, slots=True)
class NoFileKept:
    """There is no file to write: the source files have hooks, and the target can hold none."""

    data: bytes
    """The target's form of a file without a hook, for a file that stays for another reason."""
    files: tuple[FileOutcomes, ...]


def translate_files(
    source: HookHost, target: HookHost, files: Sequence[SourceFile]
) -> FilesTranslated | NoFileKept:
    """The one file of the target host for several files of a source host.

    One `Writer` gets the entries grouped by event. The events come in the order in which the files
    first name them. The entries of one event come in the order of the files, and then in the
    order of their file. The order of two files means nothing across events, so no hook is lost
    because of another file. Files that state no hook give a file that states none.
    """
    writer = Writer(target)
    parsed = [_parsed(source, file) for file in files]
    placed = {
        (index, position): _outcome(position, entry, writer, source, target)
        for index, position, entry in _by_event(parsed)
    }
    accounted = tuple(
        _accounted(
            source, target, file, tuple(placed[index, position] for position in range(len(entries)))
        )
        for index, (file, entries) in enumerate(zip(files, parsed, strict=True))
    )
    entries = [entry.outcome for file in accounted for entry in file.entries]
    if entries and all(isinstance(outcome, Dropped) for outcome in entries):
        return NoFileKept(writer.data(), accounted)
    return FilesTranslated(writer.data(), accounted)


def _parsed(source: HookHost, file: SourceFile) -> tuple[Entry, ...]:
    try:
        return parse(source, file.data)
    except Rejected as error:
        raise Rejected(error.code, f"{file.path}: {error.message}") from error


def _by_event(files: Sequence[tuple[Entry, ...]]) -> Iterator[tuple[int, int, Entry]]:
    """Each entry with the index of its file and its position there, grouped by event.

    A host has one spelling of an event for each payload, so both make the group. An entry without
    a binding goes into no target file, so its place among the others means nothing.
    """
    groups: dict[tuple[Event, Payload], list[tuple[int, int, Entry]]] = {}
    for index, entries in enumerate(files):
        for position, entry in enumerate(entries):
            match entry:
                case Unmodeled():
                    yield index, position, entry
                case (
                    Exact(binding=binding)
                    | SpellingOnly(binding=binding)
                    | Respelled(binding=binding)
                ):
                    group = groups.setdefault((binding.event, binding.payload), [])
                    group.append((index, position, entry))
    for group in groups.values():
        yield from group


def _accounted(
    source: HookHost, target: HookHost, file: SourceFile, outcomes: tuple[Outcome, ...]
) -> FileOutcomes:
    items = _items(file)
    first = len(outcomes) - len(items)
    fields = [
        ExtraField(name := _place(found, "field"), Accounted(f"{file.path}.{name}", found))
        for found in outcomes[:first]
    ]
    entries: list[Accounted] = []
    roots: set[str] = set()
    for (spot, item), found in zip(items, outcomes[first:], strict=True):
        entries.append(Accounted(f"{file.path}:{_place(found, spot)}", found))
        if not isinstance(found, Dropped):
            roots |= _respelled_roots(source, target, _command(names(source).form, item, spot))
    return FileOutcomes(file.path, tuple(fields), tuple(entries), tuple(sorted(roots)))


def _items(file: SourceFile) -> list[tuple[str, Json]]:
    """Each entry of an event with its place. `parse` gives them last, and in this order."""
    hooks = obj(obj(load(file.data, file.path), file.path).get("hooks"), file.path)
    return [
        (f"{event}[{i}]", item)
        for event, items in hooks.items()
        for i, item in enumerate(array(items, file.path))
    ]


def _place(found: Outcome, spot: str) -> str:
    """The part that `parse` could not model, or else the whole entry."""
    match found:
        case Same() | Changed():
            return spot
        case Dropped(reason=reason):
            return reason.where if isinstance(reason, Unmodeled) else spot


def _command(form: Format, item: Json, where: str) -> str:
    """The command of an entry that a binding states, as its author wrote it."""
    entry = obj(item, where)
    match form:
        case Format.CLAUDE:
            (hook,) = array(entry.get("hooks"), where)
            return text(obj(hook, where).get("command"), where)
        case Format.COPILOT:
            return text(entry.get("bash"), where)


def _respelled_roots(source: HookHost, target: HookHost, command: str) -> set[str]:
    read = {found.read.native for found in names(source).roots_in(command)}
    return read - {names(target).root.written.native}


def findings(plugin: str, entry: Accounted) -> tuple[Finding, ...]:
    """What a projection reports about one entry: nothing for `Same`, and else one finding.

    The detail has the codes and the values of `encode` in one line.
    """
    match entry.outcome:
        case Same():
            return ()
        case Changed(differences=differences):
            detail = "; ".join(map(_shown_difference, differences))
            return (Finding(plugin, Code.REWRITTEN, entry.subject, detail),)
        case Dropped(reason=reason):
            return (Finding(plugin, Code.DROPPED, entry.subject, _shown_reason(reason)),)


def _shown_difference(difference: Difference) -> str:
    match difference:
        case NotProven(read=read, written=written):
            return (
                f"{DifferenceCode.TOOLS_NOT_PROVEN} {read} to {written}: "
                "the hook can start for other tools"
            )
        case SourcesWidened(read=sources):
            return (
                f"{DifferenceCode.SOURCES_WIDENED} {_shown_sources(sources)} to "
                f"{_shown_sources(EverySource())}: the hook runs on every session source"
            )
        case StatusNotWritten(status=status):
            return (
                f'{DifferenceCode.STATUS_NOT_WRITTEN} "{status.text}": '
                "the target shows no status message for the hook"
            )
        case NotDocumented(variable=variable):
            return (
                f"{DifferenceCode.VARIABLE_NOT_DOCUMENTED} {variable}: "
                "no page says that the target sets this variable"
            )
        case NarrowerScope(variable=variable, read=before, written=after):
            return (
                f"{DifferenceCode.VARIABLE_NARROWER_SCOPE} {variable} {before} to {after}: "
                "the target may not set this variable for the hook"
            )
        case WiderScope(variable=variable, read=before, written=after):
            return (
                f"{DifferenceCode.VARIABLE_WIDER_SCOPE} {variable} {before.value} to {after}: "
                "the target sets this variable for more hooks"
            )


def _shown_reason(reason: Unmodeled | NotWritten) -> str:
    match reason:
        case Unmodeled(feature=feature):
            return (
                f"{ReasonCode.UNMODELED} {feature}: xchg cannot translate this part, "
                "so the target file has no such entry"
            )
        case NotWritten(refused=refused):
            return f"{_shown_refusal(refused)}, so the target file has no such entry"


def _shown_refusal(refused: Refused) -> str:
    match refused:
        case MissingRows(host=host, rows=rows):
            shown = ", ".join(map(_shown_row, rows))
            return f"{ReasonCode.MISSING_ROWS} {shown}: xchg knows no {host} form for this"
        case SplitEvent(event=event, payload=payload):
            return (
                f"{ReasonCode.SPLIT_EVENT} {event} {payload}: the hooks before this one are "
                "for the same event and then for another one"
            )


def _shown_row(row: Row) -> str:
    match row:
        case Payload():
            return f"{RowCode.PAYLOAD} {row}"
        case ToolWithPayload(tool=tool, payload=payload):
            return f"{RowCode.TOOL} {tool} {payload}"
        case EverySource() | OnlySources():
            return f"{RowCode.SOURCES} {_shown_sources(row)}"
        case Field.STATUS:
            return RowCode.STATUS.value


def _shown_sources(sources: SessionSources) -> str:
    match sources:
        case EverySource():
            return "EVERY"
        case OnlySources():
            return " ".join(in_order(sources))
