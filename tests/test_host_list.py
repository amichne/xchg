"""`xchg hosts`: each version in the record, and what the record says of each case of this checkout."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from test_host_check import CASE, LIVE, LOST, PINS, Cli, hooks_only, pinned, recorded, rows
from test_published_record import DOWN, FIRST, SECOND, Site, sent

from xchg.cli import main
from xchg.hostcheck import Bundled, Newest
from xchg.hostrecord import (
    Basis,
    Concluded,
    Confirmed,
    Grown,
    Inconclusive,
    LiveHost,
    Ran,
    Record,
    Regressed,
    StopCode,
    Unstable,
    Version,
    Withheld,
    WithheldReason,
    append,
)
from xchg.hostrecordjson import encode_record
from xchg.hostverdict import decode_bases
from xchg.jsonvalue import dumps, load
from xchg.publishedrecord import Library

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from xchg.hostcheck import RecordSource
    from xchg.hostrecord import Result, Row
    from xchg.jsonvalue import JsonObject

type Listed = dict[tuple[str, str], dict[str, list[str]]]


@pytest.fixture
def listed(capsys: pytest.CaptureFixture[str]) -> Lister:
    return Lister(capsys)


class Lister:
    def __init__(self, capture: pytest.CaptureFixture[str]) -> None:
        self.capture = capture

    def json(self, record: RecordSource) -> JsonObject:
        assert main(["hosts"], lambda: record) == 0
        return json.loads(self.capture.readouterr().out)

    def __call__(self, record: RecordSource) -> Listed:
        found = json.loads(json.dumps(self.json(record)["hosts"]))
        return {
            (each["host"], each["version"]): {case["case"]: case["says"] for case in each["cases"]}
            for each in found
        }


def holding(folder: Path, known: Iterable[Row]) -> Bundled:
    grown = append(Record(0, ()), known)
    record = grown.record if isinstance(grown, Grown) else Record(0, ())
    folder.mkdir()
    _ = shutil.copy(LIVE / "bases.json", folder)
    _ = (folder / "record.json").write_bytes(dumps(encode_record(record)))
    return Bundled(folder)


def cases_of(host: LiveHost) -> set[str]:
    bases = decode_bases(load((LIVE / "bases.json").read_bytes(), "bases.json"))
    return {case.case for case in bases.of(host)}


def test_a_record_without_rows_lists_nothing(listed: Lister, tmp_path: Path) -> None:
    shown = listed.json(holding(tmp_path / "record", ()))
    assert shown["type"] == "HOSTS"
    assert shown["hosts"] == []
    assert shown["hostRecord"] == {"from": "BUNDLED", "sequence": 0, "problems": []}


@pytest.mark.parametrize("host", LiveHost)
def test_a_version_has_each_case_of_its_host(
    host: LiveHost, listed: Lister, tmp_path: Path
) -> None:
    known = recorded(tmp_path / "record", host, LOST)
    expected = {case: ["CONFIRMED"] for case in cases_of(host)} | {CASE: ["REGRESSED"]}
    assert listed(known) == {(host, str(PINS[host].version)): expected}


@pytest.mark.parametrize(
    ("result", "says"),
    [
        (Inconclusive(StopCode.TIMED_OUT), "INCONCLUSIVE"),
        (Withheld(WithheldReason.NO_CONTROL), "WITHHELD"),
        (Withheld(WithheldReason.RECORD_CONTRADICTED), "CONTRADICTED"),
    ],
)
def test_a_case_without_a_result_says_why(
    result: Result, says: str, listed: Lister, tmp_path: Path
) -> None:
    (one,) = (row for row in rows(LiveHost.CODEX, Confirmed()) if row.subject.case == CASE)
    found = listed(holding(tmp_path / "record", [replace(one, result=result)]))
    ((_, cases),) = found.items()
    assert cases.pop(CASE) == [says]
    assert {tuple(each) for each in cases.values()} == {("NOT_RUN",)}


@pytest.mark.parametrize(
    ("outcome", "says", "code"),
    [
        (LOST, ["REGRESSED", "CONTRADICTED"], "HOST_REGRESSED"),
        (Confirmed(), ["CONTRADICTED"], None),
    ],
)
def test_a_contradiction_hides_no_regression(
    outcome: Confirmed | Regressed,
    says: list[str],
    code: str | None,
    listed: Lister,
    tmp_path: Path,
) -> None:
    known = list(rows(LiveHost.CODEX, outcome))
    (one,) = (row for row in known if row.subject.case == CASE)
    doubt = replace(one, result=Withheld(WithheldReason.RECORD_CONTRADICTED))
    record = holding(tmp_path / "record", [*known, doubt])
    ((_, cases),) = listed(record).items()
    assert cases[CASE] == says
    cli = Cli(listed.capture, tmp_path / "out")
    result = cli.convert(hooks_only(tmp_path), "codex", *pinned(LiveHost.CODEX), record=record)
    assert result.json.get("code") == code


def test_a_contradicted_unstable_case_says_both(listed: Lister, tmp_path: Path) -> None:
    (one,) = (row for row in rows(LiveHost.CODEX, LOST) if row.subject.case == CASE)
    unstable = Concluded(Unstable(LOST.missing, LOST.unexpected, LOST.scope), Ran())
    doubt = Withheld(WithheldReason.RECORD_CONTRADICTED)
    known = [replace(one, result=unstable), replace(one, result=doubt)]
    ((_, cases),) = listed(holding(tmp_path / "record", known)).items()
    assert cases[CASE] == ["UNSTABLE", "CONTRADICTED"]


def test_a_case_at_an_older_basis_is_stale(listed: Lister, tmp_path: Path) -> None:
    old = Basis("sha256:" + "0" * 64)
    known = recorded(tmp_path / "record", LiveHost.CODEX, Confirmed(), old)
    ((_, cases),) = listed(known).items()
    assert cases[CASE] == ["STALE_BASIS"]


def test_a_version_has_what_the_record_says_of_its_binary(listed: Lister, tmp_path: Path) -> None:
    """The lower version only shows its binary, and the other one regressed with the same files."""
    known = {row.subject.case: row for row in rows(LiveHost.CODEX, LOST)}
    other = next(row for case, row in known.items() if case != CASE)
    lower = replace(other, subject=replace(other.subject, version=Version("0.99.0")))
    found = listed(holding(tmp_path / "record", [known[CASE], lower]))
    assert found["codex", "0.99.0"][CASE] == ["REGRESSED", "NOT_RUN"]
    assert found["codex", "0.99.0"][other.subject.case] == ["CONFIRMED"]
    # That a case is confirmed is about one version.
    assert found["codex", "0.180.0"][other.subject.case] == ["NOT_RUN"]


def test_hosts_and_versions_come_in_their_order(listed: Lister, tmp_path: Path) -> None:
    def at(host: LiveHost, version: str) -> list[Row]:
        return [
            replace(row, subject=replace(row.subject, version=Version(version)))
            for row in rows(host, Confirmed())
        ]

    known = holding(
        tmp_path / "record",
        [
            *at(LiveHost.COPILOT, "1.0.129"),
            *at(LiveHost.CODEX, "0.100.0"),
            *at(LiveHost.CODEX, "0.99.0"),
            *at(LiveHost.CODEX, "0.100.0-alpha.2"),
        ],
    )
    assert list(listed(known)) == [
        ("codex", "0.99.0"),
        ("codex", "0.100.0-alpha.2"),
        ("codex", "0.100.0"),
        ("copilot", "1.0.129"),
    ]


def test_the_list_gets_the_published_record_at_most_once_a_day(
    listed: Lister, tmp_path: Path
) -> None:
    site = Site(tmp_path / "cache", sent(FIRST))
    empty = holding(tmp_path / "record", ())
    source = Newest(empty, Library(site.folder, site.fetch, lambda: site.now))
    assert list(listed(source)) == [("codex", "0.180.0")]
    site.answer, site.now = sent(SECOND), site.now + timedelta(hours=23)
    assert list(listed(source)) == [("codex", "0.180.0")]
    assert len(site.asked) == 1
    site.now += timedelta(hours=1)
    assert list(listed(source)) == [("codex", "0.180.0"), ("codex", "0.181.0")]
    site.answer, site.now = DOWN, site.now + timedelta(days=2)
    shown = json.dumps(listed.json(source)["hostRecord"])
    assert '"from": "CACHE"' in shown
    assert "NOT_FETCHED" in shown


def test_a_missing_record_rejects(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["hosts"], lambda: Bundled(tmp_path)) == 1
    assert '"code": "HOST_RECORD_UNAVAILABLE"' in capsys.readouterr().err
