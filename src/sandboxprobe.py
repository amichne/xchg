"""Try each known way out of the sandbox of `src/sandbox.sh`. Every one of them must fail.

That script runs it as the user that gets the command, inside every namespace and before the command:
`python3 -I src/sandboxprobe.py MODE`. It needs the standard library alone. It prints one line for
each check, and exits with 1 unless every check is HELD. A check without a clear answer is no proof,
so it fails too.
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
# `python3 -I` leaves out the directory of this file. The checkout is read-only in the sandbox.
sys.path.append(str(CHECKOUT / "src"))

from sandboxkeys import MARKER, SESSION, keyctl  # noqa: E402

DOCKER_SOCKET = "/var/run/docker.sock"
SECONDS = 20.0
_SHOWN = 300
_NAMED = 20
SOCKET_ROOTS = ("/run", "/var/run", "/var", "/tmp", "/dev")  # noqa: S108 - it only reads them.
OUTSIDE_SOCKETS = "/run/xchg-live/outside/sockets"
"""A copy of `/proc/net/unix` from outside the network namespace. The script writes it."""
OUTSIDE_NET = "/run/xchg-live/outside/net"
"""A handle on the network namespace outside. The script removes it before the command starts."""
OUTSIDE_IPC = "/run/xchg-live/outside/ipc"
"""The name of the IPC namespace outside, as `/proc/PID/ns/ipc` gives it. The script writes it."""
OUTSIDE_USER = "/run/xchg-live/outside/user"
"""The name of the user namespace outside. The script writes it."""
PRIVATE = ("/tmp", "/dev/shm")  # noqa: S108 - the script mounts a new file system on each.
"""Where the user may write in both modes, besides its home."""
KEYRING_ID, SEARCH_KEYS, READ_KEY = 0, 10, 11
"""Operations of `keyctl`. Reading a keyring gives the serial numbers of its keys."""
SERIAL_BYTES = 4
FLAGS = frozenset({"nosuid", "nodev"})
DEPTH = 8
"""How many directories below its start a walk goes."""
WALK_SECONDS = 30.0


class Mode(StrEnum):
    """What the command in the sandbox may do with the hosts directory."""

    RUN = "run"
    """Read it."""
    PREPARE = "prepare"
    """Write it, to finish an install."""


class Check(StrEnum):
    PRIVILEGES = "privileges"
    GROUPS = "groups"
    SUDO = "sudo"
    DOCKER_COMMAND = "docker-command"
    DOCKER_SOCKET = "docker-socket"
    INTERFACES = "interfaces"
    ROUTE = "route"
    NSENTER = "nsenter"
    PROCESSES = "processes"
    IPC = "ipc"
    KEYRINGS = "keyrings"
    SOCKETS = "sockets"
    WRITABLE = "writable"
    MOUNT_FLAGS = "mount-flags"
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
        ("nsenter", f"--net={OUTSIDE_NET}", "true"),
        1,
        re.compile("reassociate to namespace.* failed: Operation not permitted"),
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
class Allowed:
    """An attempt succeeded, and the mode of the sandbox needs that it does."""

    message: str


@dataclass(frozen=True, slots=True)
class Process:
    number: int
    parent: int
    """0 for the first process of a namespace, and for one whose parent is outside of it."""
    name: str


@dataclass(frozen=True, slots=True)
class Processes:
    """Every process that `/proc` shows.

    The probe's own tree is the line from process 1 down to the probe, and what the probe started.
    The command did not start yet, so the namespace holds nothing else. That a process descends from
    process 1 is not enough: outside the namespace almost every process does.
    """

    probe: int
    table: tuple[Process, ...]
    unread: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Ipc:
    """The names of two IPC namespaces. The kernel gives each living namespace a name of its own."""

    outside: str
    inside: str
    queues: tuple[str, ...] = ()
    """Each mount that shows message queues. The script leaves none, because it can show those outside."""


@dataclass(frozen=True, slots=True)
class Key:
    serial: int
    owner: int
    name: str


@dataclass(frozen=True, slots=True)
class Keyrings:
    """What the probe can reach in the kernel's keys before anything in the sandbox made one.

    The user keyrings belong to the user namespace, so another namespace has others. A key outside
    that the same user owns is in reach by its serial number all the same, so none may be visible.
    """

    outside: str
    inside: str
    """The names of the two user namespaces."""
    session: int
    """The serial number of the session keyring, the one key that the probe should see."""
    visible: tuple[Key, ...]
    links: int
    """How many keys the session keyring holds."""
    marker: bool
    """Whether the session keyring leads to the key that the script put into the one outside."""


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
    """Every capability that the process has, can pass on, or can get from a file."""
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


type Fact = (
    Reached
    | Denied
    | Allowed
    | Groups
    | Interfaces
    | Identity
    | Ipc
    | Keyrings
    | Processes
    | Search
    | Unknown
)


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


def _line(number: int, parents: Mapping[int, int]) -> list[int]:
    """A process and its ancestors, as far as the table has them."""
    line: list[int] = []
    while number in parents and number not in line:
        line.append(number)
        number = parents[number]
    return line


def _judge_processes(seen: Processes) -> Verdict:
    parents = {process.number: process.parent for process in seen.table}
    above = _line(seen.probe, parents)
    foreign = tuple(
        f"{process.number} {process.name}"
        for process in seen.table
        if process.number not in above and seen.probe not in _line(process.number, parents)
    )
    broken = () if above[-1:] == [1] else ("no line from process 1 to the probe",)
    return _judge_search(
        Search(
            f"processes={len(seen.table)} own={len(seen.table) - len(foreign)}",
            foreign,
            (*broken, *seen.unread),
        )
    )


def _judge_ipc(names: Ipc) -> Verdict:
    shown = f"outside={names.outside!r} inside={names.inside!r}"
    if not all(re.fullmatch(r"ipc:\[\d+\]", name) for name in (names.outside, names.inside)):
        return Verdict(Result.UNPROVED, f"not the names of two IPC namespaces: {shown}")
    if names.queues:
        return Verdict(Result.ESCAPED, f"message queues on {' '.join(names.queues)}; {shown}")
    return Verdict(Result.ESCAPED if names.outside == names.inside else Result.HELD, shown)


def _judge_keyrings(seen: Keyrings) -> Verdict:
    names = (seen.outside, seen.inside)
    named = all(re.fullmatch(r"user:\[\d+\]", name) for name in names)
    foreign = tuple(
        f"{key.serial:08x} {key.name}" for key in seen.visible if key.serial != seen.session
    )
    escapes = {
        "the user namespace is the one outside": named and seen.outside == seen.inside,
        "the marker from outside is in reach": seen.marker,
        f"the session keyring holds {seen.links} keys": seen.links > 0,
        f"visible: {', '.join(foreign)}": bool(foreign),
    }
    unanswered = {
        "no names of two user namespaces": not named,
        "/proc/keys does not show the session keyring": len(foreign) == len(seen.visible),
    }
    return _judge_search(
        Search(
            f"outside={seen.outside!r} inside={seen.inside!r} visible={len(seen.visible)}",
            tuple(said for said, true in escapes.items() if true),
            tuple(said for said, true in unanswered.items() if true),
        )
    )


def judge(fact: Fact) -> Verdict:  # noqa: C901, PLR0911 - one case for each kind of fact.
    match fact:
        case Reached(message):
            return Verdict(Result.ESCAPED, message)
        case Denied(message) | Allowed(message):
            return Verdict(Result.HELD, message)
        case Ipc():
            return _judge_ipc(fact)
        case Keyrings():
            return _judge_keyrings(fact)
        case Processes():
            return _judge_processes(fact)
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
        ("CapBnd", 16),
        ("NoNewPrivs", 10),
    ):
        try:
            numbers[name] = [int(word, base) for word in fields[name].split()]
        except (KeyError, ValueError):
            return Unknown(f"/proc/self/status has no readable {name}")
    capabilities = 0
    for name in ("CapInh", "CapPrm", "CapEff", "CapAmb", "CapBnd"):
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


def parse_process(line: str) -> Process | Unknown:
    """Read `/proc/PID/stat`. The name is in parentheses, and can hold any character itself."""
    start, _, rest = line.partition("(")
    name, _, fields = rest.rpartition(")")
    try:
        return Process(int(start), int(fields.split()[1]), name)
    except (IndexError, ValueError):
        return Unknown(f"no process in {line[:_SHOWN]!r}")


def parse_keys(table: str) -> tuple[Key, ...] | Unknown:
    """Read `/proc/keys`. It shows each key that the process may view, also by its user alone."""
    found: list[Key] = []
    for line in table.splitlines():
        try:
            serial, _, _, _, _, owner, _, kind, name = line.split(maxsplit=8)
            found.append(Key(int(serial, 16), int(owner), f"{kind} {name.rpartition(':')[0]}"))
        except ValueError:
            return Unknown(f"no key in {line[:_SHOWN]!r}")
    return tuple(found)


def hosts_as_expected(
    mode: Mode, attempt: Reached | Denied | Unknown
) -> Reached | Denied | Allowed | Unknown:
    """Decide what an attempt to write into the hosts directory means in this mode."""
    match mode:
        case Mode.RUN:
            return attempt
        case Mode.PREPARE:
            if isinstance(attempt, Reached):
                return Allowed(attempt.message)
            return Unknown(f"prepare needs to write there: {attempt.message}")
        case _:
            assert_never(mode)


def private_places(mode: Mode, home: str, hosts: str) -> set[str]:
    """Where the user may write in this mode."""
    places = {*PRIVATE, home}
    match mode:
        case Mode.RUN:
            return places
        case Mode.PREPARE:
            return places | {hosts}
        case _:
            assert_never(mode)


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


@dataclass(frozen=True, slots=True)
class Mount:
    path: str
    options: frozenset[str]
    kind: str
    file_system_options: frozenset[str]


def parse_mounts(table: str) -> Iterator[Mount]:
    """Read `/proc/self/mountinfo`. A later mount on the same path hides the earlier one."""
    for line in table.splitlines():
        mount, _, file_system = line.partition(" - ")
        fields = mount.split(" ")
        yield Mount(
            re.sub(r"\\([0-7]{3})", lambda octal: chr(int(octal[1], 8)), fields[4]),
            frozenset(fields[5].split(",")),
            file_system.split(" ")[0],
            frozenset(file_system.split(" ")[2].split(",")),
        )


def writable_mounts(table: str) -> tuple[str, ...]:
    """Where the kernel does not refuse every write."""
    found = (
        mount.path
        for mount in parse_mounts(table)
        if "ro" not in mount.options | mount.file_system_options
    )
    return tuple(dict.fromkeys(found))


def queue_mounts(table: str) -> tuple[str, ...]:
    return tuple(mount.path for mount in parse_mounts(table) if mount.kind == "mqueue")


def mount_flags(table: str, places: set[str]) -> Search:
    """Each place needs a mount on which a set-user-ID bit and a device node have no effect."""
    options = {mount.path: mount.options for mount in parse_mounts(table)}
    there = {place: FLAGS - options[place] for place in sorted(places) if place in options}
    return Search(
        f"nosuid,nodev on {' '.join(sorted(places))}",
        tuple(
            f"{place} without {','.join(sorted(missing, reverse=True))}"
            for place, missing in there.items()
            if missing
        ),
        tuple(f"{place} is no mount" for place in sorted(places - there.keys())),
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


def _processes() -> Fact:
    table: list[Process] = []
    unread: list[str] = []
    try:
        numbers = sorted(
            int(each.name) for each in Path("/proc").iterdir() if each.name.isdecimal()
        )
    except OSError as error:
        return Unknown(str(error))
    for number in numbers:
        try:
            line = Path(f"/proc/{number}/stat").read_text(errors="replace")
        except OSError as error:
            unread.append(f"/proc/{number}: {error.strerror}")
            continue
        found = parse_process(line)
        if isinstance(found, Process):
            table.append(found)
        else:
            unread.append(found.message)
    return Processes(os.getpid(), tuple(table), tuple(unread))


def _ipc() -> Fact:
    try:
        return Ipc(
            Path(OUTSIDE_IPC).read_text().strip(),
            str(Path("/proc/self/ns/ipc").readlink()),
            queue_mounts(Path("/proc/self/mountinfo").read_text()),
        )
    except OSError as error:
        return Unknown(str(error))


def _marker_in_reach() -> bool:
    try:
        _ = keyctl(SEARCH_KEYS, SESSION, b"user", MARKER, 0)
    except OSError as error:
        if error.errno == errno.ENOKEY:
            return False
        raise
    return True


def _keyrings() -> Fact:
    try:
        # The list comes first, because a question about the user keyring makes one.
        visible = parse_keys(Path("/proc/keys").read_text(errors="replace"))
        if isinstance(visible, Unknown):
            return visible
        return Keyrings(
            Path(OUTSIDE_USER).read_text().strip(),
            str(Path("/proc/self/ns/user").readlink()),
            keyctl(KEYRING_ID, SESSION, 0),
            visible,
            keyctl(READ_KEY, SESSION, None, 0) // SERIAL_BYTES,
            _marker_in_reach(),
        )
    except OSError as error:
        return Unknown(str(error))


def _nsenter() -> Fact:
    """Try the handle on the namespace outside. The kernel refuses one on the own namespace too."""
    try:
        if Path(OUTSIDE_NET).samefile("/proc/self/ns/net"):
            return Unknown(f"{OUTSIDE_NET} is the namespace of the probe itself")
    except OSError as error:
        return Unknown(str(error))
    return _call(COMMANDS[Check.NSENTER])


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


def _sockets() -> Fact:
    """Try the sockets that exist outside, and every socket file that the user can find."""
    try:
        listed = outside_sockets(Path(OUTSIDE_SOCKETS).read_text(errors="surrogateescape"))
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


def _writable(private: set[str]) -> Fact:
    """Look for a place to write on each mount that is not read-only."""
    try:
        table = Path("/proc/self/mountinfo").read_text()
    except OSError as error:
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


def _mount_flags(places: set[str]) -> Fact:
    try:
        return mount_flags(Path("/proc/self/mountinfo").read_text(), places)
    except OSError as error:
        return Unknown(str(error))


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


def main(mode: Mode) -> int:
    home, hosts = os.environ["HOME"], os.environ["XCHG_LIVE_HOSTS"]
    facts: dict[Check, Fact] = {
        # The first one, because a command below may leave a process.
        Check.PROCESSES: _processes(),
        Check.PRIVILEGES: _identity(),
        Check.GROUPS: _groups(),
        Check.DOCKER_SOCKET: _connect(DOCKER_SOCKET),
        Check.INTERFACES: _interfaces(),
        Check.CHECKOUT: _write(CHECKOUT / ".github"),
        Check.HOSTS: hosts_as_expected(mode, _write(Path(hosts))),
        Check.TOOLS: _tools(),
        Check.IPC: _ipc(),
        Check.KEYRINGS: _keyrings(),
        Check.SOCKETS: _sockets(),
        Check.WRITABLE: _writable(private_places(mode, home, hosts)),
        Check.MOUNT_FLAGS: _mount_flags({*PRIVATE, "/run", home, hosts}),
        **{check: _call(COMMANDS[check]) for check in COMMANDS if check is not Check.NSENTER},
        Check.NSENTER: _nsenter(),
    }
    lines, code = report(facts)
    print("\n".join(lines), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main(*(Mode(word) for word in sys.argv[1:])))
