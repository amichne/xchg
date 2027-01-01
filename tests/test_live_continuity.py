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
    Contradicted,
    Difference,
    EventFeature,
    FileDigest,
    Grown,
    Inconclusive,
    Instant,
    LiveHost,
    NoPrior,
    Observation,
    PlaceFeature,
    PriorVersion,
    Ran,
    Record,
    Regressed,
    Row,
    Run,
    SameArtifact,
    StopCode,
    StoredOutput,
    Subject,
    Unstable,
    Version,
    Withheld,
    append,
    current_row,
    output_path,
    rows_of,
)
from xchg.hostrecord import WithheldReason as Reason
from xchg.jsonvalue import Rejected, dumps
from xchglive.compare import against_expected
from xchglive.continuity import (
    Candidate,
    Job,
    Judged,
    NothingNew,
    Publish,
    ReadOutputs,
    RepeatCandidate,
    RunCandidate,
    RunControl,
    judge_all,
    start,
)
from xchglive.feature import Proof
from xchglive.install import Pin
from xchglive.recording import Recorded, Side
from xchglive.releases import Excluded, Exclusion, Published, candidates, read_listing
from xchglive.report import CaseRun, HostReport, Matched, conclude

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from xchg.hostrecord import Artifact
    from xchglive.continuity import Step
    from xchglive.report import Conclusion

START_RUN, STOP_RUN = Run(Event.SESSION_START, "start"), Run(Event.STOP, "stop")
EXPECTED = Observation((START_RUN, STOP_RUN))
PROOF = Proof(LiveHost.CODEX, frozenset({PlaceFeature.HOOKS_MANIFEST_FILE}), EXPECTED)
SIDE, TWIN = Side(CASE, BASIS, PROOF, {}), Side("twin", OTHER_BASIS, PROOF, {})
NEW = files(ONE)
"""The files of the candidate. The rows of `row` have `files(ONE, TWO)`."""
OLD = files(ONE, TWO)
CANDIDATE = Candidate(
    Published(LiveHost.CODEX, Version("0.181.0"), datetime(2027, 1, 1, tzinfo=UTC)), NEW
)
LATER_CANDIDATE = replace(CANDIDATE, release=replace(CANDIDATE.release, version=Version("0.182.0")))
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
    control: Mapping[str, Conclusion] = MappingProxyType({})
    stored: Observation = EXPECTED
    control_files: Artifact = OLD
    steps: list[str] = field(default_factory=list[str])

    def walk(self, step: Step) -> Publish | NothingNew:
        attempts = iter(self.candidate)
        while True:
            match step:
                case Publish() | NothingNew():
                    return step
                case RunCandidate():
                    self.steps.append("run candidate")
                    step = step.then(report("0.181.0", NEW, next(attempts)))
                case ReadOutputs(subjects=subjects):
                    self.steps.append(f"read {' '.join(s.version.text for s in subjects)}")
                    step = step.then([StoredOutput(s, (self.stored,)) for s in subjects])
                case RunControl(version=version):
                    self.steps.append(f"run {version}")
                    step = step.then(report(version.text, self.control_files, self.control))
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


def only_withheld(end: object) -> Mapping[str, Reason]:
    """The reasons of a walk that settles nothing."""
    assert isinstance(end, Publish)
    assert end.recorded.outputs == ()
    assert [type(r.result) for r in end.recorded.rows] == [Withheld] * len(end.withheld)
    return end.withheld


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
    assert end.withheld == {}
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


def test_a_candidate_that_differs_twice_is_a_regression_with_its_scope() -> None:
    world = World([{CASE: NO_STOP}, {CASE: NO_STOP}], {CASE: GOOD})
    (new,) = appended(PRIOR, world.walk(begin(PRIOR)))
    assert world.steps == ["run candidate", "read 0.180.0", "run 0.180.0", "repeat candidate"]
    assert new.result == Concluded(
        Regressed((STOP_RUN,), (), frozenset({EventFeature.HOOK_EVENT_STOP})), Ran()
    )


@pytest.mark.parametrize(
    ("prior", "reason"),
    [(NO_STOP, Reason.CONTROL_DIFFERED), (HUNG, Reason.CONTROL_INCONCLUSIVE)],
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
    assert only_withheld(end) == {CASE: reason, "twin": Reason.OTHER_CASE_IN_DOUBT}
    assert len(appended(record, end)) == 2
    assert world.steps == ["run candidate", "read 0.180.0 0.180.0", "run 0.180.0"]


def test_a_prior_with_other_files_than_its_row_yields_no_row() -> None:
    world = World([{CASE: NO_STOP}], {CASE: GOOD}, control_files=files(TWO))
    end = world.walk(begin(PRIOR))
    assert only_withheld(end) == {CASE: Reason.CONTROL_OTHER_FILES}
    unknown = World([{CASE: NO_STOP}] * 2, {CASE: GOOD}, control_files=LOST)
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


def twin_of(version: str) -> Row:
    """A confirmed row of the other case."""
    subject = replace(row(version).subject, case="twin", basis=OTHER_BASIS)
    return replace(row(version), subject=subject)


TWINS = grown(row("0.180.0"), twin_of("0.180.0"))
FINE = {CASE: GOOD, "twin": GOOD}
NO_STOP_SCOPE = frozenset({EventFeature.HOOK_EVENT_STOP})
BOTH_SCOPES = NO_STOP_SCOPE | {EventFeature.HOOK_EVENT_SESSION_START}
TWO_WAYS = Regressed((STOP_RUN,), (), BOTH_SCOPES, Difference((START_RUN,), ()))


@pytest.mark.parametrize("attempts", [[GOOD, NO_STOP], [NO_STOP, GOOD]], ids=["later", "once"])
def test_one_run_that_matches_and_one_that_differs_are_unstable(
    attempts: list[Conclusion],
) -> None:
    """The row is published with both outputs, and nothing is withheld."""
    world = World([{CASE: each, "twin": NO_STOP} for each in attempts], FINE)
    end = world.walk(begin(TWINS, (SIDE, TWIN)))
    assert [r.result for r in appended(TWINS, end)] == [
        Concluded(Unstable((STOP_RUN,), (), NO_STOP_SCOPE), Ran()),
        Concluded(Regressed((STOP_RUN,), (), NO_STOP_SCOPE), Ran()),
    ]
    assert isinstance(end, Publish)
    assert end.withheld == {}
    lost = Observation((START_RUN,))
    pair = (EXPECTED, lost) if attempts[0] == GOOD else (lost, EXPECTED)
    assert [output.observed for output in end.recorded.outputs] == [pair, (lost, lost)]


def test_two_other_differences_are_one_regression_with_both_scopes() -> None:
    world = World([{CASE: NO_STOP}, {CASE: NO_START}], {CASE: GOOD})
    end = world.walk(begin(PRIOR))
    (new,) = appended(PRIOR, end)
    assert new.result == Concluded(TWO_WAYS, Ran())
    assert isinstance(end, Publish)
    (output,) = end.recorded.outputs
    assert output.observed == (Observation((START_RUN,)), Observation((STOP_RUN,)))


def test_without_a_confirmed_version_a_difference_has_no_row() -> None:
    """Nothing separates the host from the runner, and a second run would not either."""
    world = World([{CASE: NO_STOP}])
    assert only_withheld(world.walk(begin(EMPTY))) == {CASE: Reason.NO_CONTROL}
    assert world.steps == ["run candidate"]


def test_a_higher_version_is_the_control_of_a_backport() -> None:
    record = grown(row("0.183.0"), row("0.182.0"))
    world = World([{CASE: NO_STOP}] * 2, {CASE: GOOD})
    (new,) = appended(record, world.walk(begin(record)))
    assert world.steps == ["run candidate", "run 0.182.0", "repeat candidate"]
    assert new.prior == NoPrior()
    assert new.result == Concluded(Regressed((STOP_RUN,), (), NO_STOP_SCOPE), Ran())
    failing = World([{CASE: NO_STOP}], {CASE: NO_STOP}).walk(begin(record))
    assert only_withheld(failing) == {CASE: Reason.CONTROL_DIFFERED}


def test_a_case_that_differs_only_in_the_repeat_gets_its_control_too() -> None:
    """The twin made the candidate run again, and its control is another version."""
    record = grown(row("0.180.0"), twin_of("0.179.0"))
    world = World([{CASE: GOOD, "twin": NO_STOP}, {CASE: NO_STOP, "twin": NO_STOP}], FINE)
    rows = appended(record, world.walk(begin(record, (SIDE, TWIN))))
    assert world.steps[2:] == ["run 0.179.0", "repeat candidate", "run 0.180.0"]
    assert rows[0].result == Concluded(Unstable((STOP_RUN,), (), NO_STOP_SCOPE), Ran())


def test_a_case_without_a_control_does_not_stop_the_other_one() -> None:
    world = World([{CASE: NO_STOP, "twin": NO_STOP}] * 2, FINE)
    end = world.walk(begin(PRIOR, (SIDE, TWIN)))
    kept, without = appended(PRIOR, end)
    assert isinstance(kept.result, Concluded)
    assert (without.subject.case, without.result) == ("twin", Withheld(Reason.NO_CONTROL))
    assert isinstance(end, Publish)
    assert end.withheld == {"twin": Reason.NO_CONTROL}


@pytest.mark.parametrize(
    ("recorded", "fitting"),
    [
        (Unstable((STOP_RUN,), (), NO_STOP_SCOPE), [GOOD, NO_STOP, NO_START, saw(), HUNG]),
        (TWO_WAYS, [NO_STOP, NO_START, HUNG]),
    ],
)
def test_a_recorded_outcome_of_two_runs_has_room_for_each_of_them(
    recorded: Unstable | Regressed, fitting: list[Conclusion]
) -> None:
    record = grown(replace(row("0.181.0", recorded), artifact=NEW))
    assert begin(record) == NothingNew()
    for seen in (GOOD, NO_STOP, NO_START, saw(), HUNG):
        end = World([{CASE: seen, "twin": GOOD}]).walk(begin(record, (SIDE, TWIN)))
        assert isinstance(end, Publish)
        assert end.withheld == ({} if seen in fitting else {CASE: Reason.RECORD_CONTRADICTED})


def test_a_settled_case_rejects_a_candidate_with_other_files() -> None:
    """Also when the first row of the version has no key."""
    unknown = replace(row("0.181.0"), artifact=LOST)
    for record in (grown(row("0.181.0")), grown(unknown, row("0.181.0"))):
        assert code(lambda record=record: begin(record)) == "ARTIFACT_CONFLICT"
        end = begin(record, (SIDE, TWIN))
        assert only_withheld(end) == {"twin": Reason.FILES_CHANGED}
        assert len(appended(record, end)) == 1
        assert begin(record, artifact=OLD) == begin(record, artifact=LOST) == NothingNew()
    assert begin(grown(unknown)) == NothingNew()


def test_a_copy_for_another_case_of_changed_files_is_withheld_too() -> None:
    """The twin would be a copy of `0.180.0`, which has the new files."""
    record = grown(replace(twin_of("0.180.0"), artifact=NEW), row("0.181.0"))
    assert only_withheld(begin(record, (SIDE, TWIN))) == {"twin": Reason.FILES_CHANGED}


def test_a_known_binary_that_gets_no_row_is_named() -> None:
    """The twin would have its row without a run, but the record is in doubt."""
    record = grown(row("0.180.0"), replace(twin_of("0.179.0"), artifact=NEW))
    end = World([FINE], stored=Observation(())).walk(begin(record, (SIDE, TWIN)))
    assert only_withheld(end) == {
        CASE: Reason.PRIOR_OUTPUT_WRONG,
        "twin": Reason.OTHER_CASE_IN_DOUBT,
    }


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
    assert only_withheld(end) == {CASE: Reason.PRIOR_OUTPUT_WRONG}


def test_a_stored_output_that_is_not_there_yields_no_row() -> None:
    step = begin(PRIOR)
    assert isinstance(step, RunCandidate)
    step = step.then(report("0.181.0", NEW, {CASE: GOOD}))
    assert isinstance(step, ReadOutputs)
    assert only_withheld(step.then([])) == {CASE: Reason.PRIOR_OUTPUT_MISSING}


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
    """The control of a known binary is the version that ran. Only then is the record in doubt."""
    record = grown(replace(row(version), artifact=NEW))
    lost: list[Mapping[str, Conclusion]] = [{CASE: NO_STOP, "twin": GOOD}]
    world = World(lost, FINE, control_files=NEW)
    end = world.walk(begin(record, (SIDE, TWIN)))
    assert isinstance(end, Publish)
    assert end.withheld == {CASE: Reason.RECORD_CONTRADICTED}
    assert world.steps[1:] == ([] if version == "0.181.0" else ["run 0.180.0"])
    rows = appended(record, end)
    assert {r.subject.case: type(r.result) for r in rows} == {CASE: Withheld, "twin": Concluded}
    hung = World([{CASE: HUNG, "twin": GOOD}]).walk(begin(record, (SIDE, TWIN)))
    assert isinstance(hung, Publish)
    assert hung.withheld == {}


def test_a_changed_runner_is_no_contradiction_of_the_record() -> None:
    record = grown(replace(row("0.180.0"), artifact=NEW))
    lost: dict[str, Conclusion] = {CASE: NO_STOP, "twin": GOOD}
    end = World([lost], lost, control_files=NEW).walk(begin(record, (SIDE, TWIN)))
    assert only_withheld(end) == {
        CASE: Reason.CONTROL_DIFFERED,
        "twin": Reason.OTHER_CASE_IN_DOUBT,
    }


def test_a_contradiction_without_a_key_stops_the_copy_of_the_version() -> None:
    """The install that contradicted had no key, and the outcome it contradicted has one."""
    record = grown(replace(row("0.181.0"), artifact=NEW))
    step = begin(record, (SIDE, TWIN), LOST)
    assert isinstance(step, RunCandidate)
    end = step.then(report("0.181.0", LOST, {CASE: NO_STOP, "twin": GOOD}))
    record = grown(*record.rows, *appended(record, end))
    (new,) = appended(record, start(record, LATER_CANDIDATE, (SIDE,), JOB))
    assert new.result == Withheld(Reason.RECORD_CONTRADICTED)


def test_a_second_start_of_a_contradicted_binary_changes_nothing() -> None:
    gone = Withheld(Reason.RECORD_CONTRADICTED)
    record = grown(
        replace(row("0.180.0"), artifact=NEW),
        replace(row("0.181.0"), artifact=NEW, result=gone),
    )
    rows = appended(record, start(record, LATER_CANDIDATE, (SIDE,), JOB))
    assert [each.result for each in rows] == [gone]
    assert start(grown(*record.rows, *rows), LATER_CANDIDATE, (SIDE,), JOB) == NothingNew()


def test_a_contradiction_keeps_the_regression_that_it_doubts() -> None:
    """`0.181.0` has the binary of a known regression and no result of its own."""
    lost = Regressed((STOP_RUN,), (), NO_STOP_SCOPE)
    regressed = replace(row("0.180.0", lost), artifact=NEW)
    subject = replace(row("0.178.0").subject, case="other")
    elsewhere = replace(row("0.178.0"), subject=subject, artifact=NEW)
    record = grown(row("0.179.0"), elsewhere, regressed)
    end = World([FINE], FINE).walk(begin(record, (SIDE, TWIN)))
    (gone,) = (r for r in appended(record, end) if r.subject.case == CASE)
    assert gone.result == Withheld(Reason.RECORD_CONTRADICTED)
    after = grown(*record.rows, *end.recorded.rows) if isinstance(end, Publish) else record
    for version in ("0.180.0", "0.181.0"):
        found = current_row(after, row(version).subject)
        assert found == Contradicted(regressed, gone)


def test_a_contradicted_version_is_no_prior_and_no_control() -> None:
    """Nor is a copy of it. `0.179.0` is another binary, so it still is both."""
    copy = replace(
        row("0.180.1"),
        artifact=NEW,
        result=Concluded(Confirmed(), SameArtifact(Version("0.180.0"))),
    )
    gone = replace(row("0.181.0"), artifact=NEW, result=Withheld(Reason.RECORD_CONTRADICTED))
    record = grown(row("0.179.0"), replace(row("0.180.0"), artifact=NEW), copy, gone)
    step = start(record, replace(LATER_CANDIDATE, artifact=files(TWO)), (SIDE,), JOB)
    assert isinstance(step, RunCandidate)
    step = step.then(report("0.182.0", files(TWO), {CASE: NO_STOP}))
    assert isinstance(step, ReadOutputs)
    assert [each.version for each in step.subjects] == [Version("0.179.0")]
    step = step.then([StoredOutput(each, (EXPECTED,)) for each in step.subjects])
    assert isinstance(step, RunControl)
    assert step.version == Version("0.179.0")


def test_a_settled_case_names_the_control_that_failed() -> None:
    """The record keeps the result of the case. Without its row, no row would say what happened."""
    record = grown(row("0.180.0"), replace(row("0.181.0"), artifact=NEW))
    lost: dict[str, Conclusion] = {CASE: NO_STOP, "twin": GOOD}
    end = World([lost], lost).walk(begin(record, (SIDE, TWIN)))
    assert only_withheld(end) == {
        CASE: Reason.CONTROL_DIFFERED,
        "twin": Reason.OTHER_CASE_IN_DOUBT,
    }
    after = Record(9, (*record.rows, *appended(record, end)))
    assert current_row(after, row("0.181.0").subject) == record.rows[1]


def test_a_contradiction_stops_the_copy_of_the_binary_for_ever() -> None:
    """Day one contradicts `CASE` and settles the twin. Nothing is open on day two."""
    record = grown(replace(row("0.180.0"), artifact=NEW))
    first = World([{CASE: NO_STOP, "twin": GOOD}], FINE, control_files=NEW)
    record = grown(*record.rows, *appended(record, first.walk(begin(record, (SIDE, TWIN)))))
    assert begin(record, (SIDE, TWIN)) == NothingNew()
    found = candidates(record, LISTING, [SIDE, TWIN], LATER)
    assert found.contradicted == (replace(row("0.181.0").subject),)
    assert Excluded(Version("0.181.0"), Exclusion.CONTRADICTED) in found.excluded
    later = replace(CANDIDATE, release=replace(CANDIDATE.release, version=Version("0.182.0")))
    (new,) = appended(record, start(record, later, (SIDE,), JOB))
    assert new.result == Withheld(Reason.RECORD_CONTRADICTED)
    other = World([{CASE: GOOD}])
    step = begin(record, (replace(SIDE, basis=OTHER_BASIS),))
    (fresh,) = appended(record, other.walk(step))
    assert fresh.result == Concluded(Confirmed(), Ran())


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
    for one, two, three, four, control in product(OUTCOMES, repeat=5):
        runs = [{CASE: one, "twin": two}, {CASE: three, "twin": four}]
        end = World(runs, {CASE: control, "twin": control}).walk(begin(PRIOR, (SIDE, TWIN)))
        ends += 1
        rows = appended(PRIOR, end)
        assert [r.subject.case for r in rows] == [CASE, "twin"]
        assert isinstance(end, Publish)
        gone = {r.subject.case for r in rows if isinstance(r.result, Withheld)}
        assert gone == set(end.withheld)
    assert ends == 4**5


DAY = "2026-12-{:02}T00:00:00.000Z"
RELEASES = [f"0.18{at}.0" for at in range(1, 7)]
"""The oldest first. Each one is another binary."""
LISTING = read_listing(
    LiveHost.CODEX,
    Pin("@openai/codex", Version("0.177.0")),
    dumps(
        {
            "name": "@openai/codex",
            "versions": {name: {} for name in ["0.177.0", *RELEASES]},
            "time": {name: DAY.format(at + 1) for at, name in enumerate(["0.177.0", *RELEASES])},
        }
    ),
)
LATER = Instant("2027-01-01T00:00:00Z")


def daily(
    record: Record, sides: tuple[Side, ...], does: Mapping[str, Mapping[str, Conclusion]]
) -> tuple[Record, list[list[str]]]:
    """Ten days of the job: the real chooser, walks, and `append`. Each host does the same always."""
    days: list[list[str]] = []
    for day in range(1, 11):
        chosen = candidates(record, LISTING, sides, LATER).chosen
        days.append([each.version.text for each in chosen])
        job = replace(JOB, ran_at=Instant(f"2027-01-{day:02}T00:00:00Z"))
        record = judge_all(record, chosen, sides, job, Hosts(does)).record
    return record, days


@dataclass
class Hosts:
    """Each release does the same on every day."""

    does: Mapping[str, Mapping[str, Conclusion]]
    key: Callable[[Version], Artifact] = field(default_factory=lambda: binary)
    published: list[Subject] = field(default_factory=list[Subject])
    """The outputs that a walk asked for, because this job did not make them."""

    def install(self, release: Published) -> Artifact:
        return self.key(release.version)

    def run(self, host: LiveHost, version: Version) -> HostReport:
        assert host is LiveHost.CODEX
        return report(version.text, self.key(version), self.does[version.text])

    def read(self, subject: Subject) -> tuple[StoredOutput, ...]:
        self.published.append(subject)
        return (StoredOutput(subject, (EXPECTED,)),)


def test_a_candidate_starts_from_the_rows_of_the_one_before_it() -> None:
    """Both have the binary of `0.180.0`. The first one contradicts it, so the second copies nothing."""
    record = grown(replace(row("0.180.0"), artifact=NEW))
    lost: dict[str, Conclusion] = {CASE: NO_STOP, "twin": GOOD}
    does = {"0.180.0": FINE, "0.181.0": lost, "0.182.0": lost}
    pair = [each for each in LISTING.releases if each.version.text in ("0.181.0", "0.182.0")]
    end = judge_all(record, pair, (SIDE, TWIN), JOB, Hosts(does, lambda _: NEW))
    assert end.record.rows == (*record.rows, *end.recorded.rows)
    assert [(r.subject.version.text, r.subject.case) for r in end.withheld] == [
        ("0.181.0", CASE),
        ("0.182.0", CASE),
    ]
    assert judge_all(end.record, pair, (SIDE, TWIN), JOB, Hosts(does, lambda _: NEW)) == Judged(
        end.record, Recorded((), ())
    )


def test_a_prior_of_the_same_job_has_its_output_there() -> None:
    hosts = Hosts({name: {CASE: GOOD} for name in RELEASES})
    end = judge_all(EMPTY, LISTING.releases[1:3], (SIDE,), JOB, hosts)
    assert end.recorded.rows[1].prior == PriorVersion(Version(RELEASES[0]))
    assert hosts.published == []
    _ = judge_all(end.record, LISTING.releases[3:4], (SIDE,), JOB, hosts)
    assert hosts.published == [end.recorded.rows[1].subject]


def binary(version: Version) -> Artifact:
    return files(binary_digest(version.text))


def binary_digest(name: str) -> FileDigest:
    return FileDigest(f"sha256:{RELEASES.index(name):064}")


def tries_of(days: list[list[str]]) -> dict[str, int]:
    return {name: sum(name in day for day in days) for name in RELEASES}


def test_five_releases_without_a_control_do_not_keep_out_the_sixth() -> None:
    """The sixth matches and is the control that the others lacked, so each gets its result."""
    does = {name: {CASE: NO_STOP} for name in RELEASES[:5]} | {RELEASES[5]: {CASE: GOOD}}
    record, days = daily(EMPTY, (SIDE,), does)
    assert RELEASES[5] not in days[0]
    assert days[1][0] == RELEASES[5]
    assert max(tries_of(days).values()) <= 3
    assert days[3:] == [[]] * 7
    for name in RELEASES:
        last = current_row(record, row(name).subject)
        assert isinstance(last, Row)
        assert isinstance(last.result, Concluded)


def test_five_releases_with_other_files_do_not_keep_out_the_sixth() -> None:
    """The driver digests other files now, so no key is the one in the record. The twin is new."""
    settled = [
        replace(row(name), artifact=files(ONE, binary_digest(name))) for name in RELEASES[:5]
    ]
    record, days = daily(grown(*settled), (SIDE, TWIN), dict.fromkeys(RELEASES, FINE))
    assert days[1][0] == RELEASES[5]
    assert tries_of(days) == dict.fromkeys(RELEASES[:5], 3) | {RELEASES[5]: 1}
    for old in settled:
        twin = replace(old.subject, case="twin", basis=OTHER_BASIS)
        assert [r.result for r in rows_of(record, twin)] == [Withheld(Reason.FILES_CHANGED)] * 3
        assert rows_of(record, old.subject) == (old,)


@pytest.mark.parametrize("seen", [NO_STOP, HUNG], ids=["no control", "no result"])
def test_six_releases_without_a_result_have_three_tries_each(seen: Conclusion) -> None:
    _, days = daily(EMPTY, (SIDE,), {name: {CASE: seen} for name in RELEASES})
    assert tries_of(days) == dict.fromkeys(RELEASES, 3)


def test_a_failing_control_counts_as_a_try() -> None:
    """The runner changed, so the prior fails too, and no release is at fault."""
    lost: dict[str, Conclusion] = {CASE: NO_STOP}
    record = grown(replace(row(RELEASES[0]), artifact=binary(Version(RELEASES[0]))))
    _, days = daily(record, (SIDE,), dict.fromkeys(RELEASES, lost))
    assert tries_of(days) == dict.fromkeys(RELEASES, 3) | {RELEASES[0]: 0}


def test_a_case_without_a_control_does_not_lift_the_limit_of_another_one() -> None:
    both: dict[str, Conclusion] = {CASE: NO_STOP, "twin": HUNG}
    _, days = daily(EMPTY, (SIDE, TWIN), dict.fromkeys(RELEASES, both))
    assert tries_of(days) == dict.fromkeys(RELEASES, 3)


def test_a_control_that_appears_gives_three_more_tries() -> None:
    """After three days without one, no version is left. Then a person starts one that matches."""
    does = {name: {CASE: NO_STOP} for name in RELEASES}
    record, days = daily(EMPTY, (SIDE,), does)
    assert days[-1] == []
    control = replace(row("0.190.0"), artifact=files(TWO))
    found = candidates(grown(*record.rows, control), LISTING, [SIDE], LATER)
    assert [each.version.text for each in found.chosen] == RELEASES[:5]
