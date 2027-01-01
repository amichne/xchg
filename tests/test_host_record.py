"""The host record as values: the key of a binary, growth, and lookup."""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest

from xchg.hookbinding import Event
from xchg.hostrecord import (
    CONTRADICTION,
    ActionsRun,
    ArtifactKey,
    Basis,
    Binary,
    Commit,
    Concluded,
    Confirmed,
    Contradicted,
    Difference,
    EventFeature,
    Executable,
    FileDigest,
    Gap,
    Grown,
    Identified,
    Inconclusive,
    Instant,
    Integrity,
    KnownBinary,
    LiveHost,
    NoControl,
    NoIntegrity,
    NoKey,
    NoPrior,
    NoRow,
    Observation,
    Package,
    PriorVersion,
    Provider,
    Ran,
    Record,
    Regressed,
    Row,
    Run,
    SameArtifact,
    StopCode,
    StoredOutput,
    Subject,
    Unchanged,
    Unidentified,
    UnknownBinary,
    Unstable,
    Version,
    Withheld,
    WithheldReason,
    advance,
    append,
    control_of,
    current_row,
    key_of,
    known_binary,
    output_path,
    prior_of,
    rows_of,
)
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from collections.abc import Callable

    from xchg.hostrecord import Conclusive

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
STOP = Run(Event.STOP, "stop")
REGRESSED = Regressed((STOP,), (), frozenset({EventFeature.HOOK_EVENT_STOP}))
TIMED_OUT = Inconclusive(StopCode.TIMED_OUT)


def row(version: str, outcome: Conclusive | Inconclusive | None = None) -> Row:
    found = outcome or Confirmed()
    return Row(
        Subject(LiveHost.CODEX, Version(version), CASE, BASIS),
        files(ONE, TWO),
        Commit("0" * 40),
        Provider.RESPONSES,
        Instant("2027-01-02T03:04:05Z"),
        ActionsRun("https://github.com/o/r/actions/runs/1"),
        NoPrior(),
        found if isinstance(found, Inconclusive) else Concluded(found, Ran()),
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
    "text",
    ["0.180.0", "0.181.0-alpha.9", "0.180.0-alpha.5.1", "1.0.130-23", "1.0.122-1.unstable.r4.gb9"],
)
def test_the_released_forms_of_the_three_packages_are_exact(text: str) -> None:
    assert str(Version(text)) == text


@pytest.mark.parametrize(
    "text",
    [
        *("latest", "^1.0.0", "~1.0.0", ">=1.0.0", "1.x", "1.0", "1", "*", "", "1.0.0 || 2.0.0"),
        *("v1.0.0", "01.0.0", "1.0.0-", "1.0.0-01", "1.0.0-a..b", "1.0.0\n", "1.0.0/../x", "1.0.٣"),
        *("0.180.0-linux-x64", "1.0.0+build", "../0.1.0", "0.1.0-" + "a" * 60),
    ],
)
def test_a_range_a_tag_or_a_platform_build_is_no_version(text: str) -> None:
    assert code(lambda: Version(text)) == "VERSION_NOT_EXACT"


@pytest.mark.parametrize("text", ["a" * 64, "sha256:" + "A" * 64, "sha256:../../x", "sha256:"])
def test_only_a_whole_digest_is_a_digest(text: str) -> None:
    assert code(lambda: Basis(text)) == "INVALID_DIGEST"
    assert code(lambda: FileDigest(text)) == "INVALID_DIGEST"


@pytest.mark.parametrize(
    "text",
    [
        *(
            "",
            "sha512-",
            "sha512-!",
            "md5-AAAA",
            "sha1-2jmj7l5rSw0yVb/vlWAYkK/YBwk=",
            "sha256-AAAA",
        ),
        *(f"sha256-{'A' * 42}B=", f"sha512-{'A' * 85}A== sha512-{'B' * 85}A=="),
    ],
)
def test_only_one_digest_in_its_usual_form_is_an_integrity_value(text: str) -> None:
    assert code(lambda: Integrity(text)) == "INVALID_DIGEST"


def test_a_stored_output_has_one_place_below_the_runs() -> None:
    subject = Subject(LiveHost.CODEX, Version("0.181.0-alpha.9"), CASE, BASIS)
    path = PurePosixPath(f"v1/runs/codex/0.181.0-alpha.9/{CASE}/{'a' * 64}.json")
    assert output_path(subject) == StoredOutput(subject, (Observation(()),)).path == path


def test_a_new_case_with_a_known_basis_gets_a_file_of_its_own() -> None:
    subject = row("0.180.0").subject
    others = [replace(subject, case="twin"), replace(subject, version=Version("0.180.1"))]
    others += [replace(subject, host=LiveHost.CLAUDE), replace(subject, basis=OTHER_BASIS)]
    assert len({output_path(each) for each in (subject, *others)}) == 5
    assert code(lambda: replace(subject, case="a/b")) == "INVALID_NAME"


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
    first, second = row("0.180.0"), replace(row("0.181.0", REGRESSED), artifact=files(ONE))
    assert append(grown(first), [second]) == Grown(Record(2, (first, second)), ())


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


def test_one_version_has_one_conclusive_outcome_also_without_a_key() -> None:
    first, second = (replace(row("0.180.0", o), artifact=LOST) for o in (Confirmed(), REGRESSED))
    assert code(lambda: grown(first, second)) == "OUTCOME_CONFLICT"


def test_a_repeat_with_another_binary_rejects() -> None:
    record = grown(row("0.180.0"))
    other = replace(row("0.180.0"), artifact=files(ONE))
    assert code(lambda: append(record, [other])) == "ARTIFACT_CONFLICT"
    unknown = replace(row("0.180.0"), artifact=LOST)
    assert append(record, [unknown]) == Grown(Record(2, (*record.rows, unknown)), ())
    assert append(grown(unknown), [unknown]) == Unchanged((unknown,))


def attempt(stop: StopCode, day: int) -> Row:
    return replace(row("0.180.0", Inconclusive(stop)), ran_at=Instant(f"2027-01-0{day}T00:00:00Z"))


ATTEMPTS = [
    attempt(StopCode.TIMED_OUT, 1),
    attempt(StopCode.TIMED_OUT, 2),
    attempt(StopCode.UNFINISHED, 3),
]


def test_a_withheld_case_contradicts_nothing_and_stays() -> None:
    """A later result is the normal way on, and a contradiction can follow a result."""
    for reason in WithheldReason:
        gone = replace(row("0.180.0"), result=Withheld(reason))
        again = replace(gone, ran_at=Instant("2027-01-03T00:00:00Z"))
        assert len(grown(gone, again, row("0.180.0")).rows) == 3
        assert len(grown(row("0.180.0", REGRESSED), gone).rows) == 2
        assert append(grown(gone), [gone]) == Unchanged((gone,))
        late = current_row(grown(gone, row("0.180.0", TIMED_OUT), again), gone.subject)
        contradicted = reason is WithheldReason.RECORD_CONTRADICTED
        assert late == (Contradicted(NoRow(), gone) if contradicted else again)
        done, found = row("0.180.0"), current_row(grown(row("0.180.0"), gone), gone.subject)
        assert found == (Contradicted(done, gone) if contradicted else done)


@pytest.mark.parametrize("conclusive", [[], [row("0.180.0")], [row("0.180.0", REGRESSED)]])
def test_an_inconclusive_attempt_contradicts_nothing(conclusive: list[Row]) -> None:
    rows = [*ATTEMPTS[:2], *conclusive, ATTEMPTS[2]]
    record = EMPTY
    for each in rows:
        found = append(record, [each])
        assert isinstance(found, Grown)
        record = found.record
    assert record == Record(len(rows), tuple(rows))
    assert append(record, [ATTEMPTS[0]]) == Unchanged((ATTEMPTS[0],))


def test_one_binary_has_one_conclusive_outcome_at_every_version() -> None:
    first, second = row("0.180.0"), row("0.181.0", REGRESSED)
    assert code(lambda: grown(first, second)) == "OUTCOME_CONFLICT"
    assert len(grown(first, replace(second, artifact=files(ONE))).rows) == 2
    unknown = (replace(first, artifact=LOST), replace(second, artifact=LOST))
    assert len(grown(*unknown).rows) == 2
    twin = replace(second, subject=replace(second.subject, case="twin"))
    assert len(grown(first, twin).rows) == 2


def test_a_contradiction_is_the_state_of_every_version_with_the_binary() -> None:
    """The run that contradicted `0.181.0` had no key. The rows of that version have one."""
    first, second = row("0.180.0"), row("0.181.0")
    gone = replace(second, artifact=LOST, result=CONTRADICTION)
    other = replace(row("0.182.0"), artifact=files(ONE))
    twin = replace(first, subject=replace(first.subject, basis=OTHER_BASIS))
    claude = replace(first, subject=replace(first.subject, host=LiveHost.CLAUDE))
    record = grown(gone, first, second, other, twin, claude)
    key = key_of(first.artifact)
    assert isinstance(key, ArtifactKey)
    assert current_row(record, first.subject) == Contradicted(first, gone)
    assert current_row(record, second.subject) == Contradicted(second, gone)
    assert current_row(record, Binary(key, BASIS, CASE)) == Contradicted(first, gone)
    for kept in (other, twin, claude):
        assert current_row(record, kept.subject) == kept
    assert current_row(record, row("0.183.0").subject) == NoRow()


def test_the_current_row_is_the_conclusive_one_else_the_newest_attempt() -> None:
    subject, done = row("0.180.0").subject, row("0.180.0", REGRESSED)
    same = replace(row("0.181.0"), result=Concluded(REGRESSED, SameArtifact(Version("0.180.0"))))
    key = key_of(done.artifact)
    assert isinstance(key, ArtifactKey)
    binary = Binary(key, BASIS, CASE)
    for about in (subject, binary):
        assert current_row(EMPTY, about) == NoRow()
        assert current_row(grown(*ATTEMPTS), about) == ATTEMPTS[2]
        assert current_row(grown(*ATTEMPTS[:2], done, same, ATTEMPTS[2]), about) == done
    assert current_row(grown(done, same), same.subject) == same


def test_the_same_binary_at_another_version_needs_no_run() -> None:
    same = replace(row("0.181.0"), result=Concluded(Confirmed(), SameArtifact(Version("0.180.0"))))
    assert grown(row("0.180.0"), same).rows[1] == same
    assert code(lambda: append(EMPTY, [same])) == "NO_STORED_OUTPUT"
    changed = replace(same, artifact=files(ONE))
    assert code(lambda: grown(row("0.180.0"), changed)) == "ARTIFACT_CONFLICT"


def test_a_known_binary_is_a_version_that_ran() -> None:
    first = row("0.180.0")
    same = replace(row("0.181.0"), result=Concluded(Confirmed(), SameArtifact(Version("0.180.0"))))
    record, next_one = grown(first, same), row("0.182.0")
    assert known_binary(record, next_one.subject, first.artifact) == KnownBinary(
        SameArtifact(Version("0.180.0")), Confirmed(), Provider.RESPONSES
    )
    assert known_binary(record, first.subject, first.artifact) == UnknownBinary()
    assert known_binary(record, next_one.subject, LOST) == UnknownBinary()


START = Run(Event.SESSION_START, "start")
BOTH = frozenset({EventFeature.HOOK_EVENT_STOP, EventFeature.HOOK_EVENT_SESSION_START})
UNSTABLE = Unstable((STOP,), (), frozenset({EventFeature.HOOK_EVENT_STOP}))


def test_an_unstable_version_keeps_its_one_outcome() -> None:
    """A later run that matches is what an unstable host does too, so it takes nothing back."""
    record = grown(row("0.180.0", UNSTABLE), row("0.180.0", TIMED_OUT))
    assert append(record, [row("0.180.0", UNSTABLE)]) == Unchanged((row("0.180.0", UNSTABLE),))
    for outcome in (Confirmed(), REGRESSED):
        for version in ("0.180.0", "0.181.0"):
            later = row(version, outcome)
            assert code(lambda later=later: append(record, [later])) == "OUTCOME_CONFLICT"
            assert code(lambda later=later: grown(later, record.rows[0])) == "OUTCOME_CONFLICT"
    assert current_row(record, record.rows[0].subject) == record.rows[0]
    assert prior_of(record, row("0.181.0").subject) == NoPrior()


def test_a_regression_with_two_differences_has_no_order() -> None:
    one, other = Difference((STOP,), ()), Difference((START,), ())
    first = Regressed(one.missing, one.unexpected, BOTH, other)
    second = Regressed(other.missing, other.unexpected, BOTH, one)
    assert first == second
    assert first != Regressed(one.missing, one.unexpected, BOTH)
    record = grown(row("0.180.0", first))
    assert isinstance(append(record, [row("0.180.0", second)]), Unchanged)


@pytest.mark.parametrize(
    "make",
    [
        lambda: Unstable((), (), BOTH),
        lambda: Unstable((STOP,), (), frozenset()),
        lambda: Regressed((STOP,), (), BOTH, Difference((STOP,), ())),
        lambda: Regressed((STOP,), (), REGRESSED.scope, Difference((START,), ())),
        lambda: Difference((), ()),
        lambda: Difference((STOP,), (STOP,)),
    ],
)
def test_an_outcome_of_two_runs_names_what_differed(make: Callable[[], object]) -> None:
    assert code(make) == "INVALID_OUTCOME"


@pytest.mark.parametrize("count", [0, 3])
def test_a_stored_output_has_one_or_two_runs(count: int) -> None:
    made = (Observation(()),) * count
    assert code(lambda: StoredOutput(row("0.180.0").subject, made)) == "INVALID_OUTPUT"


def test_the_control_is_the_prior_else_the_nearest_confirmed_version() -> None:
    """`0.176.1` has no confirmed lower version, and a higher one tests the runner as well."""
    stale = replace(row("0.176.2"), subject=replace(row("0.176.2").subject, basis=OTHER_BASIS))
    lost = replace(row("0.176.3", REGRESSED), artifact=files(ONE))
    record = grown(row("0.178.0"), row("0.177.0"), stale, lost)
    for version, control in (
        ("0.176.1", "0.177.0"),
        ("0.177.5", "0.177.0"),
        ("0.179.0", "0.178.0"),
    ):
        found = control_of(record, row(version).subject)
        assert not isinstance(found, NoControl)
        assert found.version == Version(control)
    assert control_of(grown(stale, lost), row("0.179.0").subject) == NoControl()
    assert control_of(grown(row("0.177.0")), row("0.177.0").subject) == NoControl()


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
    other_case = replace(old, subject=replace(old.subject, case="twin"))
    other_files = replace(row("0.182.0"), artifact=files(ONE))
    unknown = replace(row("0.183.0"), artifact=LOST)
    record = grown(old, new, other_basis, other_case, other_files, unknown)
    assert rows_of(record, old.subject) == (old,)
    key = key_of(files(ONE, TWO, package="B"))
    assert isinstance(key, ArtifactKey)
    assert rows_of(record, Binary(key, BASIS, CASE)) == (old, new)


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
    claude = replace(row("0.178.6"), subject=replace(row("0.178.6").subject, host=LiveHost.CLAUDE))
    rest = [
        replace(row("0.178.1", REGRESSED), artifact=files(ONE)),
        row("0.178.2", TIMED_OUT),
        other,
        claude,
    ]
    stale = replace(row("0.178.7"), subject=replace(row("0.178.7").subject, basis=OTHER_BASIS))
    found = prior_of(grown(*confirmed, *rest, stale), row(below).subject)
    assert found == (NoPrior() if prior is None else PriorVersion(Version(prior)))
