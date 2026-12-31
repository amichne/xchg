"""The Python sidecar reader and the Pkl schema accept and reject the same documents."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from support import ROOT, pkl_check, pkl_eval, without_empty

from xchg import governs, skillfacts
from xchg.governs import Action, GovernedAction, Pattern
from xchg.jsonvalue import Rejected, load

if TYPE_CHECKING:
    from pathlib import Path

VALID = sorted((ROOT / "conformance/skill-facts/valid").glob("*.json"))
INVALID_DIR = ROOT / "conformance/skill-facts/invalid"
EXPECTED: dict[str, str] = json.loads((INVALID_DIR / "expected.json").read_bytes())
SCHEMA_REJECTION = re.compile(r"at xchg\.(SkillFacts|CheckSkillFacts|Check|Ir)\b")
PATTERNS = ROOT / "conformance/patterns.json"
TABLE = json.loads(PATTERNS.read_bytes())
ACCEPTED: list[dict[str, list[str]]] = TABLE["accepted"]
REJECTED: list[str] = [row["pattern"] for row in TABLE["rejected"]]


@pytest.mark.parametrize("document", VALID, ids=lambda p: p.name)
def test_python_reader_round_trips_valid_facts(document: Path) -> None:
    raw = load(document.read_bytes(), document.name)
    assert skillfacts.encode(skillfacts.decode(raw, document.name)) == raw


@pytest.mark.parametrize("document", VALID, ids=lambda p: p.name)
def test_pkl_schema_accepts_valid_facts_without_changing_them(document: Path) -> None:
    result = pkl_check(document, "CheckSkillFacts.pkl")
    assert result.returncode == 0, result.stderr
    assert without_empty(json.loads(result.stdout)) == without_empty(
        json.loads(document.read_bytes())
    )


def test_every_invalid_document_names_an_expected_code() -> None:
    assert sorted((*EXPECTED, "expected.json")) == sorted(p.name for p in INVALID_DIR.iterdir())


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_python_reader_rejects_invalid_facts_with_their_code_and_file(name: str) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = skillfacts.decode(load((INVALID_DIR / name).read_bytes(), name), name)
    assert rejection.value.code == EXPECTED[name]
    assert name in rejection.value.message


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_pkl_schema_rejects_invalid_facts_at_a_schema_location(name: str) -> None:
    result = pkl_check(INVALID_DIR / name, "CheckSkillFacts.pkl")
    assert result.returncode != 0
    assert SCHEMA_REJECTION.search(result.stderr), result.stderr


@pytest.mark.parametrize("row", ACCEPTED, ids=lambda row: row["pattern"])
def test_python_searches_a_portable_pattern(row: dict[str, list[str]]) -> None:
    pattern = Pattern(str(row["pattern"]), "test")
    assert [t for t in row["found"] if not pattern.found_in(t)] == []
    assert [t for t in row["absent"] if pattern.found_in(t)] == []


@pytest.mark.parametrize("source", REJECTED)
def test_python_rejects_a_pattern_outside_the_portable_subset(source: str) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = Pattern(source, "test")
    assert rejection.value.code == "INVALID_PATTERN"


def test_a_group_with_an_unbounded_repeat_is_rejected_before_any_search() -> None:
    """A backtracking search of this pair takes hours, so the pair runs in its own process."""
    program = f"""
from pathlib import Path
from xchg import skillfacts
from xchg.jsonvalue import load
path = Path({str(INVALID_DIR / "repeated-group.json")!r})
skillfacts.decode(load(path.read_bytes(), path.name), path.name)
"""
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    result = subprocess.run(
        [sys.executable, "-c", program],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert "is '(a+)+$', not in the portable subset" in result.stderr


def test_a_pattern_nested_too_deeply_to_compile_is_rejected() -> None:
    with pytest.raises(Rejected) as rejection:
        _ = Pattern("(" * 5000 + ")" * 5000, "test")
    assert rejection.value.code == "INVALID_PATTERN"


def test_a_governed_action_cannot_be_built_with_an_example_its_pattern_misses() -> None:
    with pytest.raises(Rejected) as rejection:
        _ = GovernedAction(Action.EDIT, Pattern(r"\.py$", "test"), "notes.md", "test")
    assert rejection.value.code == "EXAMPLE_MISMATCH"


def test_pkl_reads_the_pattern_table_the_same_way(tmp_path: Path) -> None:
    probe = tmp_path / "probe.pkl"
    _ = probe.write_text(PROBE.format(schema=(ROOT / "schema/Ir.pkl").as_uri()))
    result = pkl_eval(probe, "-f", "json", "-p", "input=" + PATTERNS.as_uri())
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "accepted": [r["pattern"] for r in ACCEPTED],
        "found": [t for r in ACCEPTED for t in r["found"]],
        "rejected": REJECTED,
        "absent": [t for r in ACCEPTED for t in r["absent"]],
        "grammar": governs.PORTABLE.pattern,
        "longest": governs.LONGEST,
        "printable": governs.PRINTABLE.pattern,
    }


PROBE = """
import "pkl:json"
import "{schema}"

local table = (new json.Parser {{}}).parse(read(read("prop:input"))) as Dynamic
local rows = table.accepted.toList()

accepted = rows.map((r) -> r.pattern).filter((p) -> p is Ir.Pattern)
found = rows.flatMap((r) -> r.found.toList().filter((t) -> t.contains(Ir.search(r.pattern))))
rejected = table.rejected.toList().map((r) -> r.pattern).filter((p) -> !(p is Ir.Pattern))
absent = rows.flatMap((r) -> r.absent.toList().filter((t) -> !t.contains(Ir.search(r.pattern))))
grammar = Ir.portable.pattern
longest = Ir.longest
printable = Ir.printable.pattern
"""
