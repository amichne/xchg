"""What a record accepts and keeps depends on its rows, and not on their order or their calls."""

from __future__ import annotations

from dataclasses import replace
from itertools import combinations, pairwise, permutations
from random import Random
from typing import TYPE_CHECKING

import pytest
from test_host_record import EMPTY, LOST, ONE, REGRESSED, TIMED_OUT, TWO, attempt, code, files, row

from xchg.hostrecord import (
    Concluded,
    Confirmed,
    Gap,
    Grown,
    Inconclusive,
    Instant,
    NoKey,
    SameArtifact,
    StopCode,
    Unidentified,
    Version,
    append,
    key_of,
)
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from xchg.hostrecord import Row

LOST_ROW = replace(row("1.0.0"), artifact=LOST)
RAN = row("1.0.0")
SAME = replace(row("1.1.0"), result=Concluded(Confirmed(), SameArtifact(Version("1.0.0"))))
ACCEPTED = [
    [attempt(StopCode.TIMED_OUT, 1), row("0.180.0"), attempt(StopCode.UNFINISHED, 2)],
    [RAN, LOST_ROW, row("1.1.0")],
    [RAN, LOST_ROW, replace(RAN, ran_at=Instant("2027-01-03T00:00:00Z"))],
    [LOST_ROW, replace(LOST_ROW, artifact=Unidentified(Gap.PACKAGE_MISSING)), RAN],
]
REJECTED = [
    ([LOST_ROW, RAN, row("1.1.0", REGRESSED)], "OUTCOME_CONFLICT"),
    ([RAN, LOST_ROW, replace(RAN, artifact=files(ONE))], "ARTIFACT_CONFLICT"),
    ([LOST_ROW, RAN, replace(row("1.0.0", REGRESSED), artifact=LOST)], "OUTCOME_CONFLICT"),
]


def said(one: Row) -> object:
    """What a row says, without when and where it ran. Each inconclusive attempt is its own."""
    if isinstance(one.result, Inconclusive):
        return one
    key = key_of(one.artifact)
    return one.subject, "no key" if isinstance(key, NoKey) else key, one.result


def splits(rows: Sequence[Row]) -> Iterator[list[Sequence[Row]]]:
    """Every way to give the rows, in their order, to one call or more."""
    for count in range(len(rows)):
        for cuts in combinations(range(1, len(rows)), count):
            yield [rows[a:b] for a, b in pairwise((0, *cuts, len(rows)))]


def verdict(calls: Sequence[Sequence[Row]]) -> str | frozenset[object]:
    """The code of the first call that rejects, or what the record says in the end."""
    record = EMPTY
    for rows in calls:
        try:
            found = append(record, rows)
        except Rejected as rejection:
            return rejection.code
        if isinstance(found, Grown):
            record = found.record
    return frozenset(map(said, record.rows))


def verdicts(rows: Sequence[Row]) -> set[str | frozenset[object]]:
    return {verdict(calls) for order in permutations(rows) for calls in splits(order)}


@pytest.mark.parametrize("rows", ACCEPTED)
def test_rows_that_agree_are_kept_in_every_order(rows: list[Row]) -> None:
    assert verdicts(rows) == {frozenset(map(said, rows))}


@pytest.mark.parametrize(("rows", "expected"), REJECTED)
def test_a_contradiction_rejects_in_every_order(rows: list[Row], expected: str) -> None:
    assert verdicts(rows) == {expected}


def test_a_reference_follows_the_run_that_has_its_key() -> None:
    """The one order that counts. A row without a key before the run changes nothing."""
    rows = [LOST_ROW, RAN, SAME]
    for order in permutations(rows):
        expected = (
            frozenset(map(said, rows))
            if order.index(RAN) < order.index(SAME)
            else "NO_STORED_OUTPUT"
        )
        assert {verdict(calls) for calls in splits(order)} == {expected}


def test_two_references_of_one_version_are_two_facts() -> None:
    middle = row("1.0.5")
    other = replace(SAME, result=Concluded(Confirmed(), SameArtifact(Version("1.0.5"))))
    found = {verdict([[RAN, middle, *order]]) for order in permutations([SAME, other])}
    assert found == {frozenset(map(said, [RAN, middle, SAME, other]))}


def contradictions(rows: Sequence[Row]) -> set[str]:
    """The rule for two rows, written once more without a history."""
    found: set[str] = set()
    for a, b in combinations(rows, 2):
        if isinstance(a.result, Inconclusive) or isinstance(b.result, Inconclusive):
            continue
        version = a.subject == b.subject
        keyed = LOST not in (a.artifact, b.artifact)
        if version and keyed and a.artifact != b.artifact:
            found.add("ARTIFACT_CONFLICT")
        elif (version or (keyed and a.artifact == b.artifact)) and a.result != b.result:
            found.add("OUTCOME_CONFLICT")
    return found


@pytest.mark.parametrize("seed", range(60))
def test_the_order_of_any_four_runs_does_not_count(seed: int) -> None:
    random = Random(seed)  # noqa: S311 - a fixed seed gives every run the same rows.
    rows = [
        replace(
            row(
                random.choice(("1.0.0", "1.1.0")),
                random.choice((Confirmed(), Confirmed(), Confirmed(), REGRESSED, TIMED_OUT)),
            ),
            artifact=random.choice((files(ONE), files(ONE), files(TWO), LOST)),
        )
        for _ in range(4)
    ]
    codes = contradictions(rows)
    found = verdicts(rows)
    if codes:
        assert found <= codes
    else:
        assert found == {frozenset(map(said, rows))}


def test_a_later_identified_run_gives_a_version_its_key() -> None:
    known = append(EMPTY, [LOST_ROW])
    assert isinstance(known, Grown)
    assert code(lambda: append(known.record, [SAME])) == "NO_STORED_OUTPUT"
    found = append(known.record, [RAN, SAME])
    assert isinstance(found, Grown)
    assert found.record.rows == (LOST_ROW, RAN, SAME)
