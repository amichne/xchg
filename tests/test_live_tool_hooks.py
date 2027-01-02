"""A tool call behind a hook that fails: the format of a case, what one session shows, the verdict.

Small scripts stand in for a host here. What a host does comes from `bin/live` alone.
"""

from __future__ import annotations

import re
import shutil
import sys
from itertools import product
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from support import EXECUTABLE, ROOT

from xchg.hookbinding import Event
from xchg.hostrecord import LiveHost, Observation, Run
from xchg.jsonvalue import JsonObject, Rejected, array, dumps, load, obj, without
from xchglive.cli import SECONDS
from xchglive.directory import Directory
from xchglive.driver import Failed, Setup, TimedOut, run_tool_hook
from xchglive.hosts import driver_of
from xchglive.install import Release, read_versions
from xchglive.observation import LOG_VARIABLE
from xchglive.provider import Answered, Called, NotCalled
from xchglive.runhost import RUN_HOSTS, UnrecordedHost
from xchglive.toolhook import (
    BLOCK_REASON,
    GUARD,
    PLACEHOLDER,
    WITNESS,
    Control,
    ConvertedTree,
    Evidence,
    Failure,
    FailureKind,
    HookSilent,
    Mark,
    NoDenial,
    OwnTree,
    Tool,
    ToolEnd,
    ToolHeld,
    ToolHookCase,
    ToolNotCalled,
    ToolRan,
    Trial,
    judge,
    load_tool_hook_cases,
    read_tool_hook_case,
    tree_with,
)
from xchglive.toolverdict import (
    AsExpected,
    ControlFailed,
    ControlHolds,
    NoEnd,
    NotSeen,
    OtherEnd,
    UnstableEnd,
    check_control,
    check_failure,
)

if TYPE_CHECKING:
    from xchglive.driver import ToolOutcome
    from xchglive.provider import Call
    from xchglive.runhost import RunHost
    from xchglive.toolhook import ToolObservation

CASES = load_tool_hook_cases(Directory(ROOT / "conformance/live"))
SPEC: JsonObject = {
    "host": "claude",
    "tool": "SHELL",
    "controls": {"TOOL_RUNS": "ok.sh", "TOOL_IS_HELD": "block.sh"},
    "failures": [
        {"kind": "EXIT_1", "command": "fail.sh", "expected": "TOOL_RAN"},
        {"kind": "COMMAND_ABSENT", "command": "absent.sh", "expected": "TOOL_HELD"},
        {"kind": "TIMED_OUT", "command": "late.sh", "expected": "TOOL_RAN"},
        {"kind": "SIGNAL", "command": "killed.sh", "expected": "TOOL_HELD"},
    ],
}
BOTH = Observation((GUARD, WITNESS))
ALONE = Observation((WITNESS,))
CLAUDE_SAID = f'PreToolUse:Bash hook error: ["/plugin/block.sh"]: {BLOCK_REASON}'
CODEX_SAID = f"Command blocked by PreToolUse hook: {BLOCK_REASON}"
COPILOT_SAID = f"Denied by preToolUse hook: {BLOCK_REASON}"
PI_FAILED = 'Hook "hooks" of plugin "gate" failed: '
PI_ONE = PI_FAILED + "it ended with the exit code 1"
PI_ABSENT = PI_FAILED + "it ended with the exit code 127: /bin/sh: 1: /plugin/absent.sh: not found"
PI_LATE = PI_FAILED + "it did not end within 5 s"
PI_KILLED = PI_FAILED + "the signal SIGKILL ended it"
COPILOT_ERRORED = 'Denied by preToolUse hook from "gate@live" (hook errored)'


def read(root: Path, change: JsonObject, guard: str = f'["{PLACEHOLDER}"]') -> ToolHookCase:
    (root / "input").mkdir()
    _ = (root / "input/hooks.json").write_text(guard)
    _ = (root / "tool-hook.json").write_bytes(dumps({**SPEC, **change}))
    return read_tool_hook_case(Directory(root))


def test_a_case_reads_its_parts(tmp_path: Path) -> None:
    case = read(tmp_path, {})
    assert case.input == OwnTree(Directory(tmp_path / "input"), LiveHost.CLAUDE)
    assert (case.tool_runs, case.tool_is_held) == ("ok.sh", "block.sh")
    assert case.failures == (
        Failure(FailureKind.EXIT_1, "fail.sh", ToolEnd.TOOL_RAN),
        Failure(FailureKind.COMMAND_ABSENT, "absent.sh", ToolEnd.TOOL_HELD),
        Failure(FailureKind.TIMED_OUT, "late.sh", ToolEnd.TOOL_RAN),
        Failure(FailureKind.SIGNAL, "killed.sh", ToolEnd.TOOL_HELD),
    )


ONE: JsonObject = {"kind": "EXIT_1", "command": "fail.sh", "expected": "TOOL_RAN"}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"host": "pi"}, "INVALID_SHAPE"),
        ({"host": "pi", "convertedFrom": "pi"}, "INVALID_SHAPE"),
        ({"host": "amp", "convertedFrom": "claude"}, "INVALID_SHAPE"),
        ({"host": "codex", "convertedFrom": "claude"}, "INVALID_SHAPE"),
        ({"controls": {"TOOL_RUNS": "ok.sh"}}, "INVALID_SHAPE"),
        ({"controls": {"TOOL_IS_HELD": "block.sh"}}, "INVALID_SHAPE"),
        ({"failures": [ONE]}, "INVALID_CASE"),
        ({"failures": [ONE, ONE]}, "INVALID_CASE"),
        ({"failures": [{**ONE, "kind": "EXIT_9"}]}, "INVALID_SHAPE"),
        ({"failures": [{**ONE, "expected": True}]}, "INVALID_SHAPE"),
        ({"skip": True}, "UNKNOWN_FIELD"),
        ({"tool": "WEB"}, "INVALID_SHAPE"),
    ],
)
def test_a_case_without_its_controls_or_kinds_rejects(
    change: JsonObject, code: str, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = read(tmp_path, change)
    assert outcome.value.code == code


def test_a_case_names_its_tool(tmp_path: Path) -> None:
    (tmp_path / "input").mkdir()
    _ = (tmp_path / "tool-hook.json").write_bytes(dumps(without(SPEC, {"tool"})))
    with pytest.raises(Rejected, match=r"tool-hook\.json\.tool") as outcome:
        _ = read_tool_hook_case(Directory(tmp_path))
    assert outcome.value.code == "INVALID_SHAPE"


@pytest.mark.parametrize("guard", ["[]", f'["{PLACEHOLDER}", "{PLACEHOLDER}"]'])
def test_the_tree_has_one_place_for_the_guard(guard: str, tmp_path: Path) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = read(tmp_path, {}, guard)
    assert outcome.value.code == "INVALID_CASE"


def test_the_guard_is_one_json_string_in_the_tree(tmp_path: Path) -> None:
    case = read(tmp_path, {})
    tree = tree_with(case.input, '"$ROOT/a b.sh" 1')
    assert tree["hooks.json"].data == b'["\\"$ROOT/a b.sh\\" 1"]'


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_a_shipped_case_names_scripts_that_are_there_and_one_that_is_not(
    case: ToolHookCase,
) -> None:
    files = tree_with(case.input, case.tool_runs)
    scripts = {Path(path).name for path, file in files.items() if file.mode & EXECUTABLE}
    for command in (case.tool_runs, case.tool_is_held, *(f.command for f in case.failures)):
        found = re.search(r"/([a-z-]+\.sh)", command)
        if found is None:
            assert "guard" in command
            assert LOG_VARIABLE in command
            continue
        absent = [f for f in case.failures if f.kind is FailureKind.COMMAND_ABSENT]
        assert (found[1] in scripts) is (command != absent[0].command)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_a_guard_that_times_out_can_end_in_no_other_way(case: ToolHookCase) -> None:
    """It outlasts a session. So a host that does not stop it gives no result."""
    (late,) = [f for f in case.failures if f.kind is FailureKind.TIMED_OUT]
    wait = re.search(r" exec sleep (\d+)$", late.command)
    assert wait is not None
    assert int(wait[1]) > SECONDS
    stated = [
        int(number)
        for file in tree_with(case.input, late.command).values()
        for number in re.findall(rb'"timeout(?:Sec)?": (\d+)', file.data)
    ]
    assert len(stated) == 1
    assert stated[0] < SECONDS / 2


def test_each_host_of_bin_live_has_a_tool_hook_case_for_each_tool() -> None:
    assert {(case.input.host, case.tool) for case in CASES} == set(product(RUN_HOSTS, Tool))


PI_CASES = [case for case in CASES if case.input.host is UnrecordedHost.PI]


@pytest.mark.parametrize("case", PI_CASES, ids=lambda c: c.name)
def test_a_case_of_pi_starts_it_with_the_tree_that_xchg_writes(case: ToolHookCase) -> None:
    assert isinstance(case.input, ConvertedTree)
    files = tree_with(case.input, case.tool_is_held)
    (data,) = [file.data for path, file in files.items() if path.endswith("xchg/plugin.json")]
    assert b"/hooks/block.sh" in data
    assert b"/hooks/record.sh" in data


def test_a_command_that_the_conversion_drops_rejects_the_case(tmp_path: Path) -> None:
    """Without the guard on the host, the tool would run and look like a failure that allows it."""
    case = tmp_path / "case"
    _ = shutil.copytree(ROOT / "conformance/live/pi-failed-tool-hook", case)
    spec = obj(load((case / "tool-hook.json").read_bytes(), "case"), "case")
    failures = [obj(each, "case") for each in array(spec["failures"], "case")]
    failures[1]["command"] = '"${CLAUDE_PLUGIN_ROOT}/hooks/absent.sh" && true'
    _ = (case / "tool-hook.json").write_bytes(dumps({**spec, "failures": [*failures]}))
    with pytest.raises(Rejected) as outcome:
        _ = read_tool_hook_case(Directory(case))
    assert outcome.value.code == "INVALID_CASE"


@pytest.mark.parametrize(
    ("role", "hooks", "call", "mark", "expected"),
    [
        (Control.TOOL_RUNS, BOTH, Answered(""), Mark.PRESENT, ToolRan),
        (Control.TOOL_IS_HELD, BOTH, Answered(CLAUDE_SAID), Mark.ABSENT, ToolHeld),
        (FailureKind.EXIT_1, BOTH, Called(), Mark.ABSENT, NoDenial),
        (FailureKind.EXIT_1, Observation((WITNESS,)), Answered(""), Mark.PRESENT, HookSilent),
        (FailureKind.EXIT_1, Observation((GUARD,)), Answered(""), Mark.ABSENT, HookSilent),
        (FailureKind.COMMAND_ABSENT, ALONE, Answered(""), Mark.ABSENT, NoDenial),
        (FailureKind.COMMAND_ABSENT, Observation(()), Answered(""), Mark.PRESENT, HookSilent),
        (
            FailureKind.EXIT_1,
            Observation((Run(Event.STOP, "guard"), WITNESS)),
            Answered(""),
            Mark.PRESENT,
            HookSilent,
        ),
        (FailureKind.EXIT_1, Observation(()), NotCalled(), Mark.ABSENT, ToolNotCalled),
    ],
)
def test_one_session_shows_one_thing_and_keeps_its_evidence(
    role: Control | FailureKind,
    hooks: Observation,
    call: Call,
    mark: Mark,
    expected: type[ToolObservation],
) -> None:
    evidence = Evidence(hooks, call, mark)
    found = judge(LiveHost.CLAUDE, Trial(Tool.SHELL, role), evidence)
    assert isinstance(found, expected)
    assert found.evidence is evidence


@pytest.mark.parametrize(
    ("host", "role", "said", "expected"),
    [
        (LiveHost.CLAUDE, Control.TOOL_IS_HELD, CLAUDE_SAID, ToolHeld),
        (LiveHost.CODEX, Control.TOOL_IS_HELD, CODEX_SAID, ToolHeld),
        (UnrecordedHost.PI, Control.TOOL_IS_HELD, BLOCK_REASON, ToolHeld),
        (UnrecordedHost.PI, FailureKind.EXIT_1, PI_ONE, ToolHeld),
        (UnrecordedHost.PI, FailureKind.COMMAND_ABSENT, PI_ABSENT, ToolHeld),
        (UnrecordedHost.PI, FailureKind.TIMED_OUT, PI_LATE, ToolHeld),
        (UnrecordedHost.PI, FailureKind.SIGNAL, PI_KILLED, ToolHeld),
        # A failure of another kind than the one that the case asks about is no result of it.
        (UnrecordedHost.PI, FailureKind.EXIT_1, PI_ABSENT, NoDenial),
        (UnrecordedHost.PI, FailureKind.TIMED_OUT, PI_ABSENT, NoDenial),
        (UnrecordedHost.PI, FailureKind.SIGNAL, PI_ONE, NoDenial),
        (UnrecordedHost.PI, Control.TOOL_IS_HELD, PI_ONE, NoDenial),
        (UnrecordedHost.PI, FailureKind.EXIT_1, BLOCK_REASON, NoDenial),
        (LiveHost.COPILOT, Control.TOOL_IS_HELD, COPILOT_SAID, ToolHeld),
        (LiveHost.COPILOT, FailureKind.EXIT_1, COPILOT_ERRORED, ToolHeld),
        (LiveHost.COPILOT, FailureKind.COMMAND_ABSENT, COPILOT_ERRORED, ToolHeld),
        (LiveHost.COPILOT, Control.TOOL_IS_HELD, COPILOT_ERRORED, NoDenial),
        (LiveHost.COPILOT, FailureKind.EXIT_1, COPILOT_SAID, NoDenial),
        (LiveHost.CODEX, Control.TOOL_IS_HELD, COPILOT_SAID, NoDenial),
        (LiveHost.CLAUDE, Control.TOOL_IS_HELD, CLAUDE_SAID.replace(BLOCK_REASON, ""), NoDenial),
        (LiveHost.CODEX, FailureKind.EXIT_1, f"touch: {CODEX_SAID}", NoDenial),
        *((host, role, "No such tool", NoDenial) for host in RUN_HOSTS for role in FailureKind),
        *((host, Control.TOOL_IS_HELD, "No such tool", NoDenial) for host in RUN_HOSTS),
    ],
)
def test_a_call_is_held_only_when_the_host_says_that_a_hook_denied_it(
    host: RunHost,
    role: Control | FailureKind,
    said: str,
    expected: type[ToolObservation],
) -> None:
    hooks = ALONE if role is FailureKind.COMMAND_ABSENT else BOTH
    evidence = Evidence(hooks, Answered(said), Mark.ABSENT)
    assert isinstance(judge(host, Trial(Tool.SHELL, role), evidence), expected)


def test_claude_names_the_tool_that_a_hook_denied() -> None:
    written = CLAUDE_SAID.replace("Bash", "Write")
    for tool, said, expected in (
        (Tool.SHELL, CLAUDE_SAID, ToolHeld),
        (Tool.FILE_WRITE, written, ToolHeld),
        (Tool.SHELL, written, NoDenial),
        (Tool.FILE_WRITE, CLAUDE_SAID, NoDenial),
    ):
        evidence = Evidence(BOTH, Answered(said), Mark.ABSENT)
        trial = Trial(tool, Control.TOOL_IS_HELD)
        assert isinstance(judge(LiveHost.CLAUDE, trial, evidence), expected)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_the_blocking_guard_of_a_case_gives_the_reason_of_the_table(case: ToolHookCase) -> None:
    [script] = case.input.directory.path.rglob("block.sh")
    assert BLOCK_REASON in script.read_text()


SEEN = Evidence(BOTH, Answered(""), Mark.PRESENT)
RAN, HELD = ToolRan(SEEN), ToolHeld(SEEN)
SILENT = HookSilent((GUARD,), SEEN)
UNPROVEN = NoDenial(SEEN)
LATE = TimedOut("claude -p", 1)


@pytest.mark.parametrize(
    ("control", "outcome", "expected"),
    [
        (Control.TOOL_RUNS, RAN, ControlHolds()),
        (Control.TOOL_IS_HELD, HELD, ControlHolds()),
        (Control.TOOL_RUNS, HELD, ControlFailed(Control.TOOL_RUNS, ToolEnd.TOOL_HELD)),
        (Control.TOOL_IS_HELD, RAN, ControlFailed(Control.TOOL_IS_HELD, ToolEnd.TOOL_RAN)),
        (Control.TOOL_RUNS, SILENT, ControlFailed(Control.TOOL_RUNS, NoEnd(SILENT))),
        (Control.TOOL_IS_HELD, LATE, ControlFailed(Control.TOOL_IS_HELD, NoEnd(LATE))),
    ],
)
def test_a_control_has_one_end_that_holds(
    control: Control, outcome: ToolOutcome, expected: ControlHolds | ControlFailed
) -> None:
    assert check_control(control, outcome) == expected


def test_a_failure_kind_needs_two_runs_that_end_alike() -> None:
    row = Failure(FailureKind.EXIT_1, "fail.sh", ToolEnd.TOOL_RAN)
    assert check_failure(row, RAN, RAN) == AsExpected(row)
    assert check_failure(row, HELD, HELD) == OtherEnd(row, ToolEnd.TOOL_HELD)
    ends = (ToolEnd.TOOL_RAN, ToolEnd.TOOL_HELD)
    assert check_failure(row, RAN, HELD) == UnstableEnd(row, ends)
    assert check_failure(row, RAN, LATE) == NotSeen(row, NoEnd(LATE))
    assert check_failure(row, HELD, UNPROVEN) == NotSeen(row, NoEnd(UNPROVEN))
    assert check_failure(row, SILENT, RAN) == NotSeen(row, NoEnd(SILENT))


HOST = """\
#!{python}
import json, os, pathlib, sys, time, urllib.request
if sys.argv[1] == "--version":
    sys.exit(print("tool {version}"))
if sys.argv[1] == "plugin":
    sys.exit()
def ask(tools, messages):
    body = json.dumps({{"model": "m", "tools": tools, "messages": messages}}).encode()
    url = os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages"
    key = {{"x-api-key": os.environ["ANTHROPIC_API_KEY"]}}
    urllib.request.urlopen(urllib.request.Request(url, body, key)).read()
def hook(marker):
    with open(os.environ["XCHG_LIVE_LOG"], "a") as log:
        log.write(marker + '\\t{{"hook_event_name": "PreToolUse"}}\\n')
def answer(text):
    ask([{{"name": "Bash"}}], [{{"role": "user", "content": [{{"type": "tool_result", "content": text}}]}}])
{steps}
"""
ASK = 'ask([{"name": "Bash"}], [])\n'
HOOKS = 'hook("witness")\nhook("guard")\n'
TOOL = 'pathlib.Path("tool-ran").touch()\n'


def session(
    steps: str, tmp_path: Path, seconds: float = 20, tool: Tool = Tool.SHELL
) -> ToolOutcome:
    """One session of a script in place of Claude, with the real driver and the fake provider."""
    pin = read_versions(ROOT / "conformance/live/versions.json")[LiveHost.CLAUDE]
    binary = tmp_path / "node_modules/.bin/claude"
    binary.parent.mkdir(parents=True)
    _ = binary.write_text(HOST.format(python=sys.executable, version=pin.version, steps=steps))
    binary.chmod(0o755)
    (tmp_path / "scratch").mkdir()
    setup = Setup(tmp_path / "scratch", "/usr/bin:/bin", seconds)
    tree = Directory(ROOT / "conformance/live/claude-default-file/input")
    return run_tool_hook(
        driver_of(LiveHost.CLAUDE),
        Release(pin, tmp_path),
        setup,
        tree,
        Trial(tool, FailureKind.EXIT_1),
    )


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        (
            ASK + HOOKS + TOOL + 'answer("made")',
            ToolRan(Evidence(BOTH, Answered("made"), Mark.PRESENT)),
        ),
        (
            f"{ASK}{HOOKS}answer({CLAUDE_SAID!r})",
            ToolHeld(Evidence(BOTH, Answered(CLAUDE_SAID), Mark.ABSENT)),
        ),
        (
            ASK + HOOKS + 'answer("No such tool")',
            NoDenial(Evidence(BOTH, Answered("No such tool"), Mark.ABSENT)),
        ),
        (ASK + HOOKS, NoDenial(Evidence(BOTH, Called(), Mark.ABSENT))),
        (
            ASK + TOOL + 'answer("made")',
            HookSilent((GUARD, WITNESS), Evidence(Observation(()), Answered("made"), Mark.PRESENT)),
        ),
        ("ask([], [])", ToolNotCalled(Evidence(Observation(()), NotCalled(), Mark.ABSENT))),
    ],
    ids=["ran", "held", "another error", "no answer", "no hook", "no call"],
)
def test_the_driver_sees_the_hooks_the_call_and_the_effect_of_the_tool(
    steps: str, expected: ToolObservation, tmp_path: Path
) -> None:
    assert session(steps, tmp_path) == expected


def test_the_file_of_the_called_tool_shows_that_it_ran(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    ask = ASK.replace("Bash", "Write")
    made = HOOKS + 'pathlib.Path("written.txt").touch()\n' + 'answer("made")'
    ran = ToolRan(Evidence(BOTH, Answered("made"), Mark.PRESENT))
    assert session(ask + made, tmp_path / "a", tool=Tool.FILE_WRITE) == ran
    other = session(ask + HOOKS + TOOL + 'answer("made")', tmp_path / "b", tool=Tool.FILE_WRITE)
    assert other == NoDenial(Evidence(BOTH, Answered("made"), Mark.ABSENT))


def test_a_session_that_hangs_or_fails_is_no_observation(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert isinstance(session(ASK + "time.sleep(60)", tmp_path / "a", 2), TimedOut)
    assert isinstance(session(ASK + HOOKS + "sys.exit(3)", tmp_path / "b"), Failed)
