"""The translator gives what each case under conformance/hooks/translations states."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.hookbinding import Event, OnlySources, Payload, SessionSource
from xchg.hooktranslate import (
    DifferenceCode,
    Dropped,
    NothingKept,
    NotWritten,
    OutcomeCode,
    ReasonCode,
    ResultCode,
    RowCode,
    Translated,
    encode,
    translate,
)
from xchg.jsonvalue import array, load, member, obj, string
from xchg.nativehooks import (
    Coverage,
    Field,
    HookHost,
    MissingRows,
    SplitEvent,
    Unmodeled,
    parse,
)

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import JsonObject

CASES_ROOT = ROOT / "conformance/hooks/translations"
PROJECT = "claude-to-codex-project-directory"
CASES = sorted(CASES_ROOT.iterdir())


def stated(case: Path) -> JsonObject:
    return obj(load((case / "case.json").read_bytes(), case.name), case.name)


def host(case: Path, side: str) -> HookHost:
    return member(HookHost, stated(case).get(side), side)


def listed(raw: JsonObject, field: str) -> list[JsonObject]:
    return [obj(item, field) for item in array(raw.get(field), field)]


def coded(raw: JsonObject, field: str = "type") -> str:
    return string(raw.get(field), field)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_a_translation_is_the_one_that_its_case_states(case: Path) -> None:
    source, target = host(case, "source"), host(case, "target")
    translation = translate(source, target, (case / "input.json").read_bytes())
    assert {"source": source, "target": target, **encode(translation)} == stated(case)
    files = {path.name: path.read_bytes() for path in case.iterdir()}
    written = {"expected.json": translation.data} if isinstance(translation, Translated) else {}
    assert files == {name: files[name] for name in ("case.json", "input.json")} | written


def test_the_cases_cover_every_decision() -> None:
    """No file leads to `SPLIT_EVENT`, because `parse` gives the entries of an event together.

    None leads to a reason with a row for `SOURCES` or `STATUS` either: such a row alone drops no
    entry, and a file that names a source or a status has a payload that every host sends.
    """
    outcomes = [outcome for case in CASES for outcome in listed(stated(case), "outcomes")]
    changes = [listed(outcome, "differences") for outcome in outcomes if "differences" in outcome]
    reasons = [obj(outcome["reason"], "reason") for outcome in outcomes if "reason" in outcome]
    rows = [row for reason in reasons if "rows" in reason for row in listed(reason, "rows")]
    assert {coded(stated(case), "result") for case in CASES} == set(ResultCode)
    assert {coded(outcome, "outcome") for outcome in outcomes} == set(OutcomeCode)
    assert {coded(reason) for reason in reasons} == set(ReasonCode) - {ReasonCode.SPLIT_EVENT}
    assert {coded(row) for row in rows} == {RowCode.PAYLOAD, RowCode.TOOL}
    assert {coded(each) for change in changes for each in change} == set(DifferenceCode)
    tools, sources, status, *variables = DifferenceCode
    kinds = {frozenset(map(coded, change)) for change in changes}
    assert frozenset({tools}) in kinds
    for code in (status, *variables):
        assert frozenset({code}) in kinds
        assert any({tools, code} <= kind for kind in kinds)
    assert {frozenset({sources}), frozenset({sources, status})} <= kinds
    for part in (sources, status):
        assert any(part in kind and kind & set(variables) for kind in kinds)
    reached = {
        (coded(each, "read"), coded(each, "written"))
        for change in changes
        for each in change
        if coded(each) == tools
    }
    narrower = Coverage.NARROWER
    assert {(narrower, Coverage.NOT_STATED), (narrower, Coverage.EXACT)} <= reached


def test_the_cases_state_an_empty_file_and_a_change_on_one_host() -> None:
    shapes = {
        (
            host(case, "source") is host(case, "target"),
            frozenset(coded(outcome, "outcome") for outcome in listed(stated(case), "outcomes")),
        )
        for case in CASES
    }
    assert (False, frozenset[str]()) in shapes
    assert any(same and OutcomeCode.CHANGED in codes for same, codes in shapes)


def test_a_split_event_has_a_code_although_no_file_leads_to_it() -> None:
    (read,) = parse(HookHost.CLAUDE, (CASES_ROOT / PROJECT / "input.json").read_bytes())
    assert not isinstance(read, Unmodeled)
    split = SplitEvent(HookHost.CODEX, Event.STOP, Payload.SNAKE_CASE)
    assert encode(NothingKept((Dropped(0, NotWritten(read, split)),))) == {
        "result": "NOTHING_KEPT",
        "outcomes": [
            {
                "position": 0,
                "outcome": "DROPPED",
                "reason": {"type": "SPLIT_EVENT", "event": "STOP", "payload": "SNAKE_CASE"},
            }
        ],
    }


def test_a_reason_names_an_optional_part_although_no_file_leads_to_it() -> None:
    (read,) = parse(HookHost.CLAUDE, (CASES_ROOT / PROJECT / "input.json").read_bytes())
    assert not isinstance(read, Unmodeled)
    sources = OnlySources(frozenset({SessionSource.RESUME, SessionSource.STARTUP}), "test")
    missing = MissingRows(HookHost.COPILOT, (Payload.CAMEL_CASE, sources, Field.STATUS))
    (outcome,) = listed(encode(NothingKept((Dropped(0, NotWritten(read, missing)),))), "outcomes")
    assert outcome["reason"] == {
        "type": "MISSING_ROWS",
        "rows": [
            {"type": "PAYLOAD", "payload": "CAMEL_CASE"},
            {"type": "SOURCES", "sources": {"type": "ONLY", "names": ["STARTUP", "RESUME"]}},
            {"type": "STATUS"},
        ],
    }
