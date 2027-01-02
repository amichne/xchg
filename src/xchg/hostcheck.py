"""Holds a projected tree against the record of live runs, for the version that the caller names, and lists
the versions in that record.

This is the boundary of `hostverdict.py`: it reads the option, the record and its bases, asks
`judge`, and says whether the tree may be published. Without a question or a list it opens nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from xchg.discovery import HostName
from xchg.hostrecord import LiveHost, Version
from xchg.hostrecordjson import decode_record
from xchg.hostverdict import (
    HostRegressed,
    Unverified,
    Validated,
    decode_bases,
    encode_verdict,
    judge,
    known_versions,
    used_features,
)
from xchg.installedhost import WORD, installed_version
from xchg.jsonvalue import Rejected, load
from xchg.publishedrecord import Current, Library, NotChecked, Origin, library

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from xchg.hostrecord import Record
    from xchg.hostverdict import Bases, HostVerdict
    from xchg.jsonvalue import Json, JsonObject
    from xchg.paths import File


class Need(Enum):
    """What the caller makes of a version that the record does not verify."""

    REPORT = "REPORT"
    VALIDATED = "VALIDATED"


@dataclass(frozen=True, slots=True)
class Bundled:
    """The record and the bases in one checkout of xchg."""

    folder: Path


@dataclass(frozen=True, slots=True)
class Newest:
    """The published record, or the copy or the bundled one where that is all there is."""

    bundled: Bundled
    library: Library


type RecordSource = Bundled | Newest
"""Where the record to judge with comes from. The bases are always the ones of this checkout."""


def bundled() -> Bundled:
    """The files of the checkout that this module is in, whatever the working directory is."""
    return Bundled(Path(__file__).resolve().parents[2] / "conformance/live")


def newest() -> Newest:
    return Newest(bundled(), library())


@dataclass(frozen=True, slots=True)
class NoQuestion:
    """The caller names no version, so there is no record to read."""


@dataclass(frozen=True, slots=True)
class Question:
    """What does the record prove for this version of the target host?"""

    host: HostName
    version: Version
    need: Need
    record: RecordSource


def question(
    asked: Sequence[str], need: Need, target: str, record: Callable[[], RecordSource]
) -> Question | NoQuestion:
    """Read each `HOST=X.Y.Z` or `HOST=installed` that the caller gave for a projection to `target`.

    Only a question calls `record`, and only the word `installed` starts the command of the host.
    """
    match asked:
        case []:
            match need:
                case Need.REPORT:
                    return NoQuestion()
                case Need.VALIDATED:
                    raise Rejected("MISSING_HOST_VERSION", "--require-validated needs a version")
        case [value]:
            host, named = _host_version(value)
            if host.value != target:
                raise Rejected(
                    "HOST_VERSION_MISMATCH", f"--host-version is about {host}, and --to is {target}"
                )
            version = named if isinstance(named, Version) else installed_version(named.host)
            return Question(host, version, need, record())
        case _:
            raise Rejected(
                "REPEATED_HOST_VERSION",
                "One command takes one --host-version, for the host of --to",
            )


@dataclass(frozen=True, slots=True)
class Installed:
    """The version of the command that the caller has."""

    host: LiveHost


def _host_version(value: str) -> tuple[HostName, Version | Installed]:
    name, _, number = value.partition("=")
    try:
        host = HostName(name)
        return host, Installed(LiveHost(name)) if number == WORD else Version(number)
    except (ValueError, Rejected) as error:
        raise Rejected(
            "INVALID_HOST_VERSION",
            f"{value!r} is not a host and one exact version, such as codex=0.180.0. "
            f"For {', '.join(LiveHost)} it can also be {WORD!r}",
        ) from error


@dataclass(frozen=True, slots=True)
class Loaded:
    record: Record
    bases: Bases


@dataclass(frozen=True, slots=True)
class Missing:
    path: Path


@dataclass(frozen=True, slots=True)
class Invalid:
    """A file that is there and cannot be read, or that its codec refuses."""

    path: Path
    reason: str


def read(source: Bundled) -> Loaded | Missing | Invalid:
    """Read the record and the bases. Nothing else opens them for the CLI."""
    record = _document(source.folder / "record.json", decode_record)
    if isinstance(record, Missing | Invalid):
        return record
    bases = _document(source.folder / "bases.json", decode_bases)
    if isinstance(bases, Missing | Invalid):
        return bases
    return Loaded(record, bases)


def _document[T](path: Path, decode: Callable[[Json], T]) -> T | Missing | Invalid:
    try:
        return decode(load(path.read_bytes(), path.name))
    except FileNotFoundError:
        return Missing(path)
    except OSError as error:
        return Invalid(path, error.strerror or "I/O")
    except Rejected as error:
        return Invalid(path, f"{error.code}: {error.message}")


@dataclass(frozen=True, slots=True)
class Answer:
    verdict: HostVerdict
    current: Current
    """The record that the verdict comes from."""


class HostRefused(Rejected):
    """The record says something about the host that stops the projection."""

    def __init__(self, code: str, message: str, answer: Answer) -> None:
        super().__init__(code, message)
        self.answer = answer


def hosts_json(answer: Answer) -> JsonObject:
    """What an outcome says of the host, whether it is a projection or a rejection."""
    return {"hosts": [encode_verdict(answer.verdict)], "hostRecord": answer.current.to_json()}


def _current(asked: Question, floor: Record) -> Current:
    match asked.record:
        case Bundled():
            return Current(floor, Origin.BUNDLED, NotChecked())
        case Newest(library=library):
            if asked.host.value not in set(LiveHost):
                # No record can have a row of it, so there is nothing to ask for.
                return Current(floor, Origin.BUNDLED, NotChecked())
            return library.current(floor, asked.host, asked.version)


def _files(source: RecordSource) -> Bundled:
    match source:
        case Bundled():
            return source
        case Newest(bundled=files):
            return files


def _loaded(source: RecordSource) -> Loaded:
    match read(_files(source)):
        case Loaded() as loaded:
            return loaded
        case Missing(path):
            raise Rejected("HOST_RECORD_UNAVAILABLE", f"{path} does not exist")
        case Invalid(path, reason):
            raise Rejected("HOST_RECORD_UNAVAILABLE", f"{path} is unreadable: {reason}")


def listed(source: RecordSource) -> JsonObject:
    """Each version in the record, and what it says of each case."""
    here = _loaded(source)
    match source:
        case Bundled():
            current = Current(here.record, Origin.BUNDLED, NotChecked())
        case Newest(library=library):
            current = library.whole(here.record)
    versions: list[Json] = [each.to_json() for each in known_versions(current.record, here.bases)]
    return {"type": "HOSTS", "hosts": versions, "hostRecord": current.to_json()}


def verified(asked: Question, files: Mapping[str, File]) -> Answer:
    """What the record proves for the files. An answer that the caller cannot accept rejects."""
    here = _loaded(asked.record)
    current = _current(asked, here.record)
    used = used_features(asked.host, files)
    answer = Answer(judge(current.record, here.bases, asked.version, used), current)
    about = f"{asked.host} {asked.version}"
    match answer.verdict.verdict:
        case Validated():
            return answer
        case HostRegressed(hits):
            cases = ", ".join(sorted({hit.regression.row.subject.case for hit in hits}))
            message = f"{about} does something else than these live cases expect: {cases}"
            raise HostRefused("HOST_REGRESSED", message, answer)
        case Unverified(reasons):
            match asked.need:
                case Need.REPORT:
                    return answer
                case Need.VALIDATED:
                    message = f"The record does not verify {about}: {', '.join(reasons)}"
                    raise HostRefused("HOST_UNVERIFIED", message, answer)
