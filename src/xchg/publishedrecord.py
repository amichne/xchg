"""The host record that the workflow "Host drift" publishes, with a copy of it on this machine.

Only a question about host versions comes here. The request says nothing of that question: it asks for
the whole record. The answer never goes back behind what this machine has, and a failure leaves what is there.
"""

from __future__ import annotations

import os
import re
import tempfile
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from xchg.hostrecord import Instant, advance
from xchg.hostrecordjson import decode_record, encode_record
from xchg.https import Etag, Fetched, HttpStatus, Insecure, Limits, NoEtag, Request, get, public
from xchg.jsonvalue import Rejected, dumps, load, obj, optional_text, text

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from xchg.discovery import HostName
    from xchg.hostrecord import Record, Version
    from xchg.https import Failure
    from xchg.jsonvalue import JsonObject

    type Fetch = Callable[[Etag | NoEtag], Fetched | Failure]

HOST = "raw.githubusercontent.com"
TARGET = "/amichne/xchg/host-record/v1/record.json"
LIMITS = Limits(size=16 * 1024 * 1024, wait=5, total=10)
"""A command waits for this, so it is short. Without an answer the record that is here counts."""
FRESH = timedelta(hours=24)
FRESH_FOR_UNKNOWN = timedelta(hours=1)
"""For a version without a row: the next run of the workflow can add one."""
SCHEMA_VERSION = 1
_COPY = re.compile(r"host-record-(0|[1-9][0-9]{0,15})\.json")
_LONGEST_MESSAGE = 300
_MOST_LOOKS = 5
"""Each further look needs another command that stored a newer record during the last one."""
_SAME = HttpStatus(304)


class Origin(StrEnum):
    PUBLISHED = "PUBLISHED"
    """GitHub sent it for this command, or said that the copy is still the same."""
    CACHE = "CACHE"
    """The copy on this machine."""
    BUNDLED = "BUNDLED"
    """The one in this checkout of xchg."""


class Problem(StrEnum):
    """Why the record can be older than the published one, or why the next command has to ask again."""

    NOT_FETCHED = "NOT_FETCHED"
    NOT_A_RECORD = "NOT_A_RECORD"
    """This xchg cannot read it, for example because it has a newer schema."""
    NOT_NEWER = "NOT_NEWER"
    """It is older than the record that is here, or it lost or changed a row."""
    CACHE_UNREADABLE = "CACHE_UNREADABLE"
    CACHE_UNWRITABLE = "CACHE_UNWRITABLE"


@dataclass(frozen=True, slots=True)
class Trouble:
    code: Problem
    message: str


def _trouble(code: Problem, about: str, cause: Rejected | OSError) -> Trouble:
    """A message can quote a foreign value of any length, so it is cut."""
    match cause:
        case Rejected(code=name, message=message):
            said = f"{name}: {message}"
        case OSError():
            said = cause.strerror or "I/O"
    return Trouble(code, f"{about}: {said}"[:_LONGEST_MESSAGE])


def _shown(path: Path) -> str:
    """The name of a file can be no text, and then the output could not have it."""
    return repr(str(path))


@dataclass(frozen=True, slots=True)
class NotChecked:
    """Nobody compared this record with the published one."""


@dataclass(frozen=True, slots=True)
class Current:
    record: Record
    origin: Origin
    checked: datetime | NotChecked
    """When it was the published one."""
    troubles: tuple[Trouble, ...] = ()

    def to_json(self) -> JsonObject:
        shown: JsonObject = {"from": self.origin.value, "sequence": self.record.sequence}
        if isinstance(self.checked, datetime):
            shown["checkedAt"] = _instant(self.checked).text
        if self.record.rows:
            shown["newestRun"] = max(row.ran_at.text for row in self.record.rows)
        shown["problems"] = [
            {"code": each.code.value, "message": each.message} for each in self.troubles
        ]
        return shown


@dataclass(frozen=True, slots=True)
class NoCache:
    """This machine has no place for a copy."""


@dataclass(frozen=True, slots=True)
class _Kept:
    record: Record
    etag: Etag | NoEtag
    checked: datetime


@dataclass(frozen=True, slots=True)
class _NothingKept:
    """No copy, or one that is older than the bundled record."""


@dataclass(frozen=True, slots=True)
class Library:
    """Where a record can come from, besides the checkout."""

    cache: Path | NoCache
    fetch: Fetch
    clock: Callable[[], datetime]

    def current(self, floor: Record, host: HostName, version: Version) -> Current:
        """The newest record that this machine can get. `floor` is the bundled one.

        A version that the copy does not know can be in a newer one, so then the copy is fresh for less time.
        """

        def fresh(record: Record) -> timedelta:
            known = any(
                (row.subject.host.value, row.subject.version) == (host.value, version)
                for row in record.rows
            )
            return FRESH if known else FRESH_FOR_UNKNOWN

        return self._newest(floor, fresh)

    def whole(self, floor: Record) -> Current:
        """The same for a caller who asks about no version."""
        return self._newest(floor, lambda _: FRESH)

    def _newest(self, floor: Record, fresh: Callable[[Record], timedelta]) -> Current:
        here, etag = _here(floor, self.cache)
        now = self.clock()
        # With a problem there is a newer copy that this xchg cannot read, so an older one does not
        # count as fresh.
        if (
            isinstance(here.checked, datetime)
            and not here.troubles
            and timedelta() <= now - here.checked < fresh(here.record)
        ):
            return here
        answer = _newer(here.record, etag, self.fetch(etag))
        # Another command can have got a newer one during the request, so the answer has to follow on that.
        last, _ = _here(floor, self.cache)
        if last.record.sequence > here.record.sequence:
            if isinstance(answer, _Sent) and answer.record.sequence <= last.record.sequence:
                return last
            here, answer = last, _after(last.record, answer)
        match answer:
            case Trouble() as trouble:
                return replace(here, troubles=(*here.troubles, trouble))
            case _Sent(record, tag):
                unkept = _save(self.cache, _Kept(record, tag, now))
                found = Current(record, Origin.PUBLISHED, now, (*here.troubles, *unkept))
        last, _ = _here(floor, self.cache)
        return last if last.record.sequence > record.sequence else found


def _here(floor: Record, cache: Path | NoCache) -> tuple[Current, Etag | NoEtag]:
    """What this machine has, and the tag to ask with."""
    kept, troubles = _load(cache)
    match kept:
        case _Kept(record, etag, checked) if record.sequence >= floor.sequence:
            return Current(record, Origin.CACHE, checked, troubles), etag
        case _Kept() | _NothingKept():
            return Current(floor, Origin.BUNDLED, NotChecked(), troubles), NoEtag()


@dataclass(frozen=True, slots=True)
class _Sent:
    record: Record
    etag: Etag | NoEtag


def _newer(held: Record, asked: Etag | NoEtag, answer: Fetched | Failure) -> _Sent | Trouble:
    if answer == _SAME and isinstance(asked, Etag):
        return _Sent(held, asked)
    if not isinstance(answer, Fetched):
        return Trouble(Problem.NOT_FETCHED, str(answer))
    try:
        record = decode_record(load(answer.data, "record"))
    except Rejected as error:
        return _trouble(Problem.NOT_A_RECORD, "The published record", error)
    return _after(held, _Sent(record, answer.etag))


def _after(held: Record, answer: _Sent | Trouble) -> _Sent | Trouble:
    """Take the answer only if it goes on from this record."""
    if isinstance(answer, Trouble) or answer.record == held:
        return answer
    try:
        return _Sent(advance(held, answer.record), answer.etag)
    except Rejected as error:
        return _trouble(Problem.NOT_NEWER, "The published record", error)


def _copies(cache: Path) -> list[tuple[int, Path]]:
    """Each copy by its sequence, the newest one first.

    The name has the sequence. So a command that is late writes another file than the newer one, and no
    command needs a lock.
    """
    found = [
        (int(match[1]), path)
        for path in cache.iterdir()
        if (match := _COPY.fullmatch(path.name)) and _is_copy(path)
    ]
    return sorted(found, reverse=True)


def _is_copy(path: Path) -> bool:
    """Whether it can be read without a wait. One that went away since the list is an error."""
    if path.is_file():
        return True
    _ = path.lstat()
    return False


def _load(cache: Path | NoCache) -> tuple[_Kept | _NothingKept, tuple[Trouble, ...]]:
    """The newest copy that this xchg can read, and why it cannot read each newer one."""
    if isinstance(cache, NoCache):
        return _NothingKept(), ()
    for _ in range(_MOST_LOOKS):
        try:
            return _look(cache)
        except FileNotFoundError:
            # No copy yet, or another command put a newer one in its place since the list.
            if not cache.exists():
                break
    return _NothingKept(), ()


def _look(cache: Path) -> tuple[_Kept | _NothingKept, tuple[Trouble, ...]]:
    troubles: list[Trouble] = []
    try:
        copies = _copies(cache)
    except FileNotFoundError:
        raise
    except OSError as error:
        return _NothingKept(), (_trouble(Problem.CACHE_UNREADABLE, _shown(cache), error),)
    for sequence, path in copies:
        try:
            return _decode(path.read_bytes(), sequence), tuple(troubles)
        except FileNotFoundError:
            raise
        except (OSError, Rejected) as error:
            troubles.append(_trouble(Problem.CACHE_UNREADABLE, _shown(path), error))
    return _NothingKept(), tuple(troubles)


def _decode(data: bytes, sequence: int) -> _Kept:
    raw = obj(load(data, "copy"), "copy")
    if raw.get("schemaVersion") != SCHEMA_VERSION:
        raise Rejected("SCHEMA_VERSION", "The copy has another schemaVersion")
    record = decode_record(raw.get("record"))
    if record.sequence != sequence:
        raise Rejected("INVALID_SEQUENCE", "The copy has another sequence than its name")
    etag = optional_text(raw, "etag", "copy")
    checked = Instant(text(raw.get("checkedAt"), "copy.checkedAt"))
    return _Kept(
        record,
        NoEtag() if etag is None else Etag(etag),
        datetime.fromisoformat(checked.text),
    )


def _save(cache: Path | NoCache, kept: _Kept) -> tuple[Trouble, ...]:
    """Write the copy as a whole, because another command can read it at the same time.

    Then remove the older ones.
    """
    if isinstance(cache, NoCache):
        return ()
    document: JsonObject = {
        "schemaVersion": SCHEMA_VERSION,
        "checkedAt": _instant(kept.checked).text,
    }
    if isinstance(kept.etag, Etag):
        document["etag"] = kept.etag.text
    document["record"] = encode_record(kept.record)
    try:
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache, prefix=".new-") as staging:
            part = Path(staging) / "copy"
            _ = part.write_bytes(dumps(document))
            _ = part.replace(cache / f"host-record-{kept.record.sequence}.json")
        # One that goes away in between was removed by another command, which removes the rest too.
        with suppress(FileNotFoundError):
            for sequence, path in _copies(cache):
                if sequence < kept.record.sequence:
                    path.unlink()
    except OSError as error:
        return (_trouble(Problem.CACHE_UNWRITABLE, _shown(cache), error),)
    return ()


def _instant(at: datetime) -> Instant:
    return Instant(at.strftime("%Y-%m-%dT%H:%M:%SZ"))


def cache_folder(environment: Mapping[str, str]) -> Path | NoCache:
    """`$XDG_CACHE_HOME/xchg`, else `~/.cache/xchg`. A relative place counts as none, as XDG says."""
    shared = Path(environment.get("XDG_CACHE_HOME", ""))
    if shared.is_absolute():
        return shared / "xchg"
    home = Path(environment.get("HOME", ""))
    return home / ".cache/xchg" if home.is_absolute() else NoCache()


def library() -> Library:
    return Library(
        cache_folder(os.environ), _fetch, lambda: datetime.now(UTC).replace(microsecond=0)
    )


def _fetch(etag: Etag | NoEtag) -> Fetched | Failure:
    try:
        server = public(HOST)
    except OSError as error:
        # For example, `SSLKEYLOGFILE` names a file that cannot be opened.
        return Insecure(error.strerror or "TLS cannot start")
    return get(server, Request(TARGET, "application/json", "xchg", etag), LIMITS)
