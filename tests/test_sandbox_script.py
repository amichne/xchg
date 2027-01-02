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
    assert "'src/sandbox.sh', 'src/sandboxkeys.py'" in key


def _read_only(folder: Path, mount: str, findmnt: str) -> tuple[int, str, str]:
    """Run the function of the script that makes every mount read-only, with stubs as its tools."""
    (function,) = re.findall(
        r"^every_mount_read_only\(\) \{\n.*?^\}\n",
        SCRIPT.read_text(),
        flags=re.MULTILINE | re.DOTALL,
    )
    (stop,) = re.findall(
        r"^stop\(\) \{\n.*?^\}\n", SCRIPT.read_text(), flags=re.MULTILINE | re.DOTALL
    )
    for name, body in (("mount", mount), ("findmnt", findmnt)):
        _ = (folder / name).write_text(f"#!/bin/sh\n{body}\n")
        (folder / name).chmod(0o755)
    ended = subprocess.run(
        ["/bin/sh", "-euc", f"{stop}{function}every_mount_read_only\necho went-on"],
        env={"PATH": str(folder)},
        capture_output=True,
        text=True,
        check=False,
    )
    return ended.returncode, ended.stdout, ended.stderr


TARGETS = "printf '%s\\n' / /proc /proc/sys/fs/binfmt_misc /opt /usr"


def test_a_mount_that_stays_writable_stops_the_script(tmp_path: Path) -> None:
    ended = _read_only(tmp_path, '[ "$4" != /opt ]', TARGETS)
    assert ended == (2, "", "sandbox: outcome=NOT_READ_ONLY /opt\n")


def test_every_mount_but_the_old_proc_becomes_read_only(tmp_path: Path) -> None:
    code, out, _ = _read_only(tmp_path, 'echo "$*"', TARGETS)
    # Without `-n`, `mount` notes an option such as the `x-gdu.hide` of a snap in /run/mount, and that
    # fails when /run is read-only already.
    options = "-n -o remount,bind,ro"
    assert (code, out) == (0, f"{options} /\n{options} /opt\n{options} /usr\nwent-on\n")


def test_a_list_of_mounts_that_fails_stops_the_script(tmp_path: Path) -> None:
    code, out, _ = _read_only(tmp_path, "true", "exit 1")
    assert (code, out) == (1, "")


def test_what_a_host_writes_cannot_take_all_memory() -> None:
    mounts = re.findall(
        r"mount -t tmpfs[^&]*?/(?:home\"|tmp|dev/shm)$", SCRIPT.read_text(), re.MULTILINE
    )
    assert len(mounts) == 3
    assert [each for each in mounts if "size=25%" not in each] == []


def test_the_hosts_and_each_new_tmpfs_have_both_flags() -> None:
    mounts = re.findall(
        r"^.*mount (?:-t tmpfs|-o remount\S* \"\$PLACE/hosts|-o remount\S* /run).*$",
        SCRIPT.read_text(),
        flags=re.MULTILINE,
    )
    assert len(mounts) == 7
    assert [line for line in mounts if "nosuid,nodev" not in line] == []


def test_only_the_command_writes_to_standard_output() -> None:
    """A caller reads the report of the command there."""
    lines = [line.strip() for line in SCRIPT.read_text().splitlines()]
    probes = [line for line in lines if "sandboxprobe.py" in line and not line.startswith("#")]
    links = [line for line in lines if line.startswith("ip -o link")]
    assert (len(probes), len(links)) == (1, 1)
    assert [line for line in (*probes, *links) if not line.endswith(">&2")] == []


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
