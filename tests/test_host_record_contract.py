"""The Python codec and `HostRecord.pkl` accept and reject the same documents."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import pytest
from support import ROOT, pkl_check, without_empty

from xchg.hostrecord import Record
from xchg.hostrecordjson import decode_output, decode_record, encode_output, encode_record
from xchg.jsonvalue import Json, Rejected, dumps, load

if TYPE_CHECKING:
    from pathlib import Path

CASES = ROOT / "conformance/host-record"
FLOOR = ROOT / "conformance/live/record.json"
SCHEMAS = {"record": "CheckHostRecord.pkl", "output": "CheckHostOutput.pkl"}
EXPECTED: dict[str, dict[str, str]] = {
    kind: json.loads((CASES / kind / "invalid/expected.json").read_bytes()) for kind in SCHEMAS
}
VALID = [
    ("record", FLOOR),
    *((kind, path) for kind in SCHEMAS for path in sorted((CASES / kind / "valid").glob("*.json"))),
]
INVALID = [(kind, CASES / kind / "invalid" / name) for kind in SCHEMAS for name in EXPECTED[kind]]
SCHEMA_REJECTION = re.compile(r"at xchg\.(HostRecord|CheckHostRecord|CheckHostOutput|Check)\b")
SCHEMA_ERROR = re.compile(r"Keyword|Unexpected token|Cannot find (type|method|module)")


def _id(value: object) -> str:
    return str(value).removeprefix(f"{CASES}/").removeprefix(f"{ROOT}/")


def again(kind: str, document: Path) -> Json:
    raw = load(document.read_bytes(), document.name)
    if kind == "record":
        return encode_record(decode_record(raw))
    return encode_output(decode_output(raw))


@pytest.mark.parametrize(("kind", "document"), VALID, ids=_id)
def test_python_round_trips_a_valid_document(kind: str, document: Path) -> None:
    assert dumps(again(kind, document)) == document.read_bytes()


@pytest.mark.parametrize(("kind", "document"), VALID, ids=_id)
def test_pkl_accepts_a_valid_document_without_changing_it(kind: str, document: Path) -> None:
    result = pkl_check(document, SCHEMAS[kind])
    assert result.returncode == 0, result.stderr
    assert without_empty(json.loads(result.stdout)) == without_empty(
        json.loads(document.read_bytes())
    )


@pytest.mark.parametrize("kind", SCHEMAS)
def test_every_invalid_document_names_its_code(kind: str) -> None:
    files = {path.name for path in (CASES / kind / "invalid").glob("*.json")}
    assert files == {"expected.json", *EXPECTED[kind]}


@pytest.mark.parametrize(("kind", "document"), INVALID, ids=_id)
def test_python_rejects_an_invalid_document_with_its_code(kind: str, document: Path) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = again(kind, document)
    assert rejection.value.code == EXPECTED[kind][document.name]


@pytest.mark.parametrize(("kind", "document"), INVALID, ids=_id)
def test_pkl_rejects_an_invalid_document_at_a_schema_location(kind: str, document: Path) -> None:
    result = pkl_check(document, SCHEMAS[kind])
    assert result.returncode != 0
    assert SCHEMA_REJECTION.search(result.stderr), result.stderr
    assert not SCHEMA_ERROR.search(result.stderr), result.stderr


def test_the_bundled_record_is_the_floor_of_every_other_one() -> None:
    assert decode_record(load(FLOOR.read_bytes(), "floor")) == Record(0, ())
