"""The documented command rewrites every generated file."""

from __future__ import annotations

import re
import shlex
import subprocess
import sys
from typing import TYPE_CHECKING

from support import ROOT

if TYPE_CHECKING:
    from pathlib import Path

VARIABLE = "XCHG_UPDATE_GOLDENS"
COMMAND = re.compile(rf"`{VARIABLE}=1 uv run pytest ([^`]+)`")
COLLECT = """
import sys
from pathlib import Path
import pytest

class Writers:
    def pytest_collection_finish(self, session):
        writers = [item.nodeid for item in session.items if "update" in item.fixturenames]
        Path(sys.argv[1]).write_text("\\n".join(writers))

raise SystemExit(pytest.main(["--collect-only", "-qq", *sys.argv[2:]], plugins=[Writers()]))
"""


def writers(report: Path, *selection: str) -> list[str]:
    """Every collected test that can rewrite a file, which is one with the `update` fixture."""
    result = subprocess.run(
        [sys.executable, "-c", COLLECT, str(report), "-p", "no:cacheprovider", *selection],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return report.read_text().splitlines()


def test_the_documented_command_selects_every_test_that_rewrites_a_file(tmp_path: Path) -> None:
    commands = COMMAND.findall((ROOT / "README.md").read_text())
    assert len(commands) == 1, "README.md does not give one command that rewrites the goldens"
    everything = writers(tmp_path / "all")
    assert everything, "no test has the `update` fixture"
    assert (
        sorted(set(everything) - set(writers(tmp_path / "some", *shlex.split(commands[0])))) == []
    )


def test_only_the_update_fixture_reads_the_variable() -> None:
    readers = {p.name for p in (ROOT / "tests").glob("**/*.py") if VARIABLE in p.read_text()}
    assert readers == {"conftest.py", "test_goldens.py"}
