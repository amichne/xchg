"""Translate one host's hook file into another host's, and account for each entry of it.

`parse` reads the entries and `Writer` writes them. This module adds only the decision about
each entry, from the coverage that `parse` gave with it and the note that `Writer` gave for it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import TYPE_CHECKING

from xchg.hookbinding import EverySource, OnlySources, Payload, encode_sources
from xchg.nativehooks import (
    Coverage,
    Exact,
    Field,
    MissingRows,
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
    from collections.abc import Sequence

    from xchg.jsonvalue import JsonObject
    from xchg.nativehooks import CoverageNote, Entry, HookHost, Read, Refused, Row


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

    The table does not say what the command does then. A shell reads an unset variable as empty.
    """

    variable: str


type Differences = (
    tuple[NotProven, *tuple[NotDocumented, ...]] | tuple[NotDocumented, *tuple[NotDocumented, ...]]
)
"""Everything that is not proven the same: at least one part, and the tools at most once."""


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

    It can start for other tools, or its command can miss a variable that a host sets.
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
    a host never have one spelling on another host.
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


def translate(source: HookHost, target: HookHost, data: bytes) -> Translation:
    """The target host's file for a source host's file, and what becomes of each entry.

    An entry that the target cannot hold is dropped with its reason, and the others stay. Only a
    file that `parse` cannot read rejects.
    """
    writer = Writer(target)
    outcomes = tuple(
        _outcome(position, entry, writer, target, onto_itself=source is target)
        for position, entry in enumerate(parse(source, data))
    )
    dropped = tuple(found for found in outcomes if isinstance(found, Dropped))
    if len(dropped) == len(outcomes):
        return NothingKept(dropped)
    return Translated(writer.data(), outcomes)


def _outcome(
    position: int, entry: Entry, writer: Writer, target: HookHost, *, onto_itself: bool
) -> Outcome:
    match entry:
        case Unmodeled():
            return Dropped(position, entry)
        case Exact() | SpellingOnly() | Respelled():
            match writer.add(position, entry.binding):
                case MissingRows() | SplitEvent() as refused:
                    return Dropped(position, NotWritten(entry, refused))
                case Placed(notes=notes):
                    if onto_itself:
                        return _kept(position, entry, _rewritten(entry, notes), ())
                    missing = _not_documented(entry, target)
                    return _kept(position, entry, _carried(entry, notes), missing)


def _kept(
    position: int, read: Read, tools: SameTools | NotProven, missing: tuple[NotDocumented, ...]
) -> Kept:
    """The only place that decides between `Same` and `Changed`."""
    match tools:
        case NotProven():
            return Changed(position, read, (tools, *missing))
        case SameTools():
            if not missing:
                return Same(position, read)
            first, *others = missing
            return Changed(position, read, (first, *others))


def _not_documented(read: Read, target: HookHost) -> tuple[NotDocumented, ...]:
    """Each host variable of the command that the target is not documented to set.

    It counts whichever host sets it. A variable that neither of the two sets has no value that
    the table knows on either one, so nothing proves that the command means the same.
    """
    table = names(target)
    return tuple(
        NotDocumented(name)
        for name in host_variables(read.binding.command)
        if not table.documents(name)
    )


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
    VARIABLE_NOT_DOCUMENTED = "VARIABLE_NOT_DOCUMENTED"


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


def _encoded_difference(difference: NotProven | NotDocumented) -> JsonObject:
    match difference:
        case NotProven(read=read, written=written):
            return {
                "type": DifferenceCode.TOOLS_NOT_PROVEN.value,
                "read": read.value,
                "written": written.value,
            }
        case NotDocumented(variable=variable):
            return {"type": DifferenceCode.VARIABLE_NOT_DOCUMENTED.value, "variable": variable}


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
