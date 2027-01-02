"""The translator gives what each case under conformance/hooks/translations states."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.findings import Code
from xchg.hookbinding import Event, OnlySources, Payload, SessionSource, decode
from xchg.hookbinding import encode as document
from xchg.hooktranslate import (
    DifferenceCode,
    Dropped,
    Extension,
    FilesTranslated,
    KeptBinding,
    NoFileKept,
    NothingKept,
    NotWritten,
    OutcomeCode,
    ReasonCode,
    ResultCode,
    RowCode,
    SourceBindings,
    SourceFile,
    Translated,
    encode,
    findings,
    serve,
    translate,
    translate_files,
)
from xchg.jsonvalue import Rejected, array, dumps, load, member, obj, string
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

    from xchg.hooktranslate import (
        Accounted,
        HookSide,
        LostEntry,
        SourceHooks,
        Translation,
    )
    from xchg.jsonvalue import JsonObject

CASES_ROOT = ROOT / "conformance/hooks/translations"
PROJECT = "claude-to-codex-project-directory"
ALL_CASES = sorted(CASES_ROOT.iterdir())


def rejects(case: Path) -> bool:
    return "rejects" in stated(case)


def stated(case: Path) -> JsonObject:
    return obj(load((case / "case.json").read_bytes(), case.name), case.name)


CASES = [case for case in ALL_CASES if not rejects(case)]
REJECTED = [case for case in ALL_CASES if rejects(case)]


def side(case: Path, field: str) -> HookSide:
    """A host with hook files, or `pi`."""
    name = string(stated(case).get(field), field)
    extensions = {extension.value: extension for extension in Extension}
    return extensions[name] if name in extensions else member(HookHost, name, field)


def source(case: Path) -> SourceHooks:
    """The source of a case, which rejects when it is not one that the origin can state.

    A case has `input.json`, a file of its source, or `bindings.json`, a neutral document.
    """
    at = side(case, "source")
    neutral = case / "bindings.json"
    if neutral.exists():
        return SourceBindings(
            at, neutral.name, decode(load(neutral.read_bytes(), case.name), case.name)
        )
    assert isinstance(at, HookHost)
    return SourceFile(at, "input.json", (case / "input.json").read_bytes())


def result(
    target: HookSide, hooks: SourceHooks
) -> tuple[Translation, tuple[Accounted | KeptBinding | LostEntry, ...]]:
    """What the target gets, as its bytes and outcomes, and each entry with its place."""
    match target:
        case HookHost():
            translated = translate_files(target, [hooks])
            (file,) = translated.files
            entries = file.accounted
            match translated:
                case FilesTranslated(data=data):
                    written = data if entries else None
                case NoFileKept():
                    written = None
        case Extension.PI:
            (served,) = serve(target, [hooks])
            entries = (*(extra.entry for extra in served.fields), *served.entries)
            kept = [entry.binding for entry in served.entries if isinstance(entry, KeptBinding)]
            written = dumps(document(kept)) if kept else None
    outcomes = tuple(entry.outcome for entry in entries)
    if written is None:
        return NothingKept(tuple(each for each in outcomes if isinstance(each, Dropped))), entries
    return Translated(written, outcomes), entries


def listed(raw: JsonObject, field: str) -> list[JsonObject]:
    return [obj(item, field) for item in array(raw.get(field), field)]


def coded(raw: JsonObject, field: str = "type") -> str:
    return string(raw.get(field), field)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_a_translation_is_the_one_that_its_case_states(case: Path) -> None:
    hooks, target = source(case), side(case, "target")
    translation, entries = result(target, hooks)
    at = side(case, "source")
    assert {"source": at.value, "target": target.value, **encode(translation)} == stated(case)
    files = {path.name: path.read_bytes() for path in case.iterdir()}
    written = {"expected.json": translation.data} if isinstance(translation, Translated) else {}
    assert files == {name: files[name] for name in ("case.json", hooks.path)} | written
    if isinstance(hooks, SourceFile) and isinstance(target, HookHost):
        assert translate(hooks.host, target, hooks.data) == translation
    for entry, outcome in zip(entries, listed(stated(case), "outcomes"), strict=True):
        found = findings("kit", entry)
        assert entry.subject.startswith(hooks.path)
        match OutcomeCode(coded(outcome, "outcome")):
            case OutcomeCode.SAME:
                assert found == ()
            case OutcomeCode.CHANGED:
                assert [finding.code for finding in found] == [Code.REWRITTEN]
                codes = [coded(each) for each in listed(outcome, "differences")]
                shown = [re.split("[ :]", part)[0] for part in found[0].detail.split("; ")]
                assert shown == codes
            case OutcomeCode.DROPPED:
                assert [finding.code for finding in found] == [Code.DROPPED]


@pytest.mark.parametrize("case", REJECTED, ids=lambda case: case.name)
def test_a_source_that_its_origin_cannot_state_rejects(case: Path) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = source(case)
    expected = {"source": side(case, "source").value, "target": side(case, "target").value}
    assert stated(case) == {**expected, "rejects": rejection.value.code}
    assert {path.name for path in case.iterdir()} == {"case.json", "bindings.json"}


def test_the_cases_have_every_source_and_every_target() -> None:
    pairs = {(isinstance(source(case), SourceFile), side(case, "target")) for case in CASES}
    assert pairs >= {(form, at) for form in (True, False) for at in (*HookHost, *Extension)}
    origins = {side(case, "source") for case in CASES if side(case, "target") is Extension.PI}
    assert origins == set(HookHost)


def test_the_cases_cover_every_decision() -> None:
    """No source leads to `SPLIT_EVENT`, because a merge puts the entries of an event together.

    None leads to a reason with a row for `SOURCES` or `STATUS` either: such a row alone drops no
    entry, and a source that names a session source or a status has a payload that every side sends.

    `FAILURE_NOT_MEASURED` is between Claude and Codex only, and no matcher of these two is proven to
    match the same tools, so it never stands alone.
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
    tools, sources, *parts, _, _, _ = DifferenceCode
    variables = list(DifferenceCode)[-3:]
    kinds = {frozenset(map(coded, change)) for change in changes}
    assert frozenset({tools}) in kinds
    for code in (*parts, *variables):
        alone = code is not DifferenceCode.FAILURE_NOT_MEASURED
        assert (frozenset({code}) in kinds) is alone
        assert any({tools, code} <= kind for kind in kinds)
    assert {frozenset({sources}), frozenset({sources, DifferenceCode.STATUS_NOT_WRITTEN})} <= kinds
    for part in (sources, *parts):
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
            side(case, "source") is side(case, "target"),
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
