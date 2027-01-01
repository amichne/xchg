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

FACT = "return FailureFact(FailedHook.ALLOWS, CLAUDE_FAILURE)"


def reported(tree: Path, row: str) -> list[tuple[str, str]]:
    """The rule and the line of each error when `failed_hook` has another row for Claude."""
    _ = shutil.copytree(ROOT / "src/xchg", tree / "xchg")
    module = tree / "xchg/hooktranslate.py"
    source = module.read_text(encoding="utf-8")
    assert source.count(FACT) == 1
    _ = module.write_text(source.replace(FACT, row), encoding="utf-8")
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
        ("return FailedHook.ALLOWS", ["reportReturnType"]),
    ],
    ids=["evidence", "fact-without-evidence", "bare-call"],
)
def test_a_row_type_checks_only_with_evidence(tmp_path: Path, row: str, rules: list[str]) -> None:
    assert reported(tmp_path, row) == [(rule, row) for rule in rules]
