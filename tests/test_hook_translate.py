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
    OnlySources,
    Payload,
    PreTool,
    SessionSource,
    SessionStart,
    Tool,
)
from xchg.hooktranslate import (
    Changed,
    Dropped,
    NothingKept,
    NotProven,
    NotWritten,
    Same,
    SameTools,
    Translated,
    compared,
    translate,
)
from xchg.jsonvalue import Rejected, array, dumps, load, obj
from xchg.nativehooks import (
    Coverage,
    CoverageNotStated,
    Exact,
    Feature,
    Field,
    HookHost,
    MissingRows,
    NoTool,
    Rendered,
    Respelled,
    ToolWithPayload,
    Unmodeled,
    parse,
    render,
)

if TYPE_CHECKING:
    from xchg.hookbinding import Binding
    from xchg.hooktranslate import Kept, Outcome, Translation
    from xchg.jsonvalue import Json, JsonObject
    from xchg.nativehooks import Entry

CLAUDE, CODEX, COPILOT = HookHost
SNAKE, CAMEL = Payload
NARROWER, NOT_STATED = Coverage.NARROWER, Coverage.NOT_STATED
STARTUP = OnlySources(frozenset({SessionSource.STARTUP}), "test")
FIXED = 20261231

type Sample = tuple[str, Json]
"""An event as a host spells it, and one entry of it."""


def sampled(data: bytes) -> Sample:
    """The only entry of a file."""
    ((event, items),) = obj(obj(load(data, "file"), "file")["hooks"], "hooks").items()
    (entry,) = array(items, event)
    return event, entry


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
    return [written, rows, [sampled(data) for at, data, _, _ in UNMODELED if at is host]]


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


@pytest.mark.parametrize(("source", "target"), PAIRS)
def test_an_entry_is_dropped_exactly_when_the_target_lacks_a_row(
    source: HookHost, target: HookHost
) -> None:
    """The reason names every missing part, and an event of a file never splits another one."""
    refused = 0
    for data in FILES[source]:
        entries = parse(source, data)
        outcomes = outcomes_of(translate(source, target, data))
        reasons = {found.position: found.reason for found in outcomes if isinstance(found, Dropped)}
        expected: dict[int, Unmodeled | NotWritten] = {}
        for position, entry in enumerate(entries):
            if isinstance(entry, Unmodeled):
                expected[position] = entry
            elif rows := missing(target, entry.binding):
                expected[position] = NotWritten(entry, MissingRows(target, rows))
                refused += 1
        assert reasons == expected
    # Only these targets lack a row for something that the source's table can state.
    lacking = {(CLAUDE, COPILOT), (CODEX, CLAUDE), (CODEX, COPILOT)}
    assert bool(refused) is ((source, target) in lacking | {(COPILOT, CLAUDE), (COPILOT, CODEX)})


@pytest.mark.parametrize(("source", "target"), PAIRS)
def test_the_target_reads_back_the_kept_bindings_in_their_order(
    source: HookHost, target: HookHost
) -> None:
    kinds: set[type[Translation]] = set()
    for data in FILES[source]:
        translation = translate(source, target, data)
        kept = [found.read.binding for found in kept_of(translation)]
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


@pytest.mark.parametrize(("source", "target"), [pair for pair in PAIRS if pair[0] is not pair[1]])
def test_another_host_keeps_the_meaning_only_with_two_exact_matchers(
    source: HookHost, target: HookHost
) -> None:
    """The written coverage comes from reading the target file, and not from the translation."""
    changed = 0
    for data in FILES[source]:
        translation = translate(source, target, data)
        if isinstance(translation, NothingKept):
            continue
        for found, back in zip(kept_of(translation), parse(target, translation.data), strict=True):
            assert not isinstance(back, Unmodeled)
            read, written = found.read.coverage, back.coverage
            if isinstance(read, NoTool) or isinstance(written, NoTool):
                assert read is written
                assert found == Same(found.position, found.read)
            elif (read, written) == (Coverage.EXACT, Coverage.EXACT):
                assert found == Same(found.position, found.read)
            else:
                assert found == Changed(found.position, found.read, NotProven(read, written))
                changed += 1
    assert changed


@pytest.mark.parametrize("host", HookHost)
def test_the_same_host_changes_only_what_parse_reports_as_changed(host: HookHost) -> None:
    kept = [found for data in FILES[host] for found in kept_of(translate(host, host, data))]
    assert kept
    for found in kept:
        assert isinstance(found, Changed) is isinstance(found.read, Respelled)


def test_the_same_host_keeps_an_equal_matcher_that_is_not_exact() -> None:
    data = written_file(CLAUDE, [("PreToolUse", grouped("true", "Edit|Write"))])
    assert translate(CLAUDE, CLAUDE, data) == Translated(data, (Same(0, edits("true", NARROWER)),))


def test_a_rewritten_codex_matcher_is_a_change_on_codex_too() -> None:
    data = written_file(CODEX, [("PreToolUse", grouped("true", "apply_patch"))])
    translation = translate(CODEX, CODEX, data)
    read = Respelled(edits("true", NOT_STATED).binding, NOT_STATED, (CoverageNotStated(),))
    assert outcomes_of(translation) == (Changed(0, read, NotProven(NOT_STATED, NOT_STATED)),)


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


def test_one_reason_names_the_sources_and_the_status() -> None:
    entry = grouped("true", "startup")
    entry["hooks"] = [{"type": "command", "command": "true", "statusMessage": "x"}]
    translation = translate(CLAUDE, COPILOT, written_file(CLAUDE, [("SessionStart", entry)]))
    (dropped,) = outcomes_of(translation)
    assert isinstance(dropped, Dropped)
    assert isinstance(dropped.reason, NotWritten)
    assert dropped.reason.refused == MissingRows(COPILOT, (STARTUP, Field.STATUS))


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
READ_EDIT = edits(NEUTRAL_GUARD, NARROWER)
UNKNOWN = Dropped(2, Unmodeled(Feature.UNKNOWN_EVENT, "PostToolUse[0]"))
CODEX_EDIT = "Edit|Write|MultiEdit|NotebookEdit|apply_patch"


def test_the_example_of_the_documentation_for_copilot() -> None:
    guard = GUARD.replace("CLAUDE_PLUGIN_ROOT", "PLUGIN_ROOT")
    entry: JsonObject = {"type": "command", "bash": guard, "matcher": "Edit|Write"}
    assert translate(CLAUDE, COPILOT, EXAMPLE) == Translated(
        written_file(COPILOT, [("PreToolUse", entry)]),
        (
            Dropped(0, NotWritten(READ_START, MissingRows(COPILOT, (STARTUP,)))),
            Changed(1, READ_EDIT, NotProven(NARROWER, Coverage.EXACT)),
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
            Changed(1, READ_EDIT, NotProven(NARROWER, NOT_STATED)),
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
