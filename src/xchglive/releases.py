"""Which released versions of a host the daily job tries: a function of the npm registry document,
the record, and the time. Nothing here asks the registry or starts a host.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, override

from xchg.hostrecord import (
    CONTRADICTION,
    Concluded,
    Contradicted,
    LiveHost,
    NoControl,
    NoRow,
    Row,
    Subject,
    Version,
    Withheld,
    WithheldReason,
    control_of,
    current_row,
    rows_of,
)
from xchg.jsonvalue import Rejected, load, obj, text

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xchg.hostrecord import Instant, Record
    from xchglive.install import Pin
    from xchglive.recording import Side

MINIMUM_AGE = timedelta(hours=24)
"""Time for npm, or for the vendor, to take back a hostile release before the job runs it."""
LIMIT = 5
"""The most versions of one host in one job."""
MOST_TRIES = 3
"""After so many tries without a result, only a person starts a version again."""

_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z")
_PLATFORM = re.compile(
    r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.]+)?-(?:linux|darwin|win32)-[0-9a-z]+"
)


class Exclusion(StrEnum):
    """Why the job does not try a version. The first reason in this order counts."""

    PLATFORM_BUILD = "PLATFORM_BUILD"
    """The binary of one platform, as `0.180.0-linux-x64`, without the command of the host."""
    UNREADABLE_VERSION = "UNREADABLE_VERSION"
    """The registry lists a name that is no exact version as `Version` reads it."""
    PRE_RELEASE = "PRE_RELEASE"
    """Not `X.Y.Z`. Only a person who names it with `named` gets it."""
    NOT_AFTER_BASELINE = "NOT_AFTER_BASELINE"
    """Published before the pinned version, or at the same instant. That version is one too."""
    UNDER_24_HOURS = "UNDER_24_HOURS"
    COVERED = "COVERED"
    """Each case of the host has a conclusive row for this version and the current basis."""
    TRIED_THREE_TIMES = "TRIED_THREE_TIMES"
    """Each open case has three tries. A person starts it again with `named`."""
    CONTRADICTED = "CONTRADICTED"
    """No case is open, and one contradicted the record. Another run would not settle it."""
    OVER_THE_LIMIT = "OVER_THE_LIMIT"
    """Five other releases go first: each has fewer tries, or as many and is older."""


@dataclass(frozen=True, slots=True)
class Published:
    """One exact version that the registry lists, and when it appeared."""

    host: LiveHost
    version: Version
    at: datetime


@dataclass(frozen=True, slots=True)
class OtherName:
    """A name in the registry that is no version to install. It is foreign text."""

    raw: str
    reason: Exclusion

    @override
    def __str__(self) -> str:
        """One printable line, because a job that prints a line break can obey what follows it."""
        return self.raw if self.raw.isascii() and self.raw.isprintable() else ascii(self.raw)


@dataclass(frozen=True, slots=True)
class Listing:
    """What the registry has of one host. `baseline` is one of `releases`."""

    host: LiveHost
    baseline: Published
    releases: tuple[Published, ...]
    others: tuple[OtherName, ...]


@dataclass(frozen=True, slots=True)
class Excluded:
    name: Version | OtherName
    reason: Exclusion


@dataclass(frozen=True, slots=True)
class Selection:
    chosen: tuple[Published, ...]
    """The fewest tries first, then the oldest."""
    excluded: tuple[Excluded, ...]
    """Every other name that the registry lists."""
    contradicted: tuple[Subject, ...]
    """Each contradiction of the host that the record holds for a current basis, whatever the registry
    lists. The job is red as long as there is one, also when it runs nothing."""


def read_listing(host: LiveHost, baseline: Pin, data: bytes) -> Listing:
    """Parse `https://registry.npmjs.org/<package>`.

    `versions` says what can be installed. `time` also has the versions that were unpublished.
    """
    raw = obj(load(data, "registry"), "registry")
    name = text(raw.get("name"), "registry.name")
    if name != baseline.package:
        raise Rejected("WRONG_PACKAGE", f"The registry sent {name!r}, not {baseline.package}")
    times = obj(raw.get("time"), "registry.time")
    releases: dict[Version, Published] = {}
    others: list[OtherName] = []
    for listed in obj(raw.get("versions"), "registry.versions"):
        match _name(listed):
            case Version() as version:
                published = _instant(text(times.get(listed), f"registry.time.{version}"))
                releases[version] = Published(host, version, published)
            case OtherName() as other:
                others.append(other)
    return Listing(
        host, _listed(releases, baseline.version), tuple(releases.values()), tuple(others)
    )


def _name(listed: str) -> Version | OtherName:
    if _PLATFORM.fullmatch(listed):
        return OtherName(listed, Exclusion.PLATFORM_BUILD)
    try:
        return Version(listed)
    except Rejected:
        return OtherName(listed, Exclusion.UNREADABLE_VERSION)


def _instant(value: str) -> datetime:
    try:
        if _TIME.fullmatch(value):
            return datetime.fromisoformat(value)
    except ValueError:
        pass
    raise Rejected("INVALID_TIME", f"{value!r} is not an instant in UTC")


def _listed(releases: dict[Version, Published], version: Version) -> Published:
    if version not in releases:
        raise Rejected("VERSION_NOT_LISTED", f"The registry does not list {version}")
    return releases[version]


def candidates(record: Record, listing: Listing, sides: Iterable[Side], now: Instant) -> Selection:
    """Select the releases that the scheduled job runs, and say why it leaves out each other one.

    The date of publication decides and not the order of versions, because a fix for an older line
    can appear later: `0.176.1` came after `0.177.0`. Untried versions go first, so the ones without a
    result cannot keep a new release out.
    """
    own = tuple(side for side in sides if side.proof.host is listing.host)
    if not own:
        raise Rejected("NO_CASES", f"No case has a side of {listing.host}")
    instant = datetime.fromisoformat(now.text)
    excluded = [Excluded(other, other.reason) for other in listing.others]
    waiting: list[_Waiting] = []
    for release in sorted(listing.releases, key=lambda each: (each.at, each.version)):
        match _eligible(record, listing.baseline, own, instant, release):
            case Exclusion() as reason:
                excluded.append(Excluded(release.version, reason))
            case _Waiting() as eligible:
                waiting.append(eligible)
    waiting.sort(key=lambda each: each.tries)
    return Selection(
        tuple(each.release for each in waiting[:LIMIT]),
        (
            *excluded,
            *(Excluded(e.release.version, Exclusion.OVER_THE_LIMIT) for e in waiting[LIMIT:]),
        ),
        _contradicted(record, listing.host, own),
    )


def _contradicted(record: Record, host: LiveHost, sides: tuple[Side, ...]) -> tuple[Subject, ...]:
    current = {(side.case, side.basis) for side in sides}
    return tuple(
        dict.fromkeys(
            row.subject
            for row in record.rows
            if row.result == CONTRADICTION
            and row.subject.host is host
            and (row.subject.case, row.subject.basis) in current
        )
    )


@dataclass(frozen=True, slots=True)
class _Waiting:
    release: Published
    tries: int


def _eligible(
    record: Record,
    baseline: Published,
    sides: tuple[Side, ...],
    now: datetime,
    release: Published,
) -> _Waiting | Exclusion:
    """The release with its tries, or the first reason against it."""
    if "-" in release.version.text:
        return Exclusion.PRE_RELEASE
    if release.at <= baseline.at:
        return Exclusion.NOT_AFTER_BASELINE
    if now - release.at < MINIMUM_AGE:
        return Exclusion.UNDER_24_HOURS
    subjects = [Subject(release.host, release.version, s.case, s.basis) for s in sides]
    standings = [_standing(record, subject) for subject in subjects]
    tries = [standing.tries for standing in standings if isinstance(standing, _Tried)]
    if not tries:
        disputed = any(isinstance(standing, _Contradicted) for standing in standings)
        return Exclusion.CONTRADICTED if disputed else Exclusion.COVERED
    if min(tries) >= MOST_TRIES:
        return Exclusion.TRIED_THREE_TIMES
    return _Waiting(release, min(tries))


@dataclass(frozen=True, slots=True)
class _Settled:
    """The case has a conclusive row."""


@dataclass(frozen=True, slots=True)
class _Contradicted:
    """The case contradicted the record, at this version or at another one with its binary."""


@dataclass(frozen=True, slots=True)
class _Tried:
    """The case is open."""

    tries: int


def _standing(record: Record, subject: Subject) -> _Settled | _Contradicted | _Tried:
    """How one case of a version stands at its current basis.

    Each job leaves every open case one row: a result, or one without. So the rows without a result are
    the tries, and the open case with the fewest counts for the version. That gives a new case, or a
    new basis, its own three. `NO_CONTROL` says what was missing, so such a row does not count
    while the case has a control. A case can lose it to a contradiction, and then every row counts again.
    So a case adds at most three rows with a control, and a version with `n` open cases has at most
    `3 * (n + 1)` tries. A control that is lost between the choice and the run costs one more.
    """
    match current_row(record, subject):
        case Contradicted():
            return _Contradicted()
        case Row(result=Concluded()):
            return _Settled()
        case Row() | NoRow():
            uncontrolled = isinstance(control_of(record, subject), NoControl)
            lacking = Withheld(WithheldReason.NO_CONTROL)
            rows = rows_of(record, subject)
            return _Tried(sum(uncontrolled or row.result != lacking for row in rows))


def named(listing: Listing, versions: Iterable[Version]) -> tuple[Published, ...]:
    """The versions that a person asks for, each once: at any age, after any number of tries, and also
    a pre-release."""
    releases = {release.version: release for release in listing.releases}
    return tuple(_listed(releases, version) for version in dict.fromkeys(versions))
