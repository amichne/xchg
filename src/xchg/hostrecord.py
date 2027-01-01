"""The record of what ran: which exact version of a host did what a live case expects.

Everything here is a value. `hostrecordjson.py` holds the codec, `HostRecord.pkl` the contract, and
`xchglive.recording` makes rows from a report. The module imports nothing of `xchglive`, because the
CLI reads the record too and must not reach the code that starts a host. So it names the closed
sets of `xchglive` again, and a test holds both to the same names.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from enum import StrEnum
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, override

from xchg.hookbinding import Event
from xchg.jsonvalue import Rejected, identity
from xchg.paths import canonical

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xchg.nativehooks import HookHost

MAX_SEQUENCE = 2**53 - 1
"""The largest integer that every JSON reader keeps exactly."""

_NUMBER = "(?:0|[1-9][0-9]{0,14})"
_WORD = "[0-9]*[A-Za-z][0-9A-Za-z]*"
_PART = f"(?:{_NUMBER}|{_WORD})"
_VERSION = re.compile(rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}(?:-{_PART}(?:\.{_PART})*)?")
_LONGEST_VERSION = 64
_SHA256 = re.compile(r"sha256:[0-9a-f]{64}")
_INTEGRITY = re.compile(
    r"sha256-[0-9A-Za-z+/]{42}[AEIMQUYcgkosw048]="
    r"|sha384-[0-9A-Za-z+/]{64}"
    r"|sha512-[0-9A-Za-z+/]{85}[AQgw]=="
)
_COMMIT = re.compile(r"[0-9a-f]{40}")
_INSTANT = re.compile(
    r"[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z"
)
_ACTIONS_RUN = re.compile(
    r"https://github\.com/[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+/actions/runs/[1-9][0-9]*"
)


class Feature(StrEnum):
    """What a live case proves of a host. `xchglive.feature` says what each name means."""

    HOOKS_DEFAULT_PLACE = "HOOKS_DEFAULT_PLACE"
    HOOKS_DEFAULT_PLACE_NAMED = "HOOKS_DEFAULT_PLACE_NAMED"
    HOOKS_DEFAULT_PLACE_REPLACED = "HOOKS_DEFAULT_PLACE_REPLACED"
    HOOKS_MANIFEST_FILE = "HOOKS_MANIFEST_FILE"
    HOOKS_SNAKE_CASE_EVENTS = "HOOKS_SNAKE_CASE_EVENTS"
    HOOKS_CAMEL_CASE_EVENTS = "HOOKS_CAMEL_CASE_EVENTS"
    HOOK_EVENT_SESSION_START = "HOOK_EVENT_SESSION_START"
    HOOK_EVENT_PROMPT_SUBMIT = "HOOK_EVENT_PROMPT_SUBMIT"
    HOOK_EVENT_PRE_TOOL = "HOOK_EVENT_PRE_TOOL"
    HOOK_EVENT_STOP = "HOOK_EVENT_STOP"


class Provider(StrEnum):
    """The protocol in which the fake model provider answered the host."""

    RESPONSES = "RESPONSES"
    CHAT_COMPLETIONS = "CHAT_COMPLETIONS"
    MESSAGES = "MESSAGES"


class StopCode(StrEnum):
    """Why a run gave no observation. `xchglive.driver` says what each name means."""

    BINARY_MISSING = "BINARY_MISSING"
    WRONG_VERSION = "WRONG_VERSION"
    REFUSED = "REFUSED"
    ACCOUNT_NEEDED = "ACCOUNT_NEEDED"
    FOREIGN_KEY = "FOREIGN_KEY"
    TIMED_OUT = "TIMED_OUT"
    FAILED = "FAILED"
    UNFINISHED = "UNFINISHED"
    UNREADABLE_LOG = "UNREADABLE_LOG"
    CONVERSION_REJECTED = "CONVERSION_REJECTED"


class Gap(StrEnum):
    """Why nothing identifies the files of a host. `xchglive.artifact` says what each name means."""

    LOCK_UNREADABLE = "LOCK_UNREADABLE"
    PACKAGE_MISSING = "PACKAGE_MISSING"
    EXECUTABLE_MISSING = "EXECUTABLE_MISSING"


@dataclass(frozen=True, slots=True)
class Version:
    """One released version. No value of it can lead out of a directory."""

    text: str

    def __post_init__(self) -> None:
        if len(self.text) > _LONGEST_VERSION or not _VERSION.fullmatch(self.text):
            raise Rejected("VERSION_NOT_EXACT", f"{self.text!r} is not one exact version")

    def __lt__(self, other: Version) -> bool:
        """The order of semantic versions, which the stable versions of the three hosts follow."""
        return self._order < other._order

    @property
    def _order(self) -> tuple[tuple[int, ...], bool, tuple[tuple[bool, int, str], ...]]:
        """A pre-release is below its release, a number below a word, and a prefix below the rest."""
        release, _, pre = self.text.partition("-")
        parts = pre.split(".") if pre else []
        return (
            tuple(map(int, release.split("."))),
            not parts,
            tuple((False, int(p), "") if p.isdecimal() else (True, 0, p) for p in parts),
        )

    @override
    def __str__(self) -> str:
        return self.text


@dataclass(frozen=True, slots=True)
class _Sha256:
    text: str

    def __post_init__(self) -> None:
        if not _SHA256.fullmatch(self.text):
            raise Rejected(
                "INVALID_DIGEST", f"{self.text!r} is not sha256: and 64 lowercase hex digits"
            )

    @override
    def __str__(self) -> str:
        return self.text


class FileDigest(_Sha256):
    """The digest of the content of one file."""

    __slots__ = ()


class Basis(_Sha256):
    """What a run stood on besides the host. `xchglive.recording.basis_of` says what it covers."""

    __slots__ = ()

    @property
    def digits(self) -> str:
        return self.text.removeprefix("sha256:")


@dataclass(frozen=True, slots=True)
class Integrity:
    """The digest of a package's archive, as npm recorded it. Each has one spelling."""

    text: str

    def __post_init__(self) -> None:
        if not _INTEGRITY.fullmatch(self.text):
            raise Rejected("INVALID_DIGEST", f"{self.text!r} is not an npm integrity value")

    @override
    def __str__(self) -> str:
        return self.text


@dataclass(frozen=True, slots=True)
class NoIntegrity:
    """npm recorded no integrity value for the package."""


@dataclass(frozen=True, slots=True)
class Package:
    name: str
    """Its place below `node_modules`."""
    integrity: Integrity | NoIntegrity

    def __post_init__(self) -> None:
        _ = canonical(self.name)


@dataclass(frozen=True, slots=True)
class Executable:
    path: str
    """Below `node_modules`."""
    digest: FileDigest

    def __post_init__(self) -> None:
        _ = canonical(self.path)


@dataclass(frozen=True, slots=True)
class Identified:
    packages: tuple[Package, ...]
    executables: tuple[Executable, ...]

    def __post_init__(self) -> None:
        if not self.packages or not self.executables:
            raise Rejected("INVALID_ARTIFACT", "A host has a package and an executable file")


@dataclass(frozen=True, slots=True)
class Unidentified:
    gap: Gap


type Artifact = Identified | Unidentified


@dataclass(frozen=True, slots=True)
class ArtifactKey:
    """Two hosts with one key are the same binary, whatever their versions say.

    It holds the files that the driver starts and no package, because the integrity value of a
    package differs for every version. A host can run other files of its packages, and no digest
    covers those.
    """

    digests: frozenset[FileDigest]

    def __post_init__(self) -> None:
        if not self.digests:
            raise Rejected("INVALID_ARTIFACT", "A key has the digest of a file")


@dataclass(frozen=True, slots=True, eq=False)
class NoKey:
    """Nothing tells which binary ran, so it is equal to no other one, also not to another gap."""

    gap: Gap


def key_of(artifact: Artifact) -> ArtifactKey | NoKey:
    match artifact:
        case Identified(executables=files):
            return ArtifactKey(frozenset(file.digest for file in files))
        case Unidentified(gap):
            return NoKey(gap)


@dataclass(frozen=True, slots=True)
class Commit:
    """A commit of xchg."""

    text: str

    def __post_init__(self) -> None:
        if not _COMMIT.fullmatch(self.text):
            raise Rejected("INVALID_COMMIT", f"{self.text!r} is not 40 lowercase hex digits")


@dataclass(frozen=True, slots=True)
class Instant:
    """A second in UTC, as `2027-01-31T04:05:06Z`."""

    text: str

    def __post_init__(self) -> None:
        if not _INSTANT.fullmatch(self.text) or not _is_day(self.text[:10]):
            raise Rejected("INVALID_TIME", f"{self.text!r} is not a second in UTC")


def _is_day(value: str) -> bool:
    try:
        _ = date.fromisoformat(value)
    except ValueError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class ActionsRun:
    """The page of the GitHub Actions run that started the host."""

    url: str

    def __post_init__(self) -> None:
        if not _ACTIONS_RUN.fullmatch(self.url):
            raise Rejected("INVALID_RUN", f"{self.url!r} is not the URL of an Actions run")


@dataclass(frozen=True, slots=True)
class PriorVersion:
    """The version that the run was compared with."""

    version: Version


@dataclass(frozen=True, slots=True)
class NoPrior:
    """No lower version of the host is confirmed."""


type Prior = PriorVersion | NoPrior


@dataclass(frozen=True, slots=True, order=True)
class HookRun:
    """One start of one hook command, as `xchglive.observation.Run`."""

    event: Event
    marker: str

    def __post_init__(self) -> None:
        if not self.marker:
            raise Rejected("INVALID_SHAPE", "A hook run has a marker")


@dataclass(frozen=True, slots=True)
class Confirmed:
    """The host ran the hooks that the case expects, and no other one."""


@dataclass(frozen=True, slots=True)
class Regressed:
    missing: tuple[HookRun, ...]
    unexpected: tuple[HookRun, ...]
    scope: frozenset[Feature]
    """The features that the difference puts in doubt, also the event of each run above."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "missing", tuple(sorted(self.missing)))
        object.__setattr__(self, "unexpected", tuple(sorted(self.unexpected)))
        if not self.missing and not self.unexpected:
            raise Rejected("INVALID_OUTCOME", "A regression names a hook run")
        if set(self.missing) & set(self.unexpected):
            raise Rejected("INVALID_OUTCOME", "A hook run is either missing or unexpected")
        events = {event_feature(run.event) for run in (*self.missing, *self.unexpected)}
        if not events <= self.scope:
            raise Rejected("INVALID_OUTCOME", "The scope has the event of each run that differs")


@dataclass(frozen=True, slots=True)
class Inconclusive:
    """The run says nothing about the hooks of the host."""

    stop: StopCode


type Outcome = Confirmed | Regressed | Inconclusive


def event_feature(event: Event) -> Feature:
    match event:
        case Event.SESSION_START:
            return Feature.HOOK_EVENT_SESSION_START
        case Event.PROMPT_SUBMIT:
            return Feature.HOOK_EVENT_PROMPT_SUBMIT
        case Event.PRE_TOOL:
            return Feature.HOOK_EVENT_PRE_TOOL
        case Event.STOP:
            return Feature.HOOK_EVENT_STOP


class EvidenceKind(StrEnum):
    RAN = "RAN"
    SAME_ARTIFACT = "SAME_ARTIFACT"
    NO_OUTPUT = "NO_OUTPUT"


@dataclass(frozen=True, slots=True)
class Ran:
    """This version ran. Its observed hooks are at `output_path` of the row."""


@dataclass(frozen=True, slots=True)
class SameArtifact:
    """This version did not run. Another one with the same key did, and its output counts."""

    version: Version


@dataclass(frozen=True, slots=True)
class NoOutput:
    """The attempt gave no observation, so nothing is stored. The outcome has the stop code."""


type Evidence = Ran | SameArtifact | NoOutput


def evidence_kind(evidence: Evidence) -> EvidenceKind:
    match evidence:
        case Ran():
            return EvidenceKind.RAN
        case SameArtifact():
            return EvidenceKind.SAME_ARTIFACT
        case NoOutput():
            return EvidenceKind.NO_OUTPUT


@dataclass(frozen=True, slots=True)
class Subject:
    """What a row is about."""

    host: HookHost
    version: Version
    case: str
    basis: Basis

    def __post_init__(self) -> None:
        _ = identity(self.case, "case")


@dataclass(frozen=True, slots=True)
class Row:
    subject: Subject
    artifact: Artifact
    commit: Commit
    provider: Provider
    ran_at: Instant
    run: ActionsRun
    prior: Prior
    outcome: Outcome
    evidence: Evidence

    def __post_init__(self) -> None:
        version = self.subject.version
        if isinstance(self.prior, PriorVersion) and not self.prior.version < version:
            raise Rejected("INVALID_ROW", f"The prior version of {version} is a lower one")
        if isinstance(self.outcome, Inconclusive) != isinstance(self.evidence, NoOutput):
            raise Rejected("INVALID_ROW", "A row has no output exactly when it is inconclusive")
        if self.evidence == SameArtifact(version):
            raise Rejected("INVALID_ROW", f"{version} refers to the output of itself")

    @property
    def identity(self) -> tuple[Subject, EvidenceKind]:
        """What a record holds once."""
        return self.subject, evidence_kind(self.evidence)


@dataclass(frozen=True, slots=True)
class Record:
    """Every row so far, in the order in which they came. `append` is the way to grow it."""

    sequence: int
    """Each published record has a higher one than the record before it."""
    rows: tuple[Row, ...]

    def __post_init__(self) -> None:
        if not 0 <= self.sequence <= MAX_SEQUENCE or (self.rows and not self.sequence):
            raise Rejected("INVALID_SEQUENCE", f"{self.sequence} does not count this record")
        known: dict[tuple[Subject, EvidenceKind], Row] = {}
        for row in self.rows:
            if row.identity in known:
                raise Rejected("REPEATED_ROW", f"The record has {_shown(row)} twice")
            if isinstance(row.evidence, SameArtifact):
                origin = replace(row.subject, version=row.evidence.version)
                _check_reference(row, known.get((origin, EvidenceKind.RAN)))
            known[row.identity] = row


def _check_reference(row: Row, ran: Row | None) -> None:
    """A row without a run of its own says what the earlier run of the same binary said."""
    if ran is None:
        raise Rejected("NO_STORED_OUTPUT", f"{_shown(row)}: no earlier row ran that version")
    if key_of(ran.artifact) != key_of(row.artifact):
        raise Rejected("ARTIFACT_CONFLICT", f"{_shown(row)}: the version that ran is another file")
    if ran.outcome != row.outcome:
        raise Rejected("OUTCOME_CONFLICT", f"{_shown(row)}: the version that ran did otherwise")


def _shown(row: Row) -> str:
    subject = row.subject
    return f"{subject.host} {subject.version} {subject.case} {evidence_kind(row.evidence)}"


@dataclass(frozen=True, slots=True)
class Grown:
    record: Record
    repeated: tuple[Row, ...]
    """The rows that the record had already. It keeps the first one of each."""


@dataclass(frozen=True, slots=True)
class Unchanged:
    """The record had every row already, so there is no next record to publish."""

    repeated: tuple[Row, ...]


def append(record: Record, rows: Iterable[Row]) -> Grown | Unchanged:
    """Add what is new. No row of the record changes or goes away.

    A run of a host covers every case, so it repeats rows whenever one case is new. A repeat with the
    same outcome says nothing new and is left out. One with another outcome rejects, because either
    the record or the run is wrong, and a person must decide which.
    """
    known = {row.identity: row for row in record.rows}
    added: list[Row] = []
    repeated: list[Row] = []
    for row in rows:
        if row.identity not in known:
            known[row.identity] = row
            added.append(row)
            continue
        before = known[row.identity]
        if before.outcome != row.outcome:
            raise Rejected("OUTCOME_CONFLICT", f"{_shown(row)} has another outcome in the record")
        if _other_files(before.artifact, row.artifact):
            raise Rejected("ARTIFACT_CONFLICT", f"{_shown(row)} was another file in the record")
        repeated.append(row)
    if not added:
        return Unchanged(tuple(repeated))
    return Grown(Record(record.sequence + 1, (*record.rows, *added)), tuple(repeated))


def _other_files(left: Artifact, right: Artifact) -> bool:
    """Whether the digests prove a difference. An artifact without a key proves nothing."""
    match key_of(left), key_of(right):
        case ArtifactKey() as one, ArtifactKey() as other:
            return one != other
        case (NoKey(), _) | (_, NoKey()):
            return False


def advance(held: Record, incoming: Record) -> Record:
    """Take a newer document in place of the one that the caller has."""
    if incoming.sequence <= held.sequence:
        raise Rejected(
            "STALE_SEQUENCE", f"Sequence {incoming.sequence} is not above {held.sequence}"
        )
    if incoming.rows[: len(held.rows)] != held.rows:
        raise Rejected("HISTORY_REWRITTEN", "The newer record changed or lost a row")
    return incoming


def rows_about(record: Record, subject: Subject) -> tuple[Row, ...]:
    return tuple(row for row in record.rows if row.subject == subject)


def rows_of_binary(record: Record, key: ArtifactKey, basis: Basis) -> tuple[Row, ...]:
    """The rows of this exact binary, at any version. A binary without a key cannot ask."""
    return tuple(
        row for row in record.rows if row.subject.basis == basis and key_of(row.artifact) == key
    )


def prior_of(record: Record, host: HookHost, case: str, below: Version) -> Prior:
    """The highest confirmed version below this one. The order of publication does not count."""
    confirmed = [
        row.subject.version
        for row in record.rows
        if row.subject.host is host
        and row.subject.case == case
        and row.subject.version < below
        and isinstance(row.outcome, Confirmed)
    ]
    return PriorVersion(max(confirmed)) if confirmed else NoPrior()


@dataclass(frozen=True, slots=True)
class CaseOutput:
    case: str
    observed: tuple[HookRun, ...]
    """Every hook that ran, also when none did."""

    def __post_init__(self) -> None:
        _ = identity(self.case, "case")
        object.__setattr__(self, "observed", tuple(sorted(self.observed)))


@dataclass(frozen=True, slots=True)
class StoredOutput:
    """What one version of a host did on one basis: the input of a later comparison."""

    host: HookHost
    version: Version
    basis: Basis
    cases: tuple[CaseOutput, ...]
    """More than one only when cases differ in nothing that the basis covers."""

    def __post_init__(self) -> None:
        names = [output.case for output in self.cases]
        if not names or len(set(names)) != len(names):
            raise Rejected("INVALID_OUTPUT", "An output has a case, and each case once")

    @property
    def path(self) -> PurePosixPath:
        return output_path(self.host, self.version, self.basis)


def output_path(host: HookHost, version: Version, basis: Basis) -> PurePosixPath:
    """Where a stored output is, from the directory that holds `v1`.

    The name is the digits of the basis, because Windows allows no colon in a file name.
    """
    return PurePosixPath("v1/runs", host.value, version.text, f"{basis.digits}.json")
