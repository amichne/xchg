"""Which released versions of a host the daily job tries, from a registry document and the record."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from support import ROOT
from test_host_record import (
    BASIS,
    CASE,
    EMPTY,
    ONE,
    OTHER_BASIS,
    REGRESSED,
    TIMED_OUT,
    TWO,
    files,
    grown,
    row,
)

from xchg.hostrecord import (
    CONTRADICTION,
    Confirmed,
    Instant,
    LiveHost,
    Observation,
    PlaceFeature,
    Record,
    Version,
    Withheld,
    WithheldReason,
)
from xchg.jsonvalue import JsonObject, Rejected, dumps
from xchglive.feature import Proof
from xchglive.install import Pin
from xchglive.recording import Side
from xchglive.releases import (
    Exclusion,
    Listing,
    Published,
    Selection,
    candidates,
    named,
    read_listing,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from xchg.hostrecord import Inconclusive, Row
    from xchg.hostrecord import Regressed as RegressedOutcome

PACKAGE = "@openai/codex"
PIN = Pin(PACKAGE, Version("0.177.0"))
LISTING = read_listing(LiveHost.CODEX, PIN, (ROOT / "tests/data/npm-codex.json").read_bytes())
LATER = Instant("2027-01-01T00:00:00Z")
PROOF = Proof(LiveHost.CODEX, frozenset({PlaceFeature.HOOKS_DEFAULT_PLACE}), Observation(()))
SIDE = Side(CASE, BASIS, PROOF, {})


def document(times: dict[str, str], **fields: object) -> bytes:
    raw: JsonObject = {
        "name": PACKAGE,
        "versions": {name: {} for name in times},
        "time": {"created": "2026-01-01T00:00:00.000Z", **times},
    }
    return dumps({**raw, **fields})  # pyright: ignore[reportArgumentType]


def listing(times: dict[str, str]) -> Listing:
    return read_listing(
        LiveHost.CODEX, PIN, document({"0.177.0": "2026-12-01T00:00:00.000Z", **times})
    )


def chosen(found: Selection) -> list[str]:
    return [each.version.text for each in found.chosen]


def reasons(found: Selection) -> dict[str, Exclusion]:
    return {str(each.name): each.reason for each in found.excluded}


def code(action: Callable[[], object]) -> str:
    with pytest.raises(Rejected) as rejection:
        _ = action()
    return rejection.value.code


def test_a_backport_is_selected_by_its_date_and_each_exclusion_has_a_reason() -> None:
    """`0.176.1` is lower than the baseline `0.177.0`, and it appeared after it."""
    found = candidates(EMPTY, LISTING, [SIDE], LATER)
    assert chosen(found) == ["0.176.1", "0.178.0"]
    assert reasons(found) == {
        "0.176.0": Exclusion.NOT_AFTER_BASELINE,
        "0.177.0": Exclusion.NOT_AFTER_BASELINE,
        "0.177.0-linux-x64": Exclusion.PLATFORM_BUILD,
        "0.178.0-alpha.1": Exclusion.PRE_RELEASE,
        "0.178.0-linux-x64": Exclusion.PLATFORM_BUILD,
    }


def test_the_registry_forms_of_every_host_have_a_reason() -> None:
    day = "2026-12-02T00:00:00.000Z"
    names = {
        "1.0.130-23": Exclusion.PRE_RELEASE,
        "0.178.0-alpha.2-darwin-arm64": Exclusion.PLATFORM_BUILD,
        "0.178.0-win32-x64": Exclusion.PLATFORM_BUILD,
        "1.0.0+build": Exclusion.UNREADABLE_VERSION,
        "latest\n::error::": Exclusion.UNREADABLE_VERSION,
    }
    found = candidates(EMPTY, listing(dict.fromkeys(names, day)), [SIDE], LATER)
    assert chosen(found) == []
    assert {name: reasons(found)[name] for name in names if name.isprintable()} == {
        name: reason for name, reason in names.items() if name.isprintable()
    }
    assert all(name.isprintable() for name in reasons(found))
    assert len(found.excluded) == len(names) + 1


@pytest.mark.parametrize(
    ("published", "old_enough"),
    [
        ("2026-12-30T23:59:59.999Z", True),
        ("2026-12-31T00:00:00.000Z", True),
        ("2026-12-31T00:00:00.001Z", False),
        ("2027-06-01T00:00:00.000Z", False),
    ],
)
def test_a_release_is_a_candidate_from_exactly_24_hours(published: str, old_enough: bool) -> None:  # noqa: FBT001
    found = candidates(EMPTY, listing({"0.178.0": published}), [SIDE], LATER)
    assert chosen(found) == (["0.178.0"] if old_enough else [])
    assert reasons(found).get("0.178.0") == (None if old_enough else Exclusion.UNDER_24_HOURS)


def test_a_release_at_the_instant_of_the_baseline_is_not_after_it() -> None:
    found = candidates(EMPTY, listing({"0.178.0": "2026-12-01T00:00:00.000Z"}), [SIDE], LATER)
    assert reasons(found)["0.178.0"] is Exclusion.NOT_AFTER_BASELINE


def test_the_oldest_five_releases_are_selected() -> None:
    """The order of the versions is the reverse of the order of the dates."""
    times = {f"0.18{9 - day}.0": f"2026-12-{day + 10}T00:00:00.000Z" for day in range(7)}
    found = candidates(EMPTY, listing(times), [SIDE], LATER)
    assert chosen(found) == ["0.189.0", "0.188.0", "0.187.0", "0.186.0", "0.185.0"]
    assert reasons(found)["0.184.0"] is reasons(found)["0.183.0"] is Exclusion.OVER_THE_LIMIT


@pytest.mark.parametrize(
    ("outcome", "covered"), [(Confirmed(), True), (REGRESSED, True), (TIMED_OUT, False)]
)
def test_only_a_conclusive_row_covers_a_version(
    outcome: Confirmed | RegressedOutcome | Inconclusive,
    covered: bool,  # noqa: FBT001
) -> None:
    found = candidates(grown(row("0.178.0", outcome)), LISTING, [SIDE], LATER)
    assert chosen(found) == (["0.176.1"] if covered else ["0.176.1", "0.178.0"])
    assert (reasons(found).get("0.178.0") is Exclusion.COVERED) == covered


@pytest.mark.parametrize("side", [replace(SIDE, basis=OTHER_BASIS), replace(SIDE, case="new")])
def test_one_case_without_a_current_row_selects_the_version_again(side: Side) -> None:
    record = grown(row("0.178.0"))
    assert "0.178.0" not in chosen(candidates(record, LISTING, [SIDE], LATER))
    assert "0.178.0" in chosen(candidates(record, LISTING, [SIDE, side], LATER))


def test_a_covered_version_takes_no_place_of_the_five() -> None:
    times = {f"0.18{day}.0": f"2026-12-1{day}T00:00:00.000Z" for day in range(6)}
    record: Record = grown(row("0.180.0"))
    found = candidates(record, listing(times), [SIDE], LATER)
    assert chosen(found) == [f"0.18{day}.0" for day in range(1, 6)]


def tries(version: str, count: int, case: str = CASE) -> list[Row]:
    """One inconclusive row for each job, and two jobs can have the same page after a rerun."""
    each = row(version, TIMED_OUT)
    return [
        replace(
            each,
            subject=replace(each.subject, case=case),
            ran_at=Instant(f"2026-12-2{day}T00:00:00Z"),
        )
        for day in range(count)
    ]


def test_untried_versions_go_first_then_the_ones_with_fewer_tries() -> None:
    times = {f"0.18{day}.0": f"2026-12-1{day}T00:00:00.000Z" for day in range(7)}
    record = grown(*tries("0.180.0", 2), *tries("0.181.0", 1))
    found = candidates(record, listing(times), [SIDE], LATER)
    assert chosen(found) == ["0.182.0", "0.183.0", "0.184.0", "0.185.0", "0.186.0"]
    assert reasons(found)["0.180.0"] is reasons(found)["0.181.0"] is Exclusion.OVER_THE_LIMIT
    del times["0.186.0"], times["0.185.0"]
    found = candidates(record, listing(times), [SIDE], LATER)
    assert chosen(found)[-2:] == ["0.181.0", "0.180.0"]


def test_after_three_tries_only_a_person_starts_a_version() -> None:
    record = grown(*tries("0.178.0", 3))
    found = candidates(record, LISTING, [SIDE], LATER)
    assert chosen(found) == ["0.176.1"]
    assert reasons(found)["0.178.0"] is Exclusion.TRIED_THREE_TIMES
    assert [each.version.text for each in named(LISTING, [Version("0.178.0")])] == ["0.178.0"]


def test_the_tries_of_a_case_count_for_its_basis_and_while_it_is_open() -> None:
    record = grown(*tries("0.178.0", 3))
    for side in (replace(SIDE, basis=OTHER_BASIS), replace(SIDE, case="new")):
        assert "0.178.0" in chosen(candidates(record, LISTING, [SIDE, side], LATER))
    new = replace(SIDE, case="new")
    done = replace(row("0.178.0"), subject=replace(row("0.178.0").subject, case="new"))
    found = candidates(grown(*record.rows, done), LISTING, [SIDE, new], LATER)
    assert reasons(found)["0.178.0"] is Exclusion.TRIED_THREE_TIMES


def test_each_first_control_of_a_case_gives_three_more_tries() -> None:
    """Three without a control, and three for each of the two cases. No later row gives more."""
    sides = (SIDE, replace(SIDE, case="new"))
    lacking, hung = Withheld(WithheldReason.NO_CONTROL), TIMED_OUT

    def spend(record: Record, *results: Withheld | Inconclusive) -> tuple[Record, int]:
        """Run the version until the chooser stops, with the same result for each case."""
        count = 0
        while "0.178.0" in chosen(candidates(record, LISTING, sides, LATER)):
            count += 1
            rows = [
                replace(
                    row("0.178.0"),
                    subject=replace(row("0.178.0").subject, case=side.case),
                    ran_at=Instant(f"2026-12-20T00:00:{len(record.rows):02}Z"),
                    result=result,
                )
                for side, result in zip(sides, results, strict=True)
            ]
            record = grown(*record.rows, *rows)
        return record, count

    def control(version: str, case: str) -> Row:
        found = row(version)
        return replace(found, subject=replace(found.subject, case=case))

    record, first = spend(EMPTY, lacking, lacking)
    record, second = spend(grown(*record.rows, control("0.170.0", CASE)), hung, lacking)
    record, third = spend(grown(*record.rows, control("0.170.0", "new")), hung, hung)
    assert (first, second, third) == (3, 3, 3)
    record, more = spend(grown(*record.rows, control("0.171.0", CASE)), hung, hung)
    assert more == 0


def test_a_control_that_goes_and_comes_back_gives_no_tries_of_its_own() -> None:
    """Three rows without a control and three with one, over two controls."""
    first, second = row("0.170.0"), replace(row("0.171.0"), artifact=files(ONE))
    gone = replace(row("0.172.0"), result=CONTRADICTION)
    rows: list[Row] = []

    def tried(*held: Row) -> bool:
        return "0.178.0" in chosen(candidates(Record(9, (*held, *rows)), LISTING, [SIDE], LATER))

    def add(result: Withheld | Inconclusive) -> None:
        at = Instant(f"2026-12-20T00:00:{len(rows):02}Z")
        rows.append(replace(row("0.178.0"), artifact=files(TWO), ran_at=at, result=result))

    for _ in range(3):
        assert tried()
        add(Withheld(WithheldReason.NO_CONTROL))
    assert not tried()
    for _ in range(2):
        assert tried(first)
        add(TIMED_OUT)
    assert not tried(first, gone)
    assert tried(first, gone, second)
    add(TIMED_OUT)
    assert not tried(first, gone, second)


def test_only_the_cases_of_the_host_count() -> None:
    claude = replace(SIDE, proof=replace(PROOF, host=LiveHost.CLAUDE), case="claude")
    record = grown(row("0.178.0"))
    assert "0.178.0" not in chosen(candidates(record, LISTING, [SIDE, claude], LATER))
    assert code(lambda: candidates(EMPTY, LISTING, [claude], LATER)) == "NO_CASES"


def test_named_versions_need_only_be_in_the_registry() -> None:
    """A person names a pre-release, or the baseline, which has no row before the first run."""
    wanted = [Version("0.178.0-alpha.1"), Version("0.177.0"), Version("0.177.0")]
    found = named(LISTING, wanted)
    assert [each.version for each in found] == wanted[:2]
    assert found[1] == Published(
        LiveHost.CODEX, wanted[1], datetime(2026, 12, 5, 10, tzinfo=UTC) + timedelta(seconds=0.12)
    )


@pytest.mark.parametrize("version", ["0.178.1", "9.9.9"])
def test_a_version_that_the_registry_does_not_list_rejects(version: str) -> None:
    """`0.178.1` was unpublished, so only its time is left."""
    assert code(lambda: named(LISTING, [Version(version)])) == "VERSION_NOT_LISTED"


def test_a_baseline_that_the_registry_does_not_list_rejects() -> None:
    data = document({"0.178.0": "2026-12-01T00:00:00.000Z"})
    assert code(lambda: read_listing(LiveHost.CODEX, PIN, data)) == "VERSION_NOT_LISTED"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"{", "INVALID_JSON"),
        (document({}, name="@openai/other"), "WRONG_PACKAGE"),
        (document({}, versions=[]), "INVALID_SHAPE"),
        (document({}, time=None), "INVALID_SHAPE"),
        (document({}, versions={"0.177.0": {}}), "INVALID_SHAPE"),
        (document({"0.177.0": "yesterday"}), "INVALID_TIME"),
        (document({"0.177.0": "2026-02-30T00:00:00.000Z"}), "INVALID_TIME"),
        (document({"0.177.0": "2026-12-01T00:00:00.000"}), "INVALID_TIME"),
    ],
)
def test_a_document_of_another_shape_rejects(data: bytes, expected: str) -> None:
    assert code(lambda: read_listing(LiveHost.CODEX, PIN, data)) == expected
