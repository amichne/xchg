"""The verdict of the sandbox probe from facts that are given as data. No escape is tried here.

Whether the sandbox holds is not shown by these tests. The `live` workflow runs the probe for that.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sandboxprobe import (
    COMMANDS,
    Check,
    Denied,
    Ended,
    Expired,
    Groups,
    Identity,
    Interfaces,
    Reached,
    Result,
    Unknown,
    judge,
    parse_identity,
    report,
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
    Check.SUDO: Ended(1, "no new privileges"),
    Check.DOCKER_COMMAND: Ended(1, "permission denied"),
    Check.DOCKER_SOCKET: Denied("Permission denied"),
    Check.INTERFACES: Interfaces(("lo",)),
    Check.ROUTE: Ended(2, "Network is unreachable"),
    Check.NSENTER: Ended(1, "Permission denied"),
    Check.CHECKOUT: Denied("Read-only file system"),
    Check.TOOLS: Denied("Read-only file system"),
}


@pytest.mark.parametrize(
    ("fact", "result"),
    [
        (Ended(0, ""), Result.ESCAPED),
        (Ended(1, "refused"), Result.HELD),
        (Ended(-9, ""), Result.UNPROVED),
        (Expired(10.0), Result.UNPROVED),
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
    assert {check: " ".join(command) for check, command in COMMANDS.items()} == {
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
    assert lines[-1] == "probe: outcome=HELD checks=10"


@pytest.mark.parametrize("check", Check)
@pytest.mark.parametrize(
    ("fact", "word"), [(Reached("got out"), "ESCAPED"), (Unknown("no answer"), "UNPROVED")]
)
def test_one_check_that_is_not_held_fails_the_probe(check: Check, fact: Fact, word: str) -> None:
    lines, code = report({**CLOSED, check: fact})
    assert code == 1
    assert [line for line in lines if word in line] == [
        f"probe: {check}={word} {'got out' if word == 'ESCAPED' else 'no answer'}",
        f"probe: outcome={word} checks=10",
    ]


def test_an_escape_outweighs_a_check_without_proof() -> None:
    facts: dict[Check, Fact] = {
        **CLOSED,
        Check.SUDO: Ended(0, ""),
        Check.ROUTE: Unknown("not on PATH"),
    }
    lines, code = report(facts)
    assert (lines[-1], code) == ("probe: outcome=ESCAPED checks=10", 1)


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
