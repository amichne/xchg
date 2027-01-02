"""`bin/live` without binaries: it must fail by name and never pass."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.hookbinding import Event
from xchg.hostrecord import (
    Gap,
    Identified,
    Inconclusive,
    LiveHost,
    Observation,
    Run,
    StopCode,
    Unidentified,
    Version,
)
from xchg.hostrecordjson import decode_artifact
from xchg.jsonvalue import Rejected, dumps, load, obj
from xchglive import cli
from xchglive.cli import main
from xchglive.directory import Directory
from xchglive.driver import Ran, TimedOut
from xchglive.install import read_versions, select
from xchglive.livecase import load_cases
from xchglive.provider import Answered
from xchglive.report import Differed, Matched, Report, decode
from xchglive.runhost import RUN_HOSTS, RunHost, UnrecordedHost
from xchglive.toolhook import (
    GUARD,
    PLACEHOLDER,
    WITNESS,
    Control,
    Evidence,
    FailureKind,
    Mark,
    Tool,
    ToolEnd,
    ToolHeld,
    ToolRan,
    Trial,
    load_tool_hook_cases,
)
from xchglive.version import Named

if TYPE_CHECKING:
    from collections.abc import Callable

    from xchg.jsonvalue import JsonObject
    from xchglive.driver import Driver, Outcome, Setup, ToolOutcome
    from xchglive.install import Release
    from xchglive.livecase import Session
    from xchglive.toolhook import ToolHookCase

CASES = Directory(ROOT / "conformance/live")
VERSIONS = read_versions(ROOT / "conformance/live/versions.json")
CODEX_CASE = "codex-own-file-beside-default"
CLAUDE_TOOL_CASE = "claude-failed-tool-hook"


def test_without_a_directory_it_says_how_to_name_one(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("XCHG_LIVE_HOSTS", raising=False)
    assert main([]) == 2
    error = capsys.readouterr().err
    assert "HOSTS_MISSING" in error
    assert "--hosts or in XCHG_LIVE_HOSTS" in error


def test_without_node_it_names_the_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert main(["--hosts", str(tmp_path)]) == 2
    assert "TOOL_MISSING node" in capsys.readouterr().err


def test_a_host_without_a_binary_fails_its_case_and_each_comparison(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def found(name: str) -> str:
        return f"/usr/bin/{name}"

    monkeypatch.setattr(shutil, "which", found)
    assert main(["--hosts", str(tmp_path)]) == 1
    output = capsys.readouterr().out
    targets = [target for case in load_cases(CASES) for target in case.all_targets]
    assert output.count("NOT_COMPARED") == len(targets)
    assert "BINARY_MISSING" in output
    assert "outcome=failed" in output


@pytest.mark.parametrize("wrong", [None, *RUN_HOSTS])
def test_an_install_checks_each_binary_and_hides_the_proxy_from_scripts(
    wrong: RunHost | None,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A small script stands in for npm. It writes three binaries that print a version."""
    tools, target = tmp_path / "tools", tmp_path / "hosts"
    tools.mkdir()
    versions = {
        host.value: "0.0.1" if host is wrong else pin.version.text for host, pin in VERSIONS.items()
    }
    binaries = "".join(
        f"printf '#!/bin/sh\\necho {version}\\n' > {host}; chmod +x {host}\n"
        for host, version in versions.items()
    )
    _ = (tools / "npm").write_text(
        f'#!/bin/sh\nif [ "$1" = --version ]; then echo 11.21.3; exit; fi\necho "$1 proxy=$HTTPS_PROXY" >> "{tmp_path}/calls"\n'
        f"mkdir -p {target}/node_modules/.bin && cd {target}/node_modules/.bin\n{binaries}"
    )
    _ = (tools / "node").write_text("#!/bin/sh\n")
    for name in ("npm", "node"):
        (tools / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin")
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@proxy")
    code = main(["--install", "--hosts", str(target)])
    printed = capsys.readouterr()
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls == ["install proxy=http://user:secret@proxy", "rebuild proxy="]
    if wrong is None:
        assert (code, printed.err) == (0, "")
        assert "outcome=installed" in printed.out
    else:
        assert code == 2
        assert f"INSTALL_UNVERIFIED {wrong}: WRONG_VERSION" in printed.err


def test_relative_directories_still_name_the_input_from_the_place_of_the_host(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host starts in its own directory. The stand-ins refuse a marketplace that is not there."""
    binaries = tmp_path / "hosts/node_modules/.bin"
    binaries.mkdir(parents=True)
    for host, pin in VERSIONS.items():
        _ = (binaries / host).write_text(
            f'#!/bin/sh\n[ "$1" = --version ] && echo {pin.version}\n'
            '[ "$2" = marketplace ] && { [ -d "$4" ] || { echo "no directory $4"; exit 1; }; }\nexit 0\n'
        )
        (binaries / host).chmod(0o755)
    (tmp_path / "cases").symlink_to(ROOT / "conformance/live")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(shutil, "which", "/usr/bin/{}".format)
    assert main(["--cases", "cases", "--hosts", "hosts"]) == 1
    output = capsys.readouterr().out
    assert "no directory" not in output
    assert "BINARY_MISSING" not in output
    assert "UNFINISHED" in output


def test_cases_that_are_not_there_reject(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--cases", str(tmp_path / "none"), "--hosts", str(tmp_path)]) == 2
    assert "NO_DIRECTORY" in capsys.readouterr().err


def stand_ins(
    monkeypatch: pytest.MonkeyPatch, *hosts: RunHost, changed: Outcome | None = None
) -> list[tuple[str, RunHost]]:
    """Put a function in place of `hosts`, which alone may run. Each does what its case expects.

    The list fills with each side that ran. `changed` is the outcome of the first one.
    """
    sides = [
        (case, host)
        for case in load_cases(CASES)
        for host in (case.origin, *case.all_targets)
        if host in hosts
    ]
    started: list[tuple[str, RunHost]] = []

    def run_host(
        driver: Driver[RunHost],
        release: Release,
        setup: Setup,
        tree: Directory,
        session: Session,
    ) -> Outcome:
        del release, setup, tree
        case, host = sides[len(started)]
        assert (driver.host, session) == (host, case.session)
        started.append((case.name, host))
        if changed is not None and len(started) == 1:
            return changed
        return Ran(case.expected_of(host))

    monkeypatch.setattr(cli, "run_host", run_host)
    monkeypatch.setattr(shutil, "which", "/usr/bin/{}".format)
    _ = tool_stand_ins(monkeypatch, tool_cases(*hosts))
    return started


SEEN = Evidence(Observation((GUARD, WITNESS)), Answered("said"), Mark.PRESENT)
ENDS: dict[ToolEnd, ToolOutcome] = {
    ToolEnd.TOOL_RAN: ToolRan(SEEN),
    ToolEnd.TOOL_HELD: ToolHeld(SEEN),
}


def tool_cases(*hosts: RunHost) -> tuple[ToolHookCase, ...]:
    """Every shipped tool-hook case of these hosts, in the order of a run."""
    return tuple(case for case in load_tool_hook_cases(CASES) if case.input.host in hosts)


def tool_stand_ins(
    monkeypatch: pytest.MonkeyPatch,
    cases: tuple[ToolHookCase, ...],
    changed: dict[int, ToolOutcome] | None = None,
) -> list[tuple[RunHost, Control | FailureKind]]:
    """Put a function in place of the hosts of `cases`. Each does what its case says.

    The list fills with each run. `changed` has the outcome of a run by its number, from 0.
    """
    runs = [
        (case.input.host, role, command, ENDS[end])
        for case in cases
        for role, command, end in (
            (Control.TOOL_RUNS, case.tool_runs, ToolEnd.TOOL_RAN),
            (Control.TOOL_IS_HELD, case.tool_is_held, ToolEnd.TOOL_HELD),
            *((f.kind, f.command, f.expected) for f in case.failures for _ in range(2)),
        )
    ]
    started: list[tuple[RunHost, Control | FailureKind]] = []

    def run_tool_hook(
        driver: Driver[RunHost],
        release: Release,
        setup: Setup,
        tree: Directory,
        trial: Trial,
    ) -> ToolOutcome:
        del release, setup
        outcome = (changed or {}).get(len(started))
        host, planned, command, end = runs[len(started)]
        names = ("hooks.json", "xchg/plugin.json")
        held = "".join(path.read_text() for name in names for path in tree.path.rglob(name))
        # A conversion changes the variable before the path in the plugin, and nothing after it.
        _, separator, script = command.rpartition("/hooks/")
        assert separator + dumps(script).decode().strip()[1:] in held
        assert PLACEHOLDER not in held
        shell = re.search(r'"(?i:matcher|tools?)": \[?\s*"(?i:bash|shell)"', held) is not None
        assert trial.tool is (Tool.SHELL if shell else Tool.FILE_WRITE)
        if outcome is None:
            assert (driver.host, trial.role) == (host, planned)
        started.append((driver.host, trial.role))
        return end if outcome is None else outcome

    monkeypatch.setattr(cli, "run_tool_hook", run_tool_hook)
    return started


(CLAUDE_TOOL,) = [case for case in load_tool_hook_cases(CASES) if case.name == CLAUDE_TOOL_CASE]


def one_tool_case(tmp_path: Path) -> list[str]:
    """The options for a directory with the tool-hook case of Claude and no side of Claude."""
    return only_cases(tmp_path, CODEX_CASE, CLAUDE_TOOL_CASE)


def test_each_failure_runs_twice_after_both_controls(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = stand_ins(monkeypatch, LiveHost.CODEX)
    started = tool_stand_ins(monkeypatch, (CLAUDE_TOOL,))
    assert main([*one_tool_case(tmp_path), "--host", "claude=2.1.1"]) == 0
    assert [role for _, role in started] == [
        *Control,
        *(kind for kind in FailureKind for _ in range(2)),
    ]
    output = capsys.readouterr().out
    assert "tool hooks: cases=1 runs=10" in output
    assert "EXIT_1: " in output
    assert "the host told the model 'said'" in output
    assert output.splitlines()[-1] == "live: outcome=verified cases=0 runs=0 failures=0"


@pytest.mark.parametrize("broken", [0, 1])
def test_a_failed_control_is_no_result_and_no_failure_kind_runs(
    broken: int, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    wrong = ENDS[(ToolEnd.TOOL_HELD, ToolEnd.TOOL_RAN)[broken]]
    started = tool_stand_ins(monkeypatch, (CLAUDE_TOOL,), changed={broken: wrong})
    assert main([*one_tool_case(tmp_path), "--host", "claude=2.1.1"]) == 1
    assert [role for _, role in started] == [*Control]
    output = capsys.readouterr().out
    assert f"FAIL claude CONTROL_FAILED {[*Control][broken]}" in output
    assert output.splitlines()[-1] == "live: outcome=failed cases=0 runs=0 failures=1"


def test_two_runs_of_a_failure_that_end_in_two_ways_are_no_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    other = next(end for end in ToolEnd if end is not CLAUDE_TOOL.failures[0].expected)
    _ = tool_stand_ins(monkeypatch, (CLAUDE_TOOL,), changed={3: ENDS[other]})
    assert main([*one_tool_case(tmp_path), "--host", "claude=2.1.1"]) == 1
    assert "FAIL claude UNSTABLE EXIT_1: " in capsys.readouterr().out


def read(path: Path) -> Report:
    return decode(load(path.read_bytes(), path.name))


def test_without_an_option_every_side_runs_and_the_last_line_is_the_old_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    started = stand_ins(monkeypatch, *RUN_HOSTS)
    assert main(["--hosts", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    cases = load_cases(CASES)
    assert len(started) == sum(1 + len(case.all_targets) for case in cases)
    last = f"live: outcome=verified cases={len(cases)} runs={len(started)} failures=0"
    assert output.splitlines()[-1] == last
    assert "not compared" not in output


def test_a_named_host_runs_its_sides_alone_and_the_report_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    started = stand_ins(monkeypatch, LiveHost.CODEX)
    file = tmp_path / "report.json"
    arguments = ["--hosts", str(tmp_path), "--host", "codex=0.181.0", "--report", str(file)]
    assert main(arguments) == 0
    (entry,) = read(file).hosts
    assert (entry.host, entry.version) == (LiveHost.CODEX, Version("0.181.0"))
    assert entry.artifact == Unidentified(Gap.LOCK_UNREADABLE)
    assert [(run.case, entry.host) for run in entry.runs] == started
    assert all(isinstance(run.conclusion, Matched) for run in entry.runs)
    output = capsys.readouterr().out
    assert output.splitlines()[-1].startswith(f"live: outcome=verified cases={len(started)} ")
    assert "codex is not compared with copilot, which did not run" in output


def test_a_host_without_a_record_runs_and_is_in_no_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    started = stand_ins(monkeypatch, UnrecordedHost.PI, LiveHost.CODEX)
    file = tmp_path / "report.json"
    hosts = ["--hosts", str(tmp_path), "--host", "pi=1.12.0"]
    assert main([*hosts, "--host", "codex=0.181.0", "--report", str(file)]) == 0
    assert UnrecordedHost.PI in {host for _, host in started}
    assert [entry.host for entry in read(file).hosts] == [LiveHost.CODEX]
    assert "pi equals codex" in capsys.readouterr().out
    _ = stand_ins(monkeypatch, UnrecordedHost.PI)
    assert main([*hosts, "--report", str(file)]) == 2
    assert "REPORT_WITHOUT_RUN" in capsys.readouterr().err


def test_a_host_finds_node_and_no_other_tool_beside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "tools").mkdir()
    for name in ("node", "npm"):
        (tmp_path / "tools" / name).touch(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "tools"))
    with cli.make_setup() as setup:
        first, *others = setup.path.split(":")
        assert others == ["/usr/bin", "/bin"]
        assert [path.name for path in Path(first).iterdir()] == ["node"]
        assert (Path(first) / "node").resolve() == (tmp_path / "tools/node").resolve()


def test_two_named_hosts_are_compared_where_both_have_a_side(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = stand_ins(monkeypatch, LiveHost.CODEX, LiveHost.COPILOT)
    hosts = ["--host", "codex=0.181.0", "--host", "copilot=1.0.130-23"]
    assert main(["--hosts", str(tmp_path), *hosts]) == 0
    output = capsys.readouterr().out
    assert "copilot equals codex" in output
    assert "not compared with claude" in output


def test_a_difference_and_a_stop_are_in_the_report_and_fail_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "report.json"
    arguments = ["--hosts", str(tmp_path), "--host", "codex=0.181.0", "--report", str(file)]
    nothing = Observation(())
    for changed, conclusion in (
        (Ran(nothing), Differed),
        (TimedOut("codex exec", 1), Inconclusive),
    ):
        started = stand_ins(monkeypatch, LiveHost.CODEX, changed=changed)
        assert main(arguments) == 1
        first = read(file).hosts[0].runs[0]
        assert first.case == started[0][0]
        assert isinstance(first.conclusion, conclusion)
    assert read(file).hosts[0].runs[0].conclusion == Inconclusive(StopCode.TIMED_OUT)


def test_a_conversion_that_rejects_is_in_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without this, a later program would see fewer runs and no reason."""
    _ = stand_ins(monkeypatch)

    class Refusing:
        def __getitem__(self, host: LiveHost) -> None:
            raise Rejected("NO", f"no {host}")

    monkeypatch.setattr(cli, "HOSTS", Refusing())
    file = tmp_path / "report.json"
    cases = [case for case in load_cases(CASES) if LiveHost.CLAUDE in case.targets]
    only = tmp_path / "cases"
    only.mkdir()
    (only / cases[0].name).symlink_to(CASES.path / cases[0].name)
    hosts = ["--hosts", str(tmp_path), "--host", "claude=2.1.1", "--cases", str(only)]
    assert main([*hosts, "--report", str(file)]) == 1
    (run,) = read(file).hosts[0].runs
    assert run.conclusion == Inconclusive(StopCode.CONVERSION_REJECTED)


def test_a_named_host_without_a_case_proves_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "codex-own-file-beside-default").symlink_to(
        CASES.path / "codex-own-file-beside-default"
    )
    places = ["--hosts", str(tmp_path), "--cases", str(tmp_path)]
    assert main([*places, "--host", "codex=0.181.0", "--host", "claude=2.1.1"]) == 2
    assert "outcome=NO_CASES" in capsys.readouterr().err


def only_cases(tmp_path: Path, *names: str) -> list[str]:
    """The options for a directory that holds these shipped cases and no other."""
    only = tmp_path / "cases"
    only.mkdir()
    for name in names:
        (only / name).symlink_to(CASES.path / name)
    return ["--hosts", str(tmp_path), "--cases", str(only)]


def one_case(tmp_path: Path) -> list[str]:
    """The options for a directory whose only case has a side of Codex and of no other host."""
    return only_cases(tmp_path, CODEX_CASE)


@pytest.mark.parametrize("options", [[], ["--host", "claude=2.1.1"]])
def test_a_directory_with_only_a_tool_hook_case_runs_it(
    options: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = stand_ins(monkeypatch)
    started = tool_stand_ins(monkeypatch, (CLAUDE_TOOL,))
    assert main([*only_cases(tmp_path, CLAUDE_TOOL_CASE), *options]) == 0
    assert len(started) == 10
    output = capsys.readouterr().out
    assert "tool hooks: cases=1 runs=10" in output
    assert output.splitlines()[-1] == "live: outcome=verified cases=0 runs=0 failures=0"


def test_a_directory_with_only_a_tool_hook_case_has_none_for_another_host(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = only_cases(tmp_path, CLAUDE_TOOL_CASE)
    assert main([*options, "--host", "codex=0.181.0"]) == 2
    error = capsys.readouterr().err
    assert "outcome=NO_CASES" in error
    assert "holds no case with codex" in error


@pytest.mark.parametrize("options", [[], ["--host", "claude=2.1.1"]])
def test_only_tool_hook_cases_have_no_report_and_no_host_starts(
    options: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = stand_ins(monkeypatch)
    started = tool_stand_ins(monkeypatch, (CLAUDE_TOOL,))
    file = tmp_path / "report.json"
    arguments = [*only_cases(tmp_path, CLAUDE_TOOL_CASE), *options, "--report", str(file)]
    assert main(arguments) == 2
    assert "outcome=REPORT_WITHOUT_RUN" in capsys.readouterr().err
    assert started == []
    assert file.read_bytes() == b""


def test_a_directory_without_a_tool_hook_case_runs_its_cases(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    started = tool_stand_ins(monkeypatch, ())
    monkeypatch.setattr(shutil, "which", "/usr/bin/{}".format)
    assert main(only_cases(tmp_path, CODEX_CASE)) == 1
    assert started == []
    output = capsys.readouterr().out
    assert "tool hooks: cases=0 runs=0" in output
    assert output.splitlines()[-1] == "live: outcome=failed cases=1 runs=1 failures=1"


@pytest.mark.parametrize("other", [(), ("neither-kind",)])
@pytest.mark.parametrize("options", [[], ["--host", "claude=2.1.1"]])
def test_a_directory_without_a_case_of_either_kind_rejects(
    other: tuple[str, ...], options: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = only_cases(tmp_path)
    for name in other:
        (tmp_path / "cases" / name / "input").mkdir(parents=True)
    assert main([*arguments, *options]) == 2
    error = capsys.readouterr().err
    assert "outcome=NO_CASES" in error
    assert "case.json" in error
    assert "tool-hook.json" in error


def test_without_an_option_a_pinned_host_needs_no_case(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", "/usr/bin/{}".format)
    file = tmp_path / "report.json"
    assert main([*one_case(tmp_path), "--report", str(file)]) == 1
    last = "live: outcome=failed cases=1 runs=1 failures=1"
    assert capsys.readouterr().out.splitlines()[-1] == last
    (entry,) = read(file).hosts
    assert entry.host is LiveHost.CODEX


@pytest.mark.parametrize("changes", [True, False])
def test_files_that_change_during_the_run_leave_no_report(
    changes: bool,  # noqa: FBT001
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    binary = tmp_path / "node_modules/.bin/codex"
    package, native = (tmp_path / "node_modules/@openai" / n for n in ("codex", "codex-linux-x64"))
    started = native / "vendor/linux/bin/codex"
    for folder in (binary.parent, package, started.parent):
        folder.mkdir(parents=True)
    _ = binary.write_text("launcher")
    _ = started.write_text("before")
    lock: JsonObject = {"packages": {"node_modules/@openai/codex": {"version": "0.180.0"}}}
    _ = (tmp_path / "node_modules/.package-lock.json").write_bytes(dumps(lock))

    def run_host(
        driver: Driver[RunHost],
        release: Release,
        setup: Setup,
        tree: Directory,
        session: Session,
    ) -> Outcome:
        del driver, release, setup, tree, session
        if changes:
            _ = started.write_text("after")
        (case,) = (c for c in load_cases(CASES) if c.name == "codex-own-file-beside-default")
        return Ran(case.expected[LiveHost.CODEX])

    monkeypatch.setattr(cli, "run_host", run_host)
    monkeypatch.setattr(shutil, "which", "/usr/bin/{}".format)
    file = tmp_path / "report.json"
    code = main([*one_case(tmp_path), "--report", str(file)])
    printed = capsys.readouterr()
    if changes:
        assert (code, file.read_bytes()) == (2, b"")
        assert "outcome=ARTIFACT_CHANGED codex" in printed.err
        assert "outcome=verified" not in printed.out
    else:
        assert (code, printed.err) == (0, "")
        assert isinstance(read(file).hosts[0].artifact, Identified)


@pytest.mark.parametrize(
    "options",
    [
        ["--host", "codex=latest"],
        ["--cases", "/no/such/place"],
        ["--hosts", ""],
        ["--install"],
        [],
    ],
    ids=["version", "cases", "hosts", "install", "no Node"],
)
def test_a_run_that_stops_early_leaves_no_older_report(
    options: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("XCHG_LIVE_HOSTS", raising=False)
    file = tmp_path / "report.json"
    _ = file.write_text("older")
    assert main(["--hosts", str(tmp_path), "--report", str(file), *options]) == 2
    assert file.read_bytes() == b""


def test_a_report_that_cannot_be_written_stops_before_a_host_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    started = stand_ins(monkeypatch, *RUN_HOSTS)
    assert main(["--hosts", str(tmp_path), "--report", str(tmp_path / "no/report.json")]) == 2
    assert "outcome=REPORT_NOT_WRITABLE" in capsys.readouterr().err
    assert started == []


def test_an_install_writes_no_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "report.json"
    assert main(["--hosts", str(tmp_path), "--install", "--report", str(file)]) == 2
    assert "outcome=REPORT_WITHOUT_RUN" in capsys.readouterr().err
    assert file.read_bytes() == b""


def fake_npm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, npm: str = "11.21.3"
) -> Path:
    """A script for npm that installs a Codex of this version below `--prefix`.

    `npm` is what it says about its own version.
    """
    tools = tmp_path / "tools"
    tools.mkdir()
    _ = (tools / "npm").write_text(f"""#!/bin/sh
if [ "$1" = --version ]; then echo "{npm}"; exit; fi
echo "$1 $3" >> "{tmp_path}/calls"
mkdir -p "$3/node_modules/.bin" "$3/node_modules/@openai/codex"
echo '{{"version": "{version}"}}' > "$3/node_modules/@openai/codex/package.json"
printf '#!/bin/sh\\necho {version}\\n' > "$3/node_modules/.bin/codex"
chmod +x "$3/node_modules/.bin/codex"
""")
    _ = (tools / "node").write_text("#!/bin/sh\n")
    for name in ("npm", "node"):
        (tools / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin")
    return tmp_path / "calls"


def test_each_step_of_an_install_runs_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_npm(tmp_path, monkeypatch, "0.181.0")
    hosts = tmp_path / "hosts"
    arguments = ["--hosts", str(hosts), "--host", "codex=0.181.0", "--install"]
    assert main([*arguments, "prepare"]) == 2
    assert "outcome=NOT_DOWNLOADED" in capsys.readouterr().err
    assert main([*arguments, "download"]) == 0
    assert f"live: outcome=downloaded hosts={hosts}" in capsys.readouterr().out
    assert main([*arguments, "prepare"]) == 0
    assert "  codex 0.181.0\nlive: outcome=installed" in capsys.readouterr().out
    assert calls.read_text().splitlines() == [f"install {hosts}/codex/0.181.0"]


@pytest.mark.parametrize(
    ("npm", "code"),
    [("10.9.9", 2), ("11.21.2", 2), ("no version", 2), ("11.21.3", 0), ("12.0.0", 0)],
)
def test_an_npm_that_cannot_refuse_a_git_dependency_downloads_nothing(
    npm: str,
    code: int,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It would ignore the option, and then run code from the repository of that dependency."""
    calls = fake_npm(tmp_path, monkeypatch, "0.181.0", npm=npm)
    arguments = ["--hosts", str(tmp_path / "hosts"), "--host", "codex=0.181.0"]
    assert main([*arguments, "--install", "download"]) == code
    assert ("outcome=NPM_TOO_OLD" in capsys.readouterr().err) == bool(code)
    assert calls.exists() == (not code)


def test_another_downloaded_version_is_not_prepared(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = fake_npm(tmp_path, monkeypatch, "0.180.9")
    arguments = ["--hosts", str(tmp_path / "hosts"), "--host", "codex=0.181.0", "--install"]
    assert main([*arguments, "download"]) == 0
    assert main([*arguments, "prepare"]) == 2
    assert "outcome=NOT_DOWNLOADED" in capsys.readouterr().err


def test_the_report_on_standard_output_is_alone_there(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sandbox has no directory that the caller can read later, so its output is the one way out."""
    _ = stand_ins(monkeypatch, LiveHost.CODEX, changed=Ran(Observation(())))
    options = ["--hosts", str(tmp_path), "--host", "codex=0.181.0", "--report", "-"]
    assert main(options) == 1
    printed = capsys.readouterr()
    (entry,) = decode(load(printed.out.encode(), "output")).hosts
    assert isinstance(entry.runs[0].conclusion, Differed)
    assert "FAIL" in printed.err
    assert printed.err.splitlines()[-1].startswith("live: outcome=failed ")


def ascii_output(monkeypatch: pytest.MonkeyPatch) -> Callable[[], bytes]:
    """Put a text stream that takes only ASCII on standard output, as some locales do."""
    output = io.TextIOWrapper(io.BytesIO(), encoding="ascii", write_through=True)
    monkeypatch.setattr(sys, "stdout", output)

    def written() -> bytes:
        _ = output.buffer.seek(0)
        return output.buffer.read()

    return written


def test_the_report_is_utf_8_in_every_locale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran = Observation((Run(Event.STOP, "h\u00fc"),))
    _ = stand_ins(monkeypatch, LiveHost.CODEX, changed=Ran(ran))
    written = ascii_output(monkeypatch)
    options = ["--hosts", str(tmp_path), "--host", "codex=0.181.0", "--report", "-"]
    assert main(options) == 1
    (entry,) = decode(load(written(), "output")).hosts
    conclusion = entry.runs[0].conclusion
    assert isinstance(conclusion, Differed)
    assert conclusion.observed == ran


def test_the_files_of_a_host_are_shown_in_utf_8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = Named({LiveHost.CODEX: Version("0.181.0")})
    modules = select(VERSIONS, asked, tmp_path)[LiveHost.CODEX].modules
    name = "h\u00fc"
    lock = {"node_modules/@openai/codex": {"dependencies": {name: "1"}}, f"node_modules/{name}": {}}
    for file, text in {
        ".package-lock.json": json.dumps({"packages": lock}),
        ".bin/codex": "a script",
        "@openai/codex-linux-x64/vendor/x/bin/codex": "a binary",
    }.items():
        (modules / file).parent.mkdir(parents=True, exist_ok=True)
        _ = (modules / file).write_text(text)
    written = ascii_output(monkeypatch)
    assert main(["--hosts", str(tmp_path), "--identify", "--host", "codex=0.181.0"]) == 0
    artifact = decode_artifact(obj(load(written(), "output"), "output"), "output")
    assert isinstance(artifact, Identified)
    assert [each.name for each in artifact.packages] == ["@openai/codex", name]


def test_a_run_that_stops_leaves_standard_output_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--hosts", str(tmp_path), "--host", "codex=latest", "--report", "-"]) == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert "outcome=VERSION_NOT_EXACT" in printed.err


def test_the_tool_hook_cases_can_stay_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No report holds them, and a job that wants only its report would wait for six sessions."""
    _ = stand_ins(monkeypatch, LiveHost.CODEX)
    started = tool_stand_ins(monkeypatch, tool_cases(LiveHost.CODEX))
    assert main(["--hosts", str(tmp_path), "--host", "codex=0.181.0", "--skip-tool-hooks"]) == 0
    assert started == []
    assert "tool hooks: cases=0 runs=0" in capsys.readouterr().out


def test_a_run_without_its_only_kind_of_case_rejects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = only_cases(tmp_path, CLAUDE_TOOL_CASE)
    for hosts in ([], ["--host", "claude=2.1.1"]):
        assert main([*options, *hosts, "--skip-tool-hooks"]) == 2
        assert "outcome=NO_CASES" in capsys.readouterr().err


def test_a_host_can_be_identified_without_a_start(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller outside of the sandbox reads no file that a host could have written."""
    started = stand_ins(monkeypatch, LiveHost.CODEX)
    options = ["--hosts", str(tmp_path), "--identify"]
    assert main([*options, "--host", "codex=0.181.0"]) == 0
    shown = load(capsys.readouterr().out.encode(), "output")
    assert shown == {"type": "UNIDENTIFIED", "gap": "LOCK_UNREADABLE"}
    assert started == []
    both = ["--host", "codex=0.181.0", "--host", "claude=2.1.1"]
    for hosts in ([], both, ["--host", "pi=1.12.0"]):
        assert main([*options, *hosts]) == 2
        assert "outcome=ONE_HOST_NEEDED" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux limits the memory")
def test_a_lock_file_without_an_end_ends_the_reader(tmp_path: Path) -> None:
    """The install script of a host can replace that file by such a link."""
    asked = Named({LiveHost.CODEX: Version("0.181.0")})
    modules = select(VERSIONS, asked, tmp_path)[LiveHost.CODEX].modules
    modules.mkdir(parents=True)
    (modules / ".package-lock.json").symlink_to("/dev/zero")
    command = [sys.executable, str(ROOT / "live.py"), "--hosts", str(tmp_path), "--identify"]
    ended = subprocess.run(
        [*command, "--host", "codex=0.181.0"], capture_output=True, check=False, timeout=60
    )
    assert (ended.returncode, ended.stdout) == (1, b"")
    assert b"MemoryError" in ended.stderr
