"""What the job that runs the hosts hands to the job that publishes, and its replay.

The first job runs hostile code, so nothing here is a result. A transcript has the files that each
install gave and each answer that the bench of `judge_all` got, in the order of the questions.
`replay` asks the same questions again, in the job that can write, and only that judgment counts.
"""

from __future__ import annotations

import os
import stat
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from xchg.hostrecord import (
    ActionsRun,
    Basis,
    Commit,
    Instant,
    LiveHost,
    StoredOutput,
    Subject,
    Version,
)
from xchg.hostrecordjson import artifact_json, decode_artifact, decode_output, encode_output
from xchg.jsonvalue import Rejected, array, dumps, exact, load, member, obj, text
from xchglive import report
from xchglive.continuity import Candidate, Job, judge_all
from xchglive.releases import Published

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

    from xchg.hostrecord import Artifact, Record
    from xchg.jsonvalue import Json, JsonObject
    from xchglive.continuity import Bench, Judged
    from xchglive.recording import Side

    type StoredFile = Callable[[Subject], bytes | None]
    """The bytes at `output_path` in the record that the publishing job reads, if there are any."""

SCHEMA_VERSION = 1
MOST_BYTES = 4 * 1024 * 1024
"""Of one transcript. A real report has about 2.4 kB, and a job has a few dozen of them."""
MOST_REPORT_BYTES = 1024 * 1024
"""Of one report, in the form that `publish` keeps."""
MOST_CANDIDATES = 20
"""Each one makes the judgment of the next one slower. `choose` gives five, and a person names a few."""


class Refusal(StrEnum):
    """Why a transcript does not count, besides the codes of the codecs and of `judge_all`."""

    TRANSCRIPT_NOT_A_FILE = "TRANSCRIPT_NOT_A_FILE"
    """It is a symbolic link, a directory, or a device."""
    TRANSCRIPT_TOO_LARGE = "TRANSCRIPT_TOO_LARGE"
    REPORT_TOO_LARGE = "REPORT_TOO_LARGE"
    TOO_MANY_CANDIDATES = "TOO_MANY_CANDIDATES"
    INVALID_TRANSCRIPT = "INVALID_TRANSCRIPT"
    WRONG_HOST = "WRONG_HOST"
    """An entry is about another host than the transcript."""
    WRONG_JOB = "WRONG_JOB"
    """Another commit, time, or Actions run than the publishing job has."""
    ANSWER_MISSING = "ANSWER_MISSING"
    """The judgment asks for more than the candidate has."""
    ANSWER_NOT_ASKED = "ANSWER_NOT_ASKED"
    """The candidate has more than the judgment asks for."""
    ANSWER_OUT_OF_ORDER = "ANSWER_OUT_OF_ORDER"
    """The next answer is to another question."""
    STORED_OUTPUT_MISMATCH = "STORED_OUTPUT_MISMATCH"
    """The record has another stored output than the one that the transcript says was read."""


@dataclass(frozen=True, slots=True)
class HostRan:
    """One run of the host on every case."""

    report: report.HostReport
    document: bytes = field(init=False, repr=False, compare=False)
    """The report as a file of its own."""

    def __post_init__(self) -> None:
        document = dumps(report.encode(report.Report((self.report,))))
        if len(document) > MOST_REPORT_BYTES:
            raise Rejected(
                Refusal.REPORT_TOO_LARGE, f"A report has at most {MOST_REPORT_BYTES} bytes"
            )
        object.__setattr__(self, "document", document)


@dataclass(frozen=True, slots=True)
class OutputRead:
    """The stored output of a prior version, from the record."""

    output: StoredOutput


@dataclass(frozen=True, slots=True)
class OutputAbsent:
    """The record has no file for a stored output that it refers to."""

    subject: Subject


type Answer = HostRan | OutputRead | OutputAbsent


class _Kind(StrEnum):
    RAN = "RAN"
    OUTPUT_READ = "OUTPUT_READ"
    OUTPUT_ABSENT = "OUTPUT_ABSENT"


@dataclass(frozen=True, slots=True)
class Tried:
    """One version, what its install gave, and each answer that its judgment needed."""

    candidate: Candidate
    answers: tuple[Answer, ...]


@dataclass(frozen=True, slots=True)
class Transcript:
    """Everything that one job did with one host."""

    host: LiveHost
    job: Job
    tried: tuple[Tried, ...]

    def __post_init__(self) -> None:
        check_count(len(self.tried))
        hosts = {
            host
            for each in self.tried
            for host in (each.candidate.release.host, *map(_host_of, each.answers))
        }
        if hosts - {self.host}:
            raise Rejected(Refusal.WRONG_HOST, f"An entry is about another host than {self.host}")
        versions = [each.candidate.release.version for each in self.tried]
        if len(set(versions)) != len(versions):
            raise Rejected(Refusal.INVALID_TRANSCRIPT, "A transcript has each version once")


def _host_of(answer: Answer) -> LiveHost:
    match answer:
        case HostRan(ran):
            return ran.host
        case OutputRead(StoredOutput(subject)) | OutputAbsent(subject):
            return subject.host


def encode(transcript: Transcript) -> bytes:
    data = dumps(
        {
            "schemaVersion": SCHEMA_VERSION,
            "host": transcript.host.value,
            "job": {
                "commit": transcript.job.commit.text,
                "ranAt": transcript.job.ran_at.text,
                "run": transcript.job.run.url,
            },
            "candidates": [_tried_json(each) for each in transcript.tried],
        }
    )
    _check_size(len(data))
    return data


def _tried_json(tried: Tried) -> JsonObject:
    release = tried.candidate.release
    return {
        "version": release.version.text,
        "publishedAt": _shown(release.at),
        "artifact": artifact_json(tried.candidate.artifact),
        "answers": [_answer_json(each) for each in tried.answers],
    }


def _answer_json(answer: Answer) -> JsonObject:
    match answer:
        case HostRan(ran):
            shown = report.encode(report.Report((ran,)))
            return {"type": _Kind.RAN.value, "report": shown}
        case OutputRead(output):
            return {"type": _Kind.OUTPUT_READ.value, "output": encode_output(output)}
        case OutputAbsent(subject):
            return {
                "type": _Kind.OUTPUT_ABSENT.value,
                "version": subject.version.text,
                "case": subject.case,
                "basis": subject.basis.text,
            }


def _shown(at: datetime) -> str:
    return at.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _check_size(size: int) -> None:
    if size > MOST_BYTES:
        raise Rejected(Refusal.TRANSCRIPT_TOO_LARGE, f"A transcript has at most {MOST_BYTES} bytes")


def check_count(candidates: int) -> None:
    if candidates > MOST_CANDIDATES:
        raise Rejected(
            Refusal.TOO_MANY_CANDIDATES, f"A transcript has at most {MOST_CANDIDATES} versions"
        )


def read_file(path: Path) -> bytes:
    """Read a file that hostile code could have put there. Only the last part may be no link."""
    if path.is_symlink():
        raise _not_a_file(path)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise _not_a_file(path)
    with os.fdopen(descriptor, "rb") as file:
        data = file.read(MOST_BYTES + 1)
    _check_size(len(data))
    return data


def _not_a_file(path: Path) -> Rejected:
    return Rejected(Refusal.TRANSCRIPT_NOT_A_FILE, f"{path} is not a regular file")


def decode(data: bytes) -> Transcript:
    """The only way from bytes to a transcript. It rejects every field that it does not know."""
    _check_size(len(data))
    raw = obj(load(data, "transcript"), "transcript")
    version = raw.get("schemaVersion")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise Rejected("SCHEMA_VERSION", f"transcript.schemaVersion must be {SCHEMA_VERSION}")
    _ = exact(raw, {"schemaVersion", "host", "job", "candidates"}, "transcript")
    host = member(LiveHost, raw.get("host"), "transcript.host")
    return Transcript(
        host,
        _job(raw.get("job"), "transcript.job"),
        tuple(
            _tried(item, host, "transcript.candidates[]")
            for item in array(raw.get("candidates"), "transcript.candidates")
        ),
    )


def _job(value: Json, where: str) -> Job:
    raw = exact(obj(value, where), {"commit", "ranAt", "run"}, where)
    return Job(
        Commit(text(raw.get("commit"), f"{where}.commit")),
        Instant(text(raw.get("ranAt"), f"{where}.ranAt")),
        ActionsRun(text(raw.get("run"), f"{where}.run")),
    )


def _tried(value: Json, host: LiveHost, where: str) -> Tried:
    raw = exact(obj(value, where), {"version", "publishedAt", "artifact", "answers"}, where)
    version = Version(text(raw.get("version"), f"{where}.version"))
    at = read_time(text(raw.get("publishedAt"), f"{where}.publishedAt"))
    artifact = f"{where}.artifact"
    return Tried(
        Candidate(
            Published(host, version, at),
            decode_artifact(obj(raw.get("artifact"), artifact), artifact),
        ),
        tuple(
            _answer(obj(item, f"{where}.answers[]"), host, f"{where}.answers[]")
            for item in array(raw.get("answers"), f"{where}.answers")
        ),
    )


def read_time(value: str) -> datetime:
    """Take the one spelling of a publication that `encode` writes, and `bin/drift choose` too."""
    try:
        at = datetime.fromisoformat(value)
        if value.endswith("Z") and _shown(at) == value:
            return at
    except (ValueError, OverflowError):
        pass
    raise Rejected("INVALID_TIME", f"{value!r} is not an instant in UTC")


def _answer(raw: JsonObject, host: LiveHost, where: str) -> Answer:
    match member(_Kind, raw.get("type"), f"{where}.type"):
        case _Kind.RAN:
            _ = exact(raw, {"type", "report"}, where)
            entries = report.decode(raw.get("report")).hosts
            if len(entries) != 1:
                raise Rejected(Refusal.INVALID_TRANSCRIPT, "An answer has the report of one host")
            return HostRan(entries[0])
        case _Kind.OUTPUT_READ:
            _ = exact(raw, {"type", "output"}, where)
            return OutputRead(decode_output(raw.get("output")))
        case _Kind.OUTPUT_ABSENT:
            _ = exact(raw, {"type", "version", "case", "basis"}, where)
            return OutputAbsent(
                Subject(
                    host,
                    Version(text(raw.get("version"), f"{where}.version")),
                    text(raw.get("case"), f"{where}.case"),
                    Basis(text(raw.get("basis"), f"{where}.basis")),
                )
            )


class Recorder:
    """Writes down what another bench answers, in the order of the questions."""

    def __init__(self, bench: Bench) -> None:
        self._bench = bench
        self._tried: list[tuple[Candidate, list[Answer]]] = []

    def install(self, release: Published) -> Artifact:
        artifact = self._bench.install(release)
        self._tried.append((Candidate(release, artifact), []))
        return artifact

    def run(self, host: LiveHost, version: Version) -> report.HostReport:
        found = self._bench.run(host, version)
        self._tried[-1][1].append(HostRan(found))
        return found

    def read(self, subject: Subject) -> tuple[StoredOutput, ...]:
        found = self._bench.read(subject)
        answers = [OutputRead(each) for each in found] or [OutputAbsent(subject)]
        self._tried[-1][1].extend(answers)
        return found

    def transcript(self, job: Job, host: LiveHost) -> Transcript:
        """Ask for it only between two candidates, because one without all its answers is no proof."""
        return Transcript(host, job, tuple(Tried(c, tuple(answers)) for c, answers in self._tried))


class _Replay:
    """The bench of `judge_all` that starts nothing. Each answer serves once, and in its order."""

    def __init__(self, transcript: Transcript, stored: StoredFile) -> None:
        self._tried = deque(transcript.tried)
        self._answers = deque[Answer]()
        self._stored = stored

    def install(self, release: Published) -> Artifact:
        del release  # `replay` takes the releases from the same candidates, in this order.
        self.finish()
        tried = self._tried.popleft()
        self._answers.extend(tried.answers)
        return tried.candidate.artifact

    def run(self, host: LiveHost, version: Version) -> report.HostReport:
        asked = f"a run of {host} {version}"
        match self._next(asked):
            case HostRan(ran) if (ran.host, ran.version) == (host, version):
                return ran
            case HostRan() | OutputRead() | OutputAbsent():
                raise _out_of_order(asked)

    def read(self, subject: Subject) -> tuple[StoredOutput, ...]:
        """The record of this job decides what was there. The transcript only has to agree."""
        asked = f"the stored output of {subject.host} {subject.version} for {subject.case}"
        match self._next(asked):
            case OutputRead(output) if output.subject == subject:
                found, data = (output,), dumps(encode_output(output))
            case OutputAbsent(absent) if absent == subject:
                found, data = (), None
            case HostRan() | OutputRead() | OutputAbsent():
                raise _out_of_order(asked)
        if self._stored(subject) != data:
            raise Rejected(Refusal.STORED_OUTPUT_MISMATCH, f"The record does not have {asked} so")
        return found

    def finish(self) -> None:
        if self._answers:
            raise Rejected(
                Refusal.ANSWER_NOT_ASKED, f"Nothing asks for the last {len(self._answers)} answers"
            )

    def _next(self, asked: str) -> Answer:
        if not self._answers:
            raise Rejected(Refusal.ANSWER_MISSING, f"The transcript does not have {asked}")
        return self._answers.popleft()


def _out_of_order(asked: str) -> Rejected:
    return Rejected(Refusal.ANSWER_OUT_OF_ORDER, f"The next answer is not {asked}")


def replay(
    record: Record, transcript: Transcript, sides: Iterable[Side], job: Job, stored: StoredFile
) -> Judged:
    """Judge what a transcript says that the hosts did. `job` is what the publishing job knows."""
    if transcript.job != job:
        raise Rejected(Refusal.WRONG_JOB, "The transcript is from another job or commit")
    bench = _Replay(transcript, stored)
    releases = [each.candidate.release for each in transcript.tried]
    judged = judge_all(record, releases, sides, job, bench)
    bench.finish()
    return judged


def report_files(transcript: Transcript) -> dict[PurePosixPath, bytes]:
    """Each report with its path, from the directory that holds `v1`, in the order of the runs.

    A stored output is the evidence of a conclusive row and has one place for each subject. A control,
    or a run without a result, has no such place, so each report is kept below the job that made it.
    The time is in the path, because a second attempt of an Actions run has the number of the first.
    """
    job = transcript.job
    time = job.ran_at.text.replace("-", "").replace(":", "")
    folder = PurePosixPath(
        "v1/reports", job.run.url.rpartition("/")[2], time, transcript.host.value
    )
    ran = [each for one in transcript.tried for each in one.answers if isinstance(each, HostRan)]
    return {
        folder / f"{at:02}-{each.report.version}.json": each.document
        for at, each in enumerate(ran, 1)
    }
