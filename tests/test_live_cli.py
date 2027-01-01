"""`bin/live` without binaries: it must fail by name and never pass."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from support import ROOT

from xchglive.cli import main
from xchglive.livecase import load_cases

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_without_a_directory_it_says_how_to_name_one(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("XCHG_LIVE_HOSTS", raising=False)
    assert main([]) == 2
    error = capsys.readouterr().err
    assert "HOSTS_MISSING" in error
    assert "--hosts or in XCHG_LIVE_HOSTS" in error


def test_without_node_it_names_the_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert main(["--hosts", str(tmp_path)]) == 2
    assert "TOOL_MISSING node" in capsys.readouterr().err


def test_a_host_without_a_binary_fails_its_case_and_each_comparison(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def found(name: str) -> str:
        return f"/usr/bin/{name}"

    monkeypatch.setattr(shutil, "which", found)
    assert main(["--hosts", str(tmp_path)]) == 1
    output = capsys.readouterr().out
    targets = [target for case in load_cases(ROOT / "conformance/live") for target in case.targets]
    assert output.count("NOT_COMPARED") == len(targets)
    assert "BINARY_MISSING" in output
    assert "outcome=failed" in output
