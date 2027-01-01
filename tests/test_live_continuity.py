"""What the job does next with one candidate, as a walk over values and without a host."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from itertools import product
from types import MappingProxyType
from typing import TYPE_CHECKING

import pytest
from test_host_record import BASIS, CASE, EMPTY, LOST, ONE, OTHER_BASIS, TWO, files, grown, row

from xchg.hookbinding import Event
from xchg.hostrecord import (
    Concluded,
    Confirmed,
    EventFeature,
    Grown,
    Inconclusive,
    LiveHost,
    NoPrior,
    Observation,
    PlaceFeature,
    PriorVersion,
    Ran,
    Regressed,
    Run,
    SameArtifact,
    StopCode,
    StoredOutput,
    Version,
    append,
    output_path,
)
from xchg.jsonvalue import Rejected
from xchglive.compare import against_expected
from xchglive.continuity import (
    Candidate,
    Job,
    NothingNew,
    Publish,
    PublishNothing,
    ReadOutputs,
    Reason,
    RepeatCandidate,
    RunCandidate,
    RunPrior,
    Withheld,
    start,
)
from xchglive.feature import Proof
from xchglive.recording import Side
from xchglive.releases import Published
from xchglive.report import CaseRun, HostReport, Matched, conclude

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from xchg.hostrecord import Artifact, Record, Row
    from xchglive.continuity import Step
    from xchglive.report import Conclusion

START_RUN, STOP_RUN = Run(Event.SESSION_START, "start"), Run(Event.STOP, "stop")
EXPECTED = Observation((START_RUN, STOP_RUN))
PROOF = Proof(LiveHost.CODEX, frozenset({PlaceFeature.HOOKS_MANIFEST_FILE}), EXPECTED)
SIDE, TWIN = Side(CASE, BASIS, PROOF), Side("twin", OTHER_BASIS, PROOF)
NEW = files(ONE)
"""The files of the candidate. The rows of `row` have `files(ONE, TWO)`."""
OLD = files(ONE, TWO)
CANDIDATE = Candidate(
    Published(LiveHost.CODEX, Version("0.181.0"), datetime(2027, 1, 1, tzinfo=UTC)), NEW
)
JOB = Job(row("0.1.0").commit, row("0.1.0").ran_at, row("0.1.0").run)


def saw(*runs: Run) -> Conclusion:
    observed = Observation(runs)
    return conclude(observed, against_expected(LiveHost.CODEX, EXPECTED, observed))


GOOD, NO_STOP, NO_START = saw(START_RUN, STOP_RUN), saw(START_RUN), saw(STOP_RUN)
HUNG = Inconclusive(StopCode.TIMED_OUT)


def report(version: str, artifact: Artifact, runs: Mapping[str, Conclusion]) -> HostReport:
    cases = tuple(CaseRun(case, conclusion) for case, conclusion in runs.items())
    return HostReport(LiveHost.CODEX, Version(version), row("0.1.0").provider, artifact, cases)


@dataclass
class World:
    """The hosts and the stored files that a walk finds, and each step that it took."""

    candidate: Sequence[Mapping[str, Conclusion]] = ()
    prior: Mapping[str, Conclusion] = MappingProxyType({})
    stored: Observation = EXPECTED
    prior_files: Artifact = OLD
    steps: list[str] = field(default_factory=list[str])

    def walk(self, step: Step) -> Publish | PublishNothing | NothingNew:
        attempts = iter(self.candidate)
        while True:
            match step:
                case Publish() | PublishNothing() | NothingNew():
                    return step
                case RunCandidate():
                    self.steps.append("run candidate")
                    step = step.then(report("0.181.0", NEW, next(attempts)))
                case ReadOutputs(subjects=subjects):
                    self.steps.append(f"read {' '.join(s.version.text for s in subjects)}")
                    step = step.then([StoredOutput(s, self.stored) for s in subjects])
                case RunPrior(version=version):
                    self.steps.append(f"run {version}")
                    step = step.then(report(version.text, self.prior_files, self.prior))
                case RepeatCandidate():
                    self.steps.append("repeat candidate")
                    step = step.then(report("0.181.0", NEW, next(attempts)))


def begin(record: Record, sides: Iterable[Side] = (SIDE,), artifact: Artifact = NEW) -> Step:
    return start(record, replace(CANDIDATE, artifact=artifact), sides, JOB)


def appended(record: Record, step: object) -> tuple[Row, ...]:
    """What the step adds to the record, through the real `append`."""
    assert isinstance(step, Publish)
    found = append(record, step.recorded.rows)
    assert isinstance(found, Grown)
    assert found.repeated == ()
    return found.record.rows[len(record.rows) :]


def code(action: Callable[[], object]) -> str:
    with pytest.raises(Rejected) as rejection:
        _ = action()
    return rejection.value.code


PRIOR = grown(row("0.180.0"))


def test_a_candidate_like_the_stored_output_of_its_prior_is_confirmed_in_one_run() -> None:
    world = World([{CASE: GOOD}])
    end = world.walk(begin(PRIOR))
    (new,) = appended(PRIOR, end)
    assert world.steps == ["run candidate", "read 0.180.0"]
    assert new.result == Concluded(Confirmed(), Ran())
    assert new.prior == PriorVersion(Version("0.180.0"))
    assert isinstance(end, Publish)
    assert end.withheld == ()
    assert [output.path for output in end.recorded.outputs] == [output_path(new.subject)]


def test_a_known_binary_does_not_run_again() -> None:
    world = World()
    (new,) = appended(PRIOR, world.walk(begin(PRIOR, artifact=OLD)))
    assert world.steps == []
    assert new.result == Concluded(Confirmed(), SameArtifact(Version("0.180.0")))
    assert new.subject.version == Version("0.181.0")


def test_a_known_binary_refers_to_the_version_that_ran() -> None:
    """Not to another one that refers to it, and with the outcome that the run had."""
    lost = Regressed((STOP_RUN,), (), frozenset({EventFeature.HOOK_EVENT_STOP}))
    first = row("0.179.0", lost)
    second = replace(row("0.180.0"), result=Concluded(lost, SameArtifact(Version("0.179.0"))))
    record = grown(first, second)
    (new,) = appended(record, World().walk(begin(record, artifact=OLD)))
    assert new.result == Concluded(lost, SameArtifact(Version("0.179.0")))
    assert new.prior == NoPrior()


@pytest.mark.parametrize(
    "record",
    [
        grown(replace(row("0.180.0"), artifact=LOST)),
        grown(replace(row("0.180.0"), subject=replace(row("0.180.0").subject, basis=OTHER_BASIS))),
        grown(row("0.180.0", HUNG)),
    ],
    ids=["no key", "another basis", "no output"],
)
def test_what_is_not_known_to_be_the_same_run_runs(record: Record) -> None:
    assert isinstance(begin(record, artifact=OLD), RunCandidate)
    assert isinstance(begin(record, artifact=LOST), RunCandidate)


def test_a_row_with_a_stale_basis_is_no_prior() -> None:
    record = grown(
        row("0.179.0"),
        replace(row("0.180.0"), subject=replace(row("0.180.0").subject, basis=OTHER_BASIS)),
    )
    world = World([{CASE: GOOD}])
    (new,) = appended(record, world.walk(begin(record)))
    assert new.prior == PriorVersion(Version("0.179.0"))
    assert world.steps == ["run candidate", "read 0.179.0"]


def test_without_a_prior_only_the_case_judges_the_candidate() -> None:
    world = World([{CASE: GOOD}])
    (new,) = appended(EMPTY, world.walk(begin(EMPTY)))
    assert (new.prior, new.result) == (NoPrior(), Concluded(Confirmed(), Ran()))
    assert world.steps == ["run candidate"]
    world = World([{CASE: NO_STOP}, {CASE: NO_STOP}])
    (new,) = appended(EMPTY, world.walk(begin(EMPTY)))
    assert isinstance(new.result, Concluded)
    assert isinstance(new.result.outcome, Regressed)
    assert world.steps == ["run candidate", "repeat candidate"]


def test_a_candidate_that_differs_twice_is_a_regression_with_its_scope() -> None:
    world = World([{CASE: NO_STOP}, {CASE: NO_STOP}], {CASE: GOOD})
    (new,) = appended(PRIOR, world.walk(begin(PRIOR)))
    assert world.steps == ["run candidate", "read 0.180.0", "run 0.180.0", "repeat candidate"]
    assert new.result == Concluded(
        Regressed((STOP_RUN,), (), frozenset({EventFeature.HOOK_EVENT_STOP})), Ran()
    )


@pytest.mark.parametrize(
    ("prior", "reason"),
    [(NO_STOP, Reason.PRIOR_DIFFERED), (HUNG, Reason.PRIOR_INCONCLUSIVE)],
)
def test_a_failing_prior_yields_no_row(prior: Conclusion, reason: Reason) -> None:
    """Also none for the case that matched: the runner is in doubt, and it ran both."""
    record = grown(
        row("0.180.0"),
        replace(
            row("0.180.0"), subject=replace(row("0.180.0").subject, case="twin", basis=OTHER_BASIS)
        ),
    )
    world = World([{CASE: NO_STOP, "twin": GOOD}], {CASE: prior, "twin": GOOD})
    end = world.walk(begin(record, (SIDE, TWIN)))
    assert end == PublishNothing((Withheld(CASE, reason),))
    assert world.steps == ["run candidate", "read 0.180.0 0.180.0", "run 0.180.0"]


def test_a_prior_with_other_files_than_its_row_yields_no_row() -> None:
    world = World([{CASE: NO_STOP}], {CASE: GOOD}, prior_files=files(TWO))
    end = world.walk(begin(PRIOR))
    assert end == PublishNothing((Withheld(CASE, Reason.PRIOR_OTHER_FILES),))
    unknown = World([{CASE: NO_STOP}] * 2, {CASE: GOOD}, prior_files=LOST)
    assert isinstance(unknown.walk(begin(PRIOR)), Publish)


def test_each_prior_that_a_differing_case_has_runs_once() -> None:
    twin = replace(
        row("0.179.0"), subject=replace(row("0.179.0").subject, case="twin", basis=OTHER_BASIS)
    )
    record = grown(row("0.180.0"), twin)
    both = {CASE: GOOD, "twin": GOOD}
    bad = {CASE: NO_STOP, "twin": NO_STOP}
    world = World([bad, bad], both)
    new = appended(record, world.walk(begin(record, (SIDE, TWIN))))
    assert [r.prior for r in new] == [PriorVersion(Version(v)) for v in ("0.180.0", "0.179.0")]
    assert world.steps[2:] == ["run 0.179.0", "run 0.180.0", "repeat candidate"]
    one = World([{**both, CASE: NO_STOP}] * 2, both)
    _ = one.walk(begin(record, (SIDE, TWIN)))
    assert one.steps[2:] == ["run 0.180.0", "repeat candidate"]


@pytest.mark.parametrize(
    "attempts",
    [[GOOD, NO_STOP], [NO_STOP, GOOD], [NO_STOP, NO_START]],
    ids=["later", "once", "two"],
)
def test_two_runs_that_disagree_give_no_row_for_the_case(attempts: list[Conclusion]) -> None:
    """The twin differs the same way twice, so it has its row."""
    runs = [{CASE: each, "twin": NO_STOP} for each in attempts]
    end = World(runs).walk(begin(EMPTY, (SIDE, TWIN)))
    assert [r.subject.case for r in appended(EMPTY, end)] == ["twin"]
    assert isinstance(end, Publish)
    assert end.withheld == (Withheld(CASE, Reason.UNSTABLE),)
    if attempts[0] != GOOD:
        alone = World([{CASE: each} for each in attempts]).walk(begin(EMPTY))
        assert alone == PublishNothing((Withheld(CASE, Reason.UNSTABLE),))


@pytest.mark.parametrize("stop", StopCode)
def test_a_run_without_a_result_is_inconclusive_and_stores_nothing(stop: StopCode) -> None:
    hung = Inconclusive(stop)
    for attempts in ([hung], [NO_STOP, hung]):
        end = World([{CASE: each} for each in attempts], {CASE: GOOD}).walk(begin(PRIOR))
        assert [r.result for r in appended(PRIOR, end)] == [hung]
        assert isinstance(end, Publish)
        assert end.recorded.outputs == ()


def test_a_stored_output_that_its_row_contradicts_yields_no_row() -> None:
    end = World([{CASE: GOOD}], stored=Observation((START_RUN,))).walk(begin(PRIOR))
    assert end == PublishNothing((Withheld(CASE, Reason.PRIOR_OUTPUT_WRONG),))


def test_a_stored_output_that_is_not_there_yields_no_row() -> None:
    step = begin(PRIOR)
    assert isinstance(step, RunCandidate)
    step = step.then(report("0.181.0", NEW, {CASE: GOOD}))
    assert isinstance(step, ReadOutputs)
    assert step.then([]) == PublishNothing((Withheld(CASE, Reason.PRIOR_OUTPUT_MISSING),))


def test_the_output_of_a_prior_that_did_not_run_is_the_one_it_refers_to() -> None:
    same = replace(row("0.180.0"), result=Concluded(Confirmed(), SameArtifact(Version("0.179.0"))))
    record = grown(row("0.179.0"), same)
    world = World([{CASE: GOOD}])
    (new,) = appended(record, world.walk(begin(record)))
    assert world.steps == ["run candidate", "read 0.179.0"]
    assert new.prior == PriorVersion(Version("0.180.0"))


def test_a_case_that_the_record_settles_gets_no_second_row() -> None:
    done = replace(row("0.181.0"), artifact=NEW)
    record = grown(done)
    assert begin(record) == NothingNew()
    (new,) = appended(record, World([{CASE: GOOD, "twin": GOOD}]).walk(begin(record, (SIDE, TWIN))))
    assert new.subject.case == "twin"


@pytest.mark.parametrize("version", ["0.181.0", "0.180.0"], ids=["recorded", "same binary"])
def test_a_run_against_a_settled_case_withholds_it(version: str) -> None:
    record = grown(replace(row(version), artifact=NEW))
    end = World([{CASE: NO_STOP, "twin": GOOD}]).walk(begin(record, (SIDE, TWIN)))
    assert [r.subject.case for r in appended(record, end)] == ["twin"]
    assert isinstance(end, Publish)
    assert end.withheld == (Withheld(CASE, Reason.RECORD_CONTRADICTED),)
    hung = World([{CASE: HUNG, "twin": GOOD}]).walk(begin(record, (SIDE, TWIN)))
    assert isinstance(hung, Publish)
    assert hung.withheld == ()


@pytest.mark.parametrize(
    "wrong",
    [
        replace(report("0.181.0", NEW, {CASE: GOOD}), host=LiveHost.CLAUDE),
        report("0.180.0", NEW, {CASE: GOOD}),
        report("0.181.0", OLD, {CASE: GOOD}),
        report("0.181.0", NEW, {"other": GOOD}),
        report("0.181.0", NEW, {CASE: GOOD, "other": GOOD}),
    ],
    ids=["host", "version", "files", "case", "more"],
)
def test_a_report_of_another_run_rejects(wrong: HostReport) -> None:
    step = begin(PRIOR)
    assert isinstance(step, RunCandidate)
    assert code(lambda: step.then(wrong)) == "WRONG_REPORT"


def test_a_conclusion_that_its_hooks_do_not_support_rejects() -> None:
    step = begin(PRIOR)
    assert isinstance(step, RunCandidate)
    forged = report("0.181.0", NEW, {CASE: Matched(Observation((START_RUN,)))})
    assert code(lambda: step.then(forged)) == "REPORT_MISMATCH"


def test_a_host_without_a_case_rejects() -> None:
    claude = replace(SIDE, proof=replace(PROOF, host=LiveHost.CLAUDE))
    assert code(lambda: begin(EMPTY, [claude])) == "NO_CASES"
    assert isinstance(begin(EMPTY, [SIDE, claude]), RunCandidate)


OUTCOMES = (GOOD, NO_STOP, NO_START, HUNG)


def test_every_walk_ends_and_the_record_takes_its_rows() -> None:
    """Two cases, one with a prior, through every result of each run."""
    ends = 0
    for one, two, three, four, prior in product(OUTCOMES, repeat=5):
        runs = [{CASE: one, "twin": two}, {CASE: three, "twin": four}]
        end = World(runs, {CASE: prior, "twin": prior}).walk(begin(PRIOR, (SIDE, TWIN)))
        ends += 1
        match end:
            case Publish():
                _ = appended(PRIOR, end)
            case PublishNothing(withheld):
                assert withheld
            case NothingNew():
                pytest.fail("Both cases were open")
    assert ends == 4**5
