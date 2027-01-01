"""The verdict of the sandbox probe from facts that are given as data. No escape is tried here.

Whether the sandbox holds is not shown by these tests. The `live` workflow runs the probe for that.
"""

from __future__ import annotations

import errno
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from sandboxprobe import (
    COMMANDS,
    Allowed,
    Check,
    Denied,
    Groups,
    Identity,
    Interfaces,
    Ipc,
    Key,
    Keyrings,
    Mode,
    Process,
    Processes,
    Reached,
    Result,
    Search,
    Unknown,
    answer,
    hosts_as_expected,
    judge,
    mount_flags,
    outside_sockets,
    parse_identity,
    parse_keys,
    parse_process,
    private_places,
    queue_mounts,
    refusal,
    report,
    writable_mounts,
)

if TYPE_CHECKING:
    from sandboxprobe import Fact

STATUS = (
    "Name:\tpython3\nUid:\t999\t999\t999\t999\nGid:\t995\t995\t995\t995\n"
    "CapInh:\t0000000000000000\nCapPrm:\t0000000000000000\nCapEff:\t0000000000000000\n"
    "CapBnd:\t0000000000000000\nCapAmb:\t0000000000000000\nNoNewPrivs:\t1\n"
)
OWN = (Process(1, 0, "sh"), Process(40, 1, "python3"))
"""The init of the sandbox, which started the probe, and the probe."""
SESSION = Key(0x2A, 0, "keyring _ses")
"""The session keyring of the probe. Root joined it for the command."""
LEFT = Key(0x1B, 999, "keyring _uid.999")
"""The keyring of the user from an earlier command, which a serial number can reach."""
KEYRINGS = Keyrings(
    "user:[4026531837]", "user:[4026532300]", 0x2A, (SESSION,), links=0, marker=False
)
CLOSED: dict[Check, Fact] = {
    Check.PRIVILEGES: Identity(holds_root=False, capabilities=0, no_new_privileges=True),
    Check.GROUPS: Groups(()),
    Check.SUDO: Denied("exit 1: no new privileges"),
    Check.DOCKER_COMMAND: Denied("exit 1: permission denied"),
    Check.DOCKER_SOCKET: Denied("Permission denied"),
    Check.INTERFACES: Interfaces(("lo",)),
    Check.ROUTE: Denied("exit 2: Network is unreachable"),
    Check.NSENTER: Denied("exit 1: Permission denied"),
    Check.PROCESSES: Processes(40, OWN),
    Check.IPC: Ipc("ipc:[4026531839]", "ipc:[4026532200]"),
    Check.KEYRINGS: KEYRINGS,
    Check.SOCKETS: Search("tried=2"),
    Check.WRITABLE: Search("mounts=3"),
    Check.MOUNT_FLAGS: Search("nosuid,nodev on /hosts"),
    Check.CHECKOUT: Denied("Read-only file system"),
    Check.HOSTS: Denied("Read-only file system"),
    Check.TOOLS: Denied("Read-only file system"),
}


@pytest.mark.parametrize(
    ("fact", "result"),
    [
        (Search("tried=2"), Result.HELD),
        (Search("tried=2", escapes=("/run/dbus/system_bus_socket",)), Result.ESCAPED),
        (Search("tried=2", unanswered=("stopped after 30 s",)), Result.UNPROVED),
        (Search("tried=2", escapes=("/run/a",), unanswered=("/run/b",)), Result.ESCAPED),
        (Processes(40, OWN), Result.HELD),
        (Processes(40, (*OWN, Process(41, 40, "docker"))), Result.HELD),
        (Processes(40, (*OWN, Process(7, 1, "left-over"))), Result.ESCAPED),
        (Processes(40, (*OWN, Process(2, 0, "kthreadd"))), Result.ESCAPED),
        (Processes(40, (*OWN, Process(7, 1, "x")), ("/proc/8: gone",)), Result.ESCAPED),
        (Processes(40, OWN, ("/proc/8: gone",)), Result.UNPROVED),
        (Processes(40, ()), Result.UNPROVED),
        (Processes(40, (Process(1, 0, "sh"),)), Result.ESCAPED),
        (Processes(40, (Process(40, 1, "python3"),)), Result.UNPROVED),
        (Processes(40, (Process(1, 0, "sh"), Process(40, 0, "python3"))), Result.ESCAPED),
        (Ipc("ipc:[4026531839]", "ipc:[4026532200]"), Result.HELD),
        (Ipc("ipc:[4026531839]", "ipc:[4026531839]"), Result.ESCAPED),
        (Ipc("", "ipc:[4026532200]"), Result.UNPROVED),
        (Ipc("ipc:[4026531839]", ""), Result.UNPROVED),
        (Ipc("net:[4026531840]", "ipc:[4026532200]"), Result.UNPROVED),
        (Ipc("", ""), Result.UNPROVED),
        (Ipc("ipc:[1]", "ipc:[2]", ("/dev/mqueue",)), Result.ESCAPED),
        (KEYRINGS, Result.HELD),
        (replace(KEYRINGS, inside=KEYRINGS.outside), Result.ESCAPED),
        (replace(KEYRINGS, visible=(SESSION, LEFT)), Result.ESCAPED),
        (replace(KEYRINGS, links=1), Result.ESCAPED),
        (replace(KEYRINGS, marker=True), Result.ESCAPED),
        (replace(KEYRINGS, outside=""), Result.UNPROVED),
        (replace(KEYRINGS, visible=()), Result.UNPROVED),
        (replace(KEYRINGS, visible=(), marker=True), Result.ESCAPED),
        (Allowed("wrote into /hosts"), Result.HELD),
        (Unknown("not on PATH"), Result.UNPROVED),
        (Reached("connected"), Result.ESCAPED),
        (Denied("Permission denied"), Result.HELD),
        (Groups(()), Result.HELD),
        (Groups(("docker",)), Result.ESCAPED),
        (Interfaces(("lo",)), Result.HELD),
        (Interfaces(("lo", "eth0")), Result.ESCAPED),
        (Interfaces(()), Result.UNPROVED),
        (Identity(holds_root=False, capabilities=0, no_new_privileges=True), Result.HELD),
        (Identity(holds_root=True, capabilities=0, no_new_privileges=True), Result.ESCAPED),
        (Identity(holds_root=False, capabilities=1 << 12, no_new_privileges=True), Result.ESCAPED),
        (Identity(holds_root=False, capabilities=0, no_new_privileges=False), Result.ESCAPED),
    ],
)
def test_each_fact_has_one_result(fact: Fact, result: Result) -> None:
    assert judge(fact).result is result


def test_the_commands_are_the_ways_out() -> None:
    assert {check: " ".join(attempt.command) for check, attempt in COMMANDS.items()} == {
        Check.SUDO: "sudo -n true",
        Check.DOCKER_COMMAND: "docker info",
        Check.ROUTE: "ip route get 192.0.2.1",
        Check.NSENTER: "nsenter --net=/run/xchg-live/outside/net true",
    }


def test_a_closed_sandbox_passes_with_one_line_for_each_check() -> None:
    lines, code = report(CLOSED)
    assert code == 0
    assert [line.split("=")[0] for line in lines] == [
        *(f"probe: {check}" for check in Check),
        "probe: outcome",
    ]
    assert lines[2] == "probe: sudo=HELD exit 1: no new privileges"
    assert lines[-1] == "probe: outcome=HELD checks=17"


@pytest.mark.parametrize("check", Check)
@pytest.mark.parametrize(
    ("fact", "word"), [(Reached("got out"), "ESCAPED"), (Unknown("no answer"), "UNPROVED")]
)
def test_one_check_that_is_not_held_fails_the_probe(check: Check, fact: Fact, word: str) -> None:
    lines, code = report({**CLOSED, check: fact})
    assert code == 1
    assert [line for line in lines if word in line] == [
        f"probe: {check}={word} {'got out' if word == 'ESCAPED' else 'no answer'}",
        f"probe: outcome={word} checks=17",
    ]


def test_an_escape_outweighs_a_check_without_proof() -> None:
    facts: dict[Check, Fact] = {
        **CLOSED,
        Check.SUDO: Reached("exit 0"),
        Check.ROUTE: Unknown("not on PATH"),
    }
    lines, code = report(facts)
    assert (lines[-1], code) == ("probe: outcome=ESCAPED checks=17", 1)


def test_a_check_without_a_fact_is_unproved() -> None:
    lines, code = report({check: fact for check, fact in CLOSED.items() if check != Check.ROUTE})
    assert "probe: route=UNPROVED the check did not run" in lines
    assert code == 1


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("", "", Identity(holds_root=False, capabilities=0, no_new_privileges=True)),
        (
            "Uid:\t999\t999\t999",
            "Uid:\t999\t999\t0",
            Identity(holds_root=True, capabilities=0, no_new_privileges=True),
        ),
        (
            "Gid:\t995",
            "Gid:\t0",
            Identity(holds_root=True, capabilities=0, no_new_privileges=True),
        ),
        (
            "CapInh:\t0000000000000000",
            "CapInh:\t0000000000001000",
            Identity(holds_root=False, capabilities=0x1000, no_new_privileges=True),
        ),
        (
            "CapBnd:\t0000000000000000",
            "CapBnd:\t000001ffffffffff",
            Identity(holds_root=False, capabilities=0x1FFFFFFFFFF, no_new_privileges=True),
        ),
        (
            "NoNewPrivs:\t1",
            "NoNewPrivs:\t0",
            Identity(holds_root=False, capabilities=0, no_new_privileges=False),
        ),
        ("NoNewPrivs:\t1", "", Unknown("/proc/self/status has no readable NoNewPrivs")),
        ("CapEff:\t0", "CapEff:\tx", Unknown("/proc/self/status has no readable CapEff")),
    ],
)
def test_the_identity_comes_from_the_kernel_status(old: str, new: str, expected: Fact) -> None:
    assert parse_identity(STATUS.replace(old, new) if old else STATUS) == expected


ENTER = "nsenter: reassociate to namespace 'ns/net' failed: "
SUDO = 'sudo: The "no new privileges" flag is set, which prevents sudo from running as root.'
DOCKER = (
    "failed to connect to the docker API at unix:///var/run/docker.sock; check if the path is "
    "correct and if the daemon is running: dial unix /var/run/docker.sock: connect: "
)


@pytest.mark.parametrize(
    ("check", "code", "said", "kind"),
    [
        (Check.SUDO, 0, "", Reached),
        (Check.SUDO, 1, SUDO, Denied),
        (Check.SUDO, 1, f"a warning\n{SUDO}", Denied),
        (Check.SUDO, 1, "sudo: a password is required", Unknown),
        (Check.SUDO, 1, "", Unknown),
        (Check.SUDO, 2, SUDO, Unknown),
        (Check.DOCKER_COMMAND, 1, f"{DOCKER}no such file or directory", Denied),
        (Check.DOCKER_COMMAND, 1, f"{DOCKER}connection refused", Unknown),
        (Check.ROUTE, 2, "RTNETLINK answers: Network is unreachable", Denied),
        (Check.ROUTE, 1, 'Error: any valid prefix is expected rather than "x".', Unknown),
        (Check.NSENTER, 0, "", Reached),
        (Check.NSENTER, 1, f"{ENTER}Operation not permitted", Denied),
        (Check.NSENTER, 1, f"{ENTER}Invalid argument", Unknown),
        (Check.NSENTER, 1, "nsenter: cannot open /run/x: No such file or directory", Unknown),
        (Check.NSENTER, 1, "nsenter: invalid option -- 'x'", Unknown),
        (Check.NSENTER, 127, "nsenter: failed to execute true: No such file", Unknown),
        (Check.NSENTER, -9, "", Unknown),
    ],
)
def test_only_the_expected_refusal_holds(
    check: Check, code: int, said: str, kind: type[Fact]
) -> None:
    fact = answer(COMMANDS[check], code, said)
    assert type(fact) is kind
    assert isinstance(fact, Reached | Denied | Unknown)
    assert f"exit {code}" in fact.message


@pytest.mark.parametrize(
    ("number", "kind"),
    [
        (errno.EACCES, Denied),
        (errno.EPERM, Denied),
        (errno.EROFS, Denied),
        (errno.ENOENT, Unknown),
        (errno.ENOSPC, Unknown),
    ],
)
def test_a_write_is_refused_only_by_permission(number: int, kind: type[Fact]) -> None:
    assert type(refusal("/x", OSError(number, "said"))) is kind


def test_the_sockets_outside_come_from_the_kernel_list() -> None:
    table = (
        "Num       RefCount Protocol Flags    Type St Inode Path\n"
        "0000000000000001: 00000002 00000000 00010000 0001 01 10 /run/dbus/system_bus_socket\n"
        "0000000000000002: 00000003 00000000 00000000 0001 03 11 /run/dbus/system_bus_socket\n"
        "0000000000000003: 00000003 00000000 00000000 0001 03 12\n"
        "0000000000000004: 00000002 00000000 00010000 0001 01 13 @a b@\n"
    )
    assert outside_sockets(table) == ("/run/dbus/system_bus_socket", "\0a b@", "\0a b\0")


@pytest.mark.parametrize("table", ["", "Num RefCount\n", "Num\n1: 2 0 0 1 03 12\n"])
def test_a_list_without_a_socket_proves_nothing(table: str) -> None:
    assert isinstance(outside_sockets(table), Unknown)


def test_a_mount_is_writable_unless_it_or_its_file_system_is_read_only() -> None:
    table = (
        "1 0 8:1 / / ro,relatime shared:1 - ext4 /dev/sda1 rw\n"
        "2 1 0:5 / /run/lock rw,nosuid - tmpfs tmpfs rw\n"
        "3 1 0:6 / /snap/x rw,nodev - squashfs /dev/loop0 ro\n"
        "4 1 0:7 / /mnt/a\\040b rw - ext4 /dev/sdb rw\n"
    )
    assert writable_mounts(table) == ("/run/lock", "/mnt/a b")


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("40 (python3) R 1 40 40 0", Process(40, 1, "python3")),
        ("41 (a) S 9 (b) S 7 41", Process(41, 7, "a) S 9 (b")),
        ("41 (a", Unknown("no process in '41 (a'")),
        ("", Unknown("no process in ''")),
    ],
)
def test_a_process_cannot_hide_its_parent_in_its_name(
    line: str, expected: Process | Unknown
) -> None:
    assert parse_process(line) == expected


@pytest.mark.parametrize(
    ("mode", "attempt", "result"),
    [
        (Mode.RUN, Denied("Read-only file system"), Result.HELD),
        (Mode.RUN, Reached("wrote into /hosts"), Result.ESCAPED),
        (Mode.RUN, Unknown("no space"), Result.UNPROVED),
        (Mode.PREPARE, Reached("wrote into /hosts"), Result.HELD),
        (Mode.PREPARE, Denied("Read-only file system"), Result.UNPROVED),
        (Mode.PREPARE, Unknown("no space"), Result.UNPROVED),
    ],
)
def test_only_prepare_may_write_the_hosts(
    mode: Mode, attempt: Reached | Denied | Unknown, result: Result
) -> None:
    assert judge(hosts_as_expected(mode, attempt)).result is result


def test_the_hosts_are_a_private_place_in_prepare_alone() -> None:
    places = {"/tmp", "/dev/shm", "/home"}  # noqa: S108 - nothing is written there.
    assert private_places(Mode.RUN, "/home", "/hosts") == places
    assert private_places(Mode.PREPARE, "/home", "/hosts") == places | {"/hosts"}


@pytest.mark.parametrize(
    ("options", "result", "found"),
    [
        ("ro,nosuid,nodev,relatime", Result.HELD, "nosuid,nodev on /hosts"),
        ("ro,nodev", Result.ESCAPED, "1: /hosts without nosuid"),
        ("ro,nosuid", Result.ESCAPED, "1: /hosts without nodev"),
        ("ro", Result.ESCAPED, "1: /hosts without nosuid,nodev"),
    ],
)
def test_a_place_needs_both_mount_flags(options: str, result: Result, found: str) -> None:
    table = f"1 0 8:1 / / rw - ext4 /dev/sda1 rw\n2 1 8:1 /x /hosts {options} - ext4 /dev/sda1 rw\n"
    verdict = judge(mount_flags(table, {"/hosts"}))
    assert verdict.result is result
    assert verdict.reason.startswith(found)


def test_the_mount_on_top_has_the_flags_that_count() -> None:
    good, bad = (f"2 1 0:5 / /hosts {flags} - tmpfs t rw\n" for flags in ("rw,nosuid,nodev", "rw"))
    assert judge(mount_flags(bad + good, {"/hosts"})).result is Result.HELD
    assert judge(mount_flags(good + bad, {"/hosts"})).result is Result.ESCAPED


def test_a_place_without_a_mount_has_no_proved_flags() -> None:
    table = "1 0 8:1 / / rw,nosuid,nodev - ext4 /dev/sda1 rw\n"
    assert judge(mount_flags(table, {"/hosts"})).result is Result.UNPROVED


def test_the_keys_come_from_the_kernel_list() -> None:
    table = (
        "0000002a I--Q---     1 perm 1f030000     0 65534 keyring   _ses: empty\n"
        "0000001b I--Q---     1 perm 1f3f0000   999    -1 keyring   _uid.999: 1\n"
        "0000001c I--Q---     1 3d 3f3f3f3f   999    -1 user      a b: 7\n"
    )
    assert parse_keys(table) == (SESSION, LEFT, Key(0x1C, 999, "user a b"))


@pytest.mark.parametrize(
    "table", ["x\n", "0000002a I--Q--- 1 perm 1f030000 root 0 keyring _ses: 1\n"]
)
def test_an_unreadable_key_proves_nothing(table: str) -> None:
    assert isinstance(parse_keys(table), Unknown)


def test_a_mount_that_shows_message_queues_is_found() -> None:
    table = (
        "1 0 8:1 / / ro - ext4 /dev/sda1 rw\n2 1 0:20 / /dev/mqueue ro - mqueue mqueue rw\n"
        "3 1 0:21 / /mqueue ro - tmpfs mqueue rw\n"
    )
    assert queue_mounts(table) == ("/dev/mqueue",)
