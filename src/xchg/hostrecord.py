"""The record of what ran: which exact version of a host did what a live case expects.

Everything here is a value, and this module is the one author of each shape that a run of a host and
the record share. `xchglive` starts the hosts and uses these types. This module imports nothing of
`xchglive`, because the CLI reads the record too and must not reach the code that runs a session of a host.
`hostrecordjson.py` holds the codec, and `HostRecord.pkl` the contract.
"""

from __future__ import annotations

import re
from collections import Counter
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

MAX_SEQUENCE = 2**53 - 1
"""The largest integer that every JSON reader keeps exactly."""

_NUMBER = "(?:0|[1-9][0-9]{0,14})"
_WORD = "[0-9]*[A-Za-z][0-9A-Za-z]*"
_PART = f"(?:{_NUMBER}|{_WORD})"
_VERSION = re.compile(rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}(?:-{_PART}(?:\.{_PART})*)?")
_LONGEST_VERSION = 64
_MOST_RUNS = 2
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


class LiveHost(StrEnum):
    """A host that can have a row. `bin/live` also runs Pi, which has none, and Amp has no driver."""

    CLAUDE = "claude"
    CODEX = "codex"
    COPILOT = "copilot"


class PlaceFeature(StrEnum):
    """How a host gets from a plugin to its hooks. `proves` in a `case.json` names these.

    A test fails for a feature that no case proves.
    """

    HOOKS_DEFAULT_PLACE = "HOOKS_DEFAULT_PLACE"
    """The host runs the file at its default place when the manifest names none."""
    HOOKS_DEFAULT_PLACE_NAMED = "HOOKS_DEFAULT_PLACE_NAMED"
    """The manifest names the file at a default place, and the host runs it once.

    It proves neither of the plain rules: a host that ignores the manifest, and one that has no
    default place, would both pass.
    """
    HOOKS_DEFAULT_PLACE_REPLACED = "HOOKS_DEFAULT_PLACE_REPLACED"
    """A file that the manifest names keeps the host from the one at the default place."""
    HOOKS_MANIFEST_FILE = "HOOKS_MANIFEST_FILE"
    """The host runs a file that only the manifest leads to."""
    HOOKS_SNAKE_CASE_EVENTS = "HOOKS_SNAKE_CASE_EVENTS"
    """Copilot runs an entry with the event name of its snake_case payloads, as `PreToolUse`."""
    HOOKS_CAMEL_CASE_EVENTS = "HOOKS_CAMEL_CASE_EVENTS"
    """Copilot runs an entry with the event name of its camelCase payloads, as `preToolUse`."""


class EventFeature(StrEnum):
    """The host runs hooks for one event. The expected runs of a case tell these."""

    HOOK_EVENT_SESSION_START = "HOOK_EVENT_SESSION_START"
    HOOK_EVENT_PROMPT_SUBMIT = "HOOK_EVENT_PROMPT_SUBMIT"
    HOOK_EVENT_PRE_TOOL = "HOOK_EVENT_PRE_TOOL"
    HOOK_EVENT_STOP = "HOOK_EVENT_STOP"


type Feature = PlaceFeature | EventFeature


class Provider(StrEnum):
    """The API that a host speaks to its model provider. The one of a live run is fake."""

    RESPONSES = "RESPONSES"
    """OpenAI Responses, for Codex."""
    CHAT_COMPLETIONS = "CHAT_COMPLETIONS"
    """OpenAI chat completions, for a custom provider of Copilot."""
    MESSAGES = "MESSAGES"
    """Anthropic Messages, for Claude."""


class StopCode(StrEnum):
    """The name of each way in which a side of a case gives no observation."""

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
    """xchg wrote no tree for the host, so the driver never started it."""


class Gap(StrEnum):
    """Why nothing identifies what is installed."""

    LOCK_UNREADABLE = "LOCK_UNREADABLE"
    """npm's own list of the installed packages is absent, or has another shape."""
    PACKAGE_MISSING = "PACKAGE_MISSING"
    """That list does not hold a package that the host needs."""
    EXECUTABLE_MISSING = "EXECUTABLE_MISSING"
    """A file that the driver or the host's launcher starts is not in the install."""


@dataclass(frozen=True, slots=True)
class Version:
    """One released version, as `0.180.0`, `0.181.0-alpha.9`, or `1.0.130-23`.

    It is never a range or a tag, and it cannot lead out of a directory. No part holds a hyphen, so
    `0.180.0-linux-x64` is refused: Codex publishes the binary of one platform under it, without the
    command `codex`. npm publishes no version with a `+`.
    """

    text: str

    def __post_init__(self) -> None:
        if len(self.text) > _LONGEST_VERSION or not _VERSION.fullmatch(self.text):
            raise Rejected(
                "VERSION_NOT_EXACT", f"{self.text!r} is not one exact version, such as 0.181.0"
            )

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
    """The digest of a package's archive, which npm checked when it unpacked the archive.

    Each digest has one spelling. SHA-1 proves no package.
    """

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
class Run:
    """One start of one hook command."""

    event: Event
    marker: str
    """The text that the command of the hook entry passes, so it tells which entry ran."""

    def __post_init__(self) -> None:
        if not self.marker:
            raise Rejected("INVALID_SHAPE", "A hook run has a marker")

    @override
    def __str__(self) -> str:
        return f"{self.event} {self.marker}"


@dataclass(frozen=True, slots=True)
class Observation:
    """Every hook run of one session, without an order.

    A hook that runs twice counts twice, because a host that reads one file in two ways does
    something else than one that reads it once.
    """

    runs: tuple[Run, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "runs", tuple(sorted(self.runs)))

    def without(self, other: Observation) -> tuple[Run, ...]:
        """The runs that the other observation does not have."""
        return tuple(sorted((Counter(self.runs) - Counter(other.runs)).elements()))

    @override
    def __str__(self) -> str:
        return ", ".join(map(str, self.runs)) or "no hook"


@dataclass(frozen=True, slots=True)
class Confirmed:
    """The host ran the hooks that the case expects, and no other one."""


@dataclass(frozen=True, slots=True, order=True)
class Difference:
    """What one run did otherwise than the case expects."""

    missing: tuple[Run, ...]
    unexpected: tuple[Run, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "missing", tuple(sorted(self.missing)))
        object.__setattr__(self, "unexpected", tuple(sorted(self.unexpected)))
        if not self.missing and not self.unexpected:
            raise Rejected("INVALID_OUTCOME", "A difference names a hook run")
        if set(self.missing) & set(self.unexpected):
            raise Rejected("INVALID_OUTCOME", "A hook run is either missing or unexpected")


@dataclass(frozen=True, slots=True)
class NoOtherDifference:
    """No other run of this version differed in another way."""


@dataclass(frozen=True, slots=True)
class Regressed:
    """The host does something else than the case expects.

    Two runs can differ in two ways. Then `other` has the second one, and the scope covers both. Their
    order has no meaning, so it is the same for two rows with the same differences.
    """

    missing: tuple[Run, ...]
    unexpected: tuple[Run, ...]
    scope: frozenset[Feature]
    """The features that a difference puts in doubt, also the event of each run above."""
    other: Difference | NoOtherDifference = NoOtherDifference()

    def __post_init__(self) -> None:
        first = Difference(self.missing, self.unexpected)
        match self.other:
            case NoOtherDifference():
                _check_scope(self.scope, first)
            case Difference() as other:
                if other == first:
                    raise Rejected("INVALID_OUTCOME", "The other difference is another one")
                _check_scope(self.scope, first, other)
                first, last = sorted((first, other))
                object.__setattr__(self, "other", last)
        object.__setattr__(self, "missing", first.missing)
        object.__setattr__(self, "unexpected", first.unexpected)

    @property
    def differences(self) -> frozenset[Difference]:
        first = Difference(self.missing, self.unexpected)
        match self.other:
            case NoOtherDifference():
                return frozenset({first})
            case Difference() as other:
                return frozenset({first, other})


@dataclass(frozen=True, slots=True)
class Unstable:
    """Of two runs, one did what the case expects, and the other one differed in this way.

    The expected hooks are in the basis, so the row tells both observations.
    """

    missing: tuple[Run, ...]
    unexpected: tuple[Run, ...]
    scope: frozenset[Feature]

    def __post_init__(self) -> None:
        difference = Difference(self.missing, self.unexpected)
        _check_scope(self.scope, difference)
        object.__setattr__(self, "missing", difference.missing)
        object.__setattr__(self, "unexpected", difference.unexpected)


def _check_scope(scope: frozenset[Feature], *differences: Difference) -> None:
    for difference in differences:
        events = {event_feature(run.event) for run in (*difference.missing, *difference.unexpected)}
        if not events <= scope:
            raise Rejected("INVALID_OUTCOME", "The scope has the event of each run that differs")


@dataclass(frozen=True, slots=True)
class Inconclusive:
    """The run says nothing about the hooks of the host."""

    stop: StopCode


class WithheldReason(StrEnum):
    """Why a case that ran, or that was to run, has no result. Each one needs a person."""

    CONTROL_DIFFERED = "CONTROL_DIFFERED"
    """The control no longer does what its row says, so the runner changed, not the host."""
    CONTROL_INCONCLUSIVE = "CONTROL_INCONCLUSIVE"
    """The run of the control gave no result, so nothing tells the two causes apart."""
    CONTROL_OTHER_FILES = "CONTROL_OTHER_FILES"
    """The control that ran is not the binary of its row."""
    NO_CONTROL = "NO_CONTROL"
    """The candidate differed, and no other version is confirmed for the case and its basis. So
    nothing tells a change of the host from one of the runner."""
    PRIOR_OUTPUT_MISSING = "PRIOR_OUTPUT_MISSING"
    """The record refers to a stored output that is not there."""
    PRIOR_OUTPUT_WRONG = "PRIOR_OUTPUT_WRONG"
    """The stored output is not the one of a confirmed run, so the record is damaged."""
    RECORD_CONTRADICTED = "RECORD_CONTRADICTED"
    """The record has an outcome for this binary, and the run had another one. From then on no row copies
    that outcome to another version of the binary."""
    FILES_CHANGED = "FILES_CHANGED"
    """Another case of this version has a result from other files. So the version was published again,
    or the driver digests other files than before."""
    OTHER_CASE_IN_DOUBT = "OTHER_CASE_IN_DOUBT"
    """Another case of this job showed that the runner or the record cannot be trusted."""


@dataclass(frozen=True, slots=True)
class Withheld:
    """What ran does not count, because the runner or the record is in doubt.

    So the row says nothing about the version that was to be tried, and counts as a try of the case. Without
    a conclusive row, the case of the version stays unverified. With one, before or after, that row stands.
    Only `RECORD_CONTRADICTED` says something: it puts the outcome of the binary in doubt.
    """

    reason: WithheldReason


type Conclusive = Confirmed | Regressed | Unstable
"""One version, or one binary, has one of these for each case and basis.

So `UNSTABLE` agrees with no other one. It already says that a run can match, so a later match must
not take its place. And a version has one stored output, which one row refers to.
"""


def event_feature(event: Event) -> EventFeature:
    match event:
        case Event.SESSION_START:
            return EventFeature.HOOK_EVENT_SESSION_START
        case Event.PROMPT_SUBMIT:
            return EventFeature.HOOK_EVENT_PROMPT_SUBMIT
        case Event.PRE_TOOL:
            return EventFeature.HOOK_EVENT_PRE_TOOL
        case Event.STOP:
            return EventFeature.HOOK_EVENT_STOP


@dataclass(frozen=True, slots=True)
class Ran:
    """This version ran. Its observed hooks are at `output_path` of the subject."""


@dataclass(frozen=True, slots=True)
class SameArtifact:
    """This version did not run. Another one with the same key did, and its output counts."""

    version: Version


type Evidence = Ran | SameArtifact


@dataclass(frozen=True, slots=True)
class Concluded:
    """An observation says what the host does."""

    outcome: Conclusive
    evidence: Evidence


type Result = Concluded | Inconclusive | Withheld
"""Only an observation that counts has evidence and a stored output."""


@dataclass(frozen=True, slots=True)
class Subject:
    """What a row is about."""

    host: LiveHost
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
    result: Result

    def __post_init__(self) -> None:
        version = self.subject.version
        if isinstance(self.prior, PriorVersion) and not self.prior.version < version:
            raise Rejected("INVALID_ROW", f"The prior version of {version} is a lower one")
        if isinstance(self.result, Concluded) and self.result.evidence == SameArtifact(version):
            raise Rejected("INVALID_ROW", f"{version} refers to the output of itself")


@dataclass(frozen=True, slots=True)
class Binary:
    """A case on one binary, at any version that has it. A binary without a key cannot ask."""

    key: ArtifactKey
    basis: Basis
    case: str


@dataclass(frozen=True, slots=True)
class NoRow:
    """Nobody tried it."""


@dataclass(frozen=True, slots=True)
class Record:
    """Every row so far, in the order in which they came. `append` is the way to grow it.

    Conclusive rows of one subject, or of one binary, basis, and case, agree on the outcome. An
    inconclusive or withheld row contradicts no other one, so each attempt stays. `current_row` says which row a
    reader takes.
    """

    sequence: int
    """Each published record has a higher one than the record before it."""
    rows: tuple[Row, ...]

    def __post_init__(self) -> None:
        if not 0 <= self.sequence <= MAX_SEQUENCE or (self.rows and not self.sequence):
            raise Rejected("INVALID_SEQUENCE", f"{self.sequence} does not count this record")
        history = _History()
        for row in self.rows:
            if not history.add(row):
                raise Rejected("REPEATED_ROW", f"The record has {_shown(row)} twice")


class _History:
    """The rows before the next one, by what every comparison needs to be equal."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, Basis], list[Row]] = {}

    def add(self, row: Row) -> bool:
        """Add a row that says something new, and tell whether it did."""
        earlier = self._rows.setdefault((row.subject.case, row.subject.basis), [])
        match row.result:
            case Inconclusive() | Withheld():
                new = row not in earlier
            case Concluded() as result:
                new = _adds(row, result, earlier)
        if new:
            earlier.append(row)
        return new


@dataclass(frozen=True, slots=True)
class _Unkeyed:
    """Stands for every artifact without a key where a row is compared with its repeat."""


@dataclass(frozen=True, slots=True)
class _Fact:
    """What a conclusive row says besides its outcome. A record holds each fact once.

    The key is a part of it. So no row with a key is a repeat of one without, and a repeat that is
    left out takes nothing with it that a later row could contradict or refer to.
    """

    subject: Subject
    binary: ArtifactKey | _Unkeyed
    evidence: Evidence


def _fact_of(row: Row, result: Concluded) -> _Fact:
    match key_of(row.artifact):
        case ArtifactKey() as key:
            return _Fact(row.subject, key, result.evidence)
        case NoKey():
            return _Fact(row.subject, _Unkeyed(), result.evidence)


def _adds(row: Row, result: Concluded, earlier: Iterable[Row]) -> bool:
    concluded = [(old, old.result) for old in earlier if isinstance(old.result, Concluded)]
    for old, other in concluded:
        same_version = old.subject == row.subject
        if same_version and other_files(old.artifact, row.artifact):
            raise Rejected("ARTIFACT_CONFLICT", f"{_shown(row)} was another file before")
        if (same_version or _same_binary(old, row)) and other.outcome != result.outcome:
            raise Rejected(
                "OUTCOME_CONFLICT", f"{_shown(row)} contradicts the row of {old.subject.version}"
            )
    if isinstance(result.evidence, SameArtifact):
        origin = replace(row.subject, version=result.evidence.version)
        ran = [old for old, other in concluded if old.subject == origin and other.evidence == Ran()]
        if any(other_files(old.artifact, row.artifact) for old in ran):
            raise Rejected("ARTIFACT_CONFLICT", f"{_shown(row)}: {origin.version} is another file")
        if not any(_same_binary(old, row) for old in ran):
            raise Rejected(
                "NO_STORED_OUTPUT",
                f"{_shown(row)}: no earlier row ran this file as {origin.version}",
            )
    fact = _fact_of(row, result)
    return all(_fact_of(old, other) != fact for old, other in concluded)


def _shown(row: Row) -> str:
    return f"{row.subject.host} {row.subject.version} {row.subject.case}"


def _same_binary(left: Row, right: Row) -> bool:
    """`NoKey` is equal to nothing, so an unidentified artifact proves no sameness."""
    return key_of(left.artifact) == key_of(right.artifact)


def other_files(left: Artifact, right: Artifact) -> bool:
    """Whether the digests prove a difference. An artifact without a key proves nothing."""
    match key_of(left), key_of(right):
        case ArtifactKey() as one, ArtifactKey() as other:
            return one != other
        case (NoKey(), _) | (_, NoKey()):
            return False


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

    A run of a host covers every case, so it repeats rows whenever one case is new. A conclusive
    repeat has the subject, the key or the lack of one, the evidence, and the outcome of a row that is
    there. It says nothing new and is left out. Another outcome rejects, because either the record or
    the run is wrong, and a person must decide which. Each inconclusive
    or withheld attempt is new, unless it is the same row.

    The order of the rows, and their split into calls, changes neither whether they are accepted nor
    what the record then says. One order counts: a `SameArtifact` row follows the run that it names.

    It does not refuse a copy of an outcome that an earlier row contradicts. `start` makes no such copy
    when it has that row, and `judge_all` gives it each row of the same job.
    """
    history = _History()
    for row in record.rows:
        _ = history.add(row)
    added: list[Row] = []
    repeated: list[Row] = []
    for row in rows:
        (added if history.add(row) else repeated).append(row)
    if not added:
        return Unchanged(tuple(repeated))
    return Grown(Record(record.sequence + 1, (*record.rows, *added)), tuple(repeated))


def advance(held: Record, incoming: Record) -> Record:
    """Take a newer document in place of the one that the caller has."""
    if incoming.sequence <= held.sequence:
        raise Rejected(
            "STALE_SEQUENCE", f"Sequence {incoming.sequence} is not above {held.sequence}"
        )
    if incoming.rows[: len(held.rows)] != held.rows:
        raise Rejected("HISTORY_REWRITTEN", "The newer record changed or lost a row")
    return incoming


def rows_of(record: Record, about: Subject | Binary) -> tuple[Row, ...]:
    """Every row about one version, or about one binary at any version, in the order of the record."""
    match about:
        case Subject():
            return tuple(row for row in record.rows if row.subject == about)
        case Binary(key, basis, case):
            return tuple(
                row
                for row in record.rows
                if (row.subject.basis, row.subject.case) == (basis, case)
                and key_of(row.artifact) == key
            )


CONTRADICTION = Withheld(WithheldReason.RECORD_CONTRADICTED)


@dataclass(frozen=True, slots=True)
class Contradicted:
    """A run of this binary had another outcome than the record, so no row tells what it does."""

    held: Row | NoRow
    """The conclusive row that is in doubt: of this version, else the first one of its binary. It
    confirms nothing, but a regression that it names still counts against the binary."""
    by: Row
    """The row that says so: of this version if there is one, else of another one."""


def current_row(record: Record, about: Subject | Binary) -> Row | Contradicted | NoRow:
    """The row that a reader takes: the first conclusive one, else the newest other one.

    The conclusive rows agree on the outcome, and a later attempt without a result does not undo it.
    Only a contradiction does, whether it came before or after.
    """
    rows = rows_of(record, about)
    concluded = [row for row in rows if isinstance(row.result, Concluded)]
    match about:
        case Subject():
            keys = _keys(concluded)
        case Binary(key):
            keys = frozenset({key})
    match _contradiction(record, about, keys):
        case Row() as by:
            return Contradicted(concluded[0] if concluded else _held(record, by), by)
        case NoRow():
            return (concluded[:1] or list(rows[-1:]) or [NoRow()])[0]


def _held(record: Record, by: Row) -> Row | NoRow:
    """The first outcome that the contradiction doubts, at any version."""
    doubted = _doubted(record, by)
    for row in record.rows:
        if (
            isinstance(row.result, Concluded)
            and _same_question(row.subject, by.subject)
            and key_of(row.artifact) in doubted
        ):
            return row
    return NoRow()


def contradiction_of(record: Record, subject: Subject, artifact: Artifact) -> Row | NoRow:
    """The row that says that this version, or one with the same binary, contradicted the record."""
    concluded = [row for row in rows_of(record, subject) if isinstance(row.result, Concluded)]
    key = key_of(artifact)
    given = frozenset({key}) if isinstance(key, ArtifactKey) else frozenset[ArtifactKey]()
    return _contradiction(record, subject, _keys(concluded) | given)


def _contradiction(
    record: Record, about: Subject | Binary, keys: frozenset[ArtifactKey]
) -> Row | NoRow:
    """The contradiction of the subject itself goes before the one of another version.

    What a run contradicts is each outcome that the record holds for its version. So the keys of those
    rows are in doubt, also when the run itself had another key or none.
    """
    found = [
        row
        for row in record.rows
        if row.result == CONTRADICTION
        and _same_question(row.subject, about)
        and (row.subject == about or keys & _doubted(record, row))
    ]
    own = [row for row in found if row.subject == about]
    return ((own or found)[:1] or [NoRow()])[0]


def _same_question(subject: Subject, about: Subject | Binary) -> bool:
    match about:
        case Subject():
            return subject == replace(about, version=subject.version)
        case Binary(_, basis, case):
            return (subject.basis, subject.case) == (basis, case)


def _doubted(record: Record, contradiction: Row) -> frozenset[ArtifactKey]:
    earlier = rows_of(record, contradiction.subject)
    return _keys([contradiction, *(row for row in earlier if isinstance(row.result, Concluded))])


def _keys(rows: Iterable[Row]) -> frozenset[ArtifactKey]:
    keys = (key_of(row.artifact) for row in rows)
    return frozenset(key for key in keys if isinstance(key, ArtifactKey))


@dataclass(frozen=True, slots=True)
class ConfirmedVersion:
    """A version to compare another one with, and what its row says of it."""

    version: Version
    artifact: Artifact
    output: Subject
    """Whose stored output counts: another version's, if this one is the same binary."""


def _confirmed(record: Record, about: Subject) -> list[ConfirmedVersion]:
    """Each other confirmed version of the same host, case, and basis.

    A row with another basis says what the host did with another tree or session. A binary that
    contradicted the record can match or not, so a run of it says nothing about the runner.
    """
    return [
        ConfirmedVersion(row.subject.version, row.artifact, _ran(row.subject, row.result.evidence))
        for row in record.rows
        if row.subject == replace(about, version=row.subject.version)
        and row.subject != about
        and isinstance(row.result, Concluded)
        and isinstance(row.result.outcome, Confirmed)
        and not isinstance(current_row(record, row.subject), Contradicted)
    ]


def confirmed_prior(record: Record, below: Subject) -> ConfirmedVersion | NoPrior:
    """The highest confirmed lower version. The order of publication does not count."""
    lower = [each for each in _confirmed(record, below) if each.version < below.version]
    return max(lower, key=lambda each: each.version) if lower else NoPrior()


@dataclass(frozen=True, slots=True)
class NoControl:
    """No other version of the host is confirmed for the case and the basis."""


def control_of(record: Record, subject: Subject) -> ConfirmedVersion | NoControl:
    """The version that must still match before a difference of this one counts against the host.

    The basis does not cover the driver, the fake provider, or Node, so only a run of a version that
    matched before shows that they did not change. That is the prior version, else the lowest higher
    one.
    """
    match confirmed_prior(record, subject):
        case ConfirmedVersion() as prior:
            return prior
        case NoPrior():
            higher = _confirmed(record, subject)
            return min(higher, key=lambda each: each.version) if higher else NoControl()


def prior_of(record: Record, below: Subject) -> Prior:
    """What a row about this subject says of its prior version."""
    match confirmed_prior(record, below):
        case ConfirmedVersion(version):
            return PriorVersion(version)
        case NoPrior() as none:
            return none


def _ran(subject: Subject, evidence: Evidence) -> Subject:
    match evidence:
        case Ran():
            return subject
        case SameArtifact(version):
            return replace(subject, version=version)


@dataclass(frozen=True, slots=True)
class KnownBinary:
    """A version that ran with the same files, so that another one need not run."""

    evidence: SameArtifact
    outcome: Conclusive
    provider: Provider


@dataclass(frozen=True, slots=True)
class UnknownBinary:
    """Nothing shows that these files ran, also because nothing identifies them."""


def known_binary(
    record: Record, subject: Subject, artifact: Artifact
) -> KnownBinary | UnknownBinary:
    """Whether the files of the subject ran at another version, with the same case and basis.

    Each conclusive outcome counts, so an `UNSTABLE` binary is unstable at its next version too.
    """
    for row in record.rows:
        if (
            row.subject == replace(subject, version=row.subject.version)
            and row.subject != subject
            and key_of(row.artifact) == key_of(artifact)
            and isinstance(row.result, Concluded)
            and row.result.evidence == Ran()
        ):
            return KnownBinary(SameArtifact(row.subject.version), row.result.outcome, row.provider)
    return UnknownBinary()


@dataclass(frozen=True, slots=True)
class StoredOutput:
    """Every hook that one version of a host ran in one case: the input of a later comparison."""

    subject: Subject
    observed: tuple[Observation, ...]
    """One for each run that the row counts, in the order of the runs: one or two."""

    def __post_init__(self) -> None:
        if not 1 <= len(self.observed) <= _MOST_RUNS:
            raise Rejected("INVALID_OUTPUT", "A stored output has one run or two")

    @property
    def path(self) -> PurePosixPath:
        return output_path(self.subject)


def output_path(subject: Subject) -> PurePosixPath:
    """Where a stored output is, from the directory that holds `v1`.

    Each part of the subject is one segment, so no two subjects share a file, and a new case changes
    no file. The name is the digits of the basis, because Windows allows no colon in a file name.
    """
    return PurePosixPath(
        "v1/runs",
        subject.host.value,
        subject.version.text,
        subject.case,
        f"{subject.basis.digits}.json",
    )
