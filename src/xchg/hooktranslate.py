"""Translate one host's hook file into another host's, and account for each entry of it.

`parse` reads the entries and `Writer` writes them. This module adds only the decision about
each entry, from the coverage that `parse` gave with it and the note that `Writer` gave for it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xchg.nativehooks import (
    Coverage,
    Exact,
    MissingRows,
    NoTool,
    Placed,
    Respelled,
    SpellingOnly,
    SplitEvent,
    Unmodeled,
    Writer,
    parse,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xchg.nativehooks import CoverageNote, Entry, HookHost, Read, Refused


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
    """The target file holds the entry, and the table states no difference in its meaning."""

    position: int
    """The index of the entry in what `parse` gives for the source file."""
    read: Read


@dataclass(frozen=True, slots=True)
class Changed:
    """The target file holds the entry, but its hook can start for other tools."""

    position: int
    read: Read
    reach: NotProven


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
        _outcome(position, entry, writer, onto_itself=source is target)
        for position, entry in enumerate(parse(source, data))
    )
    dropped = tuple(found for found in outcomes if isinstance(found, Dropped))
    if len(dropped) == len(outcomes):
        return NothingKept(dropped)
    return Translated(writer.data(), outcomes)


def _outcome(position: int, entry: Entry, writer: Writer, *, onto_itself: bool) -> Outcome:
    match entry:
        case Unmodeled():
            return Dropped(position, entry)
        case Exact() | SpellingOnly() | Respelled():
            match writer.add(position, entry.binding):
                case MissingRows() | SplitEvent() as refused:
                    return Dropped(position, NotWritten(entry, refused))
                case Placed(notes=notes):
                    if onto_itself:
                        return _rewritten(position, entry, notes)
                    return _carried(position, entry, notes)


def _rewritten(position: int, read: Read, notes: tuple[CoverageNote, ...]) -> Kept:
    """An entry on its own host, where `parse` already states whether `render` changes it."""
    match read:
        case Exact() | SpellingOnly():
            return Same(position, read)
        case Respelled():
            return _carried(position, read, notes)


def _carried(position: int, read: Read, notes: tuple[CoverageNote, ...]) -> Kept:
    """An entry whose matcher changed, judged by what the old and the new one cover."""
    match read.coverage:
        case NoTool():
            return Same(position, read)
        case Coverage() as covers:
            match compared(covers, _written(notes)):
                case SameTools():
                    return Same(position, read)
                case NotProven() as reach:
                    return Changed(position, read, reach)


def _written(notes: tuple[CoverageNote, ...]) -> Coverage:
    """The coverage of the written matcher of a tool. `Writer` gives no note for `EXACT`."""
    return next((note.coverage for note in notes), Coverage.EXACT)
