"""The report of `bin/live`: its codec, and what a run puts into it."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.hookbinding import Event
from xchg.hostrecord import (
    Executable,
    FileDigest,
    Gap,
    Identified,
    Inconclusive,
    Integrity,
    LiveHost,
    NoIntegrity,
    Observation,
    Package,
    Provider,
    Run,
    StopCode,
    Unidentified,
    Version,
)
from xchg.jsonvalue import JsonObject, Rejected, dumps, load, obj
from xchglive.compare import against_expected
from xchglive.report import (
    CaseRun,
    Conclusion,
    Differed,
    HostReport,
    Matched,
    Report,
    conclude,
    decode,
    encode,
)

if TYPE_CHECKING:
    from collections.abc import Callable

START, TOOL, STOP = (
    Run(event, "kit") for event in (Event.SESSION_START, Event.PRE_TOOL, Event.STOP)
)
ARTIFACT = Identified(
    (
        Package("@openai/codex", Integrity("sha512-" + "1" * 85 + "w==")),
        Package("x", NoIntegrity()),
    ),
    (Executable("@openai/codex/bin/codex.js", FileDigest("sha256:" + "a" * 64)),),
)
DIFFERED = Differed(Observation((START, TOOL)), (STOP,), (TOOL,))
CODEX = HostReport(
    LiveHost.CODEX,
    Version("0.181.0-alpha.9"),
    Provider.RESPONSES,
    ARTIFACT,
    (CaseRun("first", Matched(Observation((START,)))), CaseRun("second", DIFFERED)),
)
COPILOT = HostReport(
    LiveHost.COPILOT,
    Version("1.0.130-23"),
    Provider.CHAT_COMPLETIONS,
    Unidentified(Gap.LOCK_UNREADABLE),
    tuple(CaseRun(code.value, Inconclusive(code)) for code in StopCode),
)
REPORT = Report((CODEX, COPILOT))


def test_a_report_reads_back_as_the_same_value() -> None:
    assert decode(load(dumps(encode(REPORT)), "report")) == REPORT


def test_the_report_of_a_real_run_keeps_every_byte() -> None:
    """`bin/live` wrote it with Codex 0.181.0-alpha.34 and Copilot CLI 1.0.130-23."""
    written = (ROOT / "tests/data/live-report.json").read_bytes()
    assert dumps(encode(decode(load(written, "report")))) == written


def test_a_differing_run_keeps_every_hook_that_ran() -> None:
    hosts = encode(Report((replace(CODEX, runs=(CaseRun("second", DIFFERED),)),)))["hosts"]
    assert isinstance(hosts, list)
    start, tool, stop = (
        {"event": event, "marker": "kit"} for event in ("SESSION_START", "PRE_TOOL", "STOP")
    )
    outcome = {"observed": [tool, start], "missing": [stop], "unexpected": [tool]}
    assert obj(hosts[0], "host")["runs"] == [
        {"case": "second", "outcome": {"type": "DIFFERED", **outcome}}
    ]


@pytest.mark.parametrize(
    ("expected", "observed", "conclusion"),
    [
        ((START,), (START,), Matched(Observation((START,)))),
        ((START, STOP), (START, TOOL), DIFFERED),
        ((STOP, STOP), (STOP,), Differed(Observation((STOP,)), (STOP,), ())),
    ],
)
def test_a_conclusion_is_what_the_comparison_found(
    expected: tuple[Run, ...], observed: tuple[Run, ...], conclusion: Conclusion
) -> None:
    seen = Observation(observed)
    found = against_expected(LiveHost.CODEX, Observation(expected), seen)
    assert conclude(seen, found) == conclusion


@pytest.mark.parametrize(
    "build",
    [
        lambda: Differed(Observation((START,)), (), ()),
        lambda: Differed(Observation((START,)), (), (TOOL,)),
        lambda: Differed(Observation((START,)), (START,), (START,)),
        lambda: replace(CODEX, runs=()),
        lambda: replace(CODEX, runs=CODEX.runs * 2),
        lambda: Report(()),
        lambda: Report((CODEX, CODEX)),
    ],
)
def test_a_report_that_contradicts_itself_rejects(build: Callable[[], object]) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = build()
    assert outcome.value.code == "INVALID_REPORT"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"schemaVersion": 2}, "SCHEMA_VERSION"),
        ({"schemaVersion": True}, "SCHEMA_VERSION"),
        ({"schemaVersion": "1"}, "SCHEMA_VERSION"),
        ({"more": 1}, "UNKNOWN_FIELD"),
        ({"hosts": {}}, "INVALID_SHAPE"),
    ],
)
def test_another_document_rejects(change: JsonObject, code: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = decode({**encode(REPORT), **change})
    assert outcome.value.code == code


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('"MATCHED"', '"PASSED"'),
        ('"TIMED_OUT"', '"SLOW"'),
        ('"LOCK_UNREADABLE"', '"LOST"'),
        ('"RESPONSES"', '"GRPC"'),
        ('"0.181.0-alpha.9"', '"latest"'),
        ('"MISSING"', '"NONE"'),
    ],
)
def test_an_unknown_name_rejects(before: str, after: str) -> None:
    text = dumps(encode(REPORT)).decode()
    assert before in text
    with pytest.raises(Rejected):
        _ = decode(load(text.replace(before, after).encode(), "report"))
