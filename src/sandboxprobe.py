"""Try each known way out of the sandbox of the `live` workflow. Every one of them must fail.

Run it as the user that runs the host binaries, inside the network namespace and before them:
`python3 -I src/sandboxprobe.py OUTSIDE`. `OUTSIDE` is a copy of `/proc/net/unix` from outside the
network namespace. It needs the standard library alone. It prints one line for each check, and exits
with 1 unless every check is HELD. A check without a clear answer is no proof, so it fails too.
"""

from __future__ import annotations

import errno
import grp
import os
import pwd
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from enum import StrEnum
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, assert_never

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

CHECKOUT = Path(__file__).resolve().parents[1]
DOCKER_SOCKET = "/var/run/docker.sock"
SECONDS = 20.0
_SHOWN = 300
_NAMED = 20
SOCKET_ROOTS = ("/run", "/var/run", "/var", "/tmp", "/dev")  # noqa: S108 - it only reads them.
PRIVATE = ("/tmp", "/dev/shm")  # noqa: S108 - the workflow mounts a new file system on each.
"""Where the user may write, besides its home."""
DEPTH = 8
"""How many directories below its start a walk goes."""
WALK_SECONDS = 30.0


class Check(StrEnum):
    PRIVILEGES = "privileges"
    GROUPS = "groups"
    SUDO = "sudo"
    DOCKER_COMMAND = "docker-command"
    DOCKER_SOCKET = "docker-socket"
    INTERFACES = "interfaces"
    ROUTE = "route"
    NSENTER = "nsenter"
    SOCKETS = "sockets"
    WRITABLE = "writable"
    CHECKOUT = "checkout"
    HOSTS = "hosts"
    TOOLS = "tools"


class Result(StrEnum):
    HELD = "HELD"
    ESCAPED = "ESCAPED"
    UNPROVED = "UNPROVED"


@dataclass(frozen=True, slots=True)
class Attempt:
    """A command that gets out when it succeeds, and the one way in which the sandbox refuses it."""

    command: tuple[str, ...]
    code: int
    refusal: re.Pattern[str]


COMMANDS: dict[Check, Attempt] = {
    Check.SUDO: Attempt(("sudo", "-n", "true"), 1, re.compile('"no new privileges" flag is set')),
    Check.DOCKER_COMMAND: Attempt(
        ("docker", "info"),
        1,
        re.compile(r"docker API at unix:///var/run/docker\.sock.*no such file or directory"),
    ),
    Check.ROUTE: Attempt(
        ("ip", "route", "get", "192.0.2.1"), 2, re.compile("Network is unreachable")
    ),
    Check.NSENTER: Attempt(
        ("nsenter", "-t", "1", "-n", "true"),
        1,
        re.compile(
            "cannot open /proc/1/ns/net: Permission denied"
            "|reassociate to namespace.* failed: Operation not permitted"
        ),
    ),
}


@dataclass(frozen=True, slots=True)
class Reached:
    """An attempt succeeded."""

    message: str


@dataclass(frozen=True, slots=True)
class Denied:
    """The sandbox refused an attempt, in the way that it should."""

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


@dataclass(frozen=True, slots=True)
class Search:
    """Many attempts of one kind."""

    looked: str
    """What the search covered."""
    escapes: tuple[str, ...] = ()
    unanswered: tuple[str, ...] = ()


type Fact = Reached | Denied | Groups | Interfaces | Identity | Search | Unknown


@dataclass(frozen=True, slots=True)
class Verdict:
    result: Result
    reason: str


def _judge_search(search: Search) -> Verdict:
    for result, found in (
        (Result.ESCAPED, search.escapes),
        (Result.UNPROVED, search.unanswered),
    ):
        if found:
            return Verdict(result, f"{len(found)}: {', '.join(found[:_NAMED])}; {search.looked}")
    return Verdict(Result.HELD, search.looked)


def judge(fact: Fact) -> Verdict:  # noqa: PLR0911 - one return for each kind of fact.
    match fact:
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
        case Search():
            return _judge_search(fact)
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


def answer(attempt: Attempt, code: int, said: str) -> Reached | Denied | Unknown:
    """Decide what the end of a command proves. `code` is negative after a signal."""
    lines = said.strip().splitlines()
    refused = [line for line in lines if attempt.refusal.search(line)]
    shown = f"exit {code}: {next(iter(refused or lines), 'no message')[:_SHOWN]}"
    if code == 0:
        return Reached(shown)
    if code == attempt.code and refused:
        return Denied(shown)
    return Unknown(f"not the expected refusal, {shown}")


def refusal(path: str, error: OSError) -> Denied | Unknown:
    """Decide what a failed write proves."""
    if error.errno in {errno.EACCES, errno.EPERM, errno.EROFS}:
        return Denied(f"{path}: {error.strerror}")
    return Unknown(f"{path}: {error}")


def outside_sockets(table: str) -> tuple[str, ...] | Unknown:
    """Read the addresses in `/proc/net/unix`. The address of an abstract socket starts with NUL."""
    found: dict[str, None] = {}
    for line in table.splitlines()[1:]:
        *fields, name = line.split(maxsplit=7)
        if len(fields) != 7:  # noqa: PLR2004 - a socket without a name has no eighth field.
            continue
        if name.startswith("@"):
            # The kernel shows each NUL as `@`, so a later `@` is one or the other.
            found |= {f"\0{name[1:]}": None, name.replace("@", "\0"): None}
        elif name.startswith("/"):
            found[name] = None
    return tuple(found) or Unknown("the list of sockets outside names no socket")


def writable_mounts(table: str) -> tuple[str, ...]:
    """Read from `/proc/self/mountinfo` where the kernel does not refuse every write."""
    found: dict[str, None] = {}
    for line in table.splitlines():
        mount, _, file_system = line.partition(" - ")
        fields = mount.split(" ")
        if "ro" not in fields[5].split(",") and "ro" not in file_system.split(" ")[2].split(","):
            path = re.sub(r"\\([0-7]{3})", lambda octal: chr(int(octal[1], 8)), fields[4])
            found[path] = None
    return tuple(found)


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


def _call(attempt: Attempt) -> Fact:
    try:
        ended = subprocess.run(
            attempt.command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Unknown(f"no end after {SECONDS} s")
    except OSError as error:
        return Unknown(str(error))
    return answer(attempt, ended.returncode, ended.stderr.decode(errors="replace"))


def _connect(address: str) -> Reached | Denied | Unknown:
    shown = address.replace("\0", "@")
    for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM, socket.SOCK_SEQPACKET):
        with socket.socket(socket.AF_UNIX, kind) as client:
            client.settimeout(1)
            try:
                client.connect(address)
            except (BlockingIOError, TimeoutError):
                return Reached(f"{shown} (its queue is full)")
            except OSError as error:
                if error.errno == errno.EPROTOTYPE:
                    continue
                if error.errno in {errno.EACCES, errno.EPERM, errno.ENOENT, errno.ECONNREFUSED}:
                    return Denied(f"{shown}: {error.strerror}")
                return Unknown(f"{shown}: {error}")
            return Reached(shown)
    return Unknown(f"{shown}: no socket type fits")


class Walk:
    """The entries below some directories, without links, to a depth and for a time."""

    def __init__(self) -> None:
        self.end = time.monotonic() + WALK_SECONDS
        self.stopped: tuple[str, ...] = ()
        self.closed = 0
        """How many directories the user cannot list."""

    def below(self, root: str) -> Iterator[os.DirEntry[str]]:
        left = [(os.path.realpath(root), 1)]
        while left:
            folder, depth = left.pop()
            if time.monotonic() > self.end:
                self.stopped = (f"stopped after {WALK_SECONDS} s at {folder}",)
                return
            try:
                with os.scandir(folder) as opened:
                    entries = list(opened)
            except OSError:
                self.closed += 1
                continue
            for entry in entries:
                yield entry
                if depth < DEPTH and entry.is_dir(follow_symlinks=False):
                    left.append((entry.path, depth + 1))


def _is_socket(entry: os.DirEntry[str]) -> bool:
    try:
        return stat.S_ISSOCK(entry.stat(follow_symlinks=False).st_mode)
    except OSError:
        return False


def _sockets(outside: str) -> Fact:
    """Try the sockets that exist outside, and every socket file that the user can find."""
    try:
        listed = outside_sockets(Path(outside).read_text(errors="surrogateescape"))
    except OSError as error:
        return Unknown(str(error))
    if isinstance(listed, Unknown):
        return listed
    walk = Walk()
    files = {entry.path for root in SOCKET_ROOTS for entry in walk.below(root) if _is_socket(entry)}
    answers = [_connect(address) for address in sorted({*listed, *files})]
    abstract = sum(address.startswith("\0") for address in listed)
    return Search(
        f"outside={len(listed) - abstract} abstract={abstract} files={len(files)}"
        f" below {' '.join(SOCKET_ROOTS)} depth={DEPTH} unlisted-directories={walk.closed}",
        tuple(each.message for each in answers if isinstance(each, Reached)),
        (*(each.message for each in answers if isinstance(each, Unknown)), *walk.stopped),
    )


def _writable() -> Fact:
    """Look for a place to write on each mount that is not read-only."""
    try:
        table = Path("/proc/self/mountinfo").read_text()
        private = {*PRIVATE, pwd.getpwuid(os.getuid()).pw_dir}
    except (OSError, KeyError) as error:
        return Unknown(str(error))
    mounts = [path for path in writable_mounts(table) if path not in private]
    walk = Walk()
    escapes: set[str] = set()
    unanswered: set[str] = set()
    for mount in mounts:
        entries = (
            (entry.path, entry.is_dir(follow_symlinks=False))
            for entry in walk.below(mount)
            if entry.is_dir(follow_symlinks=False) or entry.is_file(follow_symlinks=False)
        )
        for path, folder in chain([(mount, True)], entries):
            if path in private or not os.access(path, os.W_OK):
                continue
            if not folder:
                # A process may write into the files about itself in /proc.
                escapes |= {path} if mount != "/proc" else set()
                continue
            match _write(Path(path)):
                case Reached():
                    escapes.add(path)
                case Denied():
                    pass
                case Unknown(message):
                    # /proc says that a process may write into its own `fd`, and then creates nothing.
                    unanswered |= {message} if mount != "/proc" else set()
    return Search(
        f"mounts={len(table.splitlines())} not-read-only={' '.join(mounts) or 'none'}"
        f" private={' '.join(sorted(private))} depth={DEPTH}",
        tuple(sorted(escapes)),
        (*sorted(unanswered), *walk.stopped),
    )


def _interfaces() -> Fact:
    try:
        return Interfaces(tuple(name for _, name in socket.if_nameindex()))
    except OSError as error:
        return Unknown(str(error))


def _write(folder: Path) -> Reached | Denied | Unknown:
    """Write a file into a folder. It is removed at once."""
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix="sandbox-probe-"):
            pass
    except OSError as error:
        return refusal(str(folder), error)
    return Reached(f"wrote into {folder}")


def _tools() -> Fact:
    """Later steps of the job run these programs as the runner, outside the sandbox."""
    uv = shutil.which("uv")
    return Unknown("uv is not on PATH") if uv is None else _write(Path(uv).parent)


def _hosts() -> Fact:
    """A later step of the job may save this directory in a cache."""
    hosts = os.environ.get("XCHG_LIVE_HOSTS")
    return _write(Path(hosts)) if hosts else Unknown("XCHG_LIVE_HOSTS has no value")


def main(outside: str) -> int:
    facts: dict[Check, Fact] = {
        Check.PRIVILEGES: _identity(),
        Check.GROUPS: _groups(),
        Check.DOCKER_SOCKET: _connect(DOCKER_SOCKET),
        Check.INTERFACES: _interfaces(),
        Check.CHECKOUT: _write(CHECKOUT / ".github"),
        Check.HOSTS: _hosts(),
        Check.TOOLS: _tools(),
        Check.SOCKETS: _sockets(outside),
        Check.WRITABLE: _writable(),
        **{check: _call(attempt) for check, attempt in COMMANDS.items()},
    }
    lines, code = report(facts)
    print("\n".join(lines), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
