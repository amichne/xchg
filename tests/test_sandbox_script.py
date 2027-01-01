"""The text of the sandbox script and of the workflow that calls it, and the arguments it refuses.

No sandbox starts here: that needs root. The `live` workflow starts one for each of its modes.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "src/sandbox.sh"
WORKFLOW = (ROOT / ".github/workflows/live.yml").read_text()


def _steps() -> dict[str, str]:
    """The text of each named step, with its continued lines joined and without comment lines."""
    _, *parts = re.split(r"^      - ", WORKFLOW, flags=re.MULTILINE)
    steps: dict[str, str] = {}
    for part in parts:
        lines = [line for line in part.splitlines() if not line.lstrip().startswith("#")]
        joined = re.sub(r"\\\n\s*", "", "\n".join(lines))
        steps[lines[0].removeprefix("name: ")] = joined
    return steps


def _calls(word: str) -> list[str]:
    return [
        line.strip() for step in _steps().values() for line in step.splitlines() if word in line
    ]


def _sandbox(mode: str, command: str) -> str:
    return (
        'sudo sh src/sandbox.sh "$GITHUB_WORKSPACE" "$XCHG_LIVE_HOSTS" "$RUNNER_TEMP/xchg-python" '
        f'"$PATH" xchg-live {mode} {command}'
    )


def _refused(*arguments: str) -> tuple[int, str]:
    ended = subprocess.run(
        ["sh", str(SCRIPT), *arguments], capture_output=True, text=True, check=False
    )
    return ended.returncode, ended.stderr.strip()


def test_the_script_alone_builds_the_sandbox() -> None:
    script = SCRIPT.read_text()
    for word in ("unshare", "setpriv", "mount", "nsenter", "sandboxprobe"):
        assert word not in WORKFLOW
    for word in ("--net", "--mount", "--ipc", "--pid", "--fork", "setpriv", "sandboxprobe.py"):
        assert word in script


def test_every_command_that_starts_host_code_is_in_the_sandbox() -> None:
    # The download runs `npm --ignore-scripts` and no binary, and `--help` reads no host.
    python = (
        'env -i HOME="$RUNNER_TEMP/xchg-python-home" PATH="$PATH" '
        'UV_PYTHON_INSTALL_DIR="$RUNNER_TEMP/xchg-python" bin/live --help'
    )
    assert sorted(line.removeprefix("run: ") for line in _calls("bin/live")) == sorted(
        [
            "bin/live --install download",
            python,
            _sandbox("prepare", "bin/live --install prepare"),
            _sandbox("run", "bin/live"),
        ]
    )


def test_a_cache_hit_skips_both_install_steps() -> None:
    steps = _steps()
    installs = [name for name, text in steps.items() if "--install" in text]
    assert len(installs) == 2
    for name, text in steps.items():
        assert ("if: steps.hosts.outputs.cache-hit != 'true'" in text) is (name in installs)


def test_hosts_from_another_sandbox_are_not_restored() -> None:
    (key,) = _calls("key: live-hosts-")
    assert "'src/sandbox.sh'" in key


def test_a_mount_that_stays_writable_stops_the_script() -> None:
    script = SCRIPT.read_text()
    (loop,) = re.findall(r"case \"\$target\" in\n(.*?)esac", script, flags=re.DOTALL)
    assert [line.strip() for line in loop.splitlines() if line.strip()] == [
        "/proc | /proc/sys/fs/binfmt_misc) ;;",
        '*) mount -o remount,bind,ro "$target" || stop "NOT_READ_ONLY $target" ;;',
    ]


def test_every_new_mount_for_the_command_has_both_flags() -> None:
    mounts = re.findall(
        r"^.*mount (?:-t tmpfs|-o remount\S* \"\$PLACE/hosts|-o remount\S* /run).*$",
        SCRIPT.read_text(),
        flags=re.MULTILINE,
    )
    assert len(mounts) == 7
    assert [line for line in mounts if "nosuid,nodev" not in line] == []


def test_the_shell_reads_the_script() -> None:
    _ = subprocess.run(["sh", "-n", str(SCRIPT)], check=True)


@pytest.mark.parametrize(
    ("count", "name"),
    enumerate(("CHECKOUT", "HOSTS", "PYTHON", "PATH", "USER", "MODE", "COMMAND")),
)
def test_a_missing_argument_has_a_name(count: int, name: str) -> None:
    folder = str(ROOT)
    given = (folder, folder, folder, "/usr/bin:/bin", "nobody", "run")[:count]
    expected = (2, f"sandbox: outcome=ARGUMENT_MISSING {name}")
    assert _refused(*given) == expected
    if count < 6:
        assert _refused(*given, "") == expected


@pytest.mark.parametrize(
    ("position", "value", "said"),
    [
        (0, "/no-such-directory", "NO_DIRECTORY CHECKOUT /no-such-directory"),
        (1, "/no-such-directory", "NO_DIRECTORY HOSTS /no-such-directory"),
        (1, "relative", "NO_DIRECTORY HOSTS relative"),
        (2, "/no-such-directory", "NO_DIRECTORY PYTHON /no-such-directory"),
        (4, "no-such-user", "UNPRIVILEGED_USER_NEEDED no-such-user"),
        (4, "root", "UNPRIVILEGED_USER_NEEDED root"),
        (5, "write", "UNKNOWN_MODE write"),
        (5, "RUN", "UNKNOWN_MODE RUN"),
    ],
)
def test_a_wrong_argument_starts_nothing(position: int, value: str, said: str) -> None:
    folder = str(ROOT)
    arguments = [folder, folder, folder, "/usr/bin:/bin", "nobody", "run", "false"]
    arguments[position] = value
    assert _refused(*arguments) == (2, f"sandbox: outcome={said}")
