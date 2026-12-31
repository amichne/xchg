"""The Python sidecar reader and the Pkl schema accept and reject the same documents."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from nodejs_wheel import node
from patternsample import sample
from support import ROOT, pkl_check, pkl_eval, without_empty

from xchg import governs, skillfacts
from xchg.governs import Action, GovernedAction, Pattern
from xchg.jsonvalue import Rejected, load

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

VALID = sorted((ROOT / "conformance/skill-facts/valid").glob("*.json"))
INVALID_DIR = ROOT / "conformance/skill-facts/invalid"
EXPECTED: dict[str, str] = json.loads((INVALID_DIR / "expected.json").read_bytes())
SCHEMA_REJECTION = re.compile(r"at xchg\.(SkillFacts|CheckSkillFacts|Check|Ir)\b")
PATTERNS = ROOT / "conformance/patterns.json"
REJECTED: list[str] = [row["pattern"] for row in json.loads(PATTERNS.read_bytes())["rejected"]]
ENGINES = ROOT / "tests/engines"
GRAMMAR = {
    "portable": governs.PORTABLE.pattern,
    "token": governs.TOKEN.pattern,
    "unbounded": governs.UNBOUNDED.pattern,
    "variable": governs.VARIABLE.pattern,
    "limits": governs.LIMITS,
    "longest": governs.LONGEST,
}
"""What decides that a pattern is in the subset, for an engine that reads it from here."""


@pytest.fixture(params=["reviewed", "generated"])
def table(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    """A table of patterns: the one that a port must pass, and a larger generated one."""
    if request.param == "reviewed":
        return PATTERNS
    path = tmp_path / "sample.json"
    _ = path.write_text(json.dumps(sample(1500)))
    return path


def reading(table: Path) -> dict[str, list[str]]:
    """What every engine must answer for a table. An empty list would prove nothing."""
    rows = json.loads(table.read_bytes())
    answers: dict[str, list[str]] = {
        "accepted": [row["pattern"] for row in rows["accepted"]],
        "found": [text for row in rows["accepted"] for text in row["found"]],
        "rejected": [row["pattern"] for row in rows["rejected"]],
        "absent": [text for row in rows["accepted"] for text in row["absent"]],
    }
    assert [name for name, cases in answers.items() if not cases] == []
    return answers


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


def test_xchg_searches_a_table_like_the_python_engine(table: Path) -> None:
    """xchg has its own search, so `re` is one more engine that it must agree with."""
    answers = reading(table)
    for search in (_own, _engine):
        found: list[str] = []
        absent: list[str] = []
        for row in json.loads(table.read_bytes())["accepted"]:
            finds = search(row["pattern"])
            found += [text for text in row["found"] if finds(text)]
            absent += [text for text in row["absent"] if not finds(text)]
        assert (found, absent) == (answers["found"], answers["absent"]), search


def _own(source: str) -> Callable[[str], object]:
    return Pattern(source, "test").found_in


def _engine(source: str) -> Callable[[str], object]:
    return re.compile(source, re.ASCII).search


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


def test_neither_a_pattern_nor_an_action_can_be_built_empty() -> None:
    anything = Pattern("a*", "test")
    for build in (
        lambda: Pattern("", "test"),
        lambda: GovernedAction(Action.EDIT, anything, "", "test"),
    ):
        with pytest.raises(Rejected) as rejection:
            _ = build()
        assert rejection.value.code == "INVALID_SHAPE"


def test_a_governed_action_cannot_be_built_with_an_example_its_pattern_misses() -> None:
    with pytest.raises(Rejected) as rejection:
        _ = GovernedAction(Action.EDIT, Pattern(r"\.py$", "test"), "notes.md", "test")
    assert rejection.value.code == "EXAMPLE_MISMATCH"


def test_pkl_reads_a_pattern_table_the_same_way(table: Path, tmp_path: Path) -> None:
    probe = tmp_path / "probe.pkl"
    _ = probe.write_text(PROBE.format(schema=(ROOT / "schema/Ir.pkl").as_uri()))
    result = pkl_eval(probe, "-f", "json", "-p", "input=" + table.as_uri())
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        **reading(table),
        "grammar": GRAMMAR,
        "printable": governs.PRINTABLE.pattern,
        "costs": [governs.cost(pattern) for pattern in reading(table)["accepted"]],
    }


def test_javascript_reads_a_pattern_table_the_same_way(table: Path) -> None:
    """Node is the one that uv.lock pins for pyright, so its version is exact everywhere."""
    result = node(
        [str(ENGINES / "patterns.mjs"), str(table), json.dumps(GRAMMAR)],
        return_completed_process=True,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == reading(table)


@pytest.mark.skipif(
    shutil.which("go") is None and "CI" not in os.environ, reason="Go is not on PATH"
)
def test_go_searches_the_accepted_patterns_the_same_way(table: Path) -> None:
    """A CI run without Go fails here, so it cannot pass with this engine unproven."""
    result = subprocess.run(
        ["go", "run", str(ENGINES / "patterns.go"), str(table)],
        env={**os.environ, "GOTOOLCHAIN": "local", "GOWORK": "off", "GOFLAGS": ""},
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {k: v for k, v in reading(table).items() if k != "rejected"}


PROBE = """
import "pkl:json"
import "{schema}"

local table = (new json.Parser {{}}).parse(read(read("prop:input"))) as Dynamic
local rows = table.accepted.toList()

accepted = rows.map((r) -> r.pattern).filter((p) -> p is Ir.Pattern)
found = rows.flatMap((r) -> r.found.toList().filter((t) -> t.contains(Ir.search(r.pattern))))
rejected = table.rejected.toList().map((r) -> r.pattern).filter((p) -> !(p is Ir.Pattern))
absent = rows.flatMap((r) -> r.absent.toList().filter((t) -> !t.contains(Ir.search(r.pattern))))
grammar = new Mapping {{
  ["portable"] = Ir.portable.pattern
  ["token"] = Ir.token.pattern
  ["unbounded"] = Ir.unbounded.pattern
  ["variable"] = Ir.variable.pattern
  ["limits"] = Ir.limits
  ["longest"] = Ir.longest
}}
costs = rows.map((r) -> Ir.cost(r.pattern))
printable = Ir.printable.pattern
"""
