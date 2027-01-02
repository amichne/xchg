"""What a person must see in a record: the issues that the last job of `host-drift.yml` opens.

A record says it again in each run, so an issue that is there, open or closed, is never opened twice.
No text of a host gets into an issue. It has names from closed sets, case names, exact versions, and
the page of the run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xchg.hostrecord import (
    Concluded,
    Confirmed,
    Contradicted,
    Inconclusive,
    NoRow,
    Regressed,
    Row,
    Unstable,
    Withheld,
    WithheldReason,
    current_row,
    rows_of,
)
from xchg.jsonvalue import array, load, obj, text

if TYPE_CHECKING:
    from xchg.hostrecord import Feature, LiveHost, Record, Subject, Version

AUTHOR = "github-actions[bot]"
"""Who opens an issue with the token of a workflow. No other account can use this name."""
_MARKER = re.compile(r"<!-- host-drift: ([A-Za-z0-9_. -]+) -->")


@dataclass(frozen=True, slots=True)
class Notice:
    key: str
    """The host, the version, and what is wrong. An issue keeps it where a person does not see it."""
    title: str
    body: str


@dataclass(frozen=True, slots=True)
class _Regression:
    host: LiveHost
    version: Version
    scope: frozenset[Feature]


@dataclass(frozen=True, slots=True)
class _Doubt:
    """It has no scope, because nothing says what the host does."""

    host: LiveHost
    version: Version


@dataclass(frozen=True, slots=True)
class _Contradiction:
    """It has an issue of its own, because it puts a result in doubt that the record already has."""

    host: LiveHost
    version: Version


type _About = _Regression | _Doubt | _Contradiction


@dataclass(frozen=True, slots=True)
class _Found:
    about: _About
    row: Row
    said: str
    """What the list of cases has."""


def notices(record: Record) -> tuple[Notice, ...]:
    """One for each host, version, and scope of a regression, and one for the withheld cases of a version.

    A contradiction has its own one, so an older withheld case does not hide it.
    `UNSTABLE` has none: a run of that version also did what the case expects.
    """
    found: dict[_About, dict[str, Row]] = {}
    for subject in dict.fromkeys(row.subject for row in record.rows):
        for each in _standing(record, subject):
            _ = found.setdefault(each.about, {}).setdefault(each.said, each.row)
    return tuple(sorted((_notice(*each) for each in found.items()), key=lambda each: each.key))


def known(issues: bytes) -> frozenset[str]:
    """The keys of the issues that this workflow opened.

    `issues` is what `gh api --paginate --slurp` prints: an array with the array of each page.
    """
    entries = [
        obj(entry, "issues[][]")
        for page in array(load(issues, "issues"), "issues")
        for entry in array(page, "issues[]")
    ]
    bodies = [
        entry.get("body")
        for entry in entries
        if entry.get("user") is not None  # GitHub allows null for an account that is gone.
        and text(obj(entry["user"], "issues[][].user").get("login"), "login") == AUTHOR
    ]
    # An issue without a text has no marker. GitHub gives null for it.
    texts = [body for body in bodies if isinstance(body, str)]
    return frozenset(key for body in texts for key in _MARKER.findall(body))


def _standing(record: Record, subject: Subject) -> tuple[_Found, ...]:
    match current_row(record, subject):
        case Contradicted(held, by):
            return (*(_found(held) if isinstance(held, Row) else ()), *_found(by))
        case Row(result=Inconclusive()):
            # A withheld row stands over it, as in the verdict, because its issue can be missing.
            withheld = [row for row in rows_of(record, subject) if isinstance(row.result, Withheld)]
            return tuple(each for row in withheld[-1:] for each in _found(row))
        case Row() as row:
            return _found(row)
        case NoRow():
            return ()


def _found(row: Row) -> tuple[_Found, ...]:
    subject = row.subject
    match row.result:
        case Concluded(outcome):
            match outcome:
                case Regressed(scope=scope):
                    about = _Regression(subject.host, subject.version, scope)
                    return (_Found(about, row, f"`{subject.case}`"),)
                case Confirmed() | Unstable():
                    return ()
        case Withheld(WithheldReason.RECORD_CONTRADICTED):
            about = _Contradiction(subject.host, subject.version)
            return (_Found(about, row, f"`{subject.case}`"),)
        case Withheld(reason):
            about = _Doubt(subject.host, subject.version)
            return (_Found(about, row, f"`{subject.case}`: `{reason}`"),)
        case Inconclusive():
            return ()


def _notice(about: _About, rows: dict[str, Row]) -> Notice:
    name = f"{about.host} {about.version}"
    match about:
        case _Regression(scope=scope):
            features = sorted(scope)
            key = " ".join((name, "REGRESSED", *features))
            title = f"{name} regressed: {', '.join(features)}"
            said = (
                "This version, or one with the same files, ran twice and differed from what these cases "
                "expect. Another version still did what they expect.",
                f"In doubt: {', '.join(f'`{each}`' for each in features)}.",
            )
        case _Doubt():
            key = f"{name} WITHHELD"
            title = f"{name} has cases without a result that counts"
            said = (
                "These cases ran or were to run, and the record does not count what happened. "
                '"New versions of a host" in `docs/evaluation.md` says what each reason means.',
            )
        case _Contradiction():
            key = f"{name} CONTRADICTED"
            title = f"{name} contradicts the record"
            said = (
                "For these cases, a run had another outcome than the one that the record has for the "
                "same files. So the record confirms nothing for them, until a person finds the cause.",
            )
    runs = sorted({row.run.url for row in rows.values()})
    parts = (
        *said,
        "\n".join(f"- {each}" for each in sorted(rows)),
        "\n".join(f"Run: {each}" for each in runs),
        "The rows are in `v1/record.json` on the branch `host-record`. Close this issue when nothing is "
        "left to do. The workflow opens no second one for the same version and scope.",
        f"<!-- host-drift: {key} -->",
    )
    return Notice(key, title, "\n\n".join(parts) + "\n")
