"""Every source of hooks has one path to an outcome, for a host file and for an extension."""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from typing import TYPE_CHECKING

import pytest
from support import ROOT
from test_hook_translate import FILES, accounted, one, written_file
from test_native_hooks_render import BINDINGS, KEYS, apart

from xchg.findings import Code, Finding
from xchg.hookbinding import Event, Payload, PreTool, Scope, decode
from xchg.hooktranslate import (
    Changed,
    Dropped,
    Extension,
    FailedHook,
    FailureAllows,
    FailureBlocks,
    FailureNotMeasured,
    FilesTranslated,
    KeptBinding,
    LostEntry,
    Measured,
    NarrowerScope,
    NotDocumented,
    NotWritten,
    Same,
    Served,
    SourceBindings,
    SourceFile,
    Specified,
    StatusNotAlwaysShown,
    Translated,
    WiderScope,
    encode,
    failed_hook,
    findings,
    serve,
    translate,
    translate_files,
)
from xchg.jsonvalue import Rejected, array, load, obj, string
from xchg.nativehooks import (
    Documentation,
    Exact,
    Feature,
    HookHost,
    MissingRows,
    NoRow,
    NotNormal,
    Rendered,
    RepeatedCommand,
    ToolWithPayload,
    Unmodeled,
    normal_form,
    parse,
    render,
)

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hookbinding import Binding
    from xchg.hooktranslate import Difference, HookSide, Outcome
    from xchg.jsonvalue import Json, JsonObject

CLAUDE, CODEX, COPILOT = HookHost
PI = Extension.PI
SNAKE, CAMEL = Payload
LIVE = ROOT / "conformance/live"
SIDES: tuple[HookSide, ...] = (*HookHost, PI)
ALL = [apart(binding, i) for key in KEYS for i, binding in enumerate(BINDINGS[key])]


def can_state(side: HookSide, binding: Binding) -> bool:
    """Whether a side has a form for every part of a binding."""
    match side:
        case HookHost():
            return isinstance(render(side, [binding]), Rendered)
        case Extension.PI:
            return binding.payload is SNAKE


STATED = {side: [binding for binding in ALL if can_state(side, binding)] for side in SIDES}


def every(side: HookSide) -> SourceBindings:
    return SourceBindings(side, "h.json", tuple(STATED[side]))


def outcomes(source: HookSide, target: HookSide) -> list[tuple[Binding, Outcome]]:
    """What becomes of each binding that a source can state."""
    hooks = every(source)
    match target:
        case HookHost():
            (file,) = translate_files(target, [hooks]).files
            found = [entry.outcome for entry in file.entries]
        case Extension.PI:
            found = [entry.outcome for entry in served(hooks)]
    return list(zip(hooks.bindings, found, strict=True))


def grouped(command: str, matcher: str | None = None) -> Json:
    stated: dict[str, Json] = {} if matcher is None else {"matcher": matcher}
    return {**stated, "hooks": [{"type": "command", "command": command}]}


def served(*hooks: SourceFile | SourceBindings) -> list[KeptBinding | LostEntry]:
    return [entry for source in serve(PI, hooks) for entry in source.entries]


def differences(entry: KeptBinding | LostEntry) -> tuple[Difference, ...]:
    assert isinstance(entry, KeptBinding)
    match entry.outcome:
        case Same():
            return ()
        case Changed(differences=found):
            return found


@pytest.mark.parametrize("side", SIDES)
def test_a_source_holds_only_bindings_that_its_side_can_state(side: HookSide) -> None:
    """Nothing else makes a `SourceBindings`, and its `read` is all that the translator sees."""
    for binding in ALL:
        if can_state(side, binding):
            (read,) = SourceBindings(side, "h.json", (binding,)).read
            assert read.binding == binding
            continue
        good = STATED[side][0]
        for start in ((good, binding), (good,)):
            with pytest.raises(Rejected, match=r"^h\.json:bindings\[1\]: ") as rejection:
                _ = replace(SourceBindings(side, "h.json", start), bindings=(good, binding))
            assert rejection.value.code == "UNSUPPORTED_HOOK_ORIGIN"
    assert STATED[side]
    assert len(STATED[side]) < len(ALL)


def test_a_rejection_names_the_origin_and_what_it_lacks() -> None:
    camel = next(each for each in BINDINGS[Event.STOP, CAMEL] if each.status is None)
    with pytest.raises(Rejected) as rejection:
        _ = SourceBindings(CLAUDE, "h.json", (camel,))
    assert rejection.value.message == (
        "h.json:bindings[0]: claude cannot load this hook: "
        "MISSING_ROWS PAYLOAD CAMEL_CASE: xchg knows no claude form for this"
    )


@pytest.mark.parametrize("side", SIDES)
def test_pi_keeps_each_part_of_a_binding(side: HookSide) -> None:
    for i, entry in enumerate(served(every(side))):
        binding = STATED[side][i]
        assert entry.subject == f"h.json:bindings[{i}]"
        match entry:
            case KeptBinding():
                assert binding.payload is SNAKE
                assert entry.binding == binding
                shown = [
                    each for each in differences(entry) if isinstance(each, StatusNotAlwaysShown)
                ]
                assert shown == (
                    []
                    if binding.status is None or side is PI
                    else [StatusNotAlwaysShown(binding.status)]
                )
            case LostEntry(outcome=Dropped(reason=reason)):
                assert isinstance(reason, NotWritten)
                before_tool = isinstance(binding, PreTool)
                assert binding.payload is CAMEL
                tool = (ToolWithPayload(binding.tool, CAMEL),) if before_tool else ()
                assert reason.refused == MissingRows(PI, (CAMEL, *tool))


@pytest.mark.parametrize(("source", "target"), tuple(product(SIDES, SIDES)))
def test_a_kept_guard_is_silent_only_on_its_own_side_or_with_evidence_for_every_way(
    source: HookSide, target: HookSide
) -> None:
    """No hook that both sides can state is lost over it.

    Only one side compared with itself, and two sides whose evidence covers every way, are silent.
    """
    read, written = failed_hook(source).call, failed_hook(target).call
    every_way = all(
        any(not isinstance(evidence, Measured) for evidence in failed_hook(side).evidence)
        for side in (source, target)
    )
    seen = 0
    for binding, outcome in outcomes(source, target):
        before_tool = isinstance(binding, PreTool)
        if before_tool and can_state(target, binding):
            assert not isinstance(outcome, Dropped)
            seen += 1
        if isinstance(outcome, Dropped):
            continue
        found = outcome.differences if isinstance(outcome, Changed) else ()
        kinds = (FailureBlocks, FailureAllows, FailureNotMeasured)
        failures = [type(each) for each in found if isinstance(each, kinds)]
        strictness = [FailedHook.ALLOWS, FailedHook.BLOCKS_UNLESS_TIMED_OUT, FailedHook.BLOCKS]
        stricter = strictness.index(written) > strictness.index(read)
        blocks = FailureBlocks if stricter else FailureAllows
        assert (blocks in failures) is (before_tool and read is not written)
        silent = not before_tool or source is target or (read is written and every_way)
        assert len(failures) == int(not silent)
    assert seen


EVERY, MEASURED_WAYS = "EVERY_WAY", "EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL"
NO_TIMEOUT, TIMEOUT = "EXIT_1_ABSENT_OR_SIGNAL", "TIMEOUT"


@pytest.mark.parametrize(
    ("source", "target", "expected"),
    [
        (CLAUDE, CLAUDE, None),
        (CLAUDE, CODEX, ("FAILURE_NOT_MEASURED", MEASURED_WAYS)),
        (CLAUDE, COPILOT, ("FAILURE_BLOCKS", NO_TIMEOUT)),
        (CLAUDE, PI, ("FAILURE_BLOCKS", EVERY)),
        (CODEX, CLAUDE, ("FAILURE_NOT_MEASURED", MEASURED_WAYS)),
        (CODEX, CODEX, None),
        (CODEX, COPILOT, ("FAILURE_BLOCKS", NO_TIMEOUT)),
        (CODEX, PI, ("FAILURE_BLOCKS", MEASURED_WAYS)),
        (COPILOT, CLAUDE, ("FAILURE_ALLOWS", NO_TIMEOUT)),
        (COPILOT, CODEX, ("FAILURE_ALLOWS", NO_TIMEOUT)),
        (COPILOT, COPILOT, None),
        (COPILOT, PI, ("FAILURE_BLOCKS", TIMEOUT)),
        (PI, CLAUDE, ("FAILURE_ALLOWS", EVERY)),
        (PI, CODEX, ("FAILURE_ALLOWS", MEASURED_WAYS)),
        (PI, COPILOT, ("FAILURE_ALLOWS", TIMEOUT)),
        (PI, PI, None),
    ],
)
def test_each_pair_of_sides_has_one_result_for_a_guard_that_fails(
    source: HookSide, target: HookSide, expected: tuple[str, str] | None
) -> None:
    """The encoded form, so an implementation that loses the ways to fail does not pass the cases."""
    guard = next(each for each in BINDINGS[Event.PRE_TOOL, SNAKE] if each.status is None)
    failures = [
        (each["type"], each["ways"])
        for each in listed_differences(source, target, guard)
        if string(each["type"], "type").startswith("FAILURE_")
    ]
    assert failures == ([] if expected is None else [expected])


def test_a_guard_of_pi_that_can_run_out_of_time_is_kept_for_copilot_with_a_finding() -> None:
    """Pi blocks the call at a timeout by contract, and Copilot lets it run."""
    (guard,) = decode(
        {
            "type": "HOOK_BINDINGS",
            "schemaVersion": 3,
            "bindings": [
                {
                    "event": "PRE_TOOL",
                    "payload": "SNAKE_CASE",
                    "tool": "FILE_EDIT",
                    "command": "sleep 10",
                    "timeout": 1,
                }
            ],
        },
        "h.json",
    )
    result = translate_files(COPILOT, [SourceBindings(PI, "h.json", (guard,))])
    assert isinstance(result, FilesTranslated)
    assert [each.binding for each in parse(COPILOT, result.data) if isinstance(each, Exact)] == [
        guard
    ]
    (finding,) = findings("kit", result.files[0].entries[0])
    assert finding == Finding("kit", Code.REWRITTEN, "h.json:bindings[0]", ALLOWS_TIMEOUT)


def listed_differences(source: HookSide, target: HookSide, binding: Binding) -> list[JsonObject]:
    """The differences of one binding in the form of a translation case."""
    hooks = SourceBindings(source, "h.json", (binding,))
    match target:
        case HookHost():
            (entry,) = translate_files(target, [hooks]).files[0].entries
        case Extension.PI:
            (entry,) = served(hooks)
    (outcome,) = array(encode(Translated(b"", (entry.outcome,)))["outcomes"], "outcomes")
    return [
        obj(each, "difference") for each in array(obj(outcome, "o").get("differences", []), "d")
    ]


def end_of_the_call(fact: FailedHook, way: str) -> str:
    """What a live case must expect, when the fact holds and the hook fails in this way."""
    match fact:
        case FailedHook.ALLOWS:
            return "TOOL_RAN"
        case FailedHook.BLOCKS:
            return "TOOL_HELD"
        case FailedHook.BLOCKS_UNLESS_TIMED_OUT:
            return "TOOL_RAN" if way == "TIMED_OUT" else "TOOL_HELD"


@pytest.mark.parametrize("side", SIDES)
def test_a_measured_fact_says_what_every_result_of_its_cases_says(side: HookSide) -> None:
    """So a row claims no more than its cases show, and a changed case breaks the row."""
    fact = failed_hook(side)
    named: list[str] = []
    for evidence in fact.evidence:
        if not isinstance(evidence, Measured):
            continue
        named += evidence.cases
        for name in evidence.cases:
            path = LIVE / name / "tool-hook.json"
            case = obj(load(path.read_bytes(), name), name)
            failures = [obj(each, name) for each in array(case["failures"], name)]
            assert case["host"] == side.value
            assert {
                string(each["kind"], name): string(each["expected"], name) for each in failures
            } == {way: end_of_the_call(fact.call, way) for way in evidence.ways.value}
    there = [
        path.parent.name
        for path in LIVE.glob("*/tool-hook.json")
        if obj(load(path.read_bytes(), path.name), path.name)["host"] == side.value
    ]
    assert sorted(named) == sorted(there)


def test_each_side_has_its_kinds_of_evidence() -> None:
    kinds = {side: [type(each) for each in failed_hook(side).evidence] for side in SIDES}
    assert kinds == {
        CLAUDE: [Documentation, Measured],
        CODEX: [Measured],
        COPILOT: [Measured],
        PI: [Specified, Measured],
    }
    pi, _ = failed_hook(PI).evidence
    assert isinstance(pi, Specified)
    page = (ROOT / "docs/evaluation.md").read_text(encoding="utf-8")
    assert f"#### {pi.section}\n" in page


ON_TARGET = "blocks the tool call on the target and not on the source"
ON_SOURCE = "blocks the tool call on the source and not on the target"
MEASURED = "a hook that exits with 1, runs out of time, is killed, or has no command to start"
PART = "a hook that exits with 1, is killed, or has no command to start"
LATE = "a hook that runs out of time"
NOT_MEASURED = "and no run covers another exit code or too much output"
BLOCKS_MEASURED = f"FAILURE_BLOCKS {MEASURED_WAYS}: {MEASURED} {ON_TARGET}, {NOT_MEASURED}"
ALLOWS_MEASURED = f"FAILURE_ALLOWS {MEASURED_WAYS}: {MEASURED} {ON_SOURCE}, {NOT_MEASURED}"
BLOCKS_PART = f"FAILURE_BLOCKS {NO_TIMEOUT}: {PART} {ON_TARGET}, {NOT_MEASURED}"
ALLOWS_PART = f"FAILURE_ALLOWS {NO_TIMEOUT}: {PART} {ON_SOURCE}, {NOT_MEASURED}"
BLOCKS_TIMEOUT = f"FAILURE_BLOCKS {TIMEOUT}: {LATE} {ON_TARGET}, {NOT_MEASURED}"
ALLOWS_TIMEOUT = f"FAILURE_ALLOWS {TIMEOUT}: {LATE} {ON_SOURCE}, {NOT_MEASURED}"
SAME_MEASURED = (
    f"FAILURE_NOT_MEASURED {MEASURED_WAYS}: {MEASURED} does the same to the tool call on "
    f"both sides, {NOT_MEASURED}"
)
GUARDS: dict[tuple[HookSide, HookSide], str] = {
    (CLAUDE, CODEX): SAME_MEASURED,
    (CODEX, CLAUDE): SAME_MEASURED,
    (COPILOT, PI): BLOCKS_TIMEOUT,
    (PI, COPILOT): ALLOWS_TIMEOUT,
    (CLAUDE, COPILOT): BLOCKS_PART,
    (CODEX, COPILOT): BLOCKS_PART,
    (CODEX, PI): BLOCKS_MEASURED,
    (CLAUDE, PI): f"FAILURE_BLOCKS EVERY_WAY: a hook that fails {ON_TARGET}",
    (COPILOT, CLAUDE): ALLOWS_PART,
    (COPILOT, CODEX): ALLOWS_PART,
    (PI, CODEX): ALLOWS_MEASURED,
    (PI, CLAUDE): f"FAILURE_ALLOWS EVERY_WAY: a hook that fails {ON_SOURCE}",
}
"""What a finding says about a guard, for each pair of two sides."""


@pytest.mark.parametrize(("source", "target"), tuple(product(SIDES, SIDES)))
def test_a_finding_says_what_a_failed_guard_does_on_the_target(
    source: HookSide, target: HookSide
) -> None:
    """A guard from a file and the same one from bindings are kept, with the same finding."""
    guard = next(each for each in BINDINGS[Event.PRE_TOOL, SNAKE] if each.status is None)
    hooks: list[SourceFile | SourceBindings] = [SourceBindings(source, "h.json", (guard,))]
    if isinstance(source, HookHost):
        written = render(source, [guard])
        assert isinstance(written, Rendered)
        hooks.append(SourceFile(source, "h.json", written.data))
    for each in hooks:
        match target:
            case HookHost():
                (entry,) = translate_files(target, [each]).files[0].entries
            case Extension.PI:
                (entry,) = served(each)
        assert not isinstance(entry.outcome, Dropped)
        parts = [part for found in findings("kit", entry) for part in found.detail.split("; ")]
        shown = [part for part in parts if part.startswith("FAILURE_")]
        assert shown == ([GUARDS[source, target]] if (source, target) in GUARDS else [])


@pytest.mark.parametrize("host", HookHost)
def test_pi_gets_from_a_file_what_it_gets_from_the_bindings_that_the_file_states(
    host: HookHost,
) -> None:
    """Each entry of the file has an outcome, also one without a binding."""
    for data in FILES[host]:
        (result,) = serve(PI, [SourceFile(host, "h.json", data)])
        entries = parse(host, data)
        outcomes = [
            *(extra.entry.outcome for extra in result.fields),
            *(entry.outcome for entry in result.entries),
        ]
        for entry, outcome in zip(entries, outcomes, strict=True):
            assert accounted(outcome) == entry
        kept = [entry.binding for entry in result.entries if isinstance(entry, KeptBinding)]
        assert kept == [
            entry.binding
            for entry in entries
            if not isinstance(entry, Unmodeled) and entry.binding.payload is SNAKE
        ]


@pytest.mark.parametrize(("side", "target"), tuple(product(HookHost, HookHost)))
def test_bindings_have_the_outcomes_of_the_file_that_their_side_has_for_them(
    side: HookHost, target: HookHost
) -> None:
    """So an author's file in normal form and its bindings give the same findings and bytes."""
    compared = 0
    for binding in ALL:
        written = render(side, [binding])
        if not isinstance(written, Rendered):
            continue
        source = SourceBindings(side, "h.json", (binding,))
        from_bindings = translate_files(target, [source])
        from_file = translate_files(target, [SourceFile(side, "h.json", written.data)])
        assert from_bindings.data == from_file.data
        ((found,),) = [file.accounted for file in from_bindings.files]
        ((expected,),) = [file.accounted for file in from_file.files]
        assert found.outcome == expected.outcome
        assert found.subject == "h.json:bindings[0]"
        assert [file.roots for file in from_bindings.files] == [()]
        if side is target:
            assert isinstance(found.outcome, Same)
        compared += 1
    assert compared


@pytest.mark.parametrize("side", HookHost)
def test_pi_gives_bindings_the_outcomes_of_the_file_that_their_side_has_for_them(
    side: HookHost,
) -> None:
    compared = 0
    for binding in ALL:
        written = render(side, [binding])
        if not isinstance(written, Rendered):
            continue
        (found,) = served(SourceBindings(side, "h.json", (binding,)))
        (expected,) = served(SourceFile(side, "h.json", written.data))
        assert found.outcome == expected.outcome
        if isinstance(found, KeptBinding) and isinstance(expected, KeptBinding):
            assert found.binding == expected.binding == binding
        compared += 1
    assert compared


def test_one_file_holds_the_hooks_of_files_and_bindings_of_several_sides() -> None:
    (stop, *_), (start, *_) = BINDINGS[Event.STOP, SNAKE], BINDINGS[Event.SESSION_START, SNAKE]
    last = apart(stop, 2)
    bindings = SourceBindings(PI, "b.json", (stop, start, last, stop))
    file = SourceFile(COPILOT, "a.json", one(COPILOT, "a"))
    result = translate_files(CLAUDE, [file, bindings])
    assert isinstance(result, FilesTranslated)
    (a,) = parse(COPILOT, file.data)
    assert not isinstance(a, Unmodeled)
    read = [entry.binding for entry in parse(CLAUDE, result.data) if isinstance(entry, Exact)]
    assert read == [a.binding, stop, last, start]
    assert [[entry.subject for entry in each.entries] for each in result.files] == [
        ["a.json:Stop[0]"],
        ["b.json:bindings[0]", "b.json:bindings[1]", "b.json:bindings[2]", "b.json:bindings[3]"],
    ]


def test_an_equal_command_of_another_source_is_lost_on_claude_with_the_reason() -> None:
    sources = [
        SourceBindings(PI, f"{name}.json", (BINDINGS[Event.STOP, SNAKE][0],)) for name in "ab"
    ]
    result = translate_files(CLAUDE, sources)
    (kept,), (lost,) = (each.entries for each in result.files)
    assert not isinstance(kept.outcome, Dropped)
    assert isinstance(lost.outcome, Dropped)
    assert isinstance(lost.outcome.reason, NotWritten)
    assert lost.outcome.reason.refused == RepeatedCommand(CLAUDE, Event.STOP)


PROJECT = "CLAUDE_PROJECT_DIR"
OTHERS = ("CLAUDE_ENV_FILE", "CLAUDE_PLUGIN_DATA", "PLUGIN_DATA", "COPILOT_HOOK_DIR")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (CLAUDE, ()),
        (CODEX, (WiderScope(PROJECT, NoRow.NO_ROW, Scope.EVERY_HOOK),)),
        (COPILOT, (WiderScope(PROJECT, Scope.PLUGIN_HOOKS, Scope.EVERY_HOOK),)),
    ],
)
def test_pi_sets_only_the_project_directory(
    source: HookHost, expected: tuple[Difference, ...]
) -> None:
    (entry,) = served(SourceFile(source, "h.json", one(source, f"ls ${PROJECT}")))
    assert differences(entry) == expected
    for name in OTHERS:
        (entry,) = served(SourceFile(source, "h.json", one(source, f"ls ${name}")))
        assert differences(entry) == (NotDocumented(name),)


def test_a_binding_from_pi_has_the_environment_of_pi() -> None:
    (read,) = parse(CLAUDE, one(CLAUDE, f"ls ${PROJECT}"))
    assert isinstance(read, Exact)
    source = SourceBindings(PI, "h.json", (read.binding,))
    assert differences(served(source)[0]) == ()
    (claude,) = translate_files(CLAUDE, [source]).files[0].entries
    assert claude.outcome == Same(0, read)
    (copilot,) = translate_files(COPILOT, [source]).files[0].entries
    scopes = NarrowerScope(PROJECT, Scope.EVERY_HOOK, Scope.PLUGIN_HOOKS)
    assert copilot.outcome == Changed(0, read, (scopes,))


def test_a_finding_for_pi_names_the_failure_and_the_missing_rows() -> None:
    shell = BINDINGS[Event.PRE_TOOL, CAMEL]
    lost = next(
        binding for binding in shell if isinstance(binding, PreTool) and can_state(COPILOT, binding)
    )
    data = written_file(CLAUDE, [("PreToolUse", grouped("true", "Edit|Write|NotebookEdit"))])
    (blocks,) = served(SourceFile(CLAUDE, "h.json", data))
    assert findings("kit", blocks) == (
        Finding(
            "kit",
            Code.REWRITTEN,
            "h.json:PreToolUse[0]",
            "FAILURE_BLOCKS EVERY_WAY: a hook that fails blocks the tool call on the target and not on the "
            "source",
        ),
    )
    guard = next(each for each in BINDINGS[Event.PRE_TOOL, SNAKE] if each.status is None)
    (file,) = translate_files(CLAUDE, [SourceBindings(PI, "h.json", (guard,))]).files
    (finding,) = findings("kit", file.entries[0])
    assert finding.detail.endswith(
        "FAILURE_ALLOWS EVERY_WAY: a hook that fails blocks the tool call on the source and not on the target"
    )
    shown = next(each for each in BINDINGS[Event.STOP, SNAKE] if each.status is not None)
    assert shown.status is not None
    (status,) = served(SourceBindings(CLAUDE, "h.json", (shown,)))
    (finding,) = findings("kit", status)
    assert finding.detail == (
        f'STATUS_NOT_ALWAYS_SHOWN "{shown.status.text}": '
        "the target shows no status message in its print and JSON modes"
    )
    (dropped,) = served(SourceBindings(COPILOT, "h.json", (lost,)))
    assert findings("kit", dropped) == (
        Finding(
            "kit",
            Code.DROPPED,
            "h.json:bindings[0]",
            f"MISSING_ROWS PAYLOAD CAMEL_CASE, TOOL {lost.tool} CAMEL_CASE: xchg knows no pi form "
            "for this, so the target file has no such entry",
        ),
    )


def test_each_source_keeps_its_place_and_its_fields_for_pi() -> None:
    data = written_file(CLAUDE, [("Stop", grouped("a"))], description="x")
    first, second = serve(
        PI, [SourceFile(CLAUDE, "a.json", data), SourceBindings(CODEX, "b.json", ())]
    )
    assert [(extra.name, extra.entry.subject) for extra in first.fields] == [
        ("description", "a.json.description")
    ]
    assert [(entry.subject, entry.outcome.position) for entry in first.entries] == [
        ("a.json:Stop[0]", 1)
    ]
    assert second == Served("b.json", (), ())


def test_a_rejected_file_for_pi_names_its_path() -> None:
    with pytest.raises(Rejected, match=r"^b\.json: ") as rejection:
        _ = serve(PI, [SourceFile(CLAUDE, "b.json", b'{"hooks": []}')])
    assert rejection.value.code == "INVALID_SHAPE"


def test_served_entries_that_skip_a_position_do_not_construct() -> None:
    lost = LostEntry("h", Dropped(1, Unmodeled(Feature.MATCHER, "x")))
    with pytest.raises(ValueError, match="one outcome for each entry"):
        _ = Served("h", (), (lost,))


CASE = ROOT / "conformance/cases"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"{", NotNormal.UNREADABLE),
        (b"[]", NotNormal.UNREADABLE),
        (b'{"hooks": []}', NotNormal.UNREADABLE),
        (written_file(CLAUDE, []), NotNormal.NO_ENTRY),
        (written_file(CLAUDE, [], description="x"), NotNormal.NOT_EXACT),
        (written_file(CLAUDE, [("Other", grouped("a"))]), NotNormal.NOT_EXACT),
        (written_file(CLAUDE, [("PreToolUse", grouped("a", "Edit|Write"))]), NotNormal.NOT_EXACT),
        (written_file(CLAUDE, [("PreToolUse", grouped("a", "^Bash$"))]), NotNormal.NOT_EXACT),
        (one(CLAUDE, "a").rstrip(), NotNormal.OTHER_BYTES),
        (one(CLAUDE, "a").replace(b"  ", b" "), NotNormal.OTHER_BYTES),
    ],
)
def test_a_file_that_is_not_in_normal_form_has_a_reason(data: bytes, expected: NotNormal) -> None:
    assert normal_form(CLAUDE, data) is expected


def test_one_entry_without_a_binding_makes_the_whole_file_not_exact() -> None:
    data = written_file(CLAUDE, [("Stop", grouped("a")), ("Other", grouped("b"))])
    assert normal_form(CLAUDE, data) is NotNormal.NOT_EXACT


def test_the_edit_guard_of_claude_stays_a_file_and_the_one_of_codex_does_not() -> None:
    claude = CASE / "claude-edit-guard/input/plugins/guard-kit/hooks/hooks.json"
    codex = CASE / "codex-edit-guard/input/.agents/plugins/guard-kit/hooks/edits.hooks.json"
    assert normal_form(CLAUDE, claude.read_bytes()) is NotNormal.NOT_EXACT
    assert isinstance(normal_form(CODEX, codex.read_bytes()), tuple)


DOCUMENTS = sorted(
    path
    for path in (ROOT / "conformance").rglob("*.json")
    if b'"hooks"' in path.read_bytes() and "host-record" not in path.parts
)


@pytest.mark.parametrize("host", HookHost)
def test_the_bindings_of_each_hook_file_give_back_its_bytes(host: HookHost) -> None:
    seen: dict[NotNormal | type[tuple[Binding, ...]], list[Path]] = {}
    for path in DOCUMENTS:
        data = path.read_bytes()
        match normal_form(host, data):
            case NotNormal() as reason:
                seen.setdefault(reason, []).append(path)
            case tuple() as bindings:
                written = render(host, bindings)
                assert isinstance(written, Rendered)
                assert written.data == data
                translation = translate(host, host, data)
                assert isinstance(translation, Translated)
                assert translation.data == data
                assert all(isinstance(each, Same) for each in translation.outcomes)
                seen.setdefault(tuple, []).append(path)
    assert {tuple, NotNormal.UNREADABLE, NotNormal.NOT_EXACT} <= set(seen)
