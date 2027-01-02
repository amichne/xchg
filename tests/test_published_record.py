"""The published record: when xchg asks for it, what it keeps, and what it takes when that fails."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from test_host_record import row

from xchg import publishedrecord
from xchg.discovery import HostName
from xchg.hostrecord import Record, Version
from xchg.hostrecordjson import encode_record
from xchg.https import Etag, Fetched, HttpStatus, NoEtag, Request, Unreachable
from xchg.jsonvalue import dumps, load, obj
from xchg.publishedrecord import (
    LIMITS,
    Current,
    Library,
    NoCache,
    Origin,
    Problem,
    cache_folder,
    library,
)

if TYPE_CHECKING:
    from xchg.https import Failure, Limits, Server
    from xchg.jsonvalue import JsonObject

START = datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC)
EMPTY = Record(0, ())
FIRST = Record(1, (row("0.180.0"),))
SECOND = Record(2, (*FIRST.rows, row("0.181.0")))
KNOWN = Version("0.180.0")
UNKNOWN = Version("0.199.0")
ONE, TWO = Etag('"one"'), Etag('W/"two"')
DOWN = Unreachable("no name")


def sent(record: Record, etag: Etag | NoEtag = ONE) -> Fetched:
    return Fetched(dumps(encode_record(record)), etag)


@dataclass
class Site:
    """GitHub and the clock, as a test sets them."""

    folder: Path | NoCache
    answer: Fetched | Failure = DOWN
    now: datetime = START
    asked: list[Etag | NoEtag] = field(default_factory=list[Etag | NoEtag])

    def fetch(self, etag: Etag | NoEtag) -> Fetched | Failure:
        self.asked.append(etag)
        return self.answer

    def look(self, version: Version = KNOWN, floor: Record = EMPTY) -> Current:
        library = Library(self.folder, self.fetch, lambda: self.now)
        return library.current(floor, HostName.CODEX, version)

    def later(self, answer: Fetched | Failure, **wait: float) -> None:
        self.answer, self.now = answer, self.now + timedelta(**wait)


@pytest.fixture
def site(tmp_path: Path) -> Site:
    return Site(tmp_path / "cache/xchg", sent(FIRST))


def codes(current: Current) -> list[Problem]:
    return [each.code for each in current.troubles]


def test_the_first_question_gets_the_published_record_and_keeps_it(site: Site) -> None:
    first = site.look()
    assert (first.record, first.origin, first.checked, first.troubles) == (
        FIRST,
        Origin.PUBLISHED,
        START,
        (),
    )
    site.later(sent(SECOND), hours=23, minutes=59)
    second = site.look()
    assert (second.record, second.origin, second.checked) == (FIRST, Origin.CACHE, START)
    assert site.asked == [NoEtag()]


def test_after_a_day_it_asks_again_with_the_tag(site: Site) -> None:
    _ = site.look()
    site.later(sent(SECOND, TWO), hours=24)
    assert site.look().record == SECOND
    site.later(HttpStatus(304), hours=24)
    same = site.look()
    assert (same.record, same.origin, same.checked) == (SECOND, Origin.PUBLISHED, site.now)
    site.later(DOWN, hours=1)
    assert site.look().origin is Origin.CACHE
    assert site.asked == [NoEtag(), ONE, TWO]


def test_an_unknown_version_asks_again_once_an_hour(site: Site) -> None:
    _ = site.look(UNKNOWN)
    site.later(HttpStatus(304), minutes=59)
    assert site.look(UNKNOWN).origin is Origin.CACHE
    site.later(HttpStatus(304), minutes=1)
    assert site.look(KNOWN).origin is Origin.CACHE
    assert site.look(UNKNOWN).origin is Origin.PUBLISHED
    assert site.look(UNKNOWN).origin is Origin.CACHE
    assert site.asked == [NoEtag(), ONE]


def test_a_clock_that_went_back_makes_the_copy_old(site: Site) -> None:
    _ = site.look()
    site.later(HttpStatus(304), seconds=-1)
    _ = site.look()
    assert len(site.asked) == 2


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (DOWN, Problem.NOT_FETCHED),
        (HttpStatus(404), Problem.NOT_FETCHED),
        (Fetched(b"{"), Problem.NOT_A_RECORD),
        (Fetched(b'{"schemaVersion": 99}'), Problem.NOT_A_RECORD),
        (sent(EMPTY), Problem.NOT_NEWER),
        (sent(Record(1, SECOND.rows)), Problem.NOT_NEWER),
        (sent(Record(3, SECOND.rows[1:])), Problem.NOT_NEWER),
    ],
    ids=["down", "404", "no JSON", "newer schema", "lower", "same sequence", "row lost"],
)
def test_a_bad_answer_leaves_the_copy_and_says_why(
    answer: Fetched | Failure, code: Problem, site: Site
) -> None:
    _ = site.look()
    site.later(answer, days=40)
    found = site.look()
    assert (found.record, found.origin, found.checked) == (FIRST, Origin.CACHE, START)
    assert codes(found) == [code]
    site.later(sent(SECOND), seconds=1)
    assert site.look().record == SECOND


def test_without_a_copy_the_bundled_record_answers(site: Site) -> None:
    site.answer = DOWN
    found = site.look(floor=FIRST)
    assert (found.record, found.origin, codes(found)) == (
        FIRST,
        Origin.BUNDLED,
        [Problem.NOT_FETCHED],
    )


def test_a_newer_bundled_record_takes_the_place_of_the_copy(site: Site) -> None:
    """After an update of xchg. The tag belongs to the copy, so the request has none."""
    _ = site.look()
    site.later(sent(SECOND, TWO), hours=1)
    found = site.look(floor=SECOND)
    assert (found.record, found.origin) == (SECOND, Origin.PUBLISHED)
    assert site.asked == [NoEtag(), NoEtag()]


@pytest.mark.parametrize("data", [b"{", b"{}", b'{"schemaVersion": 2}'])
def test_a_damaged_copy_is_asked_for_again(data: bytes, site: Site) -> None:
    _ = site.look()
    assert not isinstance(site.folder, NoCache)
    (file,) = site.folder.iterdir()
    _ = file.write_bytes(data)
    found = site.look()
    assert (found.record, found.origin) == (FIRST, Origin.PUBLISHED)
    assert codes(found) == [Problem.CACHE_UNREADABLE]
    assert codes(site.look()) == []


def test_a_copy_that_cannot_be_written_stops_nothing(tmp_path: Path) -> None:
    _ = (tmp_path / "file").write_bytes(b"")
    site = Site(tmp_path / "file/xchg", sent(FIRST))
    found = site.look()
    assert (found.record, found.origin) == (FIRST, Origin.PUBLISHED)
    assert Problem.CACHE_UNWRITABLE in codes(found)


def test_without_a_place_for_the_copy_each_question_asks() -> None:
    site = Site(NoCache(), sent(FIRST))
    assert codes(site.look()) == codes(site.look()) == []
    assert site.asked == [NoEtag(), NoEtag()]


def test_a_copy_without_a_tag_is_asked_for_as_a_whole(site: Site) -> None:
    site.answer = sent(FIRST, NoEtag())
    _ = site.look()
    site.later(HttpStatus(304), days=2)
    found = site.look()
    assert site.asked == [NoEtag(), NoEtag()]
    assert codes(found) == [Problem.NOT_FETCHED], "nobody asked whether a tag still holds"


def test_the_age_is_the_newest_run() -> None:
    old, new = row("0.180.0"), row("0.181.0")
    later = replace(new, ran_at=replace(new.ran_at, text="2027-03-01T00:00:00Z"))
    site = Site(NoCache(), sent(Record(1, (later, old))))
    assert site.look().to_json() == {
        "from": "PUBLISHED",
        "sequence": 1,
        "checkedAt": "2027-01-02T03:04:05Z",
        "newestRun": "2027-03-01T00:00:00Z",
        "problems": [],
    }


def test_a_bundled_record_without_rows_has_no_times() -> None:
    assert Site(NoCache()).look().to_json() == {
        "from": "BUNDLED",
        "sequence": 0,
        "problems": [{"code": "NOT_FETCHED", "message": "no connection: no name"}],
    }


@pytest.mark.parametrize(
    ("environment", "place"),
    [
        ({"XDG_CACHE_HOME": "/c", "HOME": "/h"}, "/c/xchg"),
        ({"HOME": "/h"}, "/h/.cache/xchg"),
        ({"XDG_CACHE_HOME": "", "HOME": "/h"}, "/h/.cache/xchg"),
        ({"XDG_CACHE_HOME": "relative", "HOME": "/h"}, "/h/.cache/xchg"),
        ({"HOME": "relative"}, None),
        ({}, None),
    ],
)
def test_the_place_of_the_copy(environment: dict[str, str], place: str | None) -> None:
    found = cache_folder(environment)
    assert (None if isinstance(found, NoCache) else str(found)) == place


def test_the_command_asks_github_for_the_branch_and_keeps_the_copy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    asked: list[tuple[str, int, Request, Limits]] = []

    def get(server: Server, request: Request, limits: Limits) -> Fetched:
        asked.append((server.host, server.port, request, limits))
        return sent(FIRST)

    monkeypatch.setattr(publishedrecord, "get", get)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    found = library().current(EMPTY, HostName.CODEX, KNOWN)
    again = library().current(EMPTY, HostName.CODEX, KNOWN)
    assert (found.record, again.origin, again.record) == (FIRST, Origin.CACHE, FIRST)
    target = "/amichne/xchg/host-record/v1/record.json"
    request = Request(target, "application/json", "xchg", NoEtag())
    assert asked == [("raw.githubusercontent.com", 443, request, LIMITS)]


@pytest.mark.parametrize(
    "slow", [HttpStatus(304), sent(FIRST), DOWN], ids=["same", "lagging", "failed"]
)
def test_a_slower_command_does_not_put_an_older_record_back(
    slow: Fetched | Failure, site: Site
) -> None:
    """The other command gets the newer record while this one waits for its answer."""
    _ = site.look()
    other = Site(site.folder, sent(SECOND, TWO), site.now + timedelta(days=2))

    def fetch(_: Etag | NoEtag) -> Fetched | Failure:
        assert other.look().record == SECOND
        return slow

    late = Library(site.folder, fetch, lambda: other.now)
    assert late.current(EMPTY, HostName.CODEX, KNOWN).record == SECOND
    site.now = other.now
    assert (site.look().record, site.look().origin) == (SECOND, Origin.CACHE)


def test_only_the_newest_copy_stays(site: Site) -> None:
    _ = site.look()
    site.later(sent(SECOND), days=2)
    _ = site.look()
    assert not isinstance(site.folder, NoCache)
    assert [each.name for each in site.folder.iterdir()] == ["host-record-2.json"]


def test_a_copy_of_the_bundled_record_still_answers(site: Site) -> None:
    _ = site.look()
    site.later(DOWN, hours=1)
    assert site.look(floor=FIRST).origin is Origin.CACHE


def test_a_row_of_another_host_does_not_make_the_version_known(site: Site) -> None:
    _ = site.look()
    site.later(HttpStatus(304), hours=1)
    library = Library(site.folder, site.fetch, lambda: site.now)
    assert library.current(EMPTY, HostName.CLAUDE, KNOWN).origin is Origin.PUBLISHED


def test_a_changed_row_is_not_taken(site: Site) -> None:
    _ = site.look()
    (held,) = FIRST.rows
    changed = replace(held, ran_at=replace(held.ran_at, text="2027-03-01T00:00:00Z"))
    site.later(sent(Record(2, (changed, *SECOND.rows[1:]))), days=2)
    found = site.look()
    assert (found.record, codes(found)) == (FIRST, [Problem.NOT_NEWER])


def test_a_pipe_in_place_of_the_copy_does_not_block(site: Site) -> None:
    assert not isinstance(site.folder, NoCache)
    site.folder.mkdir(parents=True)
    os.mkfifo(site.folder / "host-record-7.json")
    assert site.look().record == FIRST


def test_a_place_that_is_no_text_can_be_shown(tmp_path: Path) -> None:
    _ = (tmp_path / "file").write_bytes(b"")
    found = Site(tmp_path / "file/\udcff", sent(FIRST)).look()
    assert found.troubles
    assert dumps(found.to_json())


def test_a_problem_stays_short(site: Site) -> None:
    site.answer = Fetched(dumps({"schemaVersion": 1, "sequence": 0, "rows": [], "x" * 9999: 1}))
    (trouble,) = site.look().troubles
    assert trouble.code is Problem.NOT_A_RECORD
    assert len(trouble.message) <= 300


def test_tls_that_cannot_start_is_a_failed_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Python opens the file of this variable for each TLS connection."""
    monkeypatch.setenv("SSLKEYLOGFILE", str(tmp_path / "missing/keys"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    found = library().current(FIRST, HostName.CODEX, KNOWN)
    assert (found.origin, codes(found)) == (Origin.BUNDLED, [Problem.NOT_FETCHED])


def test_a_copy_that_goes_away_during_each_look_gives_the_next_one(
    monkeypatch: pytest.MonkeyPatch, site: Site
) -> None:
    """Two other commands each store a newer record between the list of the copies and the read."""
    _ = site.look()
    newer = [SECOND, Record(3, (*SECOND.rows, row("0.182.0")))]
    read = Path.read_bytes

    def read_late(path: Path) -> bytes:
        if newer and path.name.startswith("host-record-"):
            record = newer.pop(0)
            later = site.now + timedelta(days=9 * record.sequence)
            other = Site(site.folder, sent(record), later)
            monkeypatch.setattr(Path, "read_bytes", read)
            _ = other.look()
            monkeypatch.setattr(Path, "read_bytes", read_late)
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", read_late)
    site.later(DOWN, days=9)
    assert site.look().record.sequence == 3


def test_a_copy_that_the_system_cannot_read_leaves_the_older_one(
    monkeypatch: pytest.MonkeyPatch, site: Site
) -> None:
    _ = site.look()
    assert not isinstance(site.folder, NoCache)
    bad = site.folder / "host-record-2.json"
    _ = bad.write_bytes(b"")
    read = Path.read_bytes

    def refuse(path: Path) -> bytes:
        if path == bad:
            raise PermissionError(13, "Permission denied")
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", refuse)
    site.answer = DOWN
    found = site.look()
    assert (found.record, found.origin) == (FIRST, Origin.CACHE)
    assert codes(found) == [Problem.CACHE_UNREADABLE, Problem.NOT_FETCHED]


@pytest.mark.parametrize("data", [b"{", b"{}"])
def test_an_older_copy_does_not_answer_for_a_newer_one_without_a_request(
    data: bytes, site: Site
) -> None:
    """The older one is still fresh, but there is a newer record, and it can have a regression."""
    _ = site.look()
    assert not isinstance(site.folder, NoCache)
    _ = (site.folder / "host-record-2.json").write_bytes(data)
    site.answer = sent(SECOND)
    found = site.look()
    assert (found.record, found.origin) == (SECOND, Origin.PUBLISHED)


def test_a_copy_that_goes_away_during_the_list_starts_another_look(
    monkeypatch: pytest.MonkeyPatch, site: Site
) -> None:
    _ = site.look()
    assert not isinstance(site.folder, NoCache)
    (older,) = site.folder.iterdir()
    second = site.folder / "host-record-2.json"
    envelope = obj(load(older.read_bytes(), "copy"), "copy")
    _ = second.write_bytes(dumps({**envelope, "record": encode_record(SECOND)}))
    is_file = Path.is_file

    def is_file_late(path: Path) -> bool:
        if path == second and path.exists():
            newest = Record(3, (*SECOND.rows, row("0.182.0")))
            _ = (path.parent / "host-record-3.json").write_bytes(
                dumps({**envelope, "record": encode_record(newest)})
            )
            path.unlink()
        return is_file(path)

    monkeypatch.setattr(Path, "is_file", is_file_late)
    assert site.look().record.sequence == 3


def test_a_link_to_nothing_with_the_name_of_a_copy_is_skipped(site: Site) -> None:
    _ = site.look()
    assert not isinstance(site.folder, NoCache)
    (site.folder / "host-record-9.json").symlink_to("nothing")
    found = site.look()
    assert (found.record, found.origin) == (FIRST, Origin.CACHE)


def test_an_older_copy_does_not_answer_for_one_that_goes_away(
    monkeypatch: pytest.MonkeyPatch, site: Site
) -> None:
    """A slow command left the older copy, and it is still fresh, so this look would be the only one."""
    _ = site.look()
    assert not isinstance(site.folder, NoCache)
    (older,) = site.folder.iterdir()
    left = older.read_bytes()
    site.later(sent(SECOND), days=1)
    _ = site.look()
    _ = older.write_bytes(left)
    site.now = START
    third = site.folder / "host-record-3.json"
    read = Path.read_bytes

    def read_late(path: Path) -> bytes:
        if path.name == "host-record-2.json":
            monkeypatch.setattr(Path, "read_bytes", read)
            newest = Record(3, (*SECOND.rows, row("0.182.0")))
            document: JsonObject = {
                "schemaVersion": 1,
                "checkedAt": "2027-01-02T03:04:05Z",
                "record": encode_record(newest),
            }
            _ = third.write_bytes(dumps(document))
            path.unlink()
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", read_late)
    assert site.look().record.sequence == 3


def test_two_commands_that_remove_the_same_copy_have_no_problem(
    monkeypatch: pytest.MonkeyPatch, site: Site
) -> None:
    _ = site.look()
    site.later(sent(SECOND), days=2)
    unlink = Path.unlink

    def unlink_late(path: Path, *, missing_ok: bool = False) -> None:
        if path.name == "host-record-1.json":
            unlink(path)
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink_late)
    assert site.look().troubles == ()


def test_a_rewritten_record_is_compared_with_what_another_command_got(site: Site) -> None:
    """The answer fits the copy from before the request, and not the newer one."""
    _ = site.look()
    other = Site(site.folder, sent(SECOND, TWO), site.now + timedelta(days=2))

    def fetch(_: Etag | NoEtag) -> Fetched:
        assert other.look().record == SECOND
        return sent(Record(3, FIRST.rows))

    late = Library(site.folder, fetch, lambda: other.now)
    found = late.current(EMPTY, HostName.CODEX, KNOWN)
    assert (found.record, codes(found)) == (SECOND, [Problem.NOT_NEWER])
    site.now = other.now
    assert site.look().record == SECOND
