"""Every outcome of a host run, from small scripts that stand in for a binary.

The scripts only give the harness an exit code, a message, or silence. What a host does with a
plugin comes from the real binaries alone, in `bin/live`.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.hostrecord import LiveHost, Version
from xchg.jsonvalue import Rejected, dumps
from xchglive.directory import Directory
from xchglive.driver import (
    AccountNeeded,
    BinaryMissing,
    Failed,
    ForeignKey,
    Outcome,
    Ran,
    Refused,
    Setup,
    TimedOut,
    Unfinished,
    WrongVersion,
    run_host,
)
from xchglive.hosts import driver_of
from xchglive.install import (
    Pin,
    Release,
    command,
    installs,
    read_versions,
    registry_environment,
    script_environment,
    select,
)
from xchglive.livecase import FileWrite, TextAnswer
from xchglive.provider import KEY
from xchglive.runhost import RUN_HOSTS, RunHost, UnrecordedHost
from xchglive.version import EveryPin, Named

if TYPE_CHECKING:
    from pathlib import Path

    from xchglive.livecase import Session

VERSIONS = read_versions(ROOT / "conformance/live/versions.json")
TREES = {
    LiveHost.CLAUDE: Directory(ROOT / "conformance/live/claude-default-file/input"),
    LiveHost.CODEX: Directory(ROOT / "conformance/live/codex-own-file/input"),
    LiveHost.COPILOT: Directory(ROOT / "conformance/live/copilot-basic/input"),
    UnrecordedHost.PI: Directory(ROOT / "conformance/cases/claude-hooks-to-pi/expected/pi"),
}


def outcome(
    host: RunHost,
    script: str | None,
    tmp_path: Path,
    seconds: float = 20,
    session: Session | None = None,
) -> Outcome:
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
    setup = Setup(scratch, "/usr/bin:/bin", seconds)
    found = run_host(
        driver_of(host),
        Release(VERSIONS[host], hosts),
        setup,
        TREES[host],
        session or TextAnswer(),
    )
    assert list(scratch.iterdir()) == []
    return found


@pytest.mark.parametrize("host", RUN_HOSTS)
def test_a_missing_binary_is_named(host: RunHost, tmp_path: Path) -> None:
    missing = tmp_path / "hosts/node_modules/.bin" / host.value
    assert outcome(host, None, tmp_path) == BinaryMissing(missing)


@pytest.mark.parametrize("host", RUN_HOSTS)
def test_another_version_stops_the_run(host: RunHost, tmp_path: Path) -> None:
    binary = tmp_path / "hosts/node_modules/.bin" / host.value
    binary.parent.mkdir(parents=True)
    _ = binary.write_text("#!/bin/sh\necho tool 0.0.1.\n")
    binary.chmod(0o755)
    (tmp_path / "scratch").mkdir()
    setup = Setup(tmp_path / "scratch", "/usr/bin:/bin", 20)
    release = Release(VERSIONS[host], tmp_path / "hosts")
    found = run_host(driver_of(host), release, setup, TREES[host], TextAnswer())
    assert found == WrongVersion(VERSIONS[host].version, "tool 0.0.1.")


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("tool {0}", Refused),
        ("{0} (Tool)", Refused),
        ("Tool {0}.\\nRun update", Refused),
        ("tool 0.0.1, and {0} is there", WrongVersion),
        ("tool {0}, and 0.0.1 is there", WrongVersion),
        ("tool {0} {0}", WrongVersion),
        ("tool {0}+build", WrongVersion),
        ("tool {0}.1", WrongVersion),
        ("tool {0}-dev-1", WrongVersion),
        ("tool", WrongVersion),
        ("tool {0}'; exit 3; '", Failed),
    ],
)
def test_a_binary_says_one_version_and_ends_without_an_error(
    said: str, expected: type[Outcome], tmp_path: Path
) -> None:
    """`Refused` comes from the next step, so the version passed."""
    binary = tmp_path / "hosts/node_modules/.bin/codex"
    binary.parent.mkdir(parents=True)
    text = said.format(VERSIONS[LiveHost.CODEX].version)
    _ = binary.write_text(
        f"#!/bin/sh\n[ \"$1\" = --version ] && {{ printf '{text}'; exit; }}\nexit 1\n"
    )
    binary.chmod(0o755)
    (tmp_path / "scratch").mkdir()
    release = Release(VERSIONS[LiveHost.CODEX], tmp_path / "hosts")
    setup = Setup(tmp_path / "scratch", "/usr/bin:/bin", 20)
    tree = TREES[LiveHost.CODEX]
    found = run_host(driver_of(LiveHost.CODEX), release, setup, tree, TextAnswer())
    assert isinstance(found, expected)


@pytest.mark.parametrize("host", RUN_HOSTS)
def test_a_refused_plugin_keeps_the_message_of_the_host(host: RunHost, tmp_path: Path) -> None:
    found = outcome(host, "echo 'bad manifest' >&2; exit 1", tmp_path)
    assert isinstance(found, Refused)
    assert "bad manifest" in found.message


@pytest.mark.parametrize(
    ("host", "message"),
    [
        (LiveHost.CLAUDE, "Not logged in · Please run /login"),
        (LiveHost.COPILOT, "To authenticate, you can use any of the following methods:"),
        (UnrecordedHost.PI, "Use /login to log into a provider via OAuth or API key. See:"),
    ],
)
def test_a_host_that_wants_an_account_is_not_a_failure_of_the_plugin(
    host: RunHost, message: str, tmp_path: Path
) -> None:
    script = f"case $1 in plugin | install) exit 0 ;; esac\necho '{message}' >&2; exit 1"
    found = outcome(host, script, tmp_path)
    assert isinstance(found, AccountNeeded)
    assert message in found.message


def test_a_host_that_hangs_times_out(tmp_path: Path) -> None:
    found = outcome(LiveHost.CLAUDE, "exec sleep 60", tmp_path, seconds=0.5)
    assert isinstance(found, TimedOut)


@pytest.mark.parametrize("host", [LiveHost.CLAUDE, LiveHost.COPILOT, UnrecordedHost.PI])
def test_a_session_that_fails_or_never_asks_the_model_is_no_observation(
    host: RunHost, tmp_path: Path
) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    plugin = "case $1 in plugin | install) exit 0 ;; esac\n"
    assert isinstance(outcome(host, plugin + "exit 3", tmp_path / "a"), Failed)
    assert isinstance(outcome(host, plugin + "exit 0", tmp_path / "b"), Unfinished)


@pytest.mark.parametrize("host", RUN_HOSTS)
def test_no_variable_of_the_caller_reaches_a_host(
    host: RunHost, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secrets = ("GH_TOKEN", "GITHUB_TOKEN", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "HTTPS_PROXY")
    for name in secrets:
        monkeypatch.setenv(name, "from-the-caller")
    _ = outcome(host, "exit 1", tmp_path)
    given = (tmp_path / "environment").read_text()
    assert "HOME=" in given
    assert "from-the-caller" not in given


def test_the_installer_names_exact_versions_and_runs_no_script() -> None:
    install = command("npm", VERSIONS, ROOT / "x")
    assert "--ignore-scripts" in install
    assert "--allow-git=none" in install
    assert install[-4:] == [
        "@anthropic-ai/claude-code@2.1.358",
        "@openai/codex@0.180.0",
        "@github/copilot@1.0.129",
        "@earendil-works/pi-coding-agent@1.12.0",
    ]


def test_each_version_of_a_host_has_its_own_place_and_the_pins_keep_theirs(tmp_path: Path) -> None:
    def place(version: str) -> Path:
        release = select(VERSIONS, Named({LiveHost.CODEX: Version(version)}), tmp_path)[
            LiveHost.CODEX
        ]
        return release.binary(LiveHost.CODEX)

    pinned = tmp_path / "node_modules/.bin/codex"
    newer = tmp_path / "codex/0.181.0/node_modules/.bin/codex"
    assert [place("0.181.0"), place("0.182.0")] == [
        newer,
        tmp_path / "codex/0.182.0/node_modules/.bin/codex",
    ]
    assert place(VERSIONS[LiveHost.CODEX].version.text) == pinned
    assert select(VERSIONS, EveryPin(), tmp_path)[LiveHost.CODEX].binary(LiveHost.CODEX) == pinned


def test_one_download_fills_one_place(tmp_path: Path) -> None:
    pins = installs(select(VERSIONS, EveryPin(), tmp_path))
    assert [(item.folder, item.pins) for item in pins] == [(tmp_path, VERSIONS)]
    asked = Named({LiveHost.CODEX: Version("0.181.0"), LiveHost.COPILOT: Version("1.0.130-23")})
    assert [(item.folder, item.pins) for item in installs(select(VERSIONS, asked, tmp_path))] == [
        (
            tmp_path / "codex/0.181.0",
            {LiveHost.CODEX: Pin("@openai/codex", Version("0.181.0"))},
        ),
        (
            tmp_path / "copilot/1.0.130-23",
            {LiveHost.COPILOT: Pin("@github/copilot", Version("1.0.130-23"))},
        ),
    ]


def test_npm_gets_the_way_to_the_registry_and_an_install_script_does_not() -> None:
    caller = {
        "PATH": "/bin",
        "GH_TOKEN": "secret",
        "HTTPS_PROXY": "http://user:secret@proxy",
        "NODE_EXTRA_CA_CERTS": "/ca.pem",
    }
    assert registry_environment(caller, ROOT) == {
        "PATH": "/bin",
        "HTTPS_PROXY": "http://user:secret@proxy",
        "NODE_EXTRA_CA_CERTS": "/ca.pem",
        "HOME": str(ROOT),
    }
    assert script_environment(caller, ROOT) == {"PATH": "/bin", "HOME": str(ROOT)}


def test_a_versions_file_must_name_every_host_exactly(tmp_path: Path) -> None:
    path = tmp_path / "versions.json"
    _ = path.write_bytes(dumps({"claude": {"package": "p", "version": "1.0.0"}}))
    with pytest.raises(Rejected, match="codex"):
        _ = read_versions(path)
    row = {"package": "p", "version": "^1.0.0"}
    _ = path.write_bytes(dumps({host.value: dict(row) for host in RUN_HOSTS}))
    with pytest.raises(Rejected, match="exact version"):
        _ = read_versions(path)


def alive(pid: int) -> bool:
    """A killed process that its new parent has not read yet is a zombie, and it runs nothing."""
    shown = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, check=False)
    return shown.stdout.strip()[:1] not in (b"", b"Z")


@pytest.mark.parametrize(
    ("server", "expected"),
    [
        ("""echo '{"id": 1, "error": {"message": "no"}}'""", Failed),
        ("echo 'not json'", Failed),
        ("""echo '{"id": 1, "result": []}'""", Failed),
        ("""echo '{"id": 1, "result": {}}'; echo '{"id": 2, "result": {"data": 1}}'""", Failed),
        ("", TimedOut),
    ],
    ids=["error", "no JSON", "no object", "another shape", "silence"],
)
def test_an_app_server_that_answers_badly_ends_the_run_and_leaves_no_process(
    server: str, expected: type[Outcome], tmp_path: Path
) -> None:
    script = (
        '[ "$1" = plugin ] && exit 0\n'
        f'sleep 60 &\necho $! > "{tmp_path}/child"\necho $$ > "{tmp_path}/pid"\n{server}\nwait'
    )
    found = outcome(LiveHost.CODEX, script, tmp_path, seconds=1)
    left = [name for name in ("pid", "child") if alive(int((tmp_path / name).read_text()))]
    for name in left:
        os.kill(int((tmp_path / name).read_text()), signal.SIGKILL)
    assert left == []
    assert isinstance(found, expected)


def test_a_foreign_key_outranks_the_outcome_of_the_command_that_sent_it(tmp_path: Path) -> None:
    script = (
        f'exec "{sys.executable}" -c "import os, urllib.request as r; '
        "r.urlopen(r.Request(os.environ['ANTHROPIC_BASE_URL'] + '/v1/models', "
        "headers={'x-api-key': 'another'}))\""
    )
    assert outcome(LiveHost.CLAUDE, script, tmp_path) == ForeignKey()


@pytest.mark.parametrize(("make", "expected"), [("", Failed), ("touch written.txt; ", Ran)])
def test_a_file_tool_that_made_no_file_is_no_observation(
    make: str, expected: type[Failed | Ran], tmp_path: Path
) -> None:
    """The host sends the result of the tool, and it names an error that only the model reads."""
    result = {"type": "tool_result", "tool_use_id": "toolu_0", "content": "refused"}
    body = {"model": "m", "messages": [{"role": "user", "content": [result]}]}
    _ = (tmp_path / "ask.py").write_text(
        "import os, urllib.request as r\n"
        "url = os.environ['ANTHROPIC_BASE_URL'] + '/v1/messages'\n"
        f"r.urlopen(r.Request(url, {json.dumps(body).encode()!r}, {{'x-api-key': {KEY!r}}}))\n"
    )
    script = f'[ "$1" = plugin ] && exit 0\n{make}exec "{sys.executable}" "{tmp_path}/ask.py"'
    assert isinstance(outcome(LiveHost.CLAUDE, script, tmp_path, session=FileWrite()), expected)


def test_pi_runs_in_the_mode_that_reports_a_failed_answer() -> None:
    """Pi exits with 0 after a failed last answer when a session names the JSON mode."""
    session = driver_of(UnrecordedHost.PI).session("Say ok")
    assert session[-2:] == ("-p", "Say ok")
    assert "--mode" not in session
