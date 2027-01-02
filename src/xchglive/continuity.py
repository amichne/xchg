"""What the job does next with one candidate version of a host.

`judge_all` runs the candidates of one job, each one on the record that the one before it left. It is the
way in for a job. `start` gives the first step for one candidate. Each step that waits for a result has a `then`, which takes only the
result that the step asks for and gives the next one. `Publish` and `NothingNew`
are the ends. Nothing here starts a host or opens a file.

One run of a host covers every case, so a step is about the host and a verdict about one case.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol

from xchg.hostrecord import (
    Concluded,
    Confirmed,
    ConfirmedVersion,
    Difference,
    Grown,
    Inconclusive,
    KnownBinary,
    NoControl,
    NoPrior,
    NoRow,
    PriorVersion,
    Regressed,
    Row,
    Subject,
    Unchanged,
    UnknownBinary,
    Unstable,
    Withheld,
    append,
    confirmed_prior,
    contradiction_of,
    control_of,
    known_binary,
    other_files,
    rows_of,
)
from xchg.hostrecord import WithheldReason as Reason
from xchg.jsonvalue import Rejected
from xchglive.hosts import driver_of
from xchglive.recording import Context, NotRepeated, Recorded, check, outcome_of, record_case
from xchglive.report import Differed, HostReport, Matched

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from xchg.hostrecord import (
        ActionsRun,
        Artifact,
        Commit,
        Conclusive,
        Instant,
        LiveHost,
        Prior,
        Provider,
        Record,
        StoredOutput,
        Version,
    )
    from xchglive.recording import Side
    from xchglive.releases import Published
    from xchglive.report import Conclusion


@dataclass(frozen=True, slots=True)
class Candidate:
    """A version that the registry lists, and the files that its install put on the disk."""

    release: Published
    artifact: Artifact


@dataclass(frozen=True, slots=True)
class Job:
    """What each new row says about the run that made it."""

    commit: Commit
    """The xchg that made the sides and runs the cases."""
    ran_at: Instant
    run: ActionsRun


@dataclass(frozen=True, slots=True)
class _Open:
    """A case that only a run settles."""

    side: Side
    prior: ConfirmedVersion | NoPrior
    control: ConfirmedVersion | NoControl


@dataclass(frozen=True, slots=True)
class _Known:
    """A case that the record settles, with a new row if it does so through another version."""

    side: Side
    prior: ConfirmedVersion | NoPrior
    control: ConfirmedVersion | NoControl
    outcome: Conclusive
    rows: tuple[Row, ...]


@dataclass(frozen=True, slots=True)
class _Disputed:
    """A case in which this binary contradicted the record. No run settles it, and no copy.

    A person decides, and the case or the runner then changes, which gives the case another basis.
    """

    side: Side
    rows: tuple[Row, ...]
    """The trace, unless the record has one for this version."""


@dataclass(frozen=True, slots=True)
class _OtherFiles:
    """A case that the record settles for this version, from other files than the candidate has."""

    side: Side
    provider: Provider


@dataclass(frozen=True, slots=True)
class _Author:
    """Writes the rows of one candidate that no report writes."""

    candidate: Candidate
    job: Job

    def subject(self, side: Side) -> Subject:
        release = self.candidate.release
        return Subject(release.host, release.version, side.case, side.basis)

    def row(
        self,
        side: Side,
        prior: ConfirmedVersion | NoPrior,
        provider: Provider,
        result: Concluded | Withheld,
    ) -> Row:
        return Row(
            self.subject(side),
            self.candidate.artifact,
            self.job.commit,
            provider,
            self.job.ran_at,
            self.job.run,
            _stated(prior),
            result,
        )


@dataclass(frozen=True, slots=True)
class _Plan(_Author):
    open: tuple[_Open, ...]
    known: tuple[_Known, ...]
    disputed: tuple[_Disputed, ...]

    @property
    def host(self) -> LiveHost:
        return self.candidate.release.host

    def read(self, report: HostReport, version: Version) -> _Attempt:
        """Check that a report is about the run that the step asked for, and about every case."""
        sides = {each.side.case: each.side for each in (*self.open, *self.known, *self.disputed)}
        runs = {run.case: run.conclusion for run in report.runs}
        if (report.host, report.version, runs.keys()) != (self.host, version, sides.keys()):
            raise Rejected(
                "WRONG_REPORT", f"The report is not about {self.host} {version} and its cases"
            )
        if report.provider is not driver_of(self.host).dialect:
            raise Rejected("WRONG_REPORT", f"{self.host} does not speak {report.provider}")
        for case, conclusion in runs.items():
            check(sides[case], conclusion)
        return _Attempt(report, runs)

    def read_candidate(self, report: HostReport) -> _Attempt:
        attempt = self.read(report, self.candidate.release.version)
        if report.artifact != self.candidate.artifact:
            raise Rejected("WRONG_REPORT", f"The report is about other files of {self.host}")
        return attempt


@dataclass(frozen=True, slots=True)
class _Attempt:
    """One run of a host, with a checked conclusion for each of its cases."""

    report: HostReport
    runs: Mapping[str, Conclusion]


@dataclass(frozen=True, slots=True)
class _Walk:
    """What the runs of this job said so far."""

    plan: _Plan
    first: _Attempt
    repeat: _Attempt | NotRepeated
    controlled: frozenset[Version]
    """The versions that ran again and still matched."""

    def conclusions(self, case: str) -> tuple[Conclusion, Conclusion | NotRepeated]:
        match self.repeat:
            case _Attempt(runs=runs):
                return self.first.runs[case], runs[case]
            case NotRepeated() as none:
                return self.first.runs[case], none

    def outcome(self, each: _Open) -> Conclusive | Inconclusive:
        return outcome_of(each.side, *self.conclusions(each.side.case))

    def contradicts(self, known: _Known) -> bool:
        seen = self.conclusions(known.side.case)
        return any(_contradicts(known.outcome, each) for each in seen)

    def next(self) -> Step:
        """Ask for what is missing before a difference counts against the host.

        That is a control of each case that differed, and then a repeat. The repeat can show a new
        difference, and that case needs its control too. So does a case that contradicts the record.
        """
        differing = _controls(
            each for each in self.plan.open if isinstance(self.outcome(each), Regressed | Unstable)
        )
        contradicting = _controls(each for each in self.plan.known if self.contradicts(each))
        missing = sorted((differing | contradicting) - self.controlled)
        if missing:
            return RunControl(missing[0], self)
        if differing and isinstance(self.repeat, NotRepeated):
            return RepeatCandidate(self)
        return _finish(self)

    def withhold(self, each: _Open | _Known, reason: Reason) -> Row:
        provider = self.first.report.provider
        return self.plan.row(each.side, each.prior, provider, Withheld(reason))

    def settle_nothing(self, reasons: Mapping[str, Reason]) -> Publish:
        """Withhold each case that would have got a row, and each one with a reason of its own."""
        without = (
            *self.plan.open,
            *(each for each in self.plan.known if each.rows or each.side.case in reasons),
        )
        rows = (
            self.withhold(each, reasons.get(each.side.case, Reason.OTHER_CASE_IN_DOUBT))
            for each in without
        )
        traces = (row for each in self.plan.disputed for row in each.rows)
        return Publish(Recorded((*rows, *traces), ()))


def _controls(places: Iterable[_Open | _Known]) -> set[Version]:
    return {each.control.version for each in places if isinstance(each.control, ConfirmedVersion)}


@dataclass(frozen=True, slots=True)
class RunCandidate:
    """Run the candidate on every case."""

    _plan: _Plan

    @property
    def version(self) -> Version:
        return self._plan.candidate.release.version

    def then(self, report: HostReport) -> Step:
        first = self._plan.read_candidate(report)
        walk = _Walk(self._plan, first, NotRepeated(), frozenset())
        priors = tuple(
            each.prior.output
            for each in self._plan.open
            if isinstance(each.prior, ConfirmedVersion)
            and not isinstance(first.runs[each.side.case], Inconclusive)
        )
        return ReadOutputs(priors, walk) if priors else walk.next()


@dataclass(frozen=True, slots=True)
class ReadOutputs:
    """Read the stored output of the prior version of each case, at `output_path`."""

    subjects: tuple[Subject, ...]
    _walk: _Walk

    def then(self, outputs: Iterable[StoredOutput]) -> Step:
        """Compare the candidate with what the prior versions did. Leave out a file that is absent.

        The row of a prior says `CONFIRMED`, and the expected hooks are in the basis that both share.
        So each run of a true output equals the expected one, and once that is checked, a candidate
        differs from its prior exactly when it differs from what the case expects.
        """
        plan = self._walk.plan
        found = {output.subject: set(output.observed) for output in outputs}
        expected = {each.side.case: {each.side.proof.expected} for each in plan.open}
        reasons = {
            subject.case: (
                Reason.PRIOR_OUTPUT_WRONG if subject in found else Reason.PRIOR_OUTPUT_MISSING
            )
            for subject in self.subjects
            if found.get(subject) != expected[subject.case]
        }
        return self._walk.settle_nothing(reasons) if reasons else self._walk.next()


@dataclass(frozen=True, slots=True)
class RunControl:
    """Run a confirmed version again, to tell a change of the host from a change of the runner.

    It is the prior version of a case, or a higher one for a case without a prior.
    """

    version: Version
    _walk: _Walk

    def then(self, report: HostReport) -> Step:
        """One case that fails stops everything, because the same runner ran every case."""
        plan = self._walk.plan
        again = plan.read(report, self.version)
        reasons = {
            each.side.case: reason
            for each in (*plan.open, *plan.known)
            if isinstance(each.control, ConfirmedVersion) and each.control.version == self.version
            for reason in _failures(each.control, report.artifact, again.runs[each.side.case])
        }
        if reasons:
            return self._walk.settle_nothing(reasons)
        passed = self._walk.controlled | {self.version}
        return replace(self._walk, controlled=passed).next()


def _failures(
    control: ConfirmedVersion, artifact: Artifact, conclusion: Conclusion
) -> tuple[Reason, ...]:
    if other_files(control.artifact, artifact):
        return (Reason.CONTROL_OTHER_FILES,)
    match conclusion:
        case Matched():
            return ()
        case Differed():
            return (Reason.CONTROL_DIFFERED,)
        case Inconclusive():
            return (Reason.CONTROL_INCONCLUSIVE,)


@dataclass(frozen=True, slots=True)
class RepeatCandidate:
    """Run the candidate once more, because it differed."""

    _walk: _Walk

    @property
    def version(self) -> Version:
        return self._walk.plan.candidate.release.version

    def then(self, report: HostReport) -> Step:
        return replace(self._walk, repeat=self._walk.plan.read_candidate(report)).next()


@dataclass(frozen=True, slots=True)
class Publish:
    """Append these rows, and store the output of each one that the record takes.

    The job is red if a case is withheld. A `REGRESSED` or `UNSTABLE` row is a result that the job
    found and published, so it does not make the job red.
    """

    recorded: Recorded
    """At least one row: each case without a result has one that says why, and that counts as a try."""

    @property
    def withheld(self) -> Mapping[str, Reason]:
        """Why a case got no result, by its name."""
        return {
            row.subject.case: row.result.reason
            for row in self.recorded.rows
            if isinstance(row.result, Withheld)
        }


@dataclass(frozen=True, slots=True)
class NothingNew:
    """Each case has a conclusive row or an open contradiction in the record, so nothing ran.

    That also holds for a version that a person starts by hand, and for an `UNSTABLE` one.
    """


type Step = RunCandidate | ReadOutputs | RunControl | RepeatCandidate | Publish | NothingNew


def start(record: Record, candidate: Candidate, sides: Iterable[Side], job: Job) -> Step:
    """Settle what the record knows. The candidate runs if a case of its host is left.

    The record has the rows of every earlier candidate of the job. Without them, this one could copy
    an outcome that one of those contradicted. `judge_all` sees to it.
    """
    release = candidate.release
    own = [side for side in sides if side.proof.host is release.host]
    if not own:
        raise Rejected("NO_CASES", f"No case has a side of {release.host}")
    author = _Author(candidate, job)
    placed = [_place(record, author, side) for side in own]
    changed = [each for each in placed if isinstance(each, _OtherFiles)]
    if changed:
        return _changed(author, changed[0], placed)
    plan = _Plan(
        candidate,
        job,
        tuple(each for each in placed if isinstance(each, _Open)),
        tuple(each for each in placed if isinstance(each, _Known)),
        tuple(each for each in placed if isinstance(each, _Disputed)),
    )
    if plan.open:
        return RunCandidate(plan)
    rows = tuple(row for each in (*plan.known, *plan.disputed) for row in each.rows)
    return Publish(Recorded(rows, ())) if rows else NothingNew()


type _Place = _Open | _Known | _Disputed | _OtherFiles


def _place(record: Record, author: _Author, side: Side) -> _Place:
    subject, artifact = author.subject(side), author.candidate.artifact
    settled = [
        (row, row.result.outcome)
        for row in rows_of(record, subject)
        if isinstance(row.result, Concluded)
    ]
    for row, _ in settled:
        if other_files(row.artifact, artifact):
            return _OtherFiles(side, row.provider)
    prior, control = confirmed_prior(record, subject), control_of(record, subject)
    match contradiction_of(record, subject, artifact):
        case Row() as trace:
            new = author.row(side, prior, trace.provider, Withheld(Reason.RECORD_CONTRADICTED))
            return _Disputed(side, () if trace.subject == subject else (new,))
        case NoRow():
            pass
    if settled:
        return _Known(side, prior, control, settled[0][1], ())
    match known_binary(record, subject, artifact):
        case KnownBinary(evidence, outcome, provider):
            copy = author.row(side, prior, provider, Concluded(outcome, evidence))
            return _Known(side, prior, control, outcome, (copy,))
        case UnknownBinary():
            return _Open(side, prior, control)


def _changed(author: _Author, changed: _OtherFiles, placed: Iterable[_Place]) -> Publish:
    """Withhold what has no result yet, without a run, because one version has one binary.

    A case with a result keeps its rows and gets no new one. If every case has one, no row can say what
    happened, so this rejects. Only a person can start such a version.
    """

    def rows(each: _Place) -> tuple[Row, ...]:
        match each:
            case _OtherFiles() | _Known(rows=()):
                return ()
            case _Disputed(rows=traces):
                return traces
            case _Open(side, prior) | _Known(side, prior):
                reason = Withheld(Reason.FILES_CHANGED)
                return (author.row(side, prior, changed.provider, reason),)

    found = tuple(row for each in placed for row in rows(each))
    if not found:
        release = author.candidate.release
        raise Rejected(
            "ARTIFACT_CONFLICT", f"{release.host} {release.version} was another file before"
        )
    return Publish(Recorded(found, ()))


class Bench(Protocol):
    """What a job does for `judge_all`: everything that is not a value."""

    def install(self, release: Published) -> Artifact:
        """Install a candidate, and read which files it has."""
        ...

    def run(self, host: LiveHost, version: Version) -> HostReport:
        """Run every case of the host at one version, and install the version if it is not there."""
        ...

    def read(self, subject: Subject) -> tuple[StoredOutput, ...]:
        """The published output at `output_path`, or nothing if the file is not there."""
        ...


@dataclass(frozen=True, slots=True)
class Judged:
    """What one job adds."""

    record: Record
    """The one that the job began with, if there is no new row."""
    recorded: Recorded

    @property
    def withheld(self) -> tuple[Row, ...]:
        """The job is red if there is one."""
        return tuple(row for row in self.recorded.rows if isinstance(row.result, Withheld))


def judge_all(
    record: Record, releases: Iterable[Published], sides: Iterable[Side], job: Job, bench: Bench
) -> Judged:
    """Judge one candidate after the other. Each one starts from the rows of those before it."""
    own = tuple(sides)
    rows: list[Row] = []
    outputs: dict[Subject, StoredOutput] = {}
    for release in releases:
        step = start(record, Candidate(release, bench.install(release)), own, job)
        match _walk(step, release.host, bench, outputs):
            case NothingNew():
                pass
            case Publish(recorded):
                match append(record, recorded.rows):
                    case Grown(grown):
                        record = grown
                    case Unchanged():
                        pass
                rows.extend(recorded.rows)
                outputs |= {output.subject: output for output in recorded.outputs}
    return Judged(record, Recorded(tuple(rows), tuple(outputs.values())))


def _walk(
    step: Step, host: LiveHost, bench: Bench, fresh: Mapping[Subject, StoredOutput]
) -> Publish | NothingNew:
    """`fresh` has the outputs of this job, which are not published yet."""
    while True:
        match step:
            case Publish() | NothingNew():
                return step
            case RunCandidate() | RunControl() | RepeatCandidate():
                step = step.then(bench.run(host, step.version))
            case ReadOutputs(subjects):
                step = step.then(
                    output
                    for each in subjects
                    for output in ((fresh[each],) if each in fresh else bench.read(each))
                )


def _stated(prior: ConfirmedVersion | NoPrior) -> Prior:
    match prior:
        case ConfirmedVersion(version):
            return PriorVersion(version)
        case NoPrior():
            return prior


def _finish(walk: _Walk) -> Publish:
    rows = [row for each in walk.plan.disputed for row in each.rows]
    outputs: list[StoredOutput] = []
    for known in walk.plan.known:
        if walk.contradicts(known):
            rows.append(walk.withhold(known, Reason.RECORD_CONTRADICTED))
        else:
            rows.extend(known.rows)
    for each in walk.plan.open:
        match walk.outcome(each), each.control:
            case ((Regressed() | Unstable()), NoControl()):
                rows.append(walk.withhold(each, Reason.NO_CONTROL))
            case (Confirmed() | Inconclusive(), _) | (Regressed() | Unstable(), ConfirmedVersion()):
                made = _row(walk, each)
                rows.extend(made.rows)
                outputs.extend(made.outputs)
    return Publish(Recorded(tuple(rows), tuple(outputs)))


def _contradicts(outcome: Conclusive, seen: Conclusion | NotRepeated) -> bool:
    """Whether the recorded outcome leaves no room for this run of the same binary."""
    match outcome, seen:
        case (_, Inconclusive() | NotRepeated()) | (Unstable(), _) | (Confirmed(), Matched()):
            return False
        case (Confirmed(), Differed()) | (Regressed(), Matched()):
            return True
        case Regressed() as regressed, Differed(_, missing, unexpected):
            return Difference(missing, unexpected) not in regressed.differences


def _row(walk: _Walk, place: _Open) -> Recorded:
    """The prior can be another one for each case, and a `Context` has one for each host."""
    plan, side = walk.plan, place.side
    context = Context(
        plan.job.commit, plan.job.ran_at, plan.job.run, {plan.host: _stated(place.prior)}
    )
    return record_case(walk.first.report, side, *walk.conclusions(side.case), context)
