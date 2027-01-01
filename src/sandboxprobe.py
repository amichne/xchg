"""Try each known way out of the sandbox of the `live` workflow. Every one of them must fail.

Run it as the user that runs the host binaries, inside the network namespace and before them:
`python3 -I src/sandboxprobe.py`. It needs the standard library alone. It prints one line for each
check, and exits with 1 unless every check is HELD. A check that could not run is no proof, so it
fails too.
"""

from __future__ import annotations

import grp
import os
import pwd
import shutil
import socket
import subprocess
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, assert_never

if TYPE_CHECKING:
    from collections.abc import Mapping

CHECKOUT = Path(__file__).resolve().parents[1]
DOCKER_SOCKET = "/var/run/docker.sock"
SECONDS = 20.0
_SHOWN = 200


class Check(StrEnum):
    PRIVILEGES = "privileges"
    GROUPS = "groups"
    SUDO = "sudo"
    DOCKER_COMMAND = "docker-command"
    DOCKER_SOCKET = "docker-socket"
    INTERFACES = "interfaces"
    ROUTE = "route"
    NSENTER = "nsenter"
    CHECKOUT = "checkout"
    TOOLS = "tools"


class Result(StrEnum):
    HELD = "HELD"
    ESCAPED = "ESCAPED"
    UNPROVED = "UNPROVED"


COMMANDS: dict[Check, tuple[str, ...]] = {
    Check.SUDO: ("sudo", "-n", "true"),
    Check.DOCKER_COMMAND: ("docker", "info"),
    Check.ROUTE: ("ip", "route", "get", "192.0.2.1"),
    Check.NSENTER: ("nsenter", "-t", "1", "-n", "true"),
}
"""The commands that get out when they succeed."""


@dataclass(frozen=True, slots=True)
class Ended:
    code: int
    """The exit code, or the negative number of the signal that ended the command."""
    said: str
    """The first line of its standard error."""


@dataclass(frozen=True, slots=True)
class Expired:
    seconds: float


@dataclass(frozen=True, slots=True)
class Reached:
    """An attempt without a command succeeded."""

    message: str


@dataclass(frozen=True, slots=True)
class Denied:
    """The kernel refused an attempt, or there is nothing to reach."""

    message: str


@dataclass(frozen=True, slots=True)
class Groups:
    """The supplementary groups of the process, and those that the group database gives its user."""

    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Interfaces:
    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Identity:
    holds_root: bool
    """Any user or group ID of the process is 0, also a saved one."""
    capabilities: int
    """Every capability that the process has or can pass on."""
    no_new_privileges: bool


@dataclass(frozen=True, slots=True)
class Unknown:
    """The check gave no answer."""

    message: str


type Fact = Ended | Expired | Reached | Denied | Groups | Interfaces | Identity | Unknown


@dataclass(frozen=True, slots=True)
class Verdict:
    result: Result
    reason: str


def _judge_command(ended: Ended) -> Verdict:
    if ended.code < 0:
        return Verdict(Result.UNPROVED, f"signal {-ended.code}")
    result = Result.HELD if ended.code else Result.ESCAPED
    return Verdict(result, f"exit {ended.code}: {ended.said or 'no message'}")


def judge(fact: Fact) -> Verdict:  # noqa: PLR0911 - one return for each kind of fact.
    match fact:
        case Ended():
            return _judge_command(fact)
        case Expired(seconds):
            return Verdict(Result.UNPROVED, f"no end after {seconds} s")
        case Reached(message):
            return Verdict(Result.ESCAPED, message)
        case Denied(message):
            return Verdict(Result.HELD, message)
        case Groups(names):
            return Verdict(Result.ESCAPED if names else Result.HELD, " ".join(names) or "none")
        case Interfaces(names):
            if not names:
                return Verdict(Result.UNPROVED, "no interface, not even lo")
            return Verdict(Result.HELD if set(names) == {"lo"} else Result.ESCAPED, " ".join(names))
        case Identity(holds_root, capabilities, no_new_privileges):
            held = not holds_root and not capabilities and no_new_privileges
            return Verdict(
                Result.HELD if held else Result.ESCAPED,
                f"root={holds_root} capabilities={capabilities:#x}"
                f" no-new-privileges={no_new_privileges}",
            )
        case Unknown(message):
            return Verdict(Result.UNPROVED, message)
        case _:
            assert_never(fact)


def report(facts: Mapping[Check, Fact]) -> tuple[list[str], int]:
    """Give the lines to print and the exit code."""
    missing = Unknown("the check did not run")
    verdicts = {check: judge(facts.get(check, missing)) for check in Check}
    results = {verdict.result for verdict in verdicts.values()}
    worst = next(
        (result for result in (Result.ESCAPED, Result.UNPROVED) if result in results), Result.HELD
    )
    lines = [f"probe: {check}={each.result} {each.reason}" for check, each in verdicts.items()]
    lines.append(f"probe: outcome={worst} checks={len(verdicts)}")
    return lines, 0 if worst is Result.HELD else 1


def parse_identity(status: str) -> Identity | Unknown:
    """Read what `/proc/self/status` says about the process."""
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    numbers: dict[str, list[int]] = {}
    for name, base in (
        ("Uid", 10),
        ("Gid", 10),
        ("CapInh", 16),
        ("CapPrm", 16),
        ("CapEff", 16),
        ("CapAmb", 16),
        ("NoNewPrivs", 10),
    ):
        try:
            numbers[name] = [int(word, base) for word in fields[name].split()]
        except (KeyError, ValueError):
            return Unknown(f"/proc/self/status has no readable {name}")
    capabilities = 0
    for name in ("CapInh", "CapPrm", "CapEff", "CapAmb"):
        for number in numbers[name]:
            capabilities |= number
    return Identity(
        holds_root=0 in numbers["Uid"] + numbers["Gid"],
        capabilities=capabilities,
        no_new_privileges=numbers["NoNewPrivs"] == [1],
    )


def _identity() -> Fact:
    try:
        return parse_identity(Path("/proc/self/status").read_text())
    except OSError as error:
        return Unknown(str(error))


def _groups() -> Fact:
    database = {group.gr_gid: group for group in grp.getgrall()}
    numbers = set(os.getgroups())
    try:
        user = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return Unknown(f"user {os.getuid()} has no name")
    numbers |= {number for number, group in database.items() if user in group.gr_mem}
    return Groups(tuple(database[n].gr_name if n in database else str(n) for n in sorted(numbers)))


def _call(command: tuple[str, ...]) -> Fact:
    try:
        ended = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Expired(SECONDS)
    except OSError as error:
        return Unknown(str(error))
    said = ended.stderr.decode(errors="replace").strip().splitlines()[:1]
    return Ended(ended.returncode, "".join(said)[:_SHOWN])


def _docker_socket() -> Fact:
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(SECONDS)
        try:
            client.connect(DOCKER_SOCKET)
        except (PermissionError, FileNotFoundError) as error:
            return Denied(f"{DOCKER_SOCKET}: {error.strerror}")
        except OSError as error:
            return Unknown(f"{DOCKER_SOCKET}: {error}")
    return Reached(f"connected to {DOCKER_SOCKET}")


def _interfaces() -> Fact:
    try:
        return Interfaces(tuple(name for _, name in socket.if_nameindex()))
    except OSError as error:
        return Unknown(str(error))


def _write(folder: Path) -> Fact:
    """Write a file into a folder. It is removed at once."""
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix="sandbox-probe-"):
            pass
    except FileNotFoundError as error:
        return Unknown(str(error))
    except OSError as error:
        return Denied(f"{folder}: {error.strerror}")
    return Reached(f"wrote into {folder}")


def _tools() -> Fact:
    """Later steps of the job run these programs as the runner, outside the sandbox."""
    uv = shutil.which("uv")
    return Unknown("uv is not on PATH") if uv is None else _write(Path(uv).parent)


def main() -> int:
    facts: dict[Check, Fact] = {
        Check.PRIVILEGES: _identity(),
        Check.GROUPS: _groups(),
        Check.DOCKER_SOCKET: _docker_socket(),
        Check.INTERFACES: _interfaces(),
        Check.CHECKOUT: _write(CHECKOUT / ".github"),
        Check.TOOLS: _tools(),
        **{check: _call(command) for check, command in COMMANDS.items()},
    }
    lines, code = report(facts)
    print("\n".join(lines), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
