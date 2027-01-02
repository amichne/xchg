"""A translation to another host accounts for every entry of the source file."""

from __future__ import annotations

import json
from dataclasses import replace
from itertools import product
from random import Random
from typing import TYPE_CHECKING

import pytest
from support import ROOT
from test_native_hooks import UNMODELED
from test_native_hooks_render import BINDINGS, KEYS, TABLE, missing, of_row, smallest

from xchg.hookbinding import (
    Command,
    Event,
    EverySource,
    Extent,
    HostVariable,
    OnlySources,
    Payload,
    PreTool,
    Scope,
    SessionSource,
    SessionStart,
    Status,
    Tool,
    named_in,
)
from xchg.hooktranslate import (
    AsRead,
    Changed,
    Dropped,
    FailureAllows,
    FailureBlocks,
    FailureNotMeasured,
    Held,
    MeasuredWays,
    NarrowerScope,
    Needed,
    NotDocumented,
    NothingKept,
    NotProven,
    NotWritten,
    OptionalPart,
    Same,
    SameHooks,
    SameTools,
    SomeWays,
    SourcesWidened,
    StatusNotWritten,
    Translated,
    WiderScope,
    compared,
    compared_scopes,
    encode,
    optional_part,
    place,
    translate,
)
from xchg.jsonvalue import Rejected, array, dumps, load, obj
from xchg.nativehooks import (
    Coverage,
    CoverageDiffers,
    CoverageNotStated,
    Exact,
    Feature,
    Field,
    HookHost,
    MissingRows,
    NoRow,
    NoTool,
    Rendered,
    RepeatedCommand,
    Respelled,
    SplitEvent,
    Starts,
    ToolWithPayload,
    Unmodeled,
    Writer,
    meets,
    names,
    parse,
    render,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from xchg.hookbinding import Binding
    from xchg.hooktranslate import Difference, Kept, Outcome, Translation, VariableDifference
    from xchg.jsonvalue import Json, JsonObject
    from xchg.nativehooks import Entry, Row

CLAUDE, CODEX, COPILOT = HookHost
SNAKE, CAMEL = Payload
NARROWER, NOT_STATED = Coverage.NARROWER, Coverage.NOT_STATED
STARTUP = OnlySources(frozenset({SessionSource.STARTUP}), "test")
FIXED = 20261231
CLAUDE_EDIT = "Edit|Write|NotebookEdit"
CODEX_EDIT = "Edit|Write|MultiEdit|NotebookEdit|apply_patch"

type Sample = tuple[str, Json]
"""An event as a host spells it, and one entry of it."""


def sampled(data: bytes) -> Sample:
    """The only entry of a file."""
    ((event, items),) = obj(obj(load(data, "file"), "file")["hooks"], "hooks").items()
    (entry,) = array(items, event)
    return event, entry


def several(random: Random, *pools: list[Sample]) -> list[Sample]:
    """Entries with two to four hooks, of which some have no binding."""
    lost: Json = {"type": "prompt", "prompt": "x"}
    found: list[Sample] = []
    for event, entry in (random.choice(random.choice(pools)) for _ in range(60)):
        fields = obj(entry, event)
        hook: Json = array(fields["hooks"], event)[0]
        hooks = [random.choice((_numbered(hook, i), lost)) for i in range(random.randrange(2, 5))]
        found.append((event, {**fields, "hooks": hooks}))
    return found


def _numbered(hook: Json, i: int) -> Json:
    """The hook with a command of its own, because equal ones in an entry are one hook."""
    fields = obj(hook, "hook")
    return {**fields, "command": f"{fields['command']} {i}"} if "command" in fields else fields


def samples(host: HookHost) -> list[list[Sample]]:
    """Entries of a host: from bindings, one for each row of its table, and unmodeled ones."""
    random = Random(FIXED)  # noqa: S311 - a fixed seed gives every run the same entries.
    written = [
        sampled(found.data)
        for key in KEYS
        for binding in random.sample(BINDINGS[key], k=30)
        if isinstance(found := render(host, [binding]), Rendered)
    ]
    rows = [
        sampled(smallest(host, row, payload))
        for at, row in TABLE
        if at is host
        for payload in of_row(host, row)
    ]
    unmodeled = [sampled(data) for at, data, _, _ in UNMODELED if at is host]
    return [
        written,
        rows,
        unmodeled,
        *([] if host is COPILOT else [several(random, written, rows)]),
    ]


def written_file(host: HookHost, entries: list[Sample], **fields: Json) -> bytes:
    hooks: dict[str, list[Json]] = {}
    for event, entry in entries:
        hooks.setdefault(event, []).append(entry)
    version: JsonObject = {"version": 1} if host is COPILOT else {}
    return dumps({**version, **fields, "hooks": dict(hooks.items())})


def files(host: HookHost) -> list[bytes]:
    """Files with a mix of entries under several events, and some with a field of the file."""
    random = Random(FIXED)  # noqa: S311 - a fixed seed gives every run the same files.
    pools = samples(host)
    result: list[bytes] = []
    for i in range(300):
        entries = [random.choice(random.choice(pools)) for _ in range(random.randrange(7))]
        result.append(written_file(host, entries, **({"description": "x"} if i % 5 == 0 else {})))
    return result


PAIRS = tuple(product(HookHost, HookHost))
FILES = {host: files(host) for host in HookHost}


def outcomes_of(translation: Translation) -> tuple[Outcome, ...]:
    match translation:
        case Translated(outcomes=outcomes):
            return outcomes
        case NothingKept(dropped=dropped):
            return dropped


def kept_of(translation: Translation) -> list[Kept]:
    return [found for found in outcomes_of(translation) if not isinstance(found, Dropped)]


def accounted(outcome: Outcome) -> Entry:
    """The source entry that an outcome keeps."""
    match outcome:
        case Same() | Changed():
            return outcome.read
        case Dropped(reason=reason):
            return reason if isinstance(reason, Unmodeled) else reason.read


def is_optional(row: Row) -> bool:
    return isinstance(row, OnlySources) or row is Field.STATUS


def is_needed(rows: tuple[Row, ...]) -> bool:
    return not all(map(is_optional, rows))


def fitted(
    target: HookHost, binding: Binding
) -> tuple[Binding, tuple[SourcesWidened | StatusNotWritten, ...]]:
    """The binding without each optional part that has no row, and what it lost."""
    lost: list[SourcesWidened | StatusNotWritten] = []
    for row in missing(target, binding):
        if isinstance(row, OnlySources):
            assert isinstance(binding, SessionStart)
            binding = replace(binding, sources=EverySource())
            lost.append(SourcesWidened(row))
        elif row is Field.STATUS:
            assert binding.status is not None
            lost.append(StatusNotWritten(binding.status))
            binding = replace(binding, status=None)
    return binding, tuple(lost)


@pytest.mark.parametrize(("source", "target"), PAIRS)
def test_every_entry_has_one_outcome_at_its_position(source: HookHost, target: HookHost) -> None:
    lengths: set[int] = set()
    for data in FILES[source]:
        entries = parse(source, data)
        outcomes = outcomes_of(translate(source, target, data))
        assert [found.position for found in outcomes] == list(range(len(entries)))
        for entry, found in zip(entries, outcomes, strict=True):
            assert accounted(found) == entry
        lengths.add(len(entries))
    assert set(range(7)) <= lengths


@pytest.mark.parametrize(
    ("source", "starts"),
    [(CLAUDE, ("startup", "resume")), (CODEX, ("startup", None)), (CODEX, (None, "startup"))],
    ids=["apart", "named first", "named last"],
)
def test_copilot_gets_one_of_equal_commands_that_it_would_start_together(
    source: HookHost, starts: tuple[str | None, str | None]
) -> None:
    """The source starts only one of them on `resume`. Copilot has no filter to do the same."""
    found = translate(source, COPILOT, same_command(*starts))
    assert isinstance(found, Translated)
    first, second = found.outcomes
    assert not isinstance(first, Dropped)
    assert isinstance(second, Dropped)
    assert isinstance(second.reason, NotWritten)
    assert second.reason.refused == RepeatedCommand(COPILOT, Event.SESSION_START)
    assert len(parse(COPILOT, found.data)) == 1


def test_copilot_gets_each_of_equal_commands_that_the_source_starts_on_every_source() -> None:
    found = translate(CODEX, COPILOT, same_command(None, None))
    assert isinstance(found, Translated)
    assert len(parse(COPILOT, found.data)) == 2


def same_command(*matchers: str | None) -> bytes:
    """A hook file with the same command at a session start for each matcher."""
    hook: Json = {"type": "command", "command": "true"}
    starts: list[Json] = [
        {"hooks": [hook]} if matcher is None else {"matcher": matcher, "hooks": [hook]}
        for matcher in matchers
    ]
    return dumps({"hooks": {"SessionStart": starts}})


@pytest.mark.parametrize(("source", "target"), PAIRS)
def test_an_entry_is_dropped_exactly_when_the_target_lacks_a_needed_row(
    source: HookHost, target: HookHost
) -> None:
    """The reason names every missing part, and an event of a file never splits another one.

    Claude runs equal commands for one event once, so its file has only the first of them. Copilot
    has no filter for a session source, so it would start two that the source starts apart.
    """
    refused = repeated = 0
    for data in FILES[source]:
        entries = parse(source, data)
        outcomes = outcomes_of(translate(source, target, data))
        reasons = {found.position: found.reason for found in outcomes if isinstance(found, Dropped)}
        expected: dict[int, Unmodeled | NotWritten] = {}
        placed: list[Binding] = []
        for position, entry in enumerate(entries):
            if isinstance(entry, Unmodeled):
                expected[position] = entry
            elif is_needed(rows := missing(target, entry.binding)):
                expected[position] = NotWritten(entry, MissingRows(target, rows))
                refused += 1
                # Only the payload of Copilot is needed and missing, and no file of Copilot names a
                # source or a status. So no case can state a reason with an optional part in it.
                assert not any(map(is_optional, rows))
            elif any(
                one.command == entry.binding.command
                and (
                    meets(one, entry.binding)
                    if target is CLAUDE
                    else OnlySources in {type(row) for row in (*rows, *missing(target, one))}
                )
                for one in placed
                if one.event is entry.binding.event and target is not CODEX
            ):
                refusal = RepeatedCommand(target, entry.binding.event)
                expected[position] = NotWritten(entry, refusal)
                repeated += 1
            else:
                placed.append(entry.binding)
        assert reasons == expected
    assert bool(refused) is ((source, target) in {(COPILOT, CLAUDE), (COPILOT, CODEX)})
    assert bool(repeated) is (source is not target and target is not CODEX)


@pytest.mark.parametrize(("source", "target"), PAIRS)
def test_the_target_reads_back_the_kept_bindings_in_their_order(
    source: HookHost, target: HookHost
) -> None:
    """A binding that lost a part reads back without that part."""
    kinds: set[type[Translation]] = set()
    reduced = 0
    for data in FILES[source]:
        translation = translate(source, target, data)
        kept: list[Binding] = []
        for found in kept_of(translation):
            binding, lost = fitted(target, found.read.binding)
            assert (binding != found.read.binding) is bool(lost)
            kept.append(binding)
            reduced += bool(lost)
        match translation:
            case Translated(data=written):
                read = parse(target, written)
                assert [
                    None if isinstance(entry, Unmodeled) else entry.binding for entry in read
                ] == kept
                assert kept
            case NothingKept():
                assert kept == []
        kinds.add(type(translation))
    assert kinds == {Translated, NothingKept}
    lacking = {(CLAUDE, COPILOT), (CODEX, COPILOT)}
    assert bool(reduced) is ((source, target) in lacking)


@pytest.mark.parametrize(("source", "target"), [pair for pair in PAIRS if pair[0] is not pair[1]])
def test_another_host_keeps_the_meaning_only_with_every_part_and_two_exact_matchers(
    source: HookHost, target: HookHost
) -> None:
    """The written coverage comes from reading the target file, and not from the translation.

    A hook before a tool always changes. Copilot blocks the call when the hook fails in another way
    than a timeout, and Claude and Codex do the same only in the ways that were measured.
    """
    changed = 0
    for data in FILES[source]:
        translation = translate(source, target, data)
        if isinstance(translation, NothingKept):
            continue
        for found, back in zip(kept_of(translation), parse(target, translation.data), strict=True):
            assert not isinstance(back, Unmodeled)
            read, written = found.read.coverage, back.coverage
            tools: list[NotProven] = []
            if isinstance(read, NoTool) or isinstance(written, NoTool):
                assert read is written
            elif (read, written) != (Coverage.EXACT, Coverage.EXACT):
                tools.append(NotProven(read, written))
                changed += 1
            _, lost = fitted(target, found.read.binding)
            failure: list[FailureBlocks | FailureAllows | FailureNotMeasured] = []
            if isinstance(found.read.binding, PreTool):
                if target is COPILOT:
                    failure.append(FailureBlocks(SomeWays.EXIT_1_ABSENT_OR_SIGNAL))
                elif source is COPILOT:
                    failure.append(FailureAllows(SomeWays.EXIT_1_ABSENT_OR_SIGNAL))
                else:
                    failure.append(FailureNotMeasured(MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL))
            assert isinstance(found, Changed) is bool(tools or lost or failure)
            if isinstance(found, Changed):
                assert found.differences == (*tools, *lost, *failure)
    assert changed


@pytest.mark.parametrize("host", HookHost)
def test_the_same_host_changes_only_what_parse_reports_as_changed(host: HookHost) -> None:
    kept = [found for data in FILES[host] for found in kept_of(translate(host, host, data))]
    assert kept
    for found in kept:
        assert isinstance(found, Changed) is isinstance(found.read, Respelled)
        assert missing(host, found.read.binding) == ()
        if isinstance(found, Changed):
            assert all(isinstance(each, NotProven) for each in found.differences)


def test_the_same_host_keeps_an_equal_matcher_that_is_not_exact() -> None:
    data = written_file(CODEX, [("PreToolUse", grouped("true", CODEX_EDIT))])
    assert translate(CODEX, CODEX, data) == Translated(data, (Same(0, edits("true", NOT_STATED)),))


def test_a_file_edit_from_codex_starts_for_a_notebook_edit_on_claude() -> None:
    data = written_file(CODEX, [("PreToolUse", grouped("true", CODEX_EDIT))])
    assert translate(CODEX, CLAUDE, data) == Translated(
        written_file(CLAUDE, [("PreToolUse", grouped("true", CLAUDE_EDIT))]),
        (
            Changed(
                0,
                edits("true", NOT_STATED),
                (
                    NotProven(NOT_STATED, Coverage.EXACT),
                    FailureNotMeasured(MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL),
                ),
            ),
        ),
    )


def test_a_claude_file_that_names_every_edit_tool_comes_back_with_equal_bytes() -> None:
    data = written_file(CLAUDE, [("PreToolUse", grouped("true", CLAUDE_EDIT))])
    kept = Same(0, edits("true", Coverage.EXACT))
    assert translate(CLAUDE, CLAUDE, data) == Translated(data, (kept,))


@pytest.mark.parametrize("matcher", ["Edit|Write", "Edit, Write"])
def test_a_claude_matcher_without_notebook_edits_is_a_change_when_it_is_rewritten(
    matcher: str,
) -> None:
    data = written_file(CLAUDE, [("PreToolUse", grouped("true", matcher))])
    assert translate(CLAUDE, CLAUDE, data) == Translated(
        written_file(CLAUDE, [("PreToolUse", grouped("true", CLAUDE_EDIT))]),
        (Changed(0, narrower_edits("true"), (NotProven(NARROWER, Coverage.EXACT),)),),
    )


def test_a_rewritten_codex_matcher_is_a_change_on_codex_too() -> None:
    data = written_file(CODEX, [("PreToolUse", grouped("true", "apply_patch"))])
    translation = translate(CODEX, CODEX, data)
    read = Respelled(edits("true", NOT_STATED).binding, NOT_STATED, (CoverageNotStated(),))
    assert outcomes_of(translation) == (Changed(0, read, (NotProven(NOT_STATED, NOT_STATED),)),)


@pytest.mark.parametrize(("read", "written"), tuple(product(Coverage, Coverage)))
def test_only_two_exact_coverages_prove_the_same_tools(read: Coverage, written: Coverage) -> None:
    proven = read is Coverage.EXACT and written is Coverage.EXACT
    assert compared(read, written) == (SameTools.SAME_TOOLS if proven else NotProven(read, written))


def grouped(command: str, matcher: str | None = None) -> JsonObject:
    stated: JsonObject = {} if matcher is None else {"matcher": matcher}
    return {**stated, "hooks": [{"type": "command", "command": command}]}


def edits(command: str, coverage: Coverage) -> Exact:
    return Exact(
        PreTool(
            tool=Tool.FILE_EDIT,
            payload=SNAKE,
            command=Command(command, "test"),
            timeout=None,
            status=None,
        ),
        coverage,
    )


def narrower_edits(command: str) -> Respelled:
    """A file edit that a Claude file states without `NotebookEdit`."""
    difference = CoverageDiffers(NARROWER, Coverage.EXACT)
    return Respelled(edits(command, NARROWER).binding, NARROWER, (difference,))


def started(payload: Payload, command: str, sources: OnlySources = STARTUP) -> Binding:
    return SessionStart(
        sources=sources,
        payload=payload,
        command=Command(command, "test"),
        timeout=None,
        status=None,
    )


@pytest.mark.parametrize("target", [CLAUDE, CODEX])
def test_a_hook_is_never_written_under_another_payload(target: HookHost) -> None:
    """Copilot's two spellings of one event stand in one file; only one of them has a target."""
    run: JsonObject = {"type": "command", "bash": "true"}
    shell: JsonObject = {**run, "matcher": "bash"}
    data = written_file(COPILOT, [("agentStop", run), ("Stop", run), ("preToolUse", shell)])
    camel_stop, stop, before = parse(COPILOT, data)
    assert not isinstance(camel_stop, Unmodeled)
    assert not isinstance(stop, Unmodeled)
    assert not isinstance(before, Unmodeled)
    translation = translate(COPILOT, target, data)
    assert translation == Translated(
        written_file(target, [("Stop", grouped("true"))]),
        (
            Dropped(0, NotWritten(camel_stop, MissingRows(target, (CAMEL,)))),
            Same(1, stop),
            Dropped(
                2,
                NotWritten(
                    before, MissingRows(target, (CAMEL, ToolWithPayload(Tool.SHELL, CAMEL)))
                ),
            ),
        ),
    )


def shown(command: str, status: str, matcher: str | None = None) -> JsonObject:
    """An entry of Claude or Codex with a status message."""
    entry = grouped(command, matcher)
    entry["hooks"] = [{"type": "command", "command": command, "statusMessage": status}]
    return entry


SOURCES_WIDENED: JsonObject = {
    "type": "SOURCES_WIDENED",
    "read": {"type": "ONLY", "names": ["STARTUP"]},
    "written": {"type": "EVERY"},
}
STATUS_NOT_WRITTEN: JsonObject = {"type": "STATUS_NOT_WRITTEN", "status": "Loading"}
RUN: JsonObject = {"type": "command", "bash": "true"}


def changed(*differences: Json) -> JsonObject:
    """A result with one entry that is kept with these differences."""
    outcome: JsonObject = {"position": 0, "outcome": "CHANGED", "differences": list(differences)}
    return {"result": "WRITTEN", "outcomes": [outcome]}


def test_sources_without_a_row_are_written_as_every_source() -> None:
    data = written_file(CLAUDE, [("SessionStart", grouped("true", "startup"))])
    translation = translate(CLAUDE, COPILOT, data)
    assert encode(translation) == changed(SOURCES_WIDENED)
    assert isinstance(translation, Translated)
    assert translation.data == written_file(COPILOT, [("SessionStart", RUN)])


def test_a_status_without_a_row_is_left_out() -> None:
    data = written_file(CLAUDE, [("Stop", shown("true", "Loading"))])
    translation = translate(CLAUDE, COPILOT, data)
    assert encode(translation) == changed(STATUS_NOT_WRITTEN)
    assert isinstance(translation, Translated)
    assert translation.data == written_file(COPILOT, [("Stop", RUN)])


def test_one_change_names_the_sources_and_the_status() -> None:
    data = written_file(CLAUDE, [("SessionStart", shown("true", "Loading", "startup"))])
    translation = translate(CLAUDE, COPILOT, data)
    assert encode(translation) == changed(SOURCES_WIDENED, STATUS_NOT_WRITTEN)
    assert isinstance(translation, Translated)
    assert translation.data == written_file(COPILOT, [("SessionStart", RUN)])


def test_render_refuses_a_binding_that_translate_keeps_with_a_difference() -> None:
    data = written_file(CLAUDE, [("SessionStart", shown("true", "Loading", "startup"))])
    (kept,) = kept_of(translate(CLAUDE, COPILOT, data))
    assert isinstance(kept, Changed)
    refused = MissingRows(COPILOT, (STARTUP, Field.STATUS))
    assert render(COPILOT, [kept.read.binding]) == refused
    assert Writer(COPILOT).add(0, kept.read.binding, Starts.AS_READ) == refused


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (STARTUP, OptionalPart.SOURCES),
        (OnlySources(frozenset(SessionSource), "test"), OptionalPart.SOURCES),
        (Field.STATUS, OptionalPart.STATUS),
        (EverySource(), Needed.NEEDED),
        *((payload, Needed.NEEDED) for payload in Payload),
        *((ToolWithPayload(*pair), Needed.NEEDED) for pair in product(Tool, Payload)),
    ],
)
def test_only_named_sources_and_a_status_are_optional(
    row: Row, expected: OptionalPart | Needed
) -> None:
    assert optional_part(row) is expected


@pytest.mark.parametrize("host", HookHost)
def test_a_binding_is_placed_unless_a_needed_part_has_no_row(host: HookHost) -> None:
    """On Copilot these bindings also lack a needed and an optional part together.

    No file does. Claude and Codex have a name for every optional part.
    """
    both: set[tuple[Row, ...]] = set()
    for binding in (binding for key in KEYS for binding in BINDINGS[key]):
        writer, rows = Writer(host), missing(host, binding)
        found = place(writer, 0, binding)
        if is_needed(rows):
            assert found == MissingRows(host, rows)
            assert writer.data() == Writer(host).data()
            if any(map(is_optional, rows)):
                both.add(rows)
        else:
            assert isinstance(found, Held)
            reduced, lost = fitted(host, binding)
            assert found.reduced.binding == reduced
            parts = (found.reduced.sources, found.reduced.status)
            assert tuple(part for part in parts if not isinstance(part, AsRead)) == lost
            assert render(host, [reduced]) == Rendered(writer.data(), found.notes)
    lacks_both = {(ToolWithPayload(Tool.FILE_EDIT, CAMEL), Field.STATUS)}
    assert both == (lacks_both if host is COPILOT else set())


def test_a_binding_without_its_status_can_still_split_an_event() -> None:
    """The first refusal names the status, and the second one the event that the file has left."""
    writer = Writer(COPILOT)
    for position, event in enumerate((Event.STOP, Event.PROMPT_SUBMIT)):
        assert isinstance(place(writer, position, BINDINGS[event, SNAKE][0]), Held)
    before = writer.data()
    last = replace(BINDINGS[Event.STOP, SNAKE][0], status=Status("Loading", "test"))
    assert writer.add(2, last, Starts.AS_READ) == MissingRows(COPILOT, (Field.STATUS,))
    assert place(writer, 2, last) == SplitEvent(COPILOT, Event.STOP, SNAKE)
    assert writer.data() == before


@pytest.mark.parametrize(("source", "target"), PAIRS)
def test_a_file_without_entries_gives_no_file(source: HookHost, target: HookHost) -> None:
    assert translate(source, target, written_file(source, [])) == NothingKept(())


def test_a_file_of_another_shape_rejects() -> None:
    with pytest.raises(Rejected) as rejection:
        _ = translate(CLAUDE, CODEX, b'{"hooks": []}')
    assert rejection.value.code == "INVALID_SHAPE"


FIRST, SECOND, FOURTH = (
    Dropped(position, Unmodeled(Feature.UNKNOWN_EVENT, "x")) for position in (0, 1, 3)
)
KEPT = Same(0, edits("true", Coverage.EXACT))


@pytest.mark.parametrize("outcomes", [(SECOND,), (FIRST, FIRST), (FIRST, FOURTH), (SECOND, FIRST)])
def test_outcomes_that_skip_or_repeat_an_entry_do_not_construct(
    outcomes: tuple[Dropped, ...],
) -> None:
    with pytest.raises(ValueError, match="one outcome for each entry"):
        _ = NothingKept(outcomes)
    with pytest.raises(ValueError, match="one outcome for each entry"):
        _ = Translated(b"", (replace(KEPT, position=outcomes[0].position), *outcomes[1:]))


@pytest.mark.parametrize("build", [Changed])
def test_a_change_without_a_difference_does_not_construct(build: Callable[..., object]) -> None:
    with pytest.raises(ValueError, match="at least one difference"):
        _ = build(0, KEPT.read, ())


def test_a_file_without_a_kept_entry_does_not_construct() -> None:
    with pytest.raises(ValueError, match="holds no entry"):
        _ = Translated(b"", (FIRST, SECOND))


GUARD = "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/guard.py"
NEUTRAL_GUARD = "python3 ${XCHG_PLUGIN_ROOT}/hooks/guard.py"
EXAMPLE = written_file(
    CLAUDE,
    [
        ("SessionStart", grouped("echo ready", "startup")),
        ("PreToolUse", grouped(GUARD, "Edit|Write")),
        ("PostToolUse", grouped("echo done", "Bash")),
    ],
)
READ_START = Exact(started(SNAKE, "echo ready"), NoTool.NO_TOOL)
READ_EDIT = narrower_edits(NEUTRAL_GUARD)
UNKNOWN = Dropped(2, Unmodeled(Feature.UNKNOWN_EVENT, "PostToolUse[0]"))


def test_the_example_of_the_documentation_for_copilot() -> None:
    guard = GUARD.replace("CLAUDE_PLUGIN_ROOT", "PLUGIN_ROOT")
    start: JsonObject = {"type": "command", "bash": "echo ready"}
    entry: JsonObject = {"type": "command", "bash": guard, "matcher": "Edit|Write"}
    assert translate(CLAUDE, COPILOT, EXAMPLE) == Translated(
        written_file(COPILOT, [("SessionStart", start), ("PreToolUse", entry)]),
        (
            Changed(0, READ_START, (SourcesWidened(STARTUP),)),
            Changed(
                1,
                READ_EDIT,
                (
                    NotProven(NARROWER, Coverage.EXACT),
                    FailureBlocks(SomeWays.EXIT_1_ABSENT_OR_SIGNAL),
                ),
            ),
            UNKNOWN,
        ),
    )


def test_the_example_of_the_documentation_for_codex() -> None:
    guard = GUARD.replace("CLAUDE_PLUGIN_ROOT", "PLUGIN_ROOT")
    kept: list[Sample] = [
        ("SessionStart", grouped("echo ready", "startup")),
        ("PreToolUse", grouped(guard, CODEX_EDIT)),
    ]
    assert translate(CLAUDE, CODEX, EXAMPLE) == Translated(
        written_file(CODEX, kept),
        (
            Same(0, READ_START),
            Changed(
                1,
                READ_EDIT,
                (
                    NotProven(NARROWER, NOT_STATED),
                    FailureNotMeasured(MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL),
                ),
            ),
            UNKNOWN,
        ),
    )


def test_the_documentation_shows_the_example_and_both_files() -> None:
    page = (ROOT / "docs/evaluation.md").read_text(encoding="utf-8")
    shown = [json.loads(block.split("```", 1)[0]) for block in page.split("```json\n")[1:]]
    for target in (COPILOT, CODEX):
        translation = translate(CLAUDE, target, EXAMPLE)
        assert isinstance(translation, Translated)
        assert json.loads(translation.data) in shown
    assert json.loads(EXAMPLE) in shown
    assert json.loads(one(CLAUDE, PROJECT_CHECK)) in shown


def test_the_documentation_lists_the_variables_of_each_host() -> None:
    page = (ROOT / "docs/evaluation.md").read_text(encoding="utf-8")
    for host in HookHost:
        for scope in Scope:
            listed = ", ".join(
                f"`{variable.spelling}{'<KEY>' if variable.extent is Extent.PREFIX else ''}`"
                for variable in names(host).environment
                if variable.scope is scope
            )
            row = f"| {host.value.capitalize()} | `{scope.value}` | {listed} |\n"
            assert (row in page) is bool(listed), row


PROJECT_CHECK = '"$CLAUDE_PROJECT_DIR"/.claude/hooks/check.sh'
DISTINCT = [pair for pair in PAIRS if pair[0] is not pair[1]]


def spelled(variable: HostVariable) -> str:
    """The variable as a command names it, with a key for a family."""
    return variable.spelling + ("KEY" if variable.extent is Extent.PREFIX else "")


VARIABLES = sorted({spelled(variable) for host in HookHost for variable in names(host).environment})
"""Each tabled variable of any host, and one member of each family."""
SAME_ELSEWHERE = {"CLAUDE_PLUGIN_DATA": DISTINCT}
"""Where both hosts are documented to set a variable for the same hooks."""


def one(host: HookHost, command: str) -> bytes:
    """A file with one command that starts on an event which every host has with this payload."""
    flat: JsonObject = {"type": "command", "bash": command}
    entry = flat if host is COPILOT else grouped(command)
    return written_file(host, [("Stop", entry)])


def of_variables(differences: tuple[Difference, ...]) -> list[VariableDifference]:
    return [
        each for each in differences if isinstance(each, NotDocumented | NarrowerScope | WiderScope)
    ]


def variables(source: HookHost, target: HookHost, command: str) -> list[str]:
    """The variables that keep a command from being the same on another host."""
    translation = translate(source, target, one(source, command))
    assert isinstance(translation, Translated)
    assert parse(target, translation.data) == parse(target, one(target, command))
    (found,) = translation.outcomes
    match found:
        case Same():
            return []
        case Changed(differences=differences):
            listed = of_variables(differences)
            assert len(listed) == len(differences)
            return [each.variable for each in listed]
        case Dropped():
            raise AssertionError(found)


def test_a_variable_that_only_the_source_documents_is_never_the_same() -> None:
    assert variables(CLAUDE, CODEX, PROJECT_CHECK) == ["CLAUDE_PROJECT_DIR"]


def test_a_variable_that_only_the_target_documents_is_never_the_same() -> None:
    """The test in the command is false where nothing sets the variable, and true on Claude."""
    command = '[ -n "$CLAUDE_PROJECT_DIR" ] && x'
    assert variables(CODEX, CLAUDE, command) == ["CLAUDE_PROJECT_DIR"]


def test_a_variable_for_plugin_hooks_only_is_not_the_same_as_one_for_every_hook() -> None:
    assert variables(CLAUDE, COPILOT, PROJECT_CHECK) == ["CLAUDE_PROJECT_DIR"]


@pytest.mark.parametrize(("source", "target"), DISTINCT)
@pytest.mark.parametrize("variable", VARIABLES)
def test_a_tabled_variable_is_the_same_only_where_both_hosts_set_it_for_the_same_hooks(
    source: HookHost, target: HookHost, variable: str
) -> None:
    proven = (source, target) in SAME_ELSEWHERE.get(variable, ())
    assert variables(source, target, f'"${variable}/a"') == ([] if proven else [variable])


@pytest.mark.parametrize(("scope", "other"), tuple(product(Scope, Scope)))
def test_a_scope_covers_only_itself_unless_it_is_every_hook(scope: Scope, other: Scope) -> None:
    covers = scope is Scope.EVERY_HOOK or scope is other
    assert scope.covers(other) is covers
    if covers:
        with pytest.raises(ValueError, match="no narrower scope"):
            _ = NarrowerScope("A", other, scope)
    else:
        assert NarrowerScope("A", other, scope).written is scope
    if covers and scope is not other:
        assert WiderScope("A", other, scope).written is scope
    else:
        with pytest.raises(ValueError, match="no wider scope"):
            _ = WiderScope("A", other, scope)


ROWS = (*Scope, NoRow.NO_ROW)


@pytest.mark.parametrize(("read", "written"), tuple(product(ROWS, ROWS)))
def test_only_two_rows_with_one_scope_prove_the_same_hooks(
    read: Scope | NoRow, written: Scope | NoRow
) -> None:
    """The truth table of `compared_scopes`, with each legal pair of rows."""
    found = compared_scopes("A", read, written)
    if isinstance(written, NoRow):
        assert found == NotDocumented("A")
    elif isinstance(read, NoRow):
        assert found == WiderScope("A", read, written)
    elif read is written:
        assert found is SameHooks.SAME_HOOKS
    elif written is Scope.EVERY_HOOK:
        assert found == WiderScope("A", read, written)
    else:
        assert found == NarrowerScope("A", read, written)


def differences(source: HookHost, target: HookHost, variable: str) -> tuple[object, ...]:
    (found,) = outcomes_of(translate(source, target, one(source, f"${variable}/a")))
    return found.differences if isinstance(found, Changed) else ()


@pytest.mark.parametrize("target", [CLAUDE, CODEX])
@pytest.mark.parametrize("name", ["project_dir", "plugin_data_dir"])
def test_a_template_of_copilot_is_not_the_same_on_another_host(target: HookHost, name: str) -> None:
    for command in (f"{{{{{name}}}}}/a", f"sh '{{{{ {name} }}}}/a'"):
        assert variables(COPILOT, target, command) == [f"{{{{{name}}}}}"]
        assert variables(COPILOT, COPILOT, command) == []
    assert variables(COPILOT, target, f"{name}/a {{{name}}} {{{{other}}}}") == []


def test_a_narrower_scope_and_a_missing_row_are_told_apart() -> None:
    project, data, every = "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_DATA", Scope.EVERY_HOOK
    narrower = (NarrowerScope(project, every, Scope.PLUGIN_HOOKS),)
    assert differences(CLAUDE, COPILOT, project) == narrower
    assert differences(CLAUDE, CODEX, project) == (NotDocumented(project),)
    assert differences(CLAUDE, COPILOT, data) == differences(CLAUDE, CODEX, data) == ()


def test_a_variable_that_the_target_sets_for_more_hooks_is_a_wider_scope() -> None:
    """Codex names no project directory, and Claude does not name `PLUGIN_DATA`."""
    project, every, plugin = "CLAUDE_PROJECT_DIR", Scope.EVERY_HOOK, Scope.PLUGIN_HOOKS
    absent = NoRow.NO_ROW
    assert differences(CODEX, CLAUDE, project) == (WiderScope(project, absent, every),)
    assert differences(CODEX, COPILOT, project) == (WiderScope(project, absent, plugin),)
    assert differences(COPILOT, CLAUDE, project) == (WiderScope(project, plugin, every),)
    assert differences(CLAUDE, CODEX, "PLUGIN_DATA") == (WiderScope("PLUGIN_DATA", absent, plugin),)


@pytest.mark.parametrize("host", HookHost)
@pytest.mark.parametrize("variable", VARIABLES)
def test_a_variable_changes_nothing_on_the_same_host(host: HookHost, variable: str) -> None:
    assert variables(host, host, f"${variable}/a") == []


USES = (
    "$NAME/a",
    "${NAME}/a",
    "${NAME:-x}",
    "${#NAME}",
    '"it\'s $NAME"',
    "echo 'a' \"$NAME\" 'b'",
    "echo \\' $NAME \\'",
    "echo hi\n$NAME\necho b",
    "printenv NAME",
    "env | grep NAME",
    "[ -v NAME ]",
    "cat <<EOF\nit's $NAME, isn't it\nEOF",
    "true # don't\n$NAME # don't",
    '"$(echo "a\'")" $NAME \'b\'',
    '"`echo "a\'"`" $NAME \'b\'',
    "echo $'it\\'s' $NAME 'b'",
    '"${A:-"it\'s"}" $NAME \'b\'',
)
"""Commands in which a shell or a program reads the variable."""
TEXT_USES = (
    "sh -c '$NAME/a'",
    "'${NAME}/a'",
    "'${NAME:-x}' \"$HOME\"",
    "python3 -c 'import os; os.environ[\"NAME\"]'",
    "printenv 'NAME'",
    "env | grep '\\bNAME='",
    "printf 'a\\nNAME'",
    "printf '\\012NAME'",
    "printf '\\x0aNAME'",
    "echo '$NAME'",
    "echo \\$NAME",
    "echo NAME",
    "python3 hooks/NAME/a.py",
)
"""Commands in which only the program or the host, or nothing at all, reads the variable."""
ENDS = ("$MY_NAME/a", "$1NAME/a", "MY_NAME=x true", "xNAME")
"""Commands in which the name is only the end of a longer one that has no row."""
NO_USES = ("$NAMES/a", "$NAME_X/a", "$NAME1/a")


@pytest.mark.parametrize("use", [*USES, *TEXT_USES])
def test_every_place_of_a_name_counts(use: str) -> None:
    """Nothing shows which text no program reads, so a name in plain text counts too."""
    command = use.replace("NAME", "CLAUDE_PROJECT_DIR")
    assert variables(CLAUDE, CODEX, command) == ["CLAUDE_PROJECT_DIR"]


def test_a_name_counts_after_a_letter() -> None:
    """`grep` reads the letters after `-e` as its pattern, so the name can follow a letter."""
    command = "env | grep -eCLAUDE_PROJECT_DIR"
    assert variables(CLAUDE, CODEX, command) == ["CLAUDE_PROJECT_DIR"]


@pytest.mark.parametrize("use", ENDS)
def test_the_end_of_a_longer_name_counts_although_it_is_another_variable(use: str) -> None:
    """This reports a change where there is none. No rule tells it apart from `grep -eNAME`."""
    command = use.replace("NAME", "CLAUDE_PROJECT_DIR")
    assert variables(CLAUDE, CODEX, command) == ["CLAUDE_PROJECT_DIR"]


def test_a_tabled_name_inside_a_longer_one_does_not_count() -> None:
    assert variables(CLAUDE, CODEX, "env | grep '\\bCLAUDE_PLUGIN_DATA='") == []


@pytest.mark.parametrize("use", NO_USES)
def test_a_name_that_goes_on_does_not_count(use: str) -> None:
    assert variables(CLAUDE, CODEX, use.replace("NAME", "CLAUDE_PROJECT_DIR")) == []


@pytest.mark.parametrize(
    "pattern", ["'CLAUDE_PROJECT_DIR_*='", "CLAUDE_PROJECT", "-i claude_project_dir"]
)
def test_a_pattern_without_the_exact_name_is_missed(pattern: str) -> None:
    """A documented limit: each pattern matches the variable, and the search does not find it."""
    assert variables(CLAUDE, CODEX, f"env | grep {pattern}") == []


@pytest.mark.parametrize(
    ("command", "found"),
    [
        ("$CLAUDE_PLUGIN_DATA", []),
        ("$PLUGIN_DATA", ["PLUGIN_DATA"]),
        ("grep '\\bCLAUDE_PLUGIN_DATA='", []),
        ("grep '\\bPLUGIN_DATA='", ["PLUGIN_DATA"]),
        ("$CLAUDE_PLUGIN_DATA $PLUGIN_DATA", ["PLUGIN_DATA"]),
        ("$PLUGIN_DATA:$CLAUDE_PLUGIN_DATA", ["PLUGIN_DATA"]),
        ("$CLAUDE_PLUGIN_DATAPLUGIN_DATA", ["PLUGIN_DATA"]),
    ],
)
def test_the_search_takes_the_longest_name_and_does_not_search_it_again(
    command: str, found: list[str]
) -> None:
    assert variables(CLAUDE, CODEX, command) == found


def test_the_longest_of_two_names_with_one_start_wins() -> None:
    """A shell joins `A""_B` to one name. No two names of the table start the same."""
    short, long = (
        HostVariable(spelling, Extent.NAME, Scope.EVERY_HOOK, "test") for spelling in ("A", "A_B")
    )
    for known in ((short, long), (long, short)):
        assert named_in('$A""_B', known) == {"A_B"}
        assert named_in("$A_B $A", known) == {"A", "A_B"}
    assert named_in("$A", ()) == frozenset()


@pytest.mark.parametrize("gap", ["\\\n", '""', "''", "\\"])
def test_a_name_that_a_shell_joins_counts(gap: str) -> None:
    command = f"printenv CLAUDE_PROJECT{gap}_DIR"
    assert variables(CLAUDE, CODEX, command) == ["CLAUDE_PROJECT_DIR"]


@pytest.mark.parametrize("variable", ["CLAUDE_FOO", "CODEX_HOME", "COPILOT_X", "HOME"])
@pytest.mark.parametrize(("source", "target"), DISTINCT)
def test_a_name_without_a_row_passes_as_the_variable_of_the_user(
    source: HookHost, target: HookHost, variable: str
) -> None:
    """No vendor's page reserves a prefix, so no name is a host's variable by its prefix."""
    assert variables(source, target, f"${variable}/a") == []


def test_a_change_names_the_tools_and_each_variable() -> None:
    command = "$CLAUDE_PROJECT_DIR/a $CLAUDE_EFFORT $CLAUDE_PLUGIN_DATA $CLAUDE_PLUGIN_OPTION_A"
    data = written_file(CLAUDE, [("PreToolUse", grouped(command, "Edit|Write"))])
    assert outcomes_of(translate(CLAUDE, CODEX, data)) == (
        Changed(
            0,
            narrower_edits(command),
            (
                NotProven(NARROWER, NOT_STATED),
                FailureNotMeasured(MeasuredWays.EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL),
                NotDocumented("CLAUDE_EFFORT"),
                NotDocumented("CLAUDE_PLUGIN_OPTION_A"),
                NotDocumented("CLAUDE_PROJECT_DIR"),
            ),
        ),
    )


def test_the_data_variable_of_codex_is_never_the_same_elsewhere() -> None:
    assert variables(CODEX, CLAUDE, "$PLUGIN_DATA/a") == ["PLUGIN_DATA"]
    assert variables(CODEX, COPILOT, "$PLUGIN_DATA/a") == ["PLUGIN_DATA"]
    assert variables(CLAUDE, CODEX, "$PLUGIN_DATA/a") == ["PLUGIN_DATA"]


def test_no_generated_command_with_an_unproven_variable_is_the_same() -> None:
    random = Random(FIXED)  # noqa: S311 - a fixed seed gives every run the same commands.
    shapes: tuple[Callable[[str], str], ...] = (
        lambda name: f"${name}",
        lambda name: f"${{{name}}}/a",
        lambda name: f'"${{{name}:-x}}/a"',
        lambda name: f"printenv {name}",
        lambda name: f"sh -c '${name}/a'",
        lambda name: f"'${{{name}}}'/a",
        lambda name: f"echo '{name}' it",
        lambda name: f"echo \\${name}",
    )
    fillers = ("echo ready", "'a b'", '"it\'s"', "$HOME", "\\'", "&&", "\n", "$(date)", "#")
    seen = {True: 0, False: 0}
    for _ in range(4000):
        used = random.sample(VARIABLES, k=random.randrange(3))
        parts = [random.choice(shapes)(name) for name in used]
        parts += random.choices(fillers, k=random.randrange(4))
        random.shuffle(parts)
        command = " ".join(["run", *parts])
        source, target = random.choice(DISTINCT)
        matcher = random.choice(("Bash", None))
        event = "PreToolUse" if matcher else "Stop"
        entry: JsonObject = grouped(command, matcher)
        if source is COPILOT:
            stated: JsonObject = {"matcher": matcher} if matcher else {}
            entry = {"type": "command", "bash": command, **stated}
        (found,) = outcomes_of(translate(source, target, written_file(source, [(event, entry)])))
        missing = sorted(
            name for name in used if (source, target) not in SAME_ELSEWHERE.get(name, ())
        )
        assert not isinstance(found, Dropped)
        stated_differences = found.differences if isinstance(found, Changed) else ()
        listed = [each.variable for each in of_variables(stated_differences)]
        assert listed == missing, command
        seen[isinstance(found, Same)] += 1
    assert all(seen.values())


SURROUNDINGS = (
    "NAME",
    "$NAME",
    "${NAME}",
    '"NAME"',
    "'NAME'",
    "env | grep -eNAME",
    "env | grep '\\bNAME='",
)


@pytest.mark.parametrize(("source", "target"), PAIRS)
def test_a_command_is_the_same_exactly_when_both_hosts_have_one_scope_for_its_name(
    source: HookHost, target: HookHost
) -> None:
    """`CLAUDE_PLUGIN_DATA` holds the tabled name `PLUGIN_DATA`, which must not be listed."""
    scopes = {
        host: {spelled(variable): variable.scope for variable in names(host).environment}
        for host in HookHost
    }
    seen = {True: 0, False: 0}
    for name, surrounding in product(VARIABLES, SURROUNDINGS):
        row, other = scopes[source].get(name), scopes[target].get(name)
        same = source is target or (row is not None and row is other)
        command = surrounding.replace("NAME", name)
        assert variables(source, target, command) == ([] if same else [name]), command
        seen[same] += 1
    assert seen[True]
    assert bool(seen[False]) is (source is not target)
    assert {"PLUGIN_DATA", "CLAUDE_PLUGIN_DATA", "COPILOT_PLUGIN_DATA"} <= set(VARIABLES)
