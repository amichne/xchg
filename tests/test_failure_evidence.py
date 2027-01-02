"""The type checker refuses a fact about a failed hook that has no evidence."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.jsonvalue import array, load, obj, string

if TYPE_CHECKING:
    from pathlib import Path

FACT = "return FailureFact(FailedHook.ALLOWS, (CLAUDE_FAILURE, runs))"
MEASURED = "return FailureFact(FailedHook.ALLOWS, (Measured({}),))"


def reported(tree: Path, old: str, new: str) -> list[tuple[str, str]]:
    """The rule and the line of each error when the module has another text in one place."""
    _ = shutil.copytree(ROOT / "src/xchg", tree / "xchg")
    module = tree / "xchg/hooktranslate.py"
    source = module.read_text(encoding="utf-8")
    assert source.count(old) == 1
    _ = module.write_text(source.replace(old, new), encoding="utf-8")
    config = {"include": ["xchg/hooktranslate.py"], "typeCheckingMode": "strict"}
    _ = (tree / "pyrightconfig.json").write_text(json.dumps(config))
    result = subprocess.run(
        [sys.executable, "-m", "pyright", "--project", str(tree), "--outputjson"],
        capture_output=True,
        check=False,
        env={**os.environ, "PYRIGHT_PYTHON_IGNORE_WARNINGS": "1"},
    )
    report = obj(load(result.stdout, "pyright"), "pyright")
    assert obj(report["summary"], "summary")["filesAnalyzed"] == 1
    lines = module.read_text(encoding="utf-8").splitlines()
    found: list[tuple[str, str]] = []
    for item in array(report["generalDiagnostics"], "diagnostics"):
        error = obj(item, "diagnostic")
        line = obj(obj(error["range"], "range")["start"], "start")["line"]
        assert isinstance(line, int)
        found.append((string(error["rule"], "rule"), lines[line].strip()))
    return found


@pytest.mark.parametrize(
    ("row", "rules"),
    [
        (FACT, []),
        ("return FailureFact(FailedHook.ALLOWS)", ["reportCallIssue"]),
        ("return FailureFact(FailedHook.ALLOWS, ())", ["reportArgumentType"]),
        ("return FailedHook.ALLOWS", ["reportReturnType"]),
        (MEASURED.format('("a",), measured'), []),
        (MEASURED.format("(), measured"), ["reportArgumentType"]),
        (MEASURED.format('("a",)'), ["reportCallIssue"]),
    ],
    ids=[
        "evidence",
        "fact-without-evidence",
        "no-evidence-in-the-tuple",
        "bare-call",
        "measured",
        "measured-without-a-case",
        "measured-without-the-ways",
    ],
)
def test_a_row_type_checks_only_with_evidence(tmp_path: Path, row: str, rules: list[str]) -> None:
    assert reported(tmp_path, FACT, row) == [(rule, row) for rule in rules]


def test_new_measured_ways_do_not_type_check_before_their_overlap_is_stated(tmp_path: Path) -> None:
    ways = (
        "    EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL = "
        '("EXIT_1", "COMMAND_ABSENT", "TIMED_OUT", "SIGNAL")\n'
    )
    errors = reported(tmp_path, ways, f'{ways}    EXIT_3 = ("EXIT_3",)\n')
    for match in (
        "_covered(read), _covered(written)",
        "_covered_by(evidence)",
        "_ways(read, written)",
    ):
        assert ("reportMatchNotExhaustive", f"match {match}:") in errors
