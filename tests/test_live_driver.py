"""Every outcome of a host run, from small scripts that stand in for a binary.

The scripts only give the harness an exit code, a message, or silence. What a host does with a
plugin comes from the real binaries alone, in `bin/live`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.jsonvalue import Rejected, dumps
from xchglive.driver import (
    AccountNeeded,
    BinaryMissing,
    Failed,
    Outcome,
    Refused,
    Setup,
    TimedOut,
    Unfinished,
    WrongVersion,
    run_host,
)
from xchglive.hosts import driver_of
from xchglive.install import command, environment, read_versions
from xchglive.livecase import TextAnswer
from xchglive.observation import LiveHost

if TYPE_CHECKING:
    from pathlib import Path

VERSIONS = read_versions(ROOT / "conformance/live/versions.json")
TREES = {
    LiveHost.CLAUDE: ROOT / "conformance/live/claude-default-file/input",
    LiveHost.CODEX: ROOT / "conformance/live/codex-own-file/input",
    LiveHost.COPILOT: ROOT / "conformance/live/copilot-basic/input",
}


def outcome(host: LiveHost, script: str | None, tmp_path: Path, seconds: float = 20) -> Outcome:
    hosts, scratch = tmp_path / "hosts", tmp_path / "scratch"
    scratch.mkdir()
    binary = hosts / "node_modules/.bin" / host.value
    if script is not None:
        binary.parent.mkdir(parents=True)
        version = VERSIONS[host].version
        _ = binary.write_text(
            f'#!/bin/sh\nenv > "{tmp_path}/environment"\n'
            f'[ "$1" = --version ] && {{ echo "tool {version}"; exit; }}\n{script}\n'
        )
        binary.chmod(0o755)
    setup = Setup(hosts, scratch, "/usr/bin:/bin", seconds)
    found = run_host(driver_of(host), VERSIONS[host], setup, TREES[host], TextAnswer())
    assert list(scratch.iterdir()) == []
    return found


@pytest.mark.parametrize("host", LiveHost)
def test_a_missing_binary_is_named(host: LiveHost, tmp_path: Path) -> None:
    missing = tmp_path / "hosts/node_modules/.bin" / host.value
    assert outcome(host, None, tmp_path) == BinaryMissing(missing)


@pytest.mark.parametrize("host", LiveHost)
def test_another_version_stops_the_run(host: LiveHost, tmp_path: Path) -> None:
    binary = tmp_path / "hosts/node_modules/.bin" / host.value
    binary.parent.mkdir(parents=True)
    _ = binary.write_text("#!/bin/sh\necho tool 0.0.1.\n")
    binary.chmod(0o755)
    (tmp_path / "scratch").mkdir()
    setup = Setup(tmp_path / "hosts", tmp_path / "scratch", "/usr/bin:/bin", 20)
    found = run_host(driver_of(host), VERSIONS[host], setup, TREES[host], TextAnswer())
    assert found == WrongVersion(VERSIONS[host].version, "tool 0.0.1.")


@pytest.mark.parametrize("host", LiveHost)
def test_a_refused_plugin_keeps_the_message_of_the_host(host: LiveHost, tmp_path: Path) -> None:
    found = outcome(host, "echo 'bad manifest' >&2; exit 1", tmp_path)
    assert isinstance(found, Refused)
    assert "bad manifest" in found.message


@pytest.mark.parametrize(
    ("host", "message"),
    [
        (LiveHost.CLAUDE, "Not logged in · Please run /login"),
        (LiveHost.COPILOT, "To authenticate, you can use any of the following methods:"),
    ],
)
def test_a_host_that_wants_an_account_is_not_a_failure_of_the_plugin(
    host: LiveHost, message: str, tmp_path: Path
) -> None:
    script = f"[ \"$1\" = plugin ] && exit 0\necho '{message}' >&2; exit 1"
    found = outcome(host, script, tmp_path)
    assert isinstance(found, AccountNeeded)
    assert message in found.message


def test_a_host_that_hangs_times_out(tmp_path: Path) -> None:
    found = outcome(LiveHost.CLAUDE, "exec sleep 60", tmp_path, seconds=0.5)
    assert isinstance(found, TimedOut)


@pytest.mark.parametrize("host", [LiveHost.CLAUDE, LiveHost.COPILOT])
def test_a_session_that_fails_or_never_asks_the_model_is_no_observation(
    host: LiveHost, tmp_path: Path
) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    plugin = '[ "$1" = plugin ] && exit 0\n'
    assert isinstance(outcome(host, plugin + "exit 3", tmp_path / "a"), Failed)
    assert isinstance(outcome(host, plugin + "exit 0", tmp_path / "b"), Unfinished)


@pytest.mark.parametrize("host", LiveHost)
def test_no_variable_of_the_caller_reaches_a_host(
    host: LiveHost, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secrets = ("GH_TOKEN", "GITHUB_TOKEN", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "HTTPS_PROXY")
    for name in secrets:
        monkeypatch.setenv(name, "from-the-caller")
    _ = outcome(host, "exit 1", tmp_path)
    given = (tmp_path / "environment").read_text()
    assert "HOME=" in given
    assert "from-the-caller" not in given


def test_the_installer_names_exact_versions_and_passes_no_token() -> None:
    assert command("npm", VERSIONS, ROOT / "x")[-3:] == [
        "@anthropic-ai/claude-code@2.1.358",
        "@openai/codex@0.180.0",
        "@github/copilot@1.0.129",
    ]
    caller = {"PATH": "/bin", "GH_TOKEN": "secret", "NODE_EXTRA_CA_CERTS": "/ca.pem"}
    assert environment(caller, ROOT) == {
        "PATH": "/bin",
        "NODE_EXTRA_CA_CERTS": "/ca.pem",
        "HOME": str(ROOT),
    }


def test_a_versions_file_must_name_every_host_exactly(tmp_path: Path) -> None:
    path = tmp_path / "versions.json"
    _ = path.write_bytes(dumps({"claude": {"package": "p", "version": "1.0.0"}}))
    with pytest.raises(Rejected, match="codex"):
        _ = read_versions(path)
    row = {"package": "p", "version": "^1.0.0"}
    _ = path.write_bytes(dumps({host.value: dict(row) for host in LiveHost}))
    with pytest.raises(Rejected, match="exact version"):
        _ = read_versions(path)
