"""A transcript of a host run, and its replay through the judging code. No test here starts a host."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from itertools import product
from typing import TYPE_CHECKING

import pytest
from test_host_record import BASIS, CASE, EMPTY, LOST, OTHER_BASIS, row
from test_live_continuity import (
    CANDIDATE,
    EXPECTED,
    FINE,
    GOOD,
    HUNG,
    JOB,
    LATER_CANDIDATE,
    NEW,
    NO_START,
    NO_STOP,
    OLD,
    OUTCOMES,
    PRIOR,
    SIDE,
    TWIN,
    code,
    report,
)

from xchg.hostrecord import (
    Commit,
    Instant,
    LiveHost,
    Observation,
    Provider,
    StoredOutput,
    Version,
)
from xchg.hostrecordjson import encode_output
from xchg.jsonvalue import JsonObject, array, dumps, load, obj
from xchglive.continuity import Candidate, judge_all
from xchglive.transcript import (
    MOST_BYTES,
    MOST_CANDIDATES,
    MOST_REPORT_BYTES,
    HostRan,
    OutputAbsent,
    OutputRead,
    Transcript,
    Tried,
    decode,
    encode,
    read_file,
    replay,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from pathlib import Path

    from xchg.hostrecord import Artifact, Record, Subject
    from xchglive.continuity import Bench, Job, Judged
    from xchglive.releases import Published
    from xchglive.report import Conclusion, HostReport
    from xchglive.transcript import Answer

CODEX = LiveHost.CODEX


@dataclass
class Recorder:
    """Writes down what another bench answers, as the job that runs the hosts has to."""

    bench: Bench
    tried: list[tuple[Candidate, list[Answer]]] = field(
        default_factory=list[tuple[Candidate, "list[Answer]"]]
    )

    def install(self, release: Published) -> Artifact:
        artifact = self.bench.install(release)
        self.tried.append((Candidate(release, artifact), []))
        return artifact

    def run(self, host: LiveHost, version: Version) -> HostReport:
        found = self.bench.run(host, version)
        self.tried[-1][1].append(HostRan(found))
        return found

    def read(self, subject: Subject) -> tuple[StoredOutput, ...]:
        found = self.bench.read(subject)
        answers = [OutputRead(each) for each in found] or [OutputAbsent(subject)]
        self.tried[-1][1].extend(answers)
        return found

    def transcript(self, job: Job, host: LiveHost = CODEX) -> Transcript:
        return Transcript(host, job, tuple(Tried(c, tuple(answers)) for c, answers in self.tried))


@dataclass
class Scripted:
    """Each run of a version takes its next result. `stored` is what the record branch has."""

    does: Mapping[str, Sequence[Mapping[str, Conclusion]]]
    binaries: Mapping[str, Artifact]
    stored: Mapping[Subject, StoredOutput]
    runs: dict[str, int] = field(default_factory=dict[str, int])

    def install(self, release: Published) -> Artifact:
        return self.binaries[release.version.text]

    def run(self, host: LiveHost, version: Version) -> HostReport:
        assert host is CODEX
        at = self.runs.get(version.text, 0)
        self.runs[version.text] = at + 1
        return report(version.text, self.binaries[version.text], self.does[version.text][at])

    def read(self, subject: Subject) -> tuple[StoredOutput, ...]:
        return (self.stored[subject],) if subject in self.stored else ()

    def file(self, subject: Subject) -> bytes | None:
        found = self.stored.get(subject)
        return None if found is None else dumps(encode_output(found))


PRIOR_SUBJECT = row("0.180.0").subject
STORED = {PRIOR_SUBJECT: StoredOutput(PRIOR_SUBJECT, (EXPECTED,))}
TWO = (CANDIDATE.release, LATER_CANDIDATE.release)


def scripted(
    *attempts: Mapping[str, Conclusion],
    control: Mapping[str, Conclusion] = FINE,
    later: Sequence[Mapping[str, Conclusion]] = (FINE,),
    stored: Mapping[Subject, StoredOutput] = STORED,
) -> Scripted:
    return Scripted(
        {"0.180.0": [control] * 3, "0.181.0": attempts, "0.182.0": later},
        {"0.180.0": OLD, "0.181.0": NEW, "0.182.0": LOST},
        stored,
    )


def judged(
    bench: Scripted, releases: Iterable[Published] = TWO, record: Record = PRIOR
) -> tuple[Judged, Transcript]:
    recorder = Recorder(bench)
    direct = judge_all(record, releases, (SIDE, TWIN), JOB, recorder)
    return direct, recorder.transcript(JOB)


def again(transcript: Transcript, bench: Scripted, record: Record = PRIOR) -> Judged:
    return replay(record, transcript, (SIDE, TWIN), JOB, bench.file)


BAD = {CASE: NO_STOP, "twin": GOOD}
STALE = {PRIOR_SUBJECT: StoredOutput(PRIOR_SUBJECT, (Observation(()),))}
WORLDS: dict[str, Callable[[], Scripted]] = {
    "matched": lambda: scripted(FINE),
    "regressed": lambda: scripted(BAD, BAD),
    "two ways": lambda: scripted(BAD, {**BAD, CASE: NO_START}),
    "unstable": lambda: scripted(BAD, FINE),
    "inconclusive": lambda: scripted({CASE: HUNG, "twin": HUNG}),
    "control differed": lambda: scripted(BAD, control=BAD),
    "control hung": lambda: scripted(BAD, control={**FINE, CASE: HUNG}),
    "no control": lambda: scripted({CASE: GOOD, "twin": NO_STOP}),
    "output missing": lambda: scripted(FINE, stored={}),
    "output wrong": lambda: scripted(FINE, stored=STALE),
}


@pytest.mark.parametrize("name", WORLDS)
def test_a_replay_judges_like_the_run(name: str) -> None:
    bench = WORLDS[name]()
    direct, transcript = judged(bench)
    assert direct.recorded.rows
    assert again(decode(encode(transcript)), bench) == direct


def test_every_walk_survives_the_codec_and_the_replay() -> None:
    """Two cases through every result of each run, as in the test of the walk itself."""
    seen: set[int] = set()
    for one, two, three, four, control in product(OUTCOMES, repeat=5):
        runs = [{CASE: one, "twin": two}, {CASE: three, "twin": four}]
        bench = scripted(*runs, control={CASE: control, "twin": control})
        direct, transcript = judged(bench, [CANDIDATE.release])
        assert decode(encode(transcript)) == transcript
        assert again(transcript, bench) == direct
        seen.add(len(transcript.tried[0].answers))
    assert seen == {1, 2, 3, 4}


def test_a_prior_of_the_same_transcript_needs_no_stored_output() -> None:
    direct, transcript = judged(scripted(FINE), record=EMPTY)
    later = transcript.tried[1]
    assert [type(each) for each in later.answers] == [HostRan]
    assert again(transcript, scripted(stored={}), EMPTY) == direct


def test_a_transcript_without_a_candidate_changes_nothing() -> None:
    empty = Transcript(CODEX, JOB, ())
    assert decode(encode(empty)) == empty
    assert again(empty, scripted()).record == PRIOR


REGRESSION = judged(scripted(BAD, BAD), [CANDIDATE.release])[1]
ANSWERS = REGRESSION.tried[0].answers
"""The candidate, the stored output of the prior, the control, and the repeat."""


def answering(*answers: Answer, then: tuple[Tried, ...] = ()) -> Transcript:
    return replace(REGRESSION, tried=(replace(REGRESSION.tried[0], answers=answers), *then))


NEXT = Tried(
    replace(LATER_CANDIDATE, artifact=LOST),
    (HostRan(report("0.182.0", LOST, FINE)), OutputRead(STORED[PRIOR_SUBJECT])),
)
"""A later candidate that is right, whatever is wrong with the one before it."""
ELSEWHERE = replace(PRIOR_SUBJECT, version=Version("0.179.0"))


@pytest.mark.parametrize(
    ("transcript", "expected"),
    [
        (answering(), "ANSWER_MISSING"),
        (answering(*ANSWERS[:-1]), "ANSWER_MISSING"),
        (answering(*ANSWERS[:-1], then=(NEXT,)), "ANSWER_MISSING"),
        (answering(*ANSWERS[1:]), "ANSWER_OUT_OF_ORDER"),
        (answering(ANSWERS[0], *ANSWERS[2:]), "ANSWER_OUT_OF_ORDER"),
        (answering(*ANSWERS[:2], ANSWERS[3]), "ANSWER_OUT_OF_ORDER"),
        (answering(*ANSWERS[:2], ANSWERS[3], ANSWERS[2]), "ANSWER_OUT_OF_ORDER"),
        (answering(ANSWERS[1], ANSWERS[0], *ANSWERS[2:]), "ANSWER_OUT_OF_ORDER"),
        (answering(*ANSWERS, ANSWERS[3]), "ANSWER_NOT_ASKED"),
        (answering(*ANSWERS, ANSWERS[3], then=(NEXT,)), "ANSWER_NOT_ASKED"),
        (answering(ANSWERS[0], OutputAbsent(PRIOR_SUBJECT)), "STORED_OUTPUT_MISMATCH"),
        (answering(ANSWERS[0], OutputRead(STALE[PRIOR_SUBJECT])), "STORED_OUTPUT_MISMATCH"),
        (
            answering(ANSWERS[0], OutputRead(StoredOutput(ELSEWHERE, (EXPECTED,)))),
            "ANSWER_OUT_OF_ORDER",
        ),
        (
            answering(ANSWERS[0], OutputAbsent(replace(PRIOR_SUBJECT, basis=OTHER_BASIS))),
            "ANSWER_OUT_OF_ORDER",
        ),
        (answering(HostRan(report("0.181.0", LOST, BAD))), "WRONG_REPORT"),
        (answering(HostRan(report("0.181.0", NEW, {CASE: GOOD}))), "WRONG_REPORT"),
        (
            answering(HostRan(replace(report("0.181.0", NEW, BAD), provider=Provider.MESSAGES))),
            "WRONG_REPORT",
        ),
        (replace(REGRESSION, job=replace(JOB, commit=Commit("1" * 40))), "WRONG_JOB"),
        (
            replace(REGRESSION, job=replace(JOB, ran_at=Instant("2020-01-01T00:00:00Z"))),
            "WRONG_JOB",
        ),
    ],
)
def test_a_transcript_of_another_walk_rejects(transcript: Transcript, expected: str) -> None:
    assert len(again(answering(*ANSWERS, then=(NEXT,)), scripted()).recorded.rows) == 4
    assert code(lambda: again(transcript, scripted())) == expected


def test_an_output_that_the_record_does_not_have_rejects() -> None:
    assert code(lambda: again(REGRESSION, scripted(stored={}))) == "STORED_OUTPUT_MISMATCH"


def test_a_transcript_is_about_one_host_and_each_version_once() -> None:
    other = replace(report("0.181.0", NEW, BAD), host=LiveHost.CLAUDE)
    subject = replace(PRIOR_SUBJECT, host=LiveHost.CLAUDE)
    release = replace(CANDIDATE.release, host=LiveHost.CLAUDE)
    wrong = (
        Tried(CANDIDATE, (HostRan(other),)),
        Tried(CANDIDATE, (OutputAbsent(subject),)),
        Tried(CANDIDATE, (OutputRead(StoredOutput(subject, (EXPECTED,))),)),
        Tried(replace(CANDIDATE, release=release), ()),
    )
    for tried in wrong:
        assert code(lambda tried=tried: Transcript(CODEX, JOB, (tried,))) == "WRONG_HOST"
    twice = (REGRESSION.tried[0],) * 2
    assert code(lambda: Transcript(CODEX, JOB, twice)) == "INVALID_TRANSCRIPT"


def test_a_transcript_has_a_limited_number_of_candidates() -> None:
    """The judgment of a record costs more with each row, so a small file could take hours."""

    def many(count: int) -> Transcript:
        release = CANDIDATE.release
        return Transcript(
            CODEX,
            JOB,
            tuple(
                Tried(
                    replace(CANDIDATE, release=replace(release, version=Version(f"1.0.{at}"))), ()
                )
                for at in range(count)
            ),
        )

    assert len(many(MOST_CANDIDATES).tried) == MOST_CANDIDATES
    assert code(lambda: many(MOST_CANDIDATES + 1)) == "TOO_MANY_CANDIDATES"


def document() -> JsonObject:
    return obj(load(encode(REGRESSION), "transcript"), "transcript")


def first(raw: JsonObject) -> JsonObject:
    return obj(array(raw["candidates"], "candidates")[0], "candidate")


def answer(raw: JsonObject, at: int = 0) -> JsonObject:
    return obj(array(first(raw)["answers"], "answers")[at], "answer")


def entry(raw: JsonObject) -> JsonObject:
    shown = obj(answer(raw)["report"], "report")
    return obj(array(shown["hosts"], "hosts")[0], "entry")


PLACES: dict[str, Callable[[JsonObject], JsonObject]] = {
    "transcript": lambda raw: raw,
    "job": lambda raw: obj(raw["job"], "job"),
    "candidate": first,
    "answer": answer,
    "report": entry,
    "output": lambda raw: obj(answer(raw, 1)["output"], "output"),
}


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("key", ["outcome", "rows", "evidence", "withheld"])
def test_a_transcript_cannot_state_a_row_or_an_outcome(place: str, key: str) -> None:
    raw = document()
    PLACES[place](raw)[key] = {"type": "CONFIRMED"}
    assert code(lambda: decode(dumps(raw))) == "UNKNOWN_FIELD"


@pytest.mark.parametrize(
    ("place", "key", "value", "expected"),
    [
        ("transcript", "schemaVersion", 2, "SCHEMA_VERSION"),
        ("transcript", "schemaVersion", True, "SCHEMA_VERSION"),
        ("transcript", "host", "amp", "INVALID_SHAPE"),
        ("transcript", "host", "claude", "WRONG_HOST"),
        ("transcript", "candidates", {}, "INVALID_SHAPE"),
        ("job", "commit", "main", "INVALID_COMMIT"),
        ("job", "ranAt", "2027-01-01", "INVALID_TIME"),
        ("job", "run", "https://example.com/1", "INVALID_RUN"),
        ("candidate", "version", "latest", "VERSION_NOT_EXACT"),
        ("candidate", "version", None, "INVALID_SHAPE"),
        ("candidate", "publishedAt", "2027-01-01T00:00:00", "INVALID_TIME"),
        ("candidate", "publishedAt", "2027-01-01T00:00:00+01:00", "INVALID_TIME"),
        ("candidate", "publishedAt", "2027-13-01T00:00:00Z", "INVALID_TIME"),
        ("candidate", "publishedAt", "20270101T000000Z", "INVALID_TIME"),
        ("answer", "type", "ROW", "INVALID_SHAPE"),
        ("answer", "report", {"schemaVersion": 1, "hosts": []}, "INVALID_REPORT"),
    ],
)
def test_a_wrong_value_rejects(
    place: str, key: str, value: str | int | JsonObject | None, expected: str
) -> None:
    raw = document()
    PLACES[place](raw)[key] = value
    assert code(lambda: decode(dumps(raw))) == expected


def test_an_answer_has_the_report_of_one_host() -> None:
    raw = document()
    shown = obj(answer(raw)["report"], "report")
    shown["hosts"] = [*array(shown["hosts"], "hosts"), {**entry(raw), "host": "claude"}]
    assert code(lambda: decode(dumps(raw))) == "INVALID_TRANSCRIPT"


def test_damaged_bytes_reject() -> None:
    data = encode(REGRESSION)
    assert code(lambda: decode(data[:-3])) == "INVALID_JSON"
    assert code(lambda: decode(b"")) == "INVALID_JSON"
    assert code(lambda: decode(b"\xff")) == "INVALID_JSON"
    twice = data.replace(b'"host"', b'"host": "codex", "host"', 1)
    assert code(lambda: decode(twice)) == "DUPLICATE_FIELD"


def test_each_limit_lets_its_own_size_in() -> None:
    data = encode(REGRESSION)
    assert decode(data + b" " * (MOST_BYTES - len(data))) == REGRESSION
    over = data + b" " * (MOST_BYTES - len(data) + 1)
    assert code(lambda: decode(over)) == "TRANSCRIPT_TOO_LARGE"
    bare = HostRan(report("0.181.0", NEW, {"x": GOOD}))
    room = MOST_REPORT_BYTES - len(bare.document) + 1
    full = HostRan(report("0.181.0", NEW, {"x" * room: GOOD}))
    assert len(full.document) == MOST_REPORT_BYTES
    larger = report("0.181.0", NEW, {"x" * (room + 1): GOOD})
    assert code(lambda: HostRan(larger)) == "REPORT_TOO_LARGE"
    many = answering(*[full] * (MOST_BYTES // MOST_REPORT_BYTES + 1))
    assert code(lambda: encode(many)) == "TRANSCRIPT_TOO_LARGE"


def test_only_a_regular_file_of_a_limited_size_is_read(tmp_path: Path) -> None:
    file = tmp_path / "file"
    _ = file.write_bytes(b"x")
    assert read_file(file) == b"x"
    link, pipe = tmp_path / "link", tmp_path / "pipe"
    link.symlink_to(file)
    os.mkfifo(pipe)
    for path in (link, pipe, tmp_path):
        assert code(lambda path=path: read_file(path)) == "TRANSCRIPT_NOT_A_FILE"
    with file.open("wb") as stream:
        _ = stream.truncate(MOST_BYTES + 1)
    assert code(lambda: read_file(file)) == "TRANSCRIPT_TOO_LARGE"
    with pytest.raises(FileNotFoundError):
        _ = read_file(tmp_path / "none")


def test_the_basis_of_a_side_is_not_taken_from_the_transcript() -> None:
    """A row gets the basis of the side that the judging checkout has."""
    rows = again(REGRESSION, scripted()).recorded.rows
    assert {each.subject.basis for each in rows} == {BASIS, OTHER_BASIS}
    moved = replace(SIDE, basis=TWIN.basis)
    asked = replay(EMPTY, answering(ANSWERS[0]), (moved, TWIN), JOB, scripted().file)
    assert {each.subject.basis for each in asked.recorded.rows} == {OTHER_BASIS}
