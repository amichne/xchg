"""What the job does next with one candidate version of a host.

`start` gives the first step. Each step that waits for a result has a `then`, which takes only the
result that the step asks for and gives the next one. `Publish`, `PublishNothing`, and `NothingNew`
are the ends. Nothing here starts a host or opens a file.

One run of a host covers every case, so a step is about the host and a verdict about one case.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING

from xchg.hostrecord import (
    ArtifactKey,
    Concluded,
    Confirmed,
    ConfirmedPrior,
    Inconclusive,
    KnownBinary,
    NoPrior,
    NoRow,
    PriorVersion,
    Regressed,
    Row,
    Subject,
    UnknownBinary,
    confirmed_prior,
    current_row,
    key_of,
    known_binary,
    prior_of,
)
from xchg.jsonvalue import Rejected
from xchglive.compare import against_expected
from xchglive.recording import Context, Recorded, record_report
from xchglive.report import CaseRun, Differed, HostReport, Matched, Report, conclude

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
        Record,
        StoredOutput,
        Version,
    )
    from xchglive.recording import Side
    from xchglive.releases import Published
    from xchglive.report import Conclusion


class Reason(StrEnum):
    """Why a case gets no row. Each one needs a person, so the job that meets one is red."""

    PRIOR_DIFFERED = "PRIOR_DIFFERED"
    """The prior version no longer does what its row says, so the runner changed, not the host."""
    PRIOR_INCONCLUSIVE = "PRIOR_INCONCLUSIVE"
    """The rerun of the prior version gave no result, so nothing tells the two causes apart."""
    PRIOR_OTHER_FILES = "PRIOR_OTHER_FILES"
    """The prior version that ran is not the binary of its row."""
    PRIOR_OUTPUT_MISSING = "PRIOR_OUTPUT_MISSING"
    """The record refers to a stored output that is not there."""
    PRIOR_OUTPUT_WRONG = "PRIOR_OUTPUT_WRONG"
    """The stored output is not the one of a confirmed run, so the record is damaged."""
    RECORD_CONTRADICTED = "RECORD_CONTRADICTED"
    """The record has an outcome for this binary, and the run had another one."""
    UNSTABLE = "UNSTABLE"
    """Two runs of the candidate did not do the same. No outcome of the record says that."""


@dataclass(frozen=True, slots=True)
class Withheld:
    case: str
    reason: Reason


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
    prior: ConfirmedPrior | NoPrior


@dataclass(frozen=True, slots=True)
class _Known:
    """A case that the record settles, with a new row if it does so through another version."""

    side: Side
    outcome: Conclusive
    rows: tuple[Row, ...]


@dataclass(frozen=True, slots=True)
class _Plan:
    candidate: Candidate
    job: Job
    open: tuple[_Open, ...]
    known: tuple[_Known, ...]

    @property
    def host(self) -> LiveHost:
        return self.candidate.release.host

    def read(self, report: HostReport, version: Version) -> _Attempt:
        """Check that a report is about the run that the step asked for, and about every case."""
        sides = {each.side.case: each.side for each in (*self.open, *self.known)}
        runs = {run.case: run.conclusion for run in report.runs}
        if (report.host, report.version, runs.keys()) != (self.host, version, sides.keys()):
            raise Rejected(
                "WRONG_REPORT", f"The report is not about {self.host} {version} and its cases"
            )
        for case, conclusion in runs.items():
            _check(sides[case], conclusion)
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


def _check(side: Side, conclusion: Conclusion) -> None:
    """Every branch below trusts the conclusion, and the report comes from a job that ran a host."""
    match conclusion:
        case Matched(observed) | Differed(observed):
            failures = against_expected(side.proof.host, side.proof.expected, observed)
            if conclude(observed, failures) != conclusion:
                raise Rejected(
                    "REPORT_MISMATCH", f"{side.case}: the observed hooks do not lead to this"
                )
        case Inconclusive():
            pass


@dataclass(frozen=True, slots=True)
class RunCandidate:
    """Run the candidate on every case."""

    _plan: _Plan

    @property
    def version(self) -> Version:
        return self._plan.candidate.release.version

    def then(self, report: HostReport) -> Step:
        first = self._plan.read_candidate(report)
        priors = tuple(
            each.prior.output
            for each in self._plan.open
            if isinstance(each.prior, ConfirmedPrior)
            and not isinstance(first.runs[each.side.case], Inconclusive)
        )
        return ReadOutputs(priors, self._plan, first) if priors else _compared(self._plan, first)


@dataclass(frozen=True, slots=True)
class ReadOutputs:
    """Read the stored output of the prior version of each case, at `output_path`."""

    subjects: tuple[Subject, ...]
    _plan: _Plan
    _first: _Attempt

    def then(self, outputs: Iterable[StoredOutput]) -> Step:
        """Compare the candidate with what the prior versions did. Leave out a file that is absent.

        The row of a prior says `CONFIRMED`, and the expected hooks are in the basis that both share.
        So a true output equals the expected one, and once that is checked, a candidate differs from
        its prior exactly when it differs from what the case expects.
        """
        found = {output.subject: output.observed for output in outputs}
        expected = {each.side.case: each.side.proof.expected for each in self._plan.open}
        withheld = tuple(
            Withheld(
                subject.case,
                Reason.PRIOR_OUTPUT_WRONG if subject in found else Reason.PRIOR_OUTPUT_MISSING,
            )
            for subject in self.subjects
            if found.get(subject) != expected[subject.case]
        )
        return PublishNothing(withheld) if withheld else _compared(self._plan, self._first)


@dataclass(frozen=True, slots=True)
class RunPrior:
    """Run a prior version again, to tell a change of the host from a change of the runner."""

    version: Version
    _later: tuple[Version, ...]
    """The cases of one candidate can have different priors."""
    _plan: _Plan
    _first: _Attempt

    def then(self, report: HostReport) -> Step:
        """One case that fails stops everything, because the same runner ran every case."""
        again = self._plan.read(report, self.version)
        failed = tuple(
            Withheld(each.side.case, reason)
            for each in self._plan.open
            if isinstance(each.prior, ConfirmedPrior) and each.prior.version == self.version
            for reason in _failures(each.prior, report.artifact, again.runs[each.side.case])
        )
        if failed:
            return PublishNothing(failed)
        return _after_priors(self._later, self._plan, self._first)


def _failures(
    prior: ConfirmedPrior, artifact: Artifact, conclusion: Conclusion
) -> tuple[Reason, ...]:
    recorded, found = key_of(prior.artifact), key_of(artifact)
    if isinstance(recorded, ArtifactKey) and isinstance(found, ArtifactKey) and recorded != found:
        return (Reason.PRIOR_OTHER_FILES,)
    match conclusion:
        case Matched():
            return ()
        case Differed():
            return (Reason.PRIOR_DIFFERED,)
        case Inconclusive():
            return (Reason.PRIOR_INCONCLUSIVE,)


@dataclass(frozen=True, slots=True)
class RepeatCandidate:
    """Run the candidate once more, because it differed."""

    _plan: _Plan
    _first: _Attempt

    @property
    def version(self) -> Version:
        return self._plan.candidate.release.version

    def then(self, report: HostReport) -> Step:
        return _finish(self._plan, self._first, self._plan.read_candidate(report))


@dataclass(frozen=True, slots=True)
class Publish:
    """Append these rows and store these outputs. The job is red if a case is withheld."""

    recorded: Recorded
    withheld: tuple[Withheld, ...]


@dataclass(frozen=True, slots=True)
class PublishNothing:
    """No row. The job is red."""

    withheld: tuple[Withheld, ...]
    """Never empty."""


@dataclass(frozen=True, slots=True)
class NothingNew:
    """The record already has a conclusive row for each case, so nothing ran."""


type Step = (
    RunCandidate | ReadOutputs | RunPrior | RepeatCandidate | Publish | PublishNothing | NothingNew
)


def start(record: Record, candidate: Candidate, sides: Iterable[Side], job: Job) -> Step:
    """Settle what the record knows. The candidate runs if a case of its host is left."""
    release = candidate.release
    own = [side for side in sides if side.proof.host is release.host]
    if not own:
        raise Rejected("NO_CASES", f"No case has a side of {release.host}")
    placed = [_place(record, candidate, side, job) for side in own]
    plan = _Plan(
        candidate,
        job,
        tuple(each for each in placed if isinstance(each, _Open)),
        tuple(each for each in placed if isinstance(each, _Known)),
    )
    if plan.open:
        return RunCandidate(plan)
    rows = tuple(row for each in plan.known for row in each.rows)
    return Publish(Recorded(rows, ()), ()) if rows else NothingNew()


def _place(record: Record, candidate: Candidate, side: Side, job: Job) -> _Open | _Known:
    subject = Subject(candidate.release.host, candidate.release.version, side.case, side.basis)
    match current_row(record, subject):
        case Row(result=Concluded(outcome)):
            return _Known(side, outcome, ())
        case Row() | NoRow():
            pass
    match known_binary(record, subject, candidate.artifact):
        case KnownBinary(evidence, outcome, provider):
            row = Row(
                subject,
                candidate.artifact,
                job.commit,
                provider,
                job.ran_at,
                job.run,
                prior_of(record, subject),
                Concluded(outcome, evidence),
            )
            return _Known(side, outcome, (row,))
        case UnknownBinary():
            return _Open(side, confirmed_prior(record, subject))


def _compared(plan: _Plan, first: _Attempt) -> Step:
    """Go on with the cases in which the candidate did not do what its prior and the case say."""
    differing = [each for each in plan.open if isinstance(first.runs[each.side.case], Differed)]
    if not differing:
        return _finish(plan, first)
    priors = {each.prior.version for each in differing if isinstance(each.prior, ConfirmedPrior)}
    return _after_priors(tuple(sorted(priors)), plan, first)


def _after_priors(left: tuple[Version, ...], plan: _Plan, first: _Attempt) -> Step:
    return RunPrior(left[0], left[1:], plan, first) if left else RepeatCandidate(plan, first)


def _finish(plan: _Plan, first: _Attempt, *later: _Attempt) -> Publish | PublishNothing:
    rows: list[Row] = []
    outputs: list[StoredOutput] = []
    withheld: list[Withheld] = []
    for known in plan.known:
        if any(_contradicts(known.outcome, each.runs[known.side.case]) for each in (first, *later)):
            withheld.append(Withheld(known.side.case, Reason.RECORD_CONTRADICTED))
        else:
            rows.extend(known.rows)
    for each in plan.open:
        case = each.side.case
        match _verdict(first.runs[case], tuple(attempt.runs[case] for attempt in later)):
            case Reason() as reason:
                withheld.append(Withheld(case, reason))
            case Matched() | Differed() | Inconclusive() as conclusion:
                made = _row(plan, each, first.report, conclusion)
                rows.extend(made.rows)
                outputs.extend(made.outputs)
    if rows:
        return Publish(Recorded(tuple(rows), tuple(outputs)), tuple(withheld))
    return PublishNothing(tuple(withheld))


def _contradicts(outcome: Conclusive, conclusion: Conclusion) -> bool:
    match outcome, conclusion:
        case (_, Inconclusive()) | (Confirmed(), Matched()):
            return False
        case (Confirmed(), Differed()) | (Regressed(), Matched()):
            return True
        case Regressed(missing, unexpected), Differed() as differed:
            return (Counter(missing), Counter(unexpected)) != (
                Counter(differed.missing),
                Counter(differed.unexpected),
            )


def _verdict(first: Conclusion, later: tuple[Conclusion, ...]) -> Conclusion | Reason:
    """What the runs of one case say together.

    A difference counts when the repeat shows the same one. A match counts at once, but a repeat
    that differs takes it back. A repeat without a result leaves a difference without one.
    """
    for again in later:
        match first, again:
            case (Inconclusive(), _) | (Matched(), Inconclusive()):
                pass
            case Differed(), Inconclusive():
                return again
            case (Matched() | Differed(), Matched() | Differed()):
                if again != first:
                    return Reason.UNSTABLE
    return first


def _row(plan: _Plan, place: _Open, report: HostReport, conclusion: Conclusion) -> Recorded:
    """The prior can be another one for each case, and a `Context` has one for each host."""
    side, job = place.side, plan.job
    match place.prior:
        case ConfirmedPrior(version):
            prior: Prior = PriorVersion(version)
        case NoPrior() as none:
            prior = none
    one = replace(report, runs=(CaseRun(side.case, conclusion),))
    context = Context(job.commit, job.ran_at, job.run, {plan.host: prior})
    return record_report(Report((one,)), (side,), context)
