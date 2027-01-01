"""The format of a live case, and what the shipped cases hold without a host."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.hosts import HOSTS
from xchg.jsonvalue import JsonObject, Rejected, dumps
from xchglive.compare import against_origin
from xchglive.directory import Directory
from xchglive.livecase import Case, ShellCall, load_cases, read_case
from xchglive.observation import LiveHost

if TYPE_CHECKING:
    from pathlib import Path

CASES = load_cases(Directory(ROOT / "conformance/live"))
RUN: JsonObject = {"event": "STOP", "marker": "kit"}
SPEC: JsonObject = {
    "origin": "codex",
    "targets": ["claude"],
    "session": {"type": "TEXT"},
    "expected": {"codex": [RUN], "claude": [RUN]},
    "differences": [],
}
NAMED: JsonObject = {
    "target": "claude",
    "side": "ORIGIN_ONLY",
    "run": RUN,
    "finding": {"plugin": "kit", "code": "DROPPED", "subject": "hooks.json"},
}


def read(root: Path, change: JsonObject) -> Case:
    (root / "input").mkdir(exist_ok=True)
    _ = (root / "case.json").write_bytes(dumps({**SPEC, **change}))
    return read_case(Directory(root))


def test_a_case_reads_its_parts(tmp_path: Path) -> None:
    case = read(tmp_path, {"session": {"type": "SHELL", "command": "true"}, "differences": [NAMED]})
    assert (case.origin, case.targets) == (LiveHost.CODEX, (LiveHost.CLAUDE,))
    assert case.session == ShellCall("true")
    assert case.differences[0].finding.subject == "hooks.json"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"origin": "amp"}, "INVALID_SHAPE"),
        ({"targets": ["claude", "claude"]}, "INVALID_CASE"),
        ({"targets": ["codex"]}, "INVALID_CASE"),
        ({"expected": {"codex": [RUN]}}, "INVALID_CASE"),
        ({"expected": {"codex": [RUN], "claude": [RUN], "copilot": [RUN]}}, "INVALID_CASE"),
        ({"expected": {"codex": [], "claude": []}}, "INVALID_CASE"),
        ({"expected": {"codex": [RUN], "claude": []}}, "INVALID_CASE"),
        ({"session": {"type": "EDIT"}}, "INVALID_SHAPE"),
        ({"session": {"type": "TEXT", "command": "true"}}, "UNKNOWN_FIELD"),
        ({"differences": [{**NAMED, "target": "copilot"}]}, "INVALID_CASE"),
        ({"skip": True}, "UNKNOWN_FIELD"),
    ],
)
def test_a_case_that_proves_nothing_or_contradicts_itself_rejects(
    change: JsonObject, code: str, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = read(tmp_path, change)
    assert outcome.value.code == code


def test_a_directory_without_a_case_rejects(tmp_path: Path) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = load_cases(Directory(tmp_path))
    assert outcome.value.code == "NO_CASES"


def test_each_live_host_is_an_origin_and_a_target_of_the_cases() -> None:
    assert {case.origin for case in CASES} == set(LiveHost)
    assert {target for case in CASES for target in case.targets} == set(LiveHost)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_the_findings_of_xchg_announce_each_expected_difference(case: Case) -> None:
    """`bin/live` compares what the hosts ran. This holds the written expectation to the same law."""
    market = HOSTS[case.origin].ingest(case.input.path)
    for target in case.targets:
        findings = HOSTS[target].project(market, case.input.path).findings
        pair = (case.expected[case.origin], case.expected[target])
        assert against_origin(target, *pair, case.differences, findings) == ()
