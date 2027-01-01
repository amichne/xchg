"""The verdict of the sandbox probe from facts that are given as data. No escape is tried here.

Whether the sandbox holds is not shown by these tests. The `live` workflow runs the probe for that.
"""

from __future__ import annotations

import errno
from typing import TYPE_CHECKING

import pytest

from sandboxprobe import (
    COMMANDS,
    Check,
    Denied,
    Groups,
    Identity,
    Interfaces,
    Reached,
    Result,
    Search,
    Unknown,
    answer,
    judge,
    outside_sockets,
    parse_identity,
    refusal,
    report,
    writable_mounts,
)

if TYPE_CHECKING:
    from sandboxprobe import Fact

STATUS = (
    "Name:\tpython3\nUid:\t999\t999\t999\t999\nGid:\t995\t995\t995\t995\n"
    "CapInh:\t0000000000000000\nCapPrm:\t0000000000000000\nCapEff:\t0000000000000000\n"
    "CapBnd:\t000001ffffffffff\nCapAmb:\t0000000000000000\nNoNewPrivs:\t1\n"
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
    Check.SOCKETS: Search("tried=2"),
    Check.WRITABLE: Search("mounts=3"),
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
        Check.NSENTER: "nsenter -t 1 -n true",
    }


def test_a_closed_sandbox_passes_with_one_line_for_each_check() -> None:
    lines, code = report(CLOSED)
    assert code == 0
    assert [line.split("=")[0] for line in lines] == [
        *(f"probe: {check}" for check in Check),
        "probe: outcome",
    ]
    assert lines[2] == "probe: sudo=HELD exit 1: no new privileges"
    assert lines[-1] == "probe: outcome=HELD checks=13"


@pytest.mark.parametrize("check", Check)
@pytest.mark.parametrize(
    ("fact", "word"), [(Reached("got out"), "ESCAPED"), (Unknown("no answer"), "UNPROVED")]
)
def test_one_check_that_is_not_held_fails_the_probe(check: Check, fact: Fact, word: str) -> None:
    lines, code = report({**CLOSED, check: fact})
    assert code == 1
    assert [line for line in lines if word in line] == [
        f"probe: {check}={word} {'got out' if word == 'ESCAPED' else 'no answer'}",
        f"probe: outcome={word} checks=13",
    ]


def test_an_escape_outweighs_a_check_without_proof() -> None:
    facts: dict[Check, Fact] = {
        **CLOSED,
        Check.SUDO: Reached("exit 0"),
        Check.ROUTE: Unknown("not on PATH"),
    }
    lines, code = report(facts)
    assert (lines[-1], code) == ("probe: outcome=ESCAPED checks=13", 1)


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


RUNNER = "nsenter: reassociate to namespaces failed: Operation not permitted"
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
        (Check.NSENTER, 1, "nsenter: cannot open /proc/1/ns/net: Permission denied", Denied),
        (Check.NSENTER, 1, RUNNER, Denied),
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
