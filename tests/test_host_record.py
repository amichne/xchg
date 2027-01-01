"""The host record as values: the key of a binary, growth, and lookup."""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest

from xchg.hookbinding import Event
from xchg.hostrecord import (
    ActionsRun,
    ArtifactKey,
    Basis,
    Commit,
    Confirmed,
    Executable,
    Feature,
    FileDigest,
    Gap,
    Grown,
    HookRun,
    Identified,
    Inconclusive,
    Instant,
    Integrity,
    NoIntegrity,
    NoKey,
    NoOutput,
    NoPrior,
    Package,
    PriorVersion,
    Provider,
    Ran,
    Record,
    Regressed,
    Row,
    SameArtifact,
    StopCode,
    Subject,
    Unchanged,
    Unidentified,
    Version,
    advance,
    append,
    key_of,
    output_path,
    prior_of,
    rows_about,
    rows_of_binary,
)
from xchg.jsonvalue import Rejected
from xchg.nativehooks import HookHost

if TYPE_CHECKING:
    from collections.abc import Callable

    from xchg.hostrecord import Outcome

CASE = "codex-default-file"
BASIS, OTHER_BASIS = (Basis("sha256:" + digit * 64) for digit in "ab")
ONE, TWO = (FileDigest("sha256:" + digit * 64) for digit in "12")
EMPTY = Record(0, ())


def files(*digests: FileDigest, package: str = "A") -> Identified:
    return Identified(
        (Package("@openai/codex", Integrity(f"sha512-{package * 85}A==")),),
        tuple(Executable(f"bin/{at}", digest) for at, digest in enumerate(digests)),
    )


LOST = Unidentified(Gap.LOCK_UNREADABLE)
STOP = HookRun(Event.STOP, "stop")
REGRESSED = Regressed((STOP,), (), frozenset({Feature.HOOK_EVENT_STOP}))
TIMED_OUT = Inconclusive(StopCode.TIMED_OUT)


def row(version: str, outcome: Outcome | None = None) -> Row:
    found = outcome or Confirmed()
    return Row(
        Subject(HookHost.CODEX, Version(version), CASE, BASIS),
        files(ONE, TWO),
        Commit("0" * 40),
        Provider.RESPONSES,
        Instant("2027-01-02T03:04:05Z"),
        ActionsRun("https://github.com/o/r/actions/runs/1"),
        NoPrior(),
        found,
        NoOutput() if isinstance(found, Inconclusive) else Ran(),
    )


def grown(*rows: Row) -> Record:
    found = append(EMPTY, rows)
    assert isinstance(found, Grown)
    return found.record


def code(action: Callable[[], object]) -> str:
    with pytest.raises(Rejected) as rejection:
        _ = action()
    return rejection.value.code


def test_versions_have_the_order_of_semantic_versions() -> None:
    ordered = [
        *("0.99.0", "0.176.0", "0.176.1", "0.177.0-alpha", "0.177.0-alpha.2", "0.177.0-alpha.10"),
        *("0.177.0-alpha.x", "0.177.0-beta", "0.177.0", "1.0.130-9", "1.0.130-23", "1.0.130-rc"),
        *("1.0.130", "2.0.0"),
    ]
    versions = [Version(text) for text in ordered]
    assert all(lower < higher and not higher < lower for lower, higher in pairwise(versions))


@pytest.mark.parametrize(
    "text", ["latest", "0.1", "../0.1.0", "0.1.0/..", "0.1.0-linux-x64", "0.1.0-" + "a" * 60]
)
def test_only_an_exact_version_is_a_version(text: str) -> None:
    assert code(lambda: Version(text)) == "VERSION_NOT_EXACT"


@pytest.mark.parametrize("text", ["a" * 64, "sha256:" + "A" * 64, "sha256:../../x", "sha256:"])
def test_only_a_whole_digest_is_a_basis(text: str) -> None:
    assert code(lambda: Basis(text)) == "INVALID_DIGEST"


def test_a_stored_output_has_one_place_below_the_runs() -> None:
    path = output_path(HookHost.CODEX, Version("0.181.0-alpha.9"), BASIS)
    assert path == PurePosixPath(f"v1/runs/codex/0.181.0-alpha.9/{'a' * 64}.json")


def test_the_key_is_the_executable_files_and_not_the_packages() -> None:
    assert key_of(files(ONE, TWO)) == key_of(files(TWO, ONE, package="B"))
    assert key_of(files(ONE)) != key_of(files(ONE, TWO))
    plain = replace(files(ONE), packages=(Package("@openai/codex", NoIntegrity()),))
    assert key_of(plain) == ArtifactKey(frozenset({ONE}))


def test_an_unidentified_artifact_is_the_same_as_no_other_one() -> None:
    assert isinstance(key_of(LOST), NoKey)
    assert key_of(LOST) != key_of(LOST)
    assert code(lambda: files()) == "INVALID_ARTIFACT"
    assert code(lambda: ArtifactKey(frozenset())) == "INVALID_ARTIFACT"


def test_new_rows_follow_the_old_ones_under_the_next_sequence() -> None:
    first = grown(row("0.180.0"))
    assert append(first, [row("0.181.0", REGRESSED)]) == Grown(
        Record(2, (row("0.180.0"), row("0.181.0", REGRESSED))), ()
    )


def test_a_repeat_keeps_the_first_row_and_is_named() -> None:
    record = grown(row("0.180.0"))
    again = replace(row("0.180.0"), ran_at=Instant("2027-01-03T00:00:00Z"))
    assert append(record, [again]) == Unchanged((again,))
    assert append(record, []) == Unchanged(())
    new = row("0.181.0")
    assert append(record, [again, new, new]) == Grown(Record(2, (*record.rows, new)), (again, new))


@pytest.mark.parametrize("held", [EMPTY, grown(row("0.180.0"))])
def test_a_repeat_with_another_outcome_rejects(held: Record) -> None:
    rows = [row("0.180.0"), row("0.180.0", REGRESSED)]
    assert code(lambda: append(held, rows)) == "OUTCOME_CONFLICT"


def test_a_repeat_with_another_binary_rejects() -> None:
    record = grown(row("0.180.0"))
    other = replace(row("0.180.0"), artifact=files(ONE))
    assert code(lambda: append(record, [other])) == "ARTIFACT_CONFLICT"
    unknown = replace(row("0.180.0"), artifact=LOST)
    assert append(record, [unknown]) == Unchanged((unknown,))


def test_a_second_attempt_can_follow_an_inconclusive_one() -> None:
    record = grown(row("0.180.0", TIMED_OUT), row("0.180.0"))
    assert [type(found.outcome) for found in record.rows] == [Inconclusive, Confirmed]


def test_the_same_binary_at_another_version_needs_no_run() -> None:
    same = replace(row("0.181.0"), evidence=SameArtifact(Version("0.180.0")))
    assert grown(row("0.180.0"), same).rows[1] == same
    assert code(lambda: append(EMPTY, [same])) == "NO_STORED_OUTPUT"
    changed = replace(same, artifact=files(ONE))
    assert code(lambda: grown(row("0.180.0"), changed)) == "ARTIFACT_CONFLICT"


def test_a_newer_document_replaces_the_one_that_is_held() -> None:
    first = grown(row("0.180.0"))
    second = Record(5, (*first.rows, row("0.181.0")))
    assert advance(first, second) is second
    assert code(lambda: advance(second, first)) == "STALE_SEQUENCE"
    assert code(lambda: advance(first, first)) == "STALE_SEQUENCE"
    lost = Record(6, (row("0.181.0"),))
    assert code(lambda: advance(second, lost)) == "HISTORY_REWRITTEN"


def test_lookup_by_subject_and_by_binary() -> None:
    old, new = row("0.180.0"), row("0.181.0")
    other_basis = replace(old, subject=replace(old.subject, basis=OTHER_BASIS))
    other_files = replace(row("0.182.0"), artifact=files(ONE))
    unknown = replace(row("0.183.0"), artifact=LOST)
    record = grown(old, new, other_basis, other_files, unknown)
    assert rows_about(record, old.subject) == (old,)
    key = key_of(files(ONE, TWO, package="B"))
    assert isinstance(key, ArtifactKey)
    assert rows_of_binary(record, key, BASIS) == (old, new)


@pytest.mark.parametrize(
    ("below", "prior"),
    [
        ("0.177.0", "0.176.1"),
        ("0.178.0-alpha.1", "0.177.0"),
        ("0.179.0", "0.178.0-alpha.10"),
        ("0.176.1", "0.176.0"),
        ("0.176.0", None),
    ],
)
def test_the_prior_is_the_highest_confirmed_lower_version(below: str, prior: str | None) -> None:
    """`0.176.1` came after `0.177.0`, and it is still the lower one."""
    versions = ("0.176.0", "0.177.0", "0.176.1", "0.178.0-alpha.9", "0.178.0-alpha.10")
    confirmed = [row(version) for version in versions]
    other = replace(row("0.178.5"), subject=replace(row("0.178.5").subject, case="other"))
    claude = replace(row("0.178.6"), subject=replace(row("0.178.6").subject, host=HookHost.CLAUDE))
    rest = [row("0.178.1", REGRESSED), row("0.178.2", TIMED_OUT), other, claude]
    found = prior_of(grown(*confirmed, *rest), HookHost.CODEX, CASE, Version(below))
    assert found == (NoPrior() if prior is None else PriorVersion(Version(prior)))
