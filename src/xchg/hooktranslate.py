"""Translate hooks for another host, and account for each entry of them.

`parse` reads the entries and `Writer` writes them. This module adds the decision about each
entry, from the coverage that `parse` gave with it and the note that `Writer` gave for it. It also
decides which parts of a hook can be left out for a host that has no row for them. A projection
calls `translate_files` for the hook files of a plugin, and `findings` for each outcome.

`serve` does the same for a target that gets bindings in place of a hook file, which
is Pi. A projection gives `SourceBindings` to `translate_files` for the hooks that the IR states as
bindings.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from enum import Enum, StrEnum
from typing import TYPE_CHECKING

from xchg.findings import Code, Finding
from xchg.hookbinding import (
    EverySource,
    Extent,
    HostVariable,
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
from xchg.jsonvalue import Rejected, array, obj, text
from xchg.nativehooks import (
    Coverage,
    Documentation,
    Exact,
    Feature,
    Field,
    HookHost,
    Located,
    MissingRows,
    NoRow,
    NoTool,
    Placed,
    Rendered,
    RepeatedCommand,
    Respelled,
    SpellingOnly,
    SplitEvent,
    Starts,
    ToolWithPayload,
    Unmodeled,
    Writer,
    host_variables,
    located,
    names,
    parse,
    render,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from xchg.hookbinding import Binding, Event, SessionSources
    from xchg.jsonvalue import Json, JsonObject
    from xchg.nativehooks import CoverageNote, Entry, Read, Refused, Row


class Extension(Enum):
    """A host that an extension of xchg is to serve. It gets bindings, and no hook file."""

    PI = "pi"


type HookSide = HookHost | Extension
"""Where hooks come from or go to."""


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


@dataclass(frozen=True, slots=True)
class StatusNotAlwaysShown:
    """The target holds the status message, and shows none in its print and JSON modes."""

    status: Status


class FailedHook(Enum):
    """What a side does with the tool call when a hook before it fails.

    A hook fails when its command does not start, runs out of time, or ends with a status that
    does not decide about the call.
    """

    BLOCKS = "BLOCKS"
    ALLOWS = "ALLOWS"
    BLOCKS_UNLESS_TIMED_OUT = "BLOCKS_UNLESS_TIMED_OUT"
    """The call runs when the hook runs out of time, and every other failure blocks it."""


@dataclass(frozen=True, slots=True)
class Specified:
    """xchg itself decides it, because its extension runs the hook."""

    section: str
    """The heading in `docs/evaluation.md` with the contract."""


class MeasuredWays(Enum):
    """The ways to fail that live cases cover, by the `kind` of each one in `tool-hook.json`.

    No run covers another exit code that decides nothing, or too much output.
    """

    EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL = ("EXIT_1", "COMMAND_ABSENT", "TIMED_OUT", "SIGNAL")


@dataclass(frozen=True, slots=True)
class Measured:
    """Runs of the real host show it, for some ways to fail and no other."""

    cases: tuple[str, *tuple[str, ...]]
    """The directories in `conformance/live`. Every result that they expect agrees with the fact."""
    ways: MeasuredWays


type FailureEvidence = Documentation | Specified | Measured


@dataclass(frozen=True, slots=True)
class FailureFact:
    """What a side does about a failed hook, which cannot be stated without evidence."""

    call: FailedHook
    evidence: tuple[FailureEvidence, *tuple[FailureEvidence, ...]]


class EveryWay(Enum):
    """Each way in which a hook can fail."""

    EVERY_WAY = "EVERY_WAY"


class SomeWays(Enum):
    """The part of the measured ways in which a side with `BLOCKS_UNLESS_TIMED_OUT` differs."""

    EXIT_1_ABSENT_OR_SIGNAL = "EXIT_1_ABSENT_OR_SIGNAL"
    """It differs from a side that always allows the call."""
    TIMEOUT = "TIMEOUT"
    """It differs from a side that always blocks the call."""


type FailureWays = EveryWay | MeasuredWays | SomeWays
"""The ways to fail for which the evidence of both sides states a difference."""


@dataclass(frozen=True, slots=True)
class FailureBlocks:
    """A hook that fails before a tool call blocks the call on the target, and not on the source."""

    ways: FailureWays


@dataclass(frozen=True, slots=True)
class FailureAllows:
    """A hook that fails before a tool call blocks the call on the source, and not on the target.

    So a guard that cannot run lets every call pass on the target.
    """

    ways: FailureWays


@dataclass(frozen=True, slots=True)
class FailureNotMeasured:
    """A hook that fails before a tool call does the same on both sides, in the measured ways only.

    Nobody knows whether the two sides differ when the hook fails in another way.
    """

    ways: MeasuredWays


class SameFailure(Enum):
    """A failed hook does the same in every way, or has no tool call that its failure can block."""

    SAME_FAILURE = "SAME_FAILURE"


type StartDifference = NotProven | SourcesWidened
"""What can start the hook at another time. A tool and a session source never start one hook."""
type StatusDifference = StatusNotWritten | StatusNotAlwaysShown
type FailureDifference = FailureBlocks | FailureAllows | FailureNotMeasured
type VariableDifference = NotDocumented | NarrowerScope | WiderScope
type Difference = StartDifference | StatusDifference | FailureDifference | VariableDifference
type Differences = (
    tuple[StartDifference, *tuple[VariableDifference, ...]]
    | tuple[StartDifference, StatusDifference, *tuple[VariableDifference, ...]]
    | tuple[StartDifference, FailureDifference, *tuple[VariableDifference, ...]]
    | tuple[StartDifference, StatusDifference, FailureDifference, *tuple[VariableDifference, ...]]
    | tuple[StatusDifference, *tuple[VariableDifference, ...]]
    | tuple[StatusDifference, FailureDifference, *tuple[VariableDifference, ...]]
    | tuple[FailureDifference, *tuple[VariableDifference, ...]]
    | tuple[VariableDifference, *tuple[VariableDifference, ...]]
)
"""Everything that is not proven the same, in this order: at least one part, and the start, the
status, and the failure at most once each."""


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

    It can start for other tools or for more session sources, it can lack its status message, its
    failure can block or allow a tool call, or a variable that its command names can be set for
    other hooks.
    """

    position: int
    read: Read
    differences: Differences

    def __post_init__(self) -> None:
        if not self.differences:
            raise ValueError("a changed entry has at least one difference")


@dataclass(frozen=True, slots=True)
class NotWritten:
    """A binding that the target cannot hold, or that xchg cannot carry to it, with every reason.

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
    """The target holds the binding of `reduced`. The notes are the ones of `Writer` for it."""

    reduced: Reduced
    notes: tuple[CoverageNote, ...]


def place(writer: Writer, position: int, binding: Binding) -> Held | Refused:
    """Put a binding into the file, without the optional parts that the host has no row for.

    When a needed part has no row too, the refusal names every missing part. `Writer` gets each
    binding exactly as it is to be written, and never leaves out a part itself.
    """
    reduced = Reduced(binding, AsRead.AS_READ, AsRead.AS_READ)
    match writer.add(position, binding, Starts.AS_READ):
        case Placed(notes=notes):
            return Held(reduced, notes)
        case (SplitEvent() | RepeatedCommand()) as refused:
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
    return _put_reduced(writer, position, reduced)


def _put_reduced(writer: Writer, position: int, reduced: Reduced) -> Held | Refused:
    match reduced.sources:
        case SourcesWidened():
            starts = Starts.MORE
        case AsRead():
            starts = Starts.AS_READ
    match writer.add(position, reduced.binding, starts):
        case Placed(notes=notes):
            return Held(reduced, notes)
        case (MissingRows() | SplitEvent() | RepeatedCommand()) as refused:
            return refused


def _extended(target: Extension, binding: Binding) -> Held | MissingRows:
    """What an extension does with a binding. It matches the neutral tool itself, so it has no note.

    Pi's extension gives a command only the payload `SNAKE_CASE`, and holds every other part.
    """
    match target:
        case Extension.PI:
            match binding.payload:
                case Payload.SNAKE_CASE:
                    return Held(Reduced(binding, AsRead.AS_READ, AsRead.AS_READ), ())
                case Payload.CAMEL_CASE:
                    return MissingRows(target, _without_payload(binding))


def _without_payload(binding: Binding) -> tuple[Row, ...]:
    """The rows that are missing with a payload, as `Writer` names them."""
    match binding:
        case PreTool(tool=tool, payload=payload):
            return (payload, ToolWithPayload(tool, payload))
        case SessionStart() | PromptSubmit() | Stop():
            return (binding.payload,)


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
        _decided(position, entry, source, writer).outcome
        for position, entry in enumerate(parse(source, data))
    )
    dropped = tuple(found for found in outcomes if isinstance(found, Dropped))
    if len(dropped) == len(outcomes):
        return NothingKept(dropped)
    return Translated(writer.data(), outcomes)


@dataclass(frozen=True, slots=True)
class _Put:
    """The target holds an entry, in the form of a binding that can lack a part."""

    outcome: Kept
    binding: Binding


@dataclass(frozen=True, slots=True)
class _Lost:
    outcome: Dropped


def _decided(
    position: int, entry: Entry, source: HookSide, target: Writer | Extension
) -> _Put | _Lost:
    """What becomes of an entry, for every source and every target. Nothing else decides it."""
    match entry:
        case Unmodeled():
            return _Lost(Dropped(position, entry))
        case Exact() | SpellingOnly() | Respelled():
            side = target.host if isinstance(target, Writer) else target
            return _put(position, entry, source, target, _failure(source, side, entry.binding))


def _put(
    position: int,
    entry: Read,
    source: HookSide,
    target: Writer | Extension,
    failure: SameFailure | FailureDifference,
) -> _Put | _Lost:
    match _held(target, position, entry.binding):
        case (MissingRows() | SplitEvent() | RepeatedCommand()) as refused:
            return _Lost(Dropped(position, NotWritten(entry, refused)))
        case Held(reduced=reduced, notes=notes):
            side = target.host if isinstance(target, Writer) else target
            if source is side:
                tools, variables = _rewritten(entry, notes), ()
            else:
                tools, variables = _carried(entry, notes), _variables(entry, source, side)
            parts = (_start(reduced, tools), _status(source, side, reduced), failure)
            return _Put(_kept(position, entry, parts, variables), reduced.binding)


def _held(target: Writer | Extension, position: int, binding: Binding) -> Held | Refused:
    match target:
        case Writer():
            return place(target, position, binding)
        case Extension.PI:
            return _extended(target, binding)


def _kept(
    position: int,
    read: Read,
    parts: tuple[
        SameTools | StartDifference, AsRead | StatusDifference, SameFailure | FailureDifference
    ],
    variables: tuple[VariableDifference, ...],
) -> Kept:
    """The only place that decides between `Same` and `Changed`."""
    start, status, failure = parts
    found: Differences
    match start, status, failure:
        case (
            (NotProven() | SourcesWidened()),
            (StatusNotWritten() | StatusNotAlwaysShown()),
            (FailureBlocks() | FailureAllows() | FailureNotMeasured()),
        ):
            found = (start, status, failure, *variables)
        case (
            (NotProven() | SourcesWidened()),
            (StatusNotWritten() | StatusNotAlwaysShown()),
            SameFailure(),
        ):
            found = (start, status, *variables)
        case (
            (NotProven() | SourcesWidened()),
            AsRead(),
            (FailureBlocks() | FailureAllows() | FailureNotMeasured()),
        ):
            found = (start, failure, *variables)
        case ((NotProven() | SourcesWidened()), AsRead(), SameFailure()):
            found = (start, *variables)
        case SameTools(), (StatusNotWritten() | StatusNotAlwaysShown()), (
            FailureBlocks() | FailureAllows() | FailureNotMeasured()
        ):
            found = (status, failure, *variables)
        case SameTools(), (StatusNotWritten() | StatusNotAlwaysShown()), SameFailure():
            found = (status, *variables)
        case SameTools(), AsRead(), (FailureBlocks() | FailureAllows() | FailureNotMeasured()):
            found = (failure, *variables)
        case SameTools(), AsRead(), SameFailure():
            if not variables:
                return Same(position, read)
            first, *others = variables
            found = (first, *others)
    return Changed(position, read, found)


def _start(reduced: Reduced, tools: SameTools | NotProven) -> SameTools | StartDifference:
    """What starts the hook. Only a session start has widened sources, and it has no tool."""
    match reduced.sources:
        case SourcesWidened() as widened:
            return widened
        case AsRead():
            return tools


def _status(source: HookSide, target: HookSide, reduced: Reduced) -> StatusDifference | AsRead:
    """What becomes of the status message. No side shows less of a status than it does itself."""
    match reduced.status:
        case StatusNotWritten() as lost:
            return lost
        case AsRead():
            status = reduced.binding.status
            if status is None or source is target:
                return AsRead.AS_READ
            match target:
                case HookHost():
                    return AsRead.AS_READ
                case Extension.PI:
                    return StatusNotAlwaysShown(status)


CLAUDE_FAILURE = Documentation(
    "https://code.claude.com/docs/en/hooks",
    "On `PreToolUse`, a timed-out `command`, `http`, or `mcp_tool` hook doesn't block the tool call",
    date(2027, 1, 1),
)
"""The sentence goes on with the exception for `onFailure`, a field that no binding can hold.

`docs/evaluation.md` also quotes what the page says about a hook that fails in another way.
"""


def failed_hook(side: HookSide) -> FailureFact:
    """What each side does when a hook before a tool fails, with the evidence for it."""
    measured = MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL
    match side:
        case HookHost.CLAUDE:
            runs = Measured(("claude-failed-tool-hook", "claude-failed-file-hook"), measured)
            return FailureFact(FailedHook.ALLOWS, (CLAUDE_FAILURE, runs))
        case HookHost.CODEX:
            runs = Measured(("codex-failed-tool-hook", "codex-failed-file-hook"), measured)
            return FailureFact(FailedHook.ALLOWS, (runs,))
        case HookHost.COPILOT:
            cases = (
                "copilot-failed-tool-hook",
                "copilot-failed-tool-hook-snake-case",
                "copilot-failed-file-hook",
            )
            return FailureFact(FailedHook.BLOCKS_UNLESS_TIMED_OUT, (Measured(cases, measured),))
        case Extension.PI:
            runs = Measured(("pi-failed-tool-hook", "pi-failed-file-hook"), measured)
            return FailureFact(FailedHook.BLOCKS, (Specified("Hooks without a hook file"), runs))


def _ways(read: FailureFact, written: FailureFact) -> EveryWay | MeasuredWays:
    """The ways to fail that the evidence of both sides covers.

    Each member is named, so a new one does not type-check until its overlap with the others is
    stated here.
    """
    match _covered(read), _covered(written):
        case EveryWay.EVERY_WAY, ways:
            return ways
        case (
            MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL,
            (EveryWay.EVERY_WAY | MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL),
        ):
            return MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL


def _covered(fact: FailureFact) -> EveryWay | MeasuredWays:
    """A page or a contract speaks of every failure. Without one, only the runs say something."""
    first, *others = fact.evidence
    ways = _covered_by(first)
    for evidence in others:
        match _covered_by(evidence):
            case EveryWay() as every:
                return every
            case MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL:
                pass
    return ways


def _covered_by(evidence: FailureEvidence) -> EveryWay | MeasuredWays:
    match evidence:
        case Documentation() | Specified():
            return EveryWay.EVERY_WAY
        case Measured(ways=ways):
            return ways


def _some(read: FailureFact, written: FailureFact, part: SomeWays) -> SomeWays:
    """The part, as long as the evidence covers the measured ways that it was taken from.

    A new member of `MeasuredWays` does not type-check until somebody says what the part is then.
    """
    match _ways(read, written):
        case EveryWay.EVERY_WAY | MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL:
            return part


def compared_failures(  # noqa: PLR0911 - one return for each kind of pair.
    read: FailureFact, written: FailureFact
) -> SameFailure | FailureDifference:
    """Whether a failed hook does something else on another side, or nobody can say so."""
    match read.call, written.call:
        case FailedHook.ALLOWS, FailedHook.BLOCKS:
            return FailureBlocks(_ways(read, written))
        case FailedHook.BLOCKS, FailedHook.ALLOWS:
            return FailureAllows(_ways(read, written))
        case FailedHook.ALLOWS, FailedHook.BLOCKS_UNLESS_TIMED_OUT:
            return FailureBlocks(_some(read, written, SomeWays.EXIT_1_ABSENT_OR_SIGNAL))
        case FailedHook.BLOCKS_UNLESS_TIMED_OUT, FailedHook.ALLOWS:
            return FailureAllows(_some(read, written, SomeWays.EXIT_1_ABSENT_OR_SIGNAL))
        case FailedHook.BLOCKS, FailedHook.BLOCKS_UNLESS_TIMED_OUT:
            return FailureAllows(_some(read, written, SomeWays.TIMEOUT))
        case FailedHook.BLOCKS_UNLESS_TIMED_OUT, FailedHook.BLOCKS:
            return FailureBlocks(_some(read, written, SomeWays.TIMEOUT))
        case (
            (FailedHook.ALLOWS, FailedHook.ALLOWS)
            | (FailedHook.BLOCKS, FailedHook.BLOCKS)
            | (FailedHook.BLOCKS_UNLESS_TIMED_OUT, FailedHook.BLOCKS_UNLESS_TIMED_OUT)
        ):
            match _ways(read, written):
                case EveryWay.EVERY_WAY:
                    return SameFailure.SAME_FAILURE
                case MeasuredWays() as ways:
                    return FailureNotMeasured(ways)


def _failure(
    source: HookSide, target: HookSide, binding: Binding
) -> SameFailure | FailureDifference:
    """Only the hook before a tool has a call that its failure can block.

    A side compared with itself is the same program, so a failed hook does the same there in every
    way, whatever the evidence covers.
    """
    match binding:
        case PreTool() if source is target:
            return SameFailure.SAME_FAILURE
        case PreTool():
            return compared_failures(failed_hook(source), failed_hook(target))
        case SessionStart() | PromptSubmit() | Stop():
            return SameFailure.SAME_FAILURE


PI_ENVIRONMENT = HostVariable(
    "CLAUDE_PROJECT_DIR", Extent.NAME, Scope.EVERY_HOOK, "the environment of Pi"
)
"""The only host variable that Pi's extension is to set, besides the root variable.

It sets the variable for each command that it runs, and Pi runs no other hook command.
"""


def _scope_of(side: HookSide, name: str) -> Scope | NoRow:
    """For which hooks a side sets an environment variable."""
    match side:
        case HookHost():
            return names(side).scope_of(name)
        case Extension.PI:
            return PI_ENVIRONMENT.scope if PI_ENVIRONMENT.includes(name) else NoRow.NO_ROW


def _variables(read: Read, source: HookSide, target: HookSide) -> tuple[VariableDifference, ...]:
    """Each host variable of the command that the two hosts may not set for the same hooks.

    A name counts whichever host documents it.
    """
    compared_names = (
        compared_scopes(name, _scope_of(source, name), _scope_of(target, name))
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
    STATUS_NOT_ALWAYS_SHOWN = "STATUS_NOT_ALWAYS_SHOWN"
    FAILURE_BLOCKS = "FAILURE_BLOCKS"
    FAILURE_ALLOWS = "FAILURE_ALLOWS"
    FAILURE_NOT_MEASURED = "FAILURE_NOT_MEASURED"
    VARIABLE_NOT_DOCUMENTED = "VARIABLE_NOT_DOCUMENTED"
    VARIABLE_NARROWER_SCOPE = "VARIABLE_NARROWER_SCOPE"
    VARIABLE_WIDER_SCOPE = "VARIABLE_WIDER_SCOPE"


class WaysCode(StrEnum):
    EVERY_WAY = "EVERY_WAY"
    EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL = "EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL"
    EXIT_1_ABSENT_OR_SIGNAL = "EXIT_1_ABSENT_OR_SIGNAL"
    TIMEOUT = "TIMEOUT"


class ReasonCode(StrEnum):
    UNMODELED = "UNMODELED"
    MISSING_ROWS = "MISSING_ROWS"
    SPLIT_EVENT = "SPLIT_EVENT"
    REPEATED_COMMAND = "REPEATED_COMMAND"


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
        case StatusNotAlwaysShown(status=status):
            return {"type": DifferenceCode.STATUS_NOT_ALWAYS_SHOWN.value, "status": status.text}
        case FailureBlocks() | FailureAllows() | FailureNotMeasured():
            return {
                "type": _failure_code(difference).value,
                "ways": _ways_code(difference.ways).value,
            }
        case NotDocumented() | NarrowerScope() | WiderScope():
            return _encoded_variable(difference)


def _failure_code(difference: FailureDifference) -> DifferenceCode:
    match difference:
        case FailureBlocks():
            return DifferenceCode.FAILURE_BLOCKS
        case FailureAllows():
            return DifferenceCode.FAILURE_ALLOWS
        case FailureNotMeasured():
            return DifferenceCode.FAILURE_NOT_MEASURED


def _ways_code(ways: FailureWays) -> WaysCode:
    match ways:
        case EveryWay.EVERY_WAY:
            return WaysCode.EVERY_WAY
        case MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL:
            return WaysCode.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL
        case SomeWays.EXIT_1_ABSENT_OR_SIGNAL:
            return WaysCode.EXIT_1_ABSENT_OR_SIGNAL
        case SomeWays.TIMEOUT:
            return WaysCode.TIMEOUT


def _encoded_variable(difference: VariableDifference) -> JsonObject:
    match difference:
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
        case RepeatedCommand(event=event):
            return {"type": ReasonCode.REPEATED_COMMAND.value, "event": event.value}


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
    """A hook file of a plugin, by its path, with the host whose form it has."""

    host: HookHost
    path: str
    data: bytes


@dataclass(frozen=True, slots=True)
class SourceBindings:
    """Hooks of a plugin that the IR states itself, each of which its side can state.

    A binding that the side cannot state rejects with `UNSUPPORTED_HOOK_ORIGIN`, because a target
    would run a hook that the origin never loads. So no other code sees such a binding.
    """

    side: HookSide
    """The origin: the host or the extension that the bindings are written for."""
    path: str
    """Where a host with one hook file for each component gets them."""
    bindings: tuple[Binding, ...]
    read: tuple[Exact, ...] = field(init=False, repr=False, compare=False)
    """What the side reads back for each binding. This is the proof, and `_entries` takes it."""

    def __post_init__(self) -> None:
        read = tuple(
            _own(self.side, binding, f"{self.path}:{_binding_spot(i)}")
            for i, binding in enumerate(self.bindings)
        )
        object.__setattr__(self, "read", read)


def _own(side: HookSide, binding: Binding, where: str) -> Exact:
    """A binding as its own side has it, with the coverage of the matcher that the side writes."""
    match _stated_by(side, binding):
        case (MissingRows() | SplitEvent() | RepeatedCommand()) as refused:
            raise Rejected(
                "UNSUPPORTED_HOOK_ORIGIN",
                f"{where}: {side.value} cannot load this hook: {_shown_refusal(refused)}",
            )
        case Rendered(notes=notes) | Held(notes=notes):
            match binding:
                case PreTool():
                    return Exact(binding, _written(notes))
                case SessionStart() | PromptSubmit() | Stop():
                    return Exact(binding, NoTool.NO_TOOL)


def _stated_by(side: HookSide, binding: Binding) -> Rendered | Held | Refused:
    """What a side makes of one binding, with every part of it."""
    match side:
        case HookHost():
            return render(side, [binding])
        case Extension.PI:
            return _extended(side, binding)


def _binding_spot(index: int) -> str:
    return f"bindings[{index}]"


type SourceHooks = SourceFile | SourceBindings


@dataclass(frozen=True, slots=True)
class Accounted:
    """What becomes of one entry, and where a reader finds the entry."""

    subject: str
    """The path of the source, with the place of the entry in it.

    The place is the event and the index in a file, with the index of a command beside others, or a
    field that is no event, and `bindings` with the index otherwise.
    """
    outcome: Outcome


@dataclass(frozen=True, slots=True)
class ExtraField:
    """A top-level field of a source file that belongs to no hook, so no target file has it."""

    name: str
    entry: Accounted


@dataclass(frozen=True, slots=True)
class FileOutcomes:
    """What becomes of each entry of one source, in its order."""

    path: str
    fields: tuple[ExtraField, ...]
    """What `parse` gives before the entries of the events."""
    entries: tuple[Accounted, ...]
    roots: tuple[str, ...]
    """Each root variable that a kept command names and that the target file spells otherwise.

    Bindings name the neutral variable, so they have none.
    """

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


@dataclass(frozen=True, slots=True)
class KeptBinding:
    """A binding to write for a target without a hook file."""

    subject: str
    outcome: Kept
    binding: Binding
    """What the target can serve. The differences of the outcome name each part that is left out."""


@dataclass(frozen=True, slots=True)
class LostEntry:
    """An entry that a target without a hook file cannot hold."""

    subject: str
    outcome: Dropped


@dataclass(frozen=True, slots=True)
class Served:
    """What a target without a hook file gets for one source. A caller reports each outcome."""

    path: str
    fields: tuple[ExtraField, ...]
    """Each top-level field of a file that belongs to no hook."""
    entries: tuple[KeptBinding | LostEntry, ...]
    """In the order of the source."""

    def __post_init__(self) -> None:
        fields = (extra.entry.outcome for extra in self.fields)
        _check_positions([*fields, *(entry.outcome for entry in self.entries)])


def serve(target: Extension, hooks: Sequence[SourceHooks]) -> tuple[Served, ...]:
    """The bindings that a target without a hook file gets, apart for each source in their order.

    Only a file that `parse` cannot read rejects.
    """
    return tuple(_served(target, source) for source in hooks)


def _served(target: Extension, hooks: SourceHooks) -> Served:
    side = _side(hooks)
    decided = [
        _decided(position, entry, side, target) for position, entry in enumerate(_entries(hooks))
    ]
    fields, accounted = _located(hooks, [found.outcome for found in decided])
    entries: list[KeptBinding | LostEntry] = []
    for entry, found in zip(accounted, decided[len(fields) :], strict=True):
        match found:
            case _Put(outcome=outcome, binding=binding):
                entries.append(KeptBinding(entry.subject, outcome, binding))
            case _Lost(outcome=outcome):
                entries.append(LostEntry(entry.subject, outcome))
    return Served(hooks.path, fields, tuple(entries))


def translate_files(target: HookHost, files: Sequence[SourceHooks]) -> FilesTranslated | NoFileKept:
    """The one file of the target host for several sources.

    One `Writer` gets the entries grouped by event. The events come in the order in which the
    sources first name them. The entries of one event come in the order of the sources, and then in
    the order of their source. The order of two sources means nothing across events, so a hook
    is lost because of another source only when that one has an equal command. Sources that state no hook give a file that states none.
    """
    writer = Writer(target)
    read = [_entries(source) for source in files]
    placed = {
        (index, position): _decided(position, entry, _side(files[index]), writer).outcome
        for index, position, entry in _by_event(read)
    }
    accounted = tuple(
        _accounted(target, source, [placed[index, position] for position in range(len(entries))])
        for index, (source, entries) in enumerate(zip(files, read, strict=True))
    )
    entries = [entry.outcome for file in accounted for entry in file.entries]
    if entries and all(isinstance(outcome, Dropped) for outcome in entries):
        return NoFileKept(writer.data(), accounted)
    return FilesTranslated(writer.data(), accounted)


def _side(hooks: SourceHooks) -> HookSide:
    match hooks:
        case SourceFile(host=host):
            return host
        case SourceBindings(side=side):
            return side


def _entries(hooks: SourceHooks) -> tuple[Entry, ...]:
    """What a source states."""
    match hooks:
        case SourceFile():
            try:
                return parse(hooks.host, hooks.data)
            except Rejected as error:
                raise Rejected(error.code, f"{hooks.path}: {error.message}") from error
        case SourceBindings(read=read):
            return read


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


def _accounted(target: HookHost, hooks: SourceHooks, outcomes: Sequence[Outcome]) -> FileOutcomes:
    fields, entries = _located(hooks, outcomes)
    return FileOutcomes(hooks.path, fields, entries, _roots(target, hooks, entries))


def _located(
    hooks: SourceHooks, outcomes: Sequence[Outcome]
) -> tuple[tuple[ExtraField, ...], tuple[Accounted, ...]]:
    """The place of each outcome of a source: first those of the fields, then those of the hooks."""
    spots = _spots(hooks)
    first = len(outcomes) - len(spots)
    fields = tuple(
        ExtraField(name := _place(found, "field"), Accounted(f"{hooks.path}.{name}", found))
        for found in outcomes[:first]
    )
    entries = tuple(
        Accounted(f"{hooks.path}:{_place(found, spot)}", found)
        for spot, found in zip(spots, outcomes[first:], strict=True)
    )
    return fields, entries


def _spots(hooks: SourceHooks) -> list[str]:
    """The place of each hook in its source."""
    match hooks:
        case SourceFile():
            return [each.spot for each in _items(hooks)]
        case SourceBindings(bindings=bindings):
            return [_binding_spot(i) for i in range(len(bindings))]


def _roots(target: HookHost, hooks: SourceHooks, entries: Sequence[Accounted]) -> tuple[str, ...]:
    """Each root variable of a kept command in a file that the target spells otherwise."""
    match hooks:
        case SourceBindings():
            return ()
        case SourceFile(host=source):
            form, found = names(source).form, set[str]()
            for each, entry in zip(_items(hooks), entries, strict=True):
                if not isinstance(entry.outcome, Dropped):
                    command = _command(form, each.item, each.spot)
                    found |= _respelled_roots(source, target, command)
            return tuple(sorted(found))


def _items(file: SourceFile) -> tuple[Located, ...]:
    """Each entry of an event with its place. `parse` gives them last, and in this order."""
    return located(file.host, file.data)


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


def findings(plugin: str, entry: Accounted | KeptBinding | LostEntry) -> tuple[Finding, ...]:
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
        case StatusNotAlwaysShown(status=status):
            return (
                f'{DifferenceCode.STATUS_NOT_ALWAYS_SHOWN} "{status.text}": '
                "the target shows no status message in its print and JSON modes"
            )
        case FailureBlocks() | FailureAllows() | FailureNotMeasured():
            ways = _ways_code(difference.ways)
            return f"{_failure_code(difference)} {ways}: {_shown_failure(difference)}"
        case NotDocumented() | NarrowerScope() | WiderScope():
            return _shown_variable(difference)


def _shown_failure(difference: FailureDifference) -> str:
    match difference:
        case FailureBlocks():
            where = "blocks the tool call on the target and not on the source"
        case FailureAllows():
            where = "blocks the tool call on the source and not on the target"
        case FailureNotMeasured():
            where = "does the same to the tool call on both sides"
    match difference.ways:
        case EveryWay():
            return f"a hook that fails {where}"
        case MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL:
            how = "exits with 1, runs out of time, is killed, or has no command to start"
        case SomeWays.EXIT_1_ABSENT_OR_SIGNAL:
            how = "exits with 1, is killed, or has no command to start"
        case SomeWays.TIMEOUT:
            how = "runs out of time"
    return f"a hook that {how} {where}, and no run covers another exit code or too much output"


def _shown_variable(difference: VariableDifference) -> str:
    match difference:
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
        case Unmodeled(feature=Feature.REPEATED_COMMAND as feature):
            return (
                f"{ReasonCode.UNMODELED} {feature}: the source runs equal "
                "commands for one event only once, and this one does not convert"
            )
        case Unmodeled(feature=Feature.REFUSED_EVENT as feature):
            return (
                f"{ReasonCode.UNMODELED} {feature}: the source starts no hook of this event, because "
                "it refuses a value of the file, so the target file has no such entry"
            )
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
            return f"{ReasonCode.MISSING_ROWS} {shown}: xchg knows no {host.value} form for this"
        case SplitEvent(event=event, payload=payload):
            return (
                f"{ReasonCode.SPLIT_EVENT} {event} {payload}: the hooks before this one are "
                "for the same event and then for another one"
            )
        case RepeatedCommand(host=host, event=event):
            return (
                f"{ReasonCode.REPEATED_COMMAND} {event}: the file has an equal command for some of "
                f"its starts, and {host.value} would not run the two as often as the source does"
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
