"""`--host-version codex=installed`: xchg asks the command of the caller for its version.

Each `codex` here is a script in a folder of the test, and `PATH` has no other folder. So no test can
start a host that this machine has.
"""

from __future__ import annotations

import json
import shlex
import subprocess
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg import installedhost
from xchg.cli import main
from xchg.hostcheck import bundled
from xchg.jsonvalue import load, obj

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import JsonObject

SOURCE = ROOT / "conformance/live/claude-default-file/input"


@pytest.fixture(autouse=True)
def tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "tools"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    return folder


def script(tools: Path, body: str, name: str = "codex") -> Path:
    path = tools / name
    _ = path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


class Cli:
    def __init__(self, capture: pytest.CaptureFixture[str], out: Path) -> None:
        self.capture = capture
        self.out = out

    def __call__(
        self, value: str, target: str = "codex", command: str = "convert"
    ) -> tuple[int, JsonObject]:
        start = ["--from", "claude"]
        if command == "project":
            assert main(["ingest", *start, "--source", str(SOURCE)]) == 0
            document = self.out.with_suffix(".ir.json")
            _ = document.write_text(self.capture.readouterr().out)
            start = ["--ir", str(document)]
        places = [*start, "--to", target, "--source", str(SOURCE)]
        code = main([command, *places, "--out", str(self.out), f"--host-version={value}"], bundled)
        seen = self.capture.readouterr()
        return code, obj(load((seen.err if code else seen.out).encode(), "outcome"), "outcome")


@pytest.fixture
def cli(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> Cli:
    return Cli(capsys, tmp_path / "out")


@pytest.mark.parametrize("command", ["convert", "project"])
@pytest.mark.parametrize(
    ("host", "output", "version"),
    [
        ("claude", "2.1.358 (Claude Code)", "2.1.358"),
        ("codex", "codex-cli 0.180.0", "0.180.0"),
        ("codex", "codex-cli 0.181.0-alpha.34", "0.181.0-alpha.34"),
        ("copilot", "GitHub Copilot CLI 1.0.129.\nOffline mode is on.", "1.0.129"),
    ],
)
def test_the_version_is_the_one_that_the_command_prints(  # noqa: PLR0913 - a case and two fixtures.
    command: str, host: str, output: str, version: str, tools: Path, cli: Cli
) -> None:
    _ = script(tools, f"[ \"$*\" = --version ] && printf '%s\\n' {shlex.quote(output)}", host)
    code, outcome = cli(f"{host}=installed", host, command)
    assert code == 0
    assert f'"host": "{host}", "version": "{version}"' in json.dumps(outcome["hosts"])


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (None, "codex is in no absolute folder of PATH"),
        ("echo broken >&2; exit 3", "exit code 3: broken"),
        ("echo nothing to say", "names no version: nothing to say"),
        ("echo codex-cli 0.180.0 on node 24.1.0", "more than one version: 0.180.0, 24.1.0"),
        ("echo 0.180.0-linux-x64", "0.180.0-linux-x64"),
        ("echo 0.180.0; sleep 60", "no answer after 1 seconds"),
    ],
)
def test_a_command_that_names_no_version_rejects(
    body: str | None, reason: str, tools: Path, cli: Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(installedhost, "SECONDS", 1)
    if body is not None:
        _ = script(tools, body.replace("sleep", "/bin/sleep"))
    code, outcome = cli("codex=installed")
    assert (code, outcome["code"]) == (1, "INSTALLED_VERSION_UNKNOWN")
    assert reason in str(outcome["message"])
    assert not cli.out.exists()


def test_a_file_that_cannot_start_rejects(tools: Path, cli: Cli) -> None:
    path = tools / "codex"
    _ = path.write_bytes(b"\x7fELF no program")
    path.chmod(0o755)
    code, outcome = cli("codex=installed")
    assert (code, outcome["code"]) == (1, "INSTALLED_VERSION_UNKNOWN")


def test_the_command_gets_no_credential_and_no_proxy(
    tools: Path, cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("GITHUB_TOKEN", "OPENAI_API_KEY", "HTTPS_PROXY", "ODD_NAME"):
        monkeypatch.setenv(name, "secret")
    seen = tmp_path / "seen"
    _ = script(tools, f"/usr/bin/env > {shlex.quote(str(seen))}; echo codex-cli 0.180.0")
    assert cli("codex=installed")[0] == 0
    assert "secret" not in seen.read_text()
    assert f"PATH={tools}" in seen.read_text().splitlines()


def test_a_command_in_the_working_directory_does_not_run(
    tools: Path, cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With `.` on `PATH`, a marketplace could bring its own `codex`."""
    started = tmp_path / "started"
    _ = script(tools, f"echo > {shlex.quote(str(started))}; echo codex-cli 0.180.0")
    monkeypatch.chdir(tools)
    monkeypatch.setenv("PATH", ".")
    code, outcome = cli("codex=installed")
    assert (code, outcome["code"]) == (1, "INSTALLED_VERSION_UNKNOWN")
    assert not started.exists()


@pytest.mark.parametrize(
    ("value", "target", "code"),
    [
        ("codex=installed", "claude", "HOST_VERSION_MISMATCH"),
        ("codex=0.180.0", "codex", None),
        ("pi=installed", "pi", "INVALID_HOST_VERSION"),
        ("amp=installed", "amp", "INVALID_HOST_VERSION"),
        ("codex=Installed", "codex", "INVALID_HOST_VERSION"),
    ],
)
def test_only_the_word_for_the_target_host_starts_a_command(  # noqa: PLR0913 - a case and two fixtures.
    value: str, target: str, code: str | None, tools: Path, cli: Cli, tmp_path: Path
) -> None:
    started = tmp_path / "started"
    for name in ("codex", "pi", "amp", "claude"):
        _ = script(tools, f"echo > {shlex.quote(str(started))}; echo 0.180.0", name)
    _, outcome = cli(value, target)
    assert outcome.get("code") == code
    assert not started.exists()


@pytest.mark.parametrize("path", [".:{tools}", ":{tools}", "{tools}:."])
def test_the_command_finds_no_program_in_the_working_directory(
    path: str, tools: Path, cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command of Codex starts `node` through `PATH`, and a marketplace could bring one."""
    market = tmp_path / "market"
    market.mkdir()
    started = tmp_path / "started"
    _ = script(market, f"echo > {shlex.quote(str(started))}; echo 9.9.9", "node")
    path_of_codex = script(tools, "")
    _ = path_of_codex.write_text("#!/usr/bin/env node\n")
    monkeypatch.chdir(market)
    monkeypatch.setenv("PATH", path.format(tools=tools))
    code, outcome = cli("codex=installed")
    assert (code, outcome["code"]) == (1, "INSTALLED_VERSION_UNKNOWN")
    assert not started.exists()


def test_a_version_file_in_the_working_directory_says_nothing(
    tools: Path, cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A version manager reads such a file where it starts."""
    _ = script(tools, "if [ -e .tool-versions ]; then echo 9.9.9; else echo 0.180.0; fi")
    _ = (tmp_path / ".tool-versions").write_text("codex 9.9.9\n")
    monkeypatch.chdir(tmp_path)
    assert '"version": "0.180.0"' in json.dumps(cli("codex=installed")[1]["hosts"])


@pytest.mark.parametrize("end", ["exit 0", "wait"])
def test_a_child_of_the_command_does_not_outlive_it(
    end: str, tools: Path, cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(installedhost, "SECONDS", 1)
    child = tmp_path / "child"
    _ = script(tools, f"echo 0.180.0; /bin/sleep 60 & echo $! > {shlex.quote(str(child))}; {end}")
    code, outcome = cli("codex=installed")
    assert (code, outcome["code"]) == (1, "INSTALLED_VERSION_UNKNOWN")
    found = subprocess.run(
        ["/bin/ps", "-o", "stat=", "-p", child.read_text().strip()],
        capture_output=True,
        text=True,
        check=False,
    )
    assert found.stdout.strip()[:1] in ("", "Z")
