"""The basis of a live run, and the rows that a report becomes."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg import hostrecord as record
from xchg.hookbinding import Event
from xchg.hostrecordjson import decode_output, decode_record, encode_output, encode_record
from xchg.jsonvalue import JsonObject, Rejected, dumps, load
from xchg.nativehooks import HookHost
from xchg.paths import File, read_tree
from xchglive import artifact, driver, provider
from xchglive.directory import Directory
from xchglive.feature import EventFeature, PlaceFeature
from xchglive.livecase import ShellCall, TextAnswer, load_cases
from xchglive.observation import LiveHost, Observation, Run
from xchglive.recording import Context, Recorded, basis_of, read_sides, record_report
from xchglive.report import decode

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json
    from xchglive.report import Report

CASES = {case.name: case for case in load_cases(Directory(ROOT / "conformance/live"))}
SIDES = tuple(side for case in CASES.values() for side in read_sides(case))
START, STOP = Run(Event.SESSION_START, "start"), Run(Event.STOP, "stop")
EXPECTED = Observation((START, STOP))
SESSION = ShellCall("true")
FILES = {"hooks/a.sh": File(b"a", 0o755), "hooks/hooks.json": File(b"{}", 0o644)}
BASIS = basis_of(SESSION, EXPECTED, FILES)
CONTEXT = Context(
    record.Commit("0" * 40),
    record.Instant("2027-01-02T03:04:05Z"),
    record.ActionsRun("https://github.com/o/r/actions/runs/1"),
    {HookHost.CODEX: record.PriorVersion(record.Version("0.180.0"))},
)
HOOKS: list[Json] = [
    {"event": event, "marker": f"default-{marker}"}
    for event, marker in (
        ("PRE_TOOL", "tool"),
        ("PROMPT_SUBMIT", "prompt"),
        ("SESSION_START", "start"),
        ("STOP", "stop"),
    )
]


def report(*runs: tuple[str, JsonObject]) -> Report:
    """A report as `bin/live` wrote it for a real Codex, with other outcomes."""
    integrity: JsonObject = {
        "type": "RECORDED",
        "value": "sha512-9owe9O1XG0W9I+UOnLIbd0/+xmWbuXyQ0M6CdFFcNPNVAAFPz/WImvHNtwbJ63sm8jv"
        "/LLBaJFvcKDY+aECbpA==",
    }
    script = "sha256:f9b71b1aa583ce0044f5b064997068db96696706e1922eff0dd071e25d9e6004"
    files: JsonObject = {
        "type": "IDENTIFIED",
        "packages": [
            {"name": "@openai/codex", "integrity": integrity},
            {"name": "@openai/codex-linux-x64", "integrity": {"type": "MISSING"}},
        ],
        "executables": [{"path": "@openai/codex/bin/codex.js", "digest": script}],
    }
    entry: JsonObject = {
        "host": "codex",
        "version": "0.181.0-alpha.34",
        "provider": "RESPONSES",
        "artifact": files,
        "runs": [{"case": case, "outcome": outcome} for case, outcome in runs],
    }
    return decode({"schemaVersion": 1, "hosts": [entry]})


MATCHED: JsonObject = {"type": "MATCHED", "observed": HOOKS}
DIFFERED: JsonObject = {
    "type": "DIFFERED",
    "observed": HOOKS[:3],
    "missing": HOOKS[3:],
    "unexpected": [],
}


def made(*runs: tuple[str, JsonObject]) -> Recorded:
    return record_report(report(*runs), SIDES, CONTEXT)


def basis(case: str, host: LiveHost) -> record.Basis:
    (found,) = (s.basis for s in SIDES if s.case == case and s.proof.host is host)
    return found


def test_the_basis_is_the_same_on_every_machine() -> None:
    """A change of this value makes every stored row stale. Change `_FORM` with it."""
    assert str(BASIS) == ("sha256:6c9ff402a941073a2e47599e71d6a90cbb5526174f58dd80097c320662a174e0")
    assert basis_of(SESSION, Observation((STOP, START)), dict(reversed(FILES.items()))) == BASIS


@pytest.mark.parametrize(
    "files",
    [
        {**FILES, "hooks/a.sh": File(b"b", 0o755)},
        {"hooks/b.sh": FILES["hooks/a.sh"], "hooks/hooks.json": FILES["hooks/hooks.json"]},
        {**FILES, "hooks/a.sh": File(b"a", 0o644)},
        {**FILES, "more": File(b"", 0o644)},
        {"hooks/a.sh": FILES["hooks/a.sh"]},
    ],
    ids=["byte", "name", "executable bit", "more", "fewer"],
)
def test_the_basis_covers_the_whole_tree(files: dict[str, File]) -> None:
    assert basis_of(SESSION, EXPECTED, files) != BASIS


def test_the_basis_covers_the_session_and_the_expected_runs() -> None:
    sessions = (SESSION, ShellCall("false"), TextAnswer())
    expected = ((START, STOP), (START,), (START, STOP, STOP), (START, replace(STOP, marker="x")))
    found = {basis_of(s, Observation(runs), FILES) for s in sessions for runs in expected}
    assert len(found) == len(sessions) * len(expected)


def test_the_basis_does_not_cover_what_a_checkout_sets(tmp_path: Path) -> None:
    for name, file in FILES.items():
        path = tmp_path / "tree" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_bytes(file.data)
        path.chmod(0o700 if file.mode == 0o755 else 0o600)
        os.utime(path, (1, 1))
    (tmp_path / "tree/empty").mkdir()
    assert basis_of(SESSION, EXPECTED, read_tree(tmp_path, "tree")) == BASIS


def test_every_side_of_a_case_has_a_basis_of_its_own() -> None:
    sides = [(case.name, host) for case in CASES.values() for host in case.expected]
    assert sorted((s.case, s.proof.host) for s in SIDES) == sorted(sides)
    assert len({(s.proof.host, s.basis) for s in SIDES}) == len(sides)
    case = CASES["codex-default-file"]
    tree = read_tree(case.input.path, ".agents/plugins")
    whole = {f".agents/plugins/{path}": file for path, file in tree.items()}
    expected = case.expected[LiveHost.CODEX]
    assert basis(case.name, LiveHost.CODEX) == basis_of(case.session, expected, whole)


def test_a_run_that_matched_is_a_confirmed_row_with_its_output() -> None:
    found = made(("codex-default-file", MATCHED))
    (row,), (output,) = found.rows, found.outputs
    assert (row.outcome, row.evidence) == (record.Confirmed(), record.Ran())
    assert row.subject == record.Subject(
        HookHost.CODEX,
        record.Version("0.181.0-alpha.34"),
        "codex-default-file",
        basis("codex-default-file", LiveHost.CODEX),
    )
    assert row.prior == record.PriorVersion(record.Version("0.180.0"))
    assert isinstance(row.artifact, record.Identified)
    assert [type(package.integrity) for package in row.artifact.packages] == [
        record.Integrity,
        record.NoIntegrity,
    ]
    (kept,) = output.cases
    assert encode_output(output)["cases"] == [{"case": kept.case, "observed": HOOKS}]
    assert output.path == record.output_path(
        row.subject.host, row.subject.version, row.subject.basis
    )


def test_a_run_that_differed_is_a_regression_with_its_scope() -> None:
    found = made(("codex-default-file", DIFFERED))
    stop = record.HookRun(Event.STOP, "default-stop")
    assert found.rows[0].outcome == record.Regressed(
        (stop,), (), frozenset({record.Feature.HOOK_EVENT_STOP})
    )
    assert [len(case.observed) for output in found.outputs for case in output.cases] == [3]


def test_an_inconclusive_run_stores_no_output() -> None:
    found = made(("codex-default-file", {"type": "INCONCLUSIVE", "stop": "TIMED_OUT"}))
    assert found.rows[0].outcome == record.Inconclusive(record.StopCode.TIMED_OUT)
    assert (found.rows[0].evidence, found.outputs) == (record.NoOutput(), ())


def test_cases_with_one_basis_share_one_output() -> None:
    """No two cases do today. The record must not write one file twice when two do."""
    twins = tuple(replace(side, basis=BASIS) for side in SIDES)
    case, twin = "codex-default-file", "twin"
    twins += tuple(replace(side, case=twin) for side in twins if side.case == case)
    found = record_report(report((case, MATCHED), (twin, MATCHED)), twins, CONTEXT)
    (output,) = found.outputs
    assert [entry.case for entry in output.cases] == [case, twin]


def test_what_a_report_becomes_survives_its_documents() -> None:
    found = made(
        ("codex-default-file", DIFFERED),
        ("codex-own-file", {"type": "INCONCLUSIVE", "stop": "REFUSED"}),
    )
    grown = record.append(record.Record(0, ()), found.rows)
    assert isinstance(grown, record.Grown)
    written = dumps(encode_record(grown.record))
    assert decode_record(load(written, "record")) == grown.record
    for output in found.outputs:
        assert decode_output(load(dumps(encode_output(output)), "output")) == output


@pytest.mark.parametrize(
    ("case", "outcome"),
    [
        ("codex-default-file", {**MATCHED, "observed": HOOKS[:3]}),
        ("codex-default-file", {**DIFFERED, "missing": HOOKS[2:3]}),
        ("codex-own-file", MATCHED),
    ],
)
def test_a_conclusion_that_its_hooks_do_not_support_rejects(case: str, outcome: JsonObject) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = made((case, outcome))
    assert rejection.value.code == "REPORT_MISMATCH"


def test_a_report_that_the_context_does_not_cover_rejects() -> None:
    with pytest.raises(Rejected) as unknown:
        _ = made(("no-such-case", MATCHED))
    assert unknown.value.code == "UNKNOWN_CASE"
    with pytest.raises(Rejected) as silent:
        _ = record_report(
            report(("codex-default-file", MATCHED)), SIDES, replace(CONTEXT, priors={})
        )
    assert silent.value.code == "PRIOR_NOT_STATED"


def test_the_record_names_the_same_closed_sets_as_a_run() -> None:
    assert set(record.Feature) == {*PlaceFeature, *EventFeature}
    assert set(record.StopCode) == set(driver.StopCode)
    assert set(record.Gap) == set(artifact.Gap)
    assert set(record.Provider) == set(provider.Dialect)
    assert set(HookHost) == set(LiveHost)
