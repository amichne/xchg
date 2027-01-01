"""`HostVerdict.pkl` accepts what Python writes and reads, and rejects the rest."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from itertools import product
from typing import TYPE_CHECKING

import pytest
from support import ROOT, pkl_check, without_empty
from test_host_verdict import BASES as SMALL
from test_host_verdict import (
    BOTH,
    CONTRADICTED,
    FEW,
    LATER,
    LOST_STOP,
    NO_CONTROL,
    NO_STOP,
    ONLY_START,
    RESULTS,
    TIMED_OUT,
    USES,
    hit,
    record,
    row,
    uses,
)
from test_schema_checks import read_by

from xchg.discovery import HostName
from xchg.hookbinding import Event
from xchg.hostrecord import (
    Confirmed,
    Difference,
    EventFeature,
    LiveHost,
    PlaceFeature,
    Run,
    Version,
    Withheld,
    WithheldReason,
)
from xchg.hostverdict import (
    ContradictedCase,
    Held,
    HostRegressed,
    HostVerdict,
    Reason,
    Unproven,
    UnstableCase,
    Unverified,
    Validated,
    WithheldCase,
    decode_bases,
    encode_verdict,
    judge,
)
from xchg.hostverdictjson import (
    Source,
    StatedContradiction,
    StatedRegressed,
    StatedRegression,
    StatedUnstable,
    StatedUnverified,
    StatedValidated,
    StatedWithheld,
    decode_verdict,
)
from xchg.jsonvalue import Rejected, dumps, load

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hostrecord import Row
    from xchg.hostverdict import Doubt
    from xchg.hostverdictjson import StatedDoubt, StatedVerdict

CASES = ROOT / "conformance/host-verdict"
TABLE = ROOT / "conformance/live/bases.json"
BASES, VERDICT = "CheckHostBases.pkl", "CheckHostVerdict.pkl"
EXPECTED: dict[str, str] = json.loads((CASES / "bases/invalid/expected.json").read_bytes())
REJECTION = re.compile(r"at xchg\.(HostVerdict|CheckHostVerdict|CheckHostBases|HostRecord|Check)\b")
SCHEMA_ERROR = re.compile(r"Keyword|Unexpected token|Cannot find (type|method|module|property)")
VERSION = Version("0.181.0")
TWICE = replace(
    NO_STOP,
    scope=frozenset({EventFeature.HOOK_EVENT_STOP, EventFeature.HOOK_EVENT_PRE_TOOL}),
    other=Difference((), (Run(Event.PRE_TOOL, "tool"),)),
)
VERDICTS = {
    "regressed": HostVerdict(
        HostName.CODEX,
        VERSION,
        HostRegressed((hit(row(BOTH, NO_STOP), EventFeature.HOOK_EVENT_STOP),)),
    ),
    "regressed-twice": HostVerdict(
        HostName.CODEX,
        VERSION,
        HostRegressed((hit(row(BOTH, TWICE), EventFeature.HOOK_EVENT_STOP),)),
    ),
    "regressed-binaries": HostVerdict(
        HostName.CODEX,
        VERSION,
        HostRegressed(
            tuple(
                hit(row(BOTH, lost, version, binary=binary), EventFeature.HOOK_EVENT_STOP)
                for lost, version, binary in (
                    (NO_STOP, Version("0.180.0"), "1"),
                    (TWICE, Version("0.182.0"), "2"),
                )
            )
        ),
    ),
    **{
        f"{reason.lower()}-at-another-version": HostVerdict(
            HostName.CODEX, VERSION, Unverified((reason,), frozenset(), (doubt,))
        )
        for reason, doubt in (
            (Reason.WITHHELD, WithheldCase(row(BOTH, NO_CONTROL, LATER), NO_CONTROL.reason)),
            (Reason.UNSTABLE, UnstableCase(row(BOTH, LOST_STOP, LATER), LOST_STOP)),
            (
                Reason.CONTRADICTED,
                ContradictedCase(Held.CONFIRMED, row(BOTH, CONTRADICTED, LATER)),
            ),
        )
    },
    "validated": HostVerdict(HostName.CODEX, VERSION, Validated()),
    "unverified": HostVerdict(
        HostName.CLAUDE,
        Version("2.1.400"),
        Unverified(
            tuple(reason for reason in Reason if reason is not Reason.NO_DRIVER),
            frozenset({*Unproven, *PlaceFeature, *EventFeature}),
            (
                WithheldCase(
                    row(ONLY_START, Withheld(WithheldReason.NO_CONTROL)), WithheldReason.NO_CONTROL
                ),
                UnstableCase(row(BOTH, LOST_STOP), LOST_STOP),
                UnstableCase(row(BOTH, LOST_STOP, Version("2.1.401")), LOST_STOP),
                *(ContradictedCase(held, row("third", CONTRADICTED)) for held in Held),
            ),
        ),
    ),
    "no-driver": HostVerdict(
        HostName.PI, Version("1.0.0"), Unverified((Reason.NO_DRIVER,), frozenset())
    ),
}


INVALID = {
    "contradicted-by-nothing.json": "INVALID_SHAPE",
    "doubt-twice.json": "INVALID_VERDICT",
    "doubt-without-case.json": "INVALID_VERDICT",
    "doubt-without-reason.json": "INVALID_VERDICT",
    "no-driver-with-driver.json": "INVALID_VERDICT",
    "no-driver-with-run.json": "INVALID_VERDICT",
    "reasons-out-of-order.json": "INVALID_VERDICT",
    "regressed-without-case.json": "INVALID_VERDICT",
    "regressed-without-feature.json": "INVALID_VERDICT",
    "regression-missing-and-unexpected.json": "INVALID_OUTCOME",
    "regression-twice.json": "INVALID_VERDICT",
    "regression-without-version.json": "INVALID_SHAPE",
    "unknown-doubt.json": "INVALID_SHAPE",
    "unknown-held.json": "INVALID_SHAPE",
    "unknown-other.json": "INVALID_SHAPE",
    "unknown-reason.json": "INVALID_SHAPE",
    "unknown-type.json": "INVALID_SHAPE",
    "unknown-withheld-reason.json": "INVALID_SHAPE",
    "unproven-without-name.json": "INVALID_VERDICT",
    "unproven-without-reason.json": "INVALID_VERDICT",
    "unstable-missing-and-unexpected.json": "INVALID_OUTCOME",
    "unstable-without-feature.json": "INVALID_VERDICT",
    "unstable-without-version.json": "INVALID_SHAPE",
    "validated-with-reason.json": "UNKNOWN_FIELD",
    "validated-without-driver.json": "INVALID_SHAPE",
    "version-range.json": "VERSION_NOT_EXACT",
    "withheld-without-version.json": "INVALID_SHAPE",
    "without-reason.json": "INVALID_VERDICT",
}
"""The code with which Python refuses each invalid verdict."""


def accepted(document: Path, schema: str) -> None:
    result = pkl_check(document, schema)
    assert result.returncode == 0, result.stderr
    written = json.loads(document.read_bytes())
    assert without_empty(json.loads(result.stdout)) == without_empty(written)


def refused(document: Path, schema: str) -> None:
    result = pkl_check(document, schema)
    assert result.returncode != 0
    assert REJECTION.search(result.stderr), result.stderr
    assert not SCHEMA_ERROR.search(result.stderr), result.stderr


@pytest.mark.parametrize(
    "document", [TABLE, *sorted((CASES / "bases/valid").glob("*.json"))], ids=lambda p: p.name
)
def test_both_read_a_valid_table(document: Path) -> None:
    assert decode_bases(load(document.read_bytes(), document.name)).cases
    accepted(document, BASES)


def test_every_invalid_table_names_its_code() -> None:
    files = {path.name for path in (CASES / "bases/invalid").glob("*.json")}
    assert files == {"expected.json", *EXPECTED}


@pytest.mark.parametrize("name", EXPECTED)
def test_both_reject_an_invalid_table(name: str) -> None:
    document = CASES / "bases/invalid" / name
    with pytest.raises(Rejected) as rejection:
        _ = decode_bases(load(document.read_bytes(), name))
    assert rejection.value.code == EXPECTED[name]
    refused(document, BASES)


@pytest.mark.parametrize("name", VERDICTS)
def test_pkl_accepts_the_golden_verdict_that_python_writes(
    name: str,
    update: bool,  # noqa: FBT001
) -> None:
    document = CASES / "verdict/valid" / f"{name}.json"
    written = dumps(encode_verdict(VERDICTS[name]))
    if update:
        document.parent.mkdir(parents=True, exist_ok=True)
        _ = document.write_bytes(written)
    assert document.read_bytes() == written
    accepted(document, VERDICT)


@pytest.mark.parametrize(
    "document", sorted((CASES / "verdict/invalid").glob("*.json")), ids=lambda p: p.name
)
def test_both_reject_an_invalid_verdict(document: Path) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = decode_verdict(load(document.read_bytes(), document.name))
    assert rejection.value.code == INVALID[document.name]
    refused(document, VERDICT)


def test_every_invalid_verdict_names_its_code() -> None:
    assert {path.name for path in (CASES / "verdict/invalid").glob("*.json")} == {*INVALID}


def stated(answer: HostVerdict) -> StatedVerdict:
    """The part of a verdict that its document has."""

    def source(row: Row) -> Source:
        return Source(row.subject.version, row.run)

    def doubt_of(doubt: Doubt) -> StatedDoubt:
        match doubt:
            case WithheldCase(row, reason):
                return StatedWithheld(row.subject.case, reason, source(row))
            case UnstableCase(row, outcome):
                lost = Difference(outcome.missing, outcome.unexpected)
                return StatedUnstable(row.subject.case, outcome.scope, lost, source(row))
            case ContradictedCase(held, by):
                return StatedContradiction(by.subject.case, held, source(by))

    match answer.verdict:
        case HostRegressed(hits):
            return StatedRegressed(
                LiveHost(answer.host.value),
                answer.version,
                tuple(
                    StatedRegression(
                        hit.regression.row.subject.case,
                        hit.features,
                        Difference(
                            hit.regression.outcome.missing, hit.regression.outcome.unexpected
                        ),
                        hit.regression.outcome.other,
                        source(hit.regression.row),
                    )
                    for hit in hits
                ),
            )
        case Validated():
            return StatedValidated(LiveHost(answer.host.value), answer.version)
        case Unverified(reasons, unproven, doubts):
            return StatedUnverified(
                answer.host, answer.version, reasons, unproven, tuple(map(doubt_of, doubts))
            )


@pytest.mark.parametrize("answer", VERDICTS.values(), ids=VERDICTS)
def test_python_reads_the_verdict_that_it_writes(answer: HostVerdict) -> None:
    assert decode_verdict(encode_verdict(answer)) == stated(answer)


def judged() -> dict[bytes, HostVerdict]:
    """Each answer of `judge`, by its document, for two rows of any kind: at two versions, of two
    binaries, beside confirmed rows, and at a version that shows both binaries or one."""
    extras = [
        row(case, result, version, binary=binary)
        for case in (BOTH, ONLY_START)
        for result in FEW
        for version in (VERSION, LATER)
        for binary in "12"
    ]
    singles = [row(case, result, LATER) for case in (BOTH, ONLY_START) for result in RESULTS]
    bases = [
        [row(ONLY_START, Confirmed()), row(BOTH, TIMED_OUT, binary="2")],
        [row(BOTH, Confirmed()), row(ONLY_START, TIMED_OUT, LATER)],
    ]
    used_ones = [uses(*each, *part) for each in USES for part in ((), (Unproven.SKILL,))]
    found: dict[bytes, HostVerdict] = {}
    for base in bases:
        for more in (*((each,) for each in singles), *product(extras, repeat=2)):
            try:
                known = record(*base, *more)
            except Rejected:
                continue  # One case with two outcomes or two files is in no record.
            for used in used_ones:
                answer = judge(known, SMALL, VERSION, used)
                found[dumps(encode_verdict(answer))] = answer
    return found


def test_both_read_each_verdict_that_judge_gives(tmp_path: Path) -> None:
    answers = judged()
    assert {type(each.verdict) for each in answers.values()} == {
        HostRegressed,
        Validated,
        Unverified,
    }
    for document, answer in answers.items():
        assert decode_verdict(load(document, "verdict")) == stated(answer)
    texts = [document.decode() for document in answers]
    refused_ones = [
        (text, told)
        for text, told in zip(texts, read_by(VERDICT, texts, tmp_path), strict=True)
        if not told.startswith("{")
    ]
    assert refused_ones == []
