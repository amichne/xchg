"""`bin/live` without binaries: it must fail by name and never pass."""

from __future__ import annotations

import os
import shutil
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchglive.cli import main
from xchglive.directory import Directory
from xchglive.install import read_versions
from xchglive.livecase import load_cases
from xchglive.observation import LiveHost

if TYPE_CHECKING:
    from pathlib import Path

CASES = Directory(ROOT / "conformance/live")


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
    targets = [target for case in load_cases(CASES) for target in case.targets]
    assert output.count("NOT_COMPARED") == len(targets)
    assert "BINARY_MISSING" in output
    assert "outcome=failed" in output


@pytest.mark.parametrize("wrong", [None, *LiveHost])
def test_an_install_checks_each_binary_and_hides_the_proxy_from_scripts(
    wrong: LiveHost | None,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A small script stands in for npm. It writes three binaries that print a version."""
    tools, target = tmp_path / "tools", tmp_path / "hosts"
    tools.mkdir()
    versions = {
        host.value: "0.0.1" if host is wrong else pin.version
        for host, pin in read_versions(ROOT / "conformance/live/versions.json").items()
    }
    binaries = "".join(
        f"printf '#!/bin/sh\\necho {version}\\n' > {host}; chmod +x {host}\n"
        for host, version in versions.items()
    )
    _ = (tools / "npm").write_text(
        f'#!/bin/sh\necho "$1 proxy=$HTTPS_PROXY" >> "{tmp_path}/calls"\n'
        f"mkdir -p {target}/node_modules/.bin && cd {target}/node_modules/.bin\n{binaries}"
    )
    _ = (tools / "node").write_text("#!/bin/sh\n")
    for name in ("npm", "node"):
        (tools / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin")
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@proxy")
    code = main(["--install", "--hosts", str(target)])
    printed = capsys.readouterr()
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls == ["install proxy=http://user:secret@proxy", "rebuild proxy="]
    if wrong is None:
        assert (code, printed.err) == (0, "")
        assert "outcome=installed" in printed.out
    else:
        assert code == 2
        assert f"INSTALL_UNVERIFIED {wrong}: WRONG_VERSION" in printed.err


def test_relative_directories_still_name_the_input_from_the_place_of_the_host(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host starts in its own directory. The stand-ins refuse a marketplace that is not there."""
    binaries = tmp_path / "hosts/node_modules/.bin"
    binaries.mkdir(parents=True)
    for host, pin in read_versions(ROOT / "conformance/live/versions.json").items():
        _ = (binaries / host).write_text(
            f'#!/bin/sh\n[ "$1" = --version ] && echo {pin.version}\n'
            '[ "$2" = marketplace ] && { [ -d "$4" ] || { echo "no directory $4"; exit 1; }; }\nexit 0\n'
        )
        (binaries / host).chmod(0o755)
    (tmp_path / "cases").symlink_to(ROOT / "conformance/live")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(shutil, "which", "/usr/bin/{}".format)
    assert main(["--cases", "cases", "--hosts", "hosts"]) == 1
    output = capsys.readouterr().out
    assert "no directory" not in output
    assert "BINARY_MISSING" not in output
    assert "UNFINISHED" in output


def test_cases_that_are_not_there_reject(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--cases", str(tmp_path / "none"), "--hosts", str(tmp_path)]) == 2
    assert "NO_DIRECTORY" in capsys.readouterr().err
