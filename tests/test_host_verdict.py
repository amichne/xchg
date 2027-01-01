"""What the record says about one exact version of a host and what a tree uses."""

from __future__ import annotations

from dataclasses import replace
from itertools import combinations, cycle, permutations, product
from typing import TYPE_CHECKING, TypeAliasType, get_args

import pytest

from xchg.discovery import HostName
from xchg.hookbinding import Event
from xchg.hostrecord import (
    ActionsRun,
    Basis,
    Commit,
    Concluded,
    Conclusive,
    Confirmed,
    Difference,
    EventFeature,
    Executable,
    FileDigest,
    Gap,
    Grown,
    Identified,
    Inconclusive,
    Instant,
    LiveHost,
    NoIntegrity,
    NoPrior,
    Package,
    PlaceFeature,
    Provider,
    Ran,
    Record,
    Regressed,
    Result,
    Row,
    Run,
    SameArtifact,
    StopCode,
    Subject,
    Unidentified,
    Unstable,
    Version,
    Withheld,
    WithheldReason,
    append,
    event_feature,
)
from xchg.hostverdict import (
    Bases,
    CaseBasis,
    ContradictedCase,
    FilePlace,
    FileState,
    Frame,
    Held,
    Hit,
    Hook,
    HookFile,
    HostRegressed,
    Layout,
    ManifestHooks,
    NoFrame,
    Reason,
    Regression,
    Unproven,
    UnstableCase,
    Unverified,
    Used,
    Validated,
    Verdict,
    WithheldCase,
    encode_verdict,
    judge,
)
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from xchg.jsonvalue import Json, JsonObject

START, _, TOOL, STOP = EventFeature
PLACE = PlaceFeature.HOOKS_MANIFEST_FILE
NOW, OLD = (Basis("sha256:" + digit * 64) for digit in "ab")
VERSION = Version("0.181.0")
NO_STOP = Regressed((Run(Event.STOP, "stop"),), (), frozenset({STOP}))
NO_START = Regressed((Run(Event.SESSION_START, "start"),), (), frozenset({START}))
TIMED_OUT = Inconclusive(StopCode.TIMED_OUT)
LOST_STOP = Unstable((Run(Event.STOP, "stop"),), (), frozenset({STOP}))
CONTRADICTED = Withheld(WithheldReason.RECORD_CONTRADICTED)
BOTH, ONLY_START = "both", "only-start"


def proves(host: LiveHost, case: str, *features: PlaceFeature | EventFeature) -> CaseBasis:
    """A case with one hook for each event, at all of these places."""
    return CaseBasis(host, case, NOW, FRAME, hooks_of(features))


def hooks_of(features: Iterable[PlaceFeature | EventFeature]) -> frozenset[Hook]:
    listed = tuple(features)
    places = frozenset(each for each in listed if isinstance(each, PlaceFeature))
    return frozenset(
        Hook(EVENTS[each], places, LAYOUT, FORM)
        for each in listed
        if isinstance(each, EventFeature)
    )


FORM, OTHER_FORM = (FileDigest("sha256:" + digit * 64) for digit in "ef")
FRAME = Frame(FORM, FORM, FORM, FORM, FORM)
LAYOUT = Layout(ManifestHooks.ONE_PATH, (HookFile(FilePlace.ELSEWHERE, FileState.LOADED),))
EVENTS = {event_feature(event): event for event in Event}
BASES = Bases(
    (
        proves(LiveHost.CLAUDE, "other", PLACE, START),
        proves(LiveHost.CODEX, BOTH, PLACE, START, STOP),
        proves(LiveHost.CODEX, ONLY_START, PLACE, START),
        proves(LiveHost.COPILOT, "other", PLACE, START),
    )
)
type Outcome = Confirmed | Regressed | Unstable | Inconclusive | Withheld


def uses(*parts: PlaceFeature | EventFeature | Unproven, host: HostName = HostName.CODEX) -> Used:
    unproven = frozenset(part for part in parts if isinstance(part, Unproven))
    places = frozenset(part for part in parts if isinstance(part, PlaceFeature))
    features = [part for part in parts if not isinstance(part, Unproven)]
    return Used(host, hooks_of(features), places, FRAME, unproven)


def row(
    case: str, outcome: Outcome, version: Version = VERSION, basis: Basis = NOW, binary: str = "1"
) -> Row:
    return Row(
        Subject(LiveHost.CODEX, version, case, basis),
        Identified(
            (Package("@openai/codex", NoIntegrity()),),
            (Executable("bin/codex", FileDigest("sha256:" + binary * 64)),),
        ),
        Commit("0" * 40),
        Provider.RESPONSES,
        Instant("2027-01-02T03:04:05Z"),
        ActionsRun("https://github.com/o/r/actions/runs/1"),
        NoPrior(),
        outcome if isinstance(outcome, Inconclusive | Withheld) else Concluded(outcome, Ran()),
    )


def hit(seen: Row, *features: PlaceFeature | EventFeature) -> Hit:
    assert isinstance(seen.result, Concluded)
    assert isinstance(seen.result.outcome, Regressed)
    return Hit(Regression(seen, seen.result.outcome), frozenset(features))


def record(*rows: Row) -> Record:
    empty = Record(0, ())
    if not rows:
        return empty
    grown = append(empty, rows)
    assert isinstance(grown, Grown)
    return grown.record


def found(known: Record, used: Used, version: Version = VERSION) -> Verdict:
    answer = judge(known, BASES, version, used)
    assert (answer.host, answer.version) == (used.host, version)
    return answer.verdict


def reasons(known: Record, used: Used, version: Version = VERSION) -> tuple[Reason, ...]:
    answer = found(known, used, version)
    assert isinstance(answer, Unverified), answer
    return answer.reasons


def test_a_stop_regression_leaves_a_tree_that_uses_only_session_start() -> None:
    lost = row(BOTH, NO_STOP)
    known = record(lost, row(ONLY_START, Confirmed()))
    assert found(known, uses(PLACE, START)) == Validated()
    assert found(known, uses(PLACE, STOP)) == HostRegressed((hit(lost, STOP),))


def test_a_regression_carries_each_row_and_the_features_in_common() -> None:
    wide = replace(NO_STOP, scope=frozenset({STOP, PLACE, TOOL}))
    first, second = row(BOTH, wide), row(ONLY_START, NO_START)
    assert found(record(second, first), uses(PLACE, START, STOP, Unproven.SKILL)) == HostRegressed(
        (hit(first, PLACE, STOP), hit(second, START))
    )


def shown(known: Record, used: Used) -> JsonObject:
    """The answer as an outcome has it, without the host and the version."""
    answer = encode_verdict(judge(known, BASES, VERSION, used))
    return {key: value for key, value in answer.items() if key not in {"host", "version"}}


RUN = "https://github.com/o/r/actions/runs/1"
NO_STOP_JSON: JsonObject = {"missing": [{"event": "STOP", "marker": "stop"}], "unexpected": []}


def test_an_unstable_version_is_unverified_with_the_features_of_its_row() -> None:
    known = record(row(BOTH, LOST_STOP), row(ONLY_START, Confirmed()))
    assert shown(known, uses(PLACE, STOP)) == {
        "type": "UNVERIFIED",
        "reasons": ["UNSTABLE"],
        "unproven": [],
        "doubts": [
            {
                "type": "UNSTABLE",
                "case": BOTH,
                "features": ["HOOK_EVENT_STOP"],
                **NO_STOP_JSON,
                "version": VERSION.text,
                "run": RUN,
            }
        ],
    }
    assert found(known, uses(PLACE, START)) == Validated()


def test_a_regression_shows_the_features_and_the_difference_of_both_runs() -> None:
    lost = Difference((Run(Event.SESSION_START, "start"),), ())
    two = replace(NO_STOP, scope=frozenset({START, STOP}), other=lost)
    assert isinstance(two.other, Difference)
    first: JsonObject = {
        "missing": [{"event": "SESSION_START", "marker": "start"}],
        "unexpected": [],
    }
    assert shown(record(row(BOTH, two)), uses(PLACE, START, STOP)) == {
        "type": "REGRESSED",
        "regressions": [
            {
                "case": BOTH,
                "features": ["HOOK_EVENT_SESSION_START", "HOOK_EVENT_STOP"],
                **first,
                "other": {"type": "DIFFERENCE", **NO_STOP_JSON},
                "version": VERSION.text,
                "run": RUN,
            }
        ],
    }


@pytest.mark.parametrize("why", [each for each in WithheldReason if Withheld(each) != CONTRADICTED])
def test_a_withheld_row_is_unverified_with_its_reason(why: WithheldReason) -> None:
    withheld = row(BOTH, Withheld(why))
    expected: JsonObject = {
        "type": "UNVERIFIED",
        "reasons": ["WITHHELD"],
        "unproven": [],
        "doubts": [
            {
                "type": "WITHHELD",
                "case": BOTH,
                "reason": why.value,
                "version": "0.181.0",
                "run": RUN,
            }
        ],
    }
    assert shown(record(withheld), uses(PLACE, STOP)) == expected
    # Another confirmed case for the same tree does not outweigh it.
    beside = record(withheld, row(ONLY_START, Confirmed()))
    assert shown(beside, uses(PLACE, START)) == expected
    # `current_row` takes the conclusive row, in either order.
    for rows in ((row(BOTH, Confirmed()), withheld), (withheld, row(BOTH, Confirmed()))):
        assert found(record(*rows), uses(PLACE, STOP)) == Validated()
    lost = row(BOTH, NO_STOP)
    assert found(record(lost, withheld), uses(PLACE, STOP)) == HostRegressed((hit(lost, STOP),))


def test_a_contradiction_clears_no_regression_and_confirms_nothing() -> None:
    lost, by = row(BOTH, NO_STOP), row(BOTH, CONTRADICTED)
    assert found(record(lost, by), uses(PLACE, STOP)) == HostRegressed((hit(lost, STOP),))

    def doubt(held: str, version: str = VERSION.text) -> JsonObject:
        by: JsonObject = {"version": version, "run": RUN}
        return {"type": "CONTRADICTED", "case": BOTH, "held": held, "by": by}

    def unverified(*doubts: JsonObject) -> JsonObject:
        kinds = {str(each["type"]) for each in doubts}
        why: list[Json] = [reason.value for reason in Reason if reason.value in kinds]
        return {"type": "UNVERIFIED", "reasons": why, "unproven": [], "doubts": [*doubts]}

    fine, other = row(BOTH, Confirmed()), row(ONLY_START, Confirmed())
    assert shown(record(fine, by), uses(PLACE, STOP)) == unverified(doubt("CONFIRMED"))
    assert shown(record(fine, by, other), uses(PLACE, START)) == unverified(doubt("CONFIRMED"))
    assert shown(record(by), uses(PLACE, STOP)) == unverified(doubt("NONE"))
    # A run of another version with the same binary puts this one in doubt too.
    later = replace(by, subject=replace(by.subject, version=Version("0.182.0")))
    assert shown(record(fine, later), uses(PLACE, STOP)) == unverified(
        doubt("CONFIRMED", "0.182.0")
    )
    # What the other states say stays in the answer.
    elsewhere = found(record(lost, by), uses(PLACE, START))
    assert isinstance(elsewhere, Unverified)
    assert elsewhere.reasons == (
        Reason.NOT_RUN,
        Reason.CONTRADICTED,
        Reason.REGRESSED_ELSEWHERE,
    )
    unstable = found(record(row(BOTH, LOST_STOP), by), uses(PLACE, STOP))
    assert isinstance(unstable, Unverified)
    assert unstable.reasons == (Reason.UNSTABLE, Reason.CONTRADICTED)


def test_a_regression_that_no_used_feature_meets_confirms_nothing() -> None:
    """The case is the only one that proves `STOP`, and its row is not `CONFIRMED`."""
    known = record(row(BOTH, NO_START), row(ONLY_START, Confirmed()))
    assert reasons(known, uses(PLACE, STOP)) == (Reason.REGRESSED_ELSEWHERE,)


def test_each_used_feature_needs_a_confirmed_case_at_this_version() -> None:
    known = record(row(ONLY_START, Confirmed()))
    assert found(known, uses(PLACE, START)) == Validated()
    assert reasons(known, uses(PLACE, START, STOP)) == (Reason.NOT_RUN,)


def test_one_confirmed_case_is_enough_for_a_feature() -> None:
    known = record(row(ONLY_START, Confirmed()), row(BOTH, TIMED_OUT))
    assert found(known, uses(PLACE, START)) == Validated()


def test_a_version_between_two_confirmed_ones_did_not_run() -> None:
    low, high = Version("0.180.0"), Version("0.182.0")
    known = record(
        *(row(case, Confirmed(), at) for at in (low, high) for case in (BOTH, ONLY_START))
    )
    used = uses(PLACE, START, STOP)
    assert reasons(known, used) == (Reason.NOT_RUN,)
    assert found(known, used, low) == found(known, used, high) == Validated()


def test_a_row_at_another_basis_counts_for_nothing() -> None:
    assert reasons(record(row(BOTH, Confirmed(), basis=OLD)), uses(PLACE, STOP)) == (
        Reason.STALE_BASIS,
    )
    assert reasons(record(row(BOTH, NO_STOP, basis=OLD)), uses(PLACE, STOP)) == (
        Reason.STALE_BASIS,
    )


def test_an_inconclusive_row_says_nothing_until_a_conclusive_one() -> None:
    assert reasons(record(row(BOTH, TIMED_OUT)), uses(PLACE, STOP)) == (Reason.INCONCLUSIVE,)
    known = record(row(BOTH, TIMED_OUT), row(BOTH, Confirmed()), row(BOTH, TIMED_OUT, basis=OLD))
    assert found(known, uses(PLACE, STOP)) == Validated()


@pytest.mark.parametrize("outcome", [Confirmed(), NO_STOP])
def test_a_row_of_the_same_binary_counts_as_its_outcome(outcome: Confirmed | Regressed) -> None:
    low = Version("0.180.0")
    ran = row(BOTH, outcome, low)
    same = replace(row(BOTH, outcome), result=Concluded(outcome, SameArtifact(low)))
    known = record(ran, same)
    answer = found(known, uses(PLACE, STOP))
    match outcome:
        case Confirmed():
            assert answer == Validated()
        case Regressed():
            assert answer == HostRegressed((hit(same, STOP),))


@pytest.mark.parametrize("host", [HostName.AMP, HostName.PI])
def test_a_host_without_a_driver_is_never_verified(host: HostName) -> None:
    known = record(row(BOTH, Confirmed()), row(ONLY_START, Confirmed()))
    assert reasons(known, uses(host=host)) == (Reason.NO_DRIVER,)
    answer = found(known, uses(Unproven.SKILL, host=host))
    assert answer == Unverified(
        (Reason.NO_DRIVER, Reason.UNPROVEN_FEATURES), frozenset({Unproven.SKILL})
    )


def test_a_row_of_another_host_does_not_count() -> None:
    known = record(row(BOTH, Confirmed()), row(ONLY_START, Confirmed()))
    assert reasons(known, uses(PLACE, START, host=HostName.CLAUDE)) == (Reason.NOT_RUN,)


def test_what_no_case_proves_keeps_a_confirmed_version_unverified() -> None:
    known = record(row(BOTH, Confirmed()), row(ONLY_START, Confirmed()))
    for part in (Unproven.SKILL, TOOL, PlaceFeature.HOOKS_DEFAULT_PLACE):
        assert found(known, uses(PLACE, START, part)) == Unverified(
            (Reason.UNPROVEN_FEATURES,), frozenset({part})
        )


def test_a_tree_without_a_hook_is_like_no_case() -> None:
    assert reasons(record(), uses()) == (Reason.NOT_RUN, Reason.UNPROVEN_FEATURES)
    assert reasons(record(), uses(Unproven.SKILL)) == (Reason.NOT_RUN, Reason.UNPROVEN_FEATURES)
    assert found(record(row(ONLY_START, Confirmed())), uses()) == Unverified(
        (Reason.UNPROVEN_FEATURES,), frozenset({Unproven.TREE_SHAPE})
    )


def test_every_reason_that_holds_comes_in_the_order_of_the_enum() -> None:
    others = (each for each in BASES.cases if each.host is not LiveHost.CODEX)
    names = ("absent", "stale", "silent")
    cases = (
        *(proves(LiveHost.CODEX, name, PLACE, STOP) for name in names),
        proves(LiveHost.CODEX, "no-start", PLACE, START, STOP),
    )
    bases = Bases((*others, *cases))
    known = record(
        row("silent", TIMED_OUT),
        row("stale", Confirmed(), basis=OLD),
        row("no-start", NO_START),
    )
    used = uses(PLACE, STOP, Unproven.MCP)
    answer = judge(known, bases, VERSION, used).verdict
    assert answer == Unverified(
        (
            Reason.NOT_RUN,
            Reason.STALE_BASIS,
            Reason.INCONCLUSIVE,
            Reason.REGRESSED_ELSEWHERE,
            Reason.UNPROVEN_FEATURES,
        ),
        frozenset({Unproven.MCP}),
    )


def test_two_hooks_that_prove_each_feature_prove_no_hook_that_needs_both() -> None:
    other = PlaceFeature.HOOKS_DEFAULT_PLACE
    each = (
        Hook(Event.STOP, frozenset({other}), LAYOUT, FORM),
        Hook(Event.SESSION_START, frozenset({PLACE}), LAYOUT, FORM),
    )
    for host in LiveHost:
        rest = (case for case in BASES.cases if case.host is not host)
        bases = Bases((*rest, CaseBasis(host, BOTH, NOW, FRAME, frozenset(each))))
        seen = row(BOTH, Confirmed())
        known = record(replace(seen, subject=replace(seen.subject, host=host)))
        name = HostName(host.value)
        for features in ((other, STOP), (PLACE, START)):
            used = uses(*features, host=name)
            assert judge(known, bases, VERSION, used).verdict == Validated()
        for features in ((PLACE, STOP), (other, START), (PLACE, other, STOP)):
            used = uses(*features, host=name)
            assert judge(known, bases, VERSION, used).verdict == Unverified(
                (Reason.UNPROVEN_FEATURES,), frozenset({Unproven.HOOK_COMBINATION})
            )


OTHER_LAYOUTS = [
    Layout(ManifestHooks.PATH_LIST, LAYOUT.files),
    Layout(ManifestHooks.ONE_PATH, (*LAYOUT.files, *LAYOUT.files)),
    *(
        Layout(ManifestHooks.ONE_PATH, (*LAYOUT.files, HookFile(FilePlace.HOOKS, state)))
        for state in FileState
    ),
]


@pytest.mark.parametrize("layout", OTHER_LAYOUTS)
def test_a_hook_in_another_layout_is_not_shown(layout: Layout) -> None:
    known = record(row(BOTH, Confirmed()), row(ONLY_START, Confirmed()))
    unshown = Unverified((Reason.UNPROVEN_FEATURES,), frozenset({Unproven.HOOK_COMBINATION}))
    (hook,) = hooks_of((PLACE, START))
    used = uses(PLACE, START)
    assert found(known, used) == Validated()
    assert found(known, replace(used, hooks=frozenset({replace(hook, layout=layout)}))) == unshown
    changed = replace(hook, form=OTHER_FORM)
    assert found(known, replace(used, hooks=frozenset({changed}))) == unshown


@pytest.mark.parametrize(
    ("part", "name"),
    [
        ("marketplace", Unproven.HOST_FIELD),
        ("entry", Unproven.HOST_FIELD),
        ("manifest", Unproven.HOST_FIELD),
        ("hooks", Unproven.HOOKS_VALUE),
        ("files", Unproven.TREE_SHAPE),
    ],
)
def test_a_frame_that_no_case_has_is_unproven(part: str, name: Unproven) -> None:
    known = record(row(BOTH, Confirmed()), row(ONLY_START, Confirmed()))
    other = Frame(**dict.fromkeys(Frame.__slots__, FORM) | {part: OTHER_FORM})
    answer = found(known, replace(uses(PLACE, START), frame=other))
    assert isinstance(answer, Unverified)
    assert answer.unproven == {name}


def test_the_parts_of_two_frames_are_no_frame() -> None:
    """And another number of plugins than one is no frame either, whatever its hooks are."""
    one, two = replace(FRAME, entry=OTHER_FORM), replace(FRAME, hooks=OTHER_FORM)
    shown = {BOTH: one, ONLY_START: two}
    cases = (replace(each, frame=shown.get(each.case, FRAME)) for each in BASES.cases)
    bases = Bases(tuple(cases))
    known = record(row(BOTH, Confirmed()), row(ONLY_START, Confirmed()))
    used = uses(PLACE, START)
    for frame in (one, two):
        answer = judge(known, bases, VERSION, replace(used, frame=frame))
        assert answer.verdict == Validated()
    for other in (FRAME, replace(one, hooks=OTHER_FORM), NoFrame.NO_FRAME):
        answer = judge(known, bases, VERSION, replace(used, frame=other)).verdict
        assert isinstance(answer, Unverified)
        assert answer.unproven == {Unproven.TREE_SHAPE}


def test_two_confirmed_cases_do_not_add_up_to_one_tree() -> None:
    others = (each for each in BASES.cases if each.host is not LiveHost.CODEX)
    ran = {BOTH: START, ONLY_START: STOP}
    bases = Bases(
        (*others, *(proves(LiveHost.CODEX, case, PLACE, each) for case, each in ran.items()))
    )
    known = record(row(BOTH, Confirmed()), row(ONLY_START, Confirmed()))
    for event in (START, STOP):
        assert judge(known, bases, VERSION, uses(PLACE, event)).verdict == Validated()
    assert judge(known, bases, VERSION, uses(PLACE, START, STOP)).verdict == Unverified(
        (Reason.UNPROVEN_FEATURES,), frozenset({Unproven.TREE_SHAPE})
    )


NO_CONTROL, CHANGED = (
    Withheld(WithheldReason.NO_CONTROL),
    Withheld(WithheldReason.FILES_CHANGED),
)
ATTEMPTS: dict[str, tuple[Basis, Outcome]] = {
    "stale": (OLD, Confirmed()),
    "confirmed": (NOW, Confirmed()),
    "no stop": (NOW, NO_STOP),
    "no start": (NOW, NO_START),
    "unstable stop": (NOW, LOST_STOP),
    "contradicted": (NOW, CONTRADICTED),
    "no control": (NOW, NO_CONTROL),
    "files changed": (NOW, CHANGED),
    "inconclusive": (NOW, TIMED_OUT),
}
CONCLUSIVE = {"confirmed", "no stop", "no start", "unstable stop"}
WITHHELD = {"no control", "files changed"}
type State = tuple[str, ...]
"""The rows of one case, in their order."""
STATES: list[State] = [
    (),
    *((each,) for each in ATTEMPTS),
    *(pair for pair in permutations(ATTEMPTS, 2) if not {*pair} <= CONCLUSIVE),
]
"""Two conclusive rows with two outcomes are in no record."""
USES = [
    *({PLACE, *some} for size in (1, 2) for some in combinations((START, STOP), size)),
]


def rows_in(case: str, state: State) -> list[Row]:
    return [row(case, ATTEMPTS[name][1], basis=ATTEMPTS[name][0]) for name in state]


def test_the_states_have_each_pair_in_both_orders() -> None:
    for one, other in (
        ("no control", "inconclusive"),
        ("unstable stop", "inconclusive"),
        ("contradicted", "inconclusive"),
        ("no control", "files changed"),
        ("no control", "confirmed"),
        ("no control", "no stop"),
    ):
        assert {(one, other), (other, one)} <= {*STATES}


@pytest.mark.parametrize("one", STATES, ids="+".join)
def test_the_verdict_is_total(one: State) -> None:
    """Every state of two cases, with every use. The law is written again, by the feature.

    It reads a state as a set, so no order of two rows counts.
    """
    shows = {BOTH: {PLACE, START, STOP}, ONLY_START: {PLACE, START}}
    for other, features, unproven in product(STATES, USES, [(), (Unproven.SKILL,)]):
        states = {BOTH: one, ONLY_START: other}
        now = [{*state} for state in states.values()]
        lost = {STOP for state in now if "no stop" in state}
        lost |= {START for state in now if "no start" in state}
        known = record(*(each for case, state in states.items() for each in rows_in(case, state)))
        answer = found(known, uses(*features, *unproven))
        confirmed = {
            case
            for case, state in states.items()
            if "confirmed" in state and "contradicted" not in state
        }
        shown = {feature for case in confirmed for feature in shows[case]}
        doubted = any(
            "contradicted" in state
            or (bool(state & WITHHELD) and not state & CONCLUSIVE)
            or ("unstable stop" in state and STOP in features)
            for state in now
        )
        match answer:
            case HostRegressed(hits):
                assert {each for met in hits for each in met.features} == features & lost != set()
            case Validated():
                assert features <= shown
                assert confirmed
                assert not unproven
                assert not doubted
                assert not features & lost
            case Unverified(why, parts):
                assert not features & lost
                assert doubted or unproven or not features <= shown or not confirmed
                assert why == tuple(reason for reason in Reason if reason in why)
                assert parts == set(unproven)


NO_ANSWER = {Reason.NOT_RUN, Reason.STALE_BASIS, Reason.INCONCLUSIVE}


def without_answer(verdict: Verdict) -> tuple[object, ...]:
    """A verdict besides the reasons that say that a case has no row with an answer."""
    match verdict:
        case HostRegressed() | Validated():
            return (verdict,)
        case Unverified(why, parts, doubts):
            return (tuple(each for each in why if each not in NO_ANSWER), parts, doubts)


LATER = Version("0.182.0")
type Rows = dict[str, State]
"""The rows of each case at one version. Each version here has the binary of the other one."""


def rows_of_version(states: Rows, version: Version = VERSION) -> list[Row]:
    return [
        row(case, outcome, version, basis)
        for case, state in states.items()
        for basis, outcome in (ATTEMPTS[name] for name in state)
    ]


def in_one_record(one: Rows, other: Rows) -> bool:
    """Whether the binary has one outcome for each case. Else a record takes only the first."""
    return all(len(CONCLUSIVE & {*one[case], *other[case]}) < 2 for case in one)


def shows_a_binary(states: Rows) -> bool:
    """Whether a row of the version, with any result, is at the basis that its case has now."""
    return any(ATTEMPTS[name][0] == NOW for state in states.values() for name in state)


@pytest.mark.parametrize("state", STATES, ids="+".join)
def test_a_run_without_a_result_changes_nothing_that_the_record_says(state: State) -> None:
    """At each place among the rows, also after the ones of another case and of another version with
    the same binary. Two exceptions. A case without any row of this basis gets another reason: a run
    at this basis makes `NOT_RUN` or `STALE_BASIS` an `INCONCLUSIVE`, and one at another basis makes
    `NOT_RUN` a `STALE_BASIS`. And the first run of a version shows its binary, see the next test."""
    beside = [(), ("confirmed",), ("no start",), ("no control",)]
    later: list[State] = [(), ("confirmed",), ("no stop",), ("contradicted",), ("inconclusive",)]
    later.append(("no control",))
    here = [ATTEMPTS[name][0] for name in state]
    codes = cycle(StopCode)
    for other, after_it, features in product(beside, later, USES):
        mine, others = {BOTH: state, ONLY_START: other}, {BOTH: after_it, ONLY_START: ()}
        if not in_one_record(mine, others):
            continue
        rows = [*rows_of_version(mine), *rows_of_version(others, LATER)]
        used = uses(*features)
        before = found(record(*rows), used)
        for basis, at in product((NOW, OLD), range(len(rows) + 1)):
            if basis == NOW and after_it and not shows_a_binary(mine):
                continue
            result = Inconclusive(next(codes))
            silent = replace(row(BOTH, result, basis=basis), run=ActionsRun(f"{RUN}2"))
            after = found(record(*rows[:at], silent, *rows[at:]), used)
            if NOW in here or (basis == OLD and OLD in here):
                assert after == before
                continue
            assert without_answer(after) == without_answer(before)
            if isinstance(after, Unverified) and isinstance(before, Unverified):
                old = Reason.STALE_BASIS if here else Reason.NOT_RUN
                new = Reason.INCONCLUSIVE if basis == NOW else Reason.STALE_BASIS
                changed = {*before.reasons} ^ {*after.reasons}
                # The other case can have the old reason too.
                assert changed <= {old, new}
                assert new in after.reasons or old not in before.reasons


def test_no_code_of_a_run_without_a_result_counts() -> None:
    for code in StopCode:
        silent = row(BOTH, Inconclusive(code))
        known = record(row(BOTH, NO_CONTROL), silent, row(ONLY_START, Confirmed()))
        assert reasons(known, uses(PLACE, START)) == (Reason.WITHHELD,)


def test_the_first_run_of_a_version_shows_its_binary() -> None:
    """It has no result, and what the record knows of the binary counts from then on."""
    lost = row(BOTH, NO_STOP, LATER)
    used = uses(PLACE, STOP)
    assert reasons(record(lost), used) == (Reason.NOT_RUN,)
    for case in (BOTH, ONLY_START):
        for silent in (TIMED_OUT, NO_CONTROL):
            assert found(record(lost, row(case, silent)), used) == HostRegressed((hit(lost, STOP),))
    # A row at another basis is no evidence, and neither is one with another binary.
    assert reasons(record(lost, row(BOTH, TIMED_OUT, basis=OLD)), used) == (Reason.STALE_BASIS,)
    assert reasons(record(lost, row(BOTH, TIMED_OUT, binary="2")), used) == (Reason.INCONCLUSIVE,)


SINGLE: list[State] = [(), *((each,) for each in ATTEMPTS)]


def bad(states: list[Rows]) -> set[str]:
    """What these versions say against their binary."""
    against = {"no stop", "no start", "unstable stop", "contradicted"}
    return {name for rows in states for state in rows.values() for name in state} & against


@pytest.mark.parametrize("here", SINGLE, ids=lambda state: "+".join(state) or "absent")
@pytest.mark.parametrize("there", SINGLE, ids=lambda state: "+".join(state) or "absent")
def test_what_counts_against_a_binary_counts_for_each_of_its_versions(
    here: State, there: State
) -> None:
    """Each state of two cases at two versions with one binary. A confirmed case counts only for the
    version that has the row."""
    shows = {BOTH: {PLACE, START, STOP}, ONLY_START: {PLACE, START}}
    for beside, beside_there in product(SINGLE, repeat=2):
        one, two = {BOTH: here, ONLY_START: beside}, {BOTH: there, ONLY_START: beside_there}
        if not in_one_record(one, two):
            continue
        rows = [rows_of_version(one), rows_of_version(two, LATER)]
        shared = shows_a_binary(one) and shows_a_binary(two)
        for features, (first, last) in product(USES, (rows, rows[::-1])):
            known = record(*first, *last)
            answers = [found(known, uses(*features), version) for version in (VERSION, LATER)]
            for answer, own, other in zip(answers, (one, two), (two, one), strict=True):
                seen = bad([own, other] if shared else [own])
                lost = {STOP} if "no stop" in seen else set[object]()
                lost |= {START} if "no start" in seen else set[object]()
                doubted = "contradicted" in seen or ("unstable stop" in seen and STOP in features)
                counted = [
                    {*own[case], *({*other[case]} - {"confirmed"} if shared else ())}
                    for case in shows
                ]
                doubted |= any(
                    bool(WITHHELD & state) and not CONCLUSIVE & state for state in counted
                )
                ran = any(
                    "confirmed" in state and features <= shows[case] for case, state in own.items()
                )
                match answer:
                    case HostRegressed(hits):
                        met = {each for one_hit in hits for each in one_hit.features}
                        assert met == features & lost != set()
                    case Validated():
                        assert ran
                        assert not doubted
                        assert not features & lost
                    case Unverified():
                        assert doubted or not ran
                        assert not features & lost
            if shared:
                lost_at = [
                    {each for met in answer.hits for each in met.features}
                    if isinstance(answer, HostRegressed)
                    else set[object]()
                    for answer in answers
                ]
                assert lost_at[0] == lost_at[1]


WIDE_LOST = replace(NO_STOP, scope=frozenset({STOP, PLACE}))
WIDE_UNSTABLE = replace(LOST_STOP, scope=frozenset({STOP, PLACE}))
RESULTS: list[Outcome] = [
    Confirmed(),
    *(NO_STOP, NO_START, WIDE_LOST),
    *(LOST_STOP, WIDE_UNSTABLE),
    *map(Withheld, WithheldReason),
    *map(Inconclusive, StopCode),
]
"""Every kind of a result. The next test holds it to the union of the record."""
NOT_CONFIRMED = [each for each in RESULTS if each != Confirmed()]
FEW = [NO_STOP, NO_START, WIDE_LOST, LOST_STOP, WIDE_UNSTABLE, CONTRADICTED, NO_CONTROL, TIMED_OUT]
"""One of each kind besides `CONFIRMED`, and each scope, for the pairs of two rows."""
VERSIONS = (Version("0.180.0"), VERSION, LATER)


def members(union: object) -> Iterator[object]:
    """Each class of a union. The outcome of a conclusive row stands for that row."""
    if union is Concluded:
        union = Conclusive
    if isinstance(union, TypeAliasType):
        for each in get_args(union.__value__) or (union.__value__,):
            yield from members(each)
    else:
        yield union


def test_the_generator_has_each_kind_of_a_result() -> None:
    """So a new kind, reason, or code fails here until the symmetry below covers it."""
    kinds = {*members(Result)}
    assert {type(each) for each in RESULTS} == kinds
    assert {type(each) for each in FEW} == kinds - {Confirmed}
    assert {each.reason for each in RESULTS if isinstance(each, Withheld)} == {*WithheldReason}
    assert {each.stop for each in RESULTS if isinstance(each, Inconclusive)} == {*StopCode}


type Extra = tuple[Version, str, Outcome]
type Answer = tuple[type[Verdict], frozenset[object]]


def answer_of(verdict: Verdict) -> Answer:
    """The type of a verdict, and the features of its hits."""
    match verdict:
        case HostRegressed(hits):
            return HostRegressed, frozenset(each for met in hits for each in met.features)
        case Validated() | Unverified():
            return type(verdict), frozenset()


def orders_of(blocks: list[list[Row]]) -> Iterable[Sequence[Row]]:
    """Every order of up to four rows, whatever their versions. Of more rows, the blocks of the versions
    forward and backward, and with a row of each half in turn. Of three versions, one way for each order of
    them, so that each version comes first by version and mixed."""
    if len(blocks[0]) <= 4:
        return permutations(blocks[0])
    half = (len(blocks[0]) + 1) // 2
    return [
        way[::step]
        for at, rows in enumerate(blocks)
        for taken, way in enumerate(
            (rows, [each for start in range(half) for each in rows[start::half]])
        )
        for step in (1, -1)
        if len(blocks) == 2 or (taken == at % 2 and (step == 1) == (at not in {2, 4}))
    ]


def one_answer(extras: tuple[Extra, ...], versions: tuple[Version, ...]) -> set[type[Verdict]]:
    """Assert the symmetry for these rows: each version has the same confirmed rows, or a run that shows
    its binary, and the other rows are at any version. Give the types that were there."""
    lost = {(case, type(each), each) for _, case, each in extras if is_outcome(each)}
    if len({case for case, _, _ in lost}) < len(lost):
        return set()  # The binary has two outcomes for one case, so no record holds both.
    seen: set[type[Verdict]] = set()
    for confirmed in ((), (ONLY_START,), (BOTH,), (BOTH, ONLY_START)):
        if {case for case, _, _ in lost} & {*confirmed}:
            continue
        blocks = [
            [
                each
                for version in order
                for each in (
                    *(row(case, Confirmed(), version) for case in confirmed),
                    *(() if confirmed else (row(ONLY_START, TIMED_OUT, version),)),
                    *(row(case, each, where) for where, case, each in extras if where == version),
                )
            ]
            for order in permutations(versions)
        ]
        known = [record(*rows) for rows in orders_of(blocks)]
        for features in USES:
            answers = {
                answer_of(found(one, uses(*features), each)) for one in known for each in versions
            }
            assert len(answers) == 1, (confirmed, features, extras, answers)
            seen |= {kind for kind, _ in answers}
    return seen


def is_outcome(result: Outcome) -> bool:
    return not isinstance(result, Inconclusive | Withheld)


@pytest.mark.parametrize("versions", [VERSIONS[:2], VERSIONS], ids=["two", "three"])
def test_one_row_of_any_kind_counts_alike_for_each_version_of_its_binary(
    versions: tuple[Version, ...],
) -> None:
    """Every result of the record besides `CONFIRMED`, which is mirrored because it counts only for the
    version of its row."""
    seen: set[type[Verdict]] = set()
    for version, case, result in product(versions, (BOTH, ONLY_START), NOT_CONFIRMED):
        seen |= one_answer(((version, case, result),), versions)
    assert seen == {HostRegressed, Validated, Unverified}


@pytest.mark.parametrize("first", FEW, ids=lambda each: type(each).__name__)
@pytest.mark.parametrize("versions", [VERSIONS[:2], VERSIONS], ids=["two", "three"])
def test_two_rows_count_alike_for_each_version_of_their_binary(
    versions: tuple[Version, ...], first: Outcome
) -> None:
    places = [*product(versions, (BOTH, ONLY_START))]
    for (one, case), (other, beside), second in product(places, places, FEW):
        if (one, case) != (other, beside) or first != second:
            _ = one_answer(((one, case, first), (other, beside, second)), versions)


@pytest.mark.parametrize("result", RESULTS, ids=lambda each: type(each).__name__)
def test_a_row_of_another_binary_changes_no_verdict(result: Outcome) -> None:
    """Of one that no row of the version has."""
    for mine, case, where in product(FEW, (BOTH, ONLY_START), (VERSIONS[0], LATER)):
        rows = [row(ONLY_START, Confirmed()), row(BOTH, mine)]
        foreign = row(case, result, where, binary="2")
        for features, at in product(USES, range(3)):
            used = uses(*features)
            known = record(*rows[:at], foreign, *rows[at:])
            assert found(known, used) == found(record(*rows), used)


def test_a_version_with_two_binaries_has_what_counts_against_either() -> None:
    fine, again = row(ONLY_START, Confirmed()), row(ONLY_START, TIMED_OUT, binary="2")
    places = [*product((BOTH, ONLY_START), FEW)]
    for (case, one), (beside, other), features in product(places, places, USES):
        if case == ONLY_START and is_outcome(one):
            continue  # Binary 1 is confirmed for that case.
        first = row(case, one, VERSIONS[0])
        second = row(beside, other, LATER, binary="2")
        used = uses(*features)
        alone = [answer_of(found(record(fine, again, each), used)) for each in (first, second)]
        kinds = [kind for kind, _ in alone]
        met = alone[0][1] | alone[1][1]
        for rows in permutations((fine, again, first, second)):
            kind, features_met = answer_of(found(record(*rows), used))
            assert features_met == met
            assert (kind is Validated) == (kinds == [Validated, Validated])
            assert (kind is HostRegressed) == (HostRegressed in kinds)


def test_a_withheld_row_counts_for_its_binary() -> None:
    fine = [row(ONLY_START, Confirmed(), version) for version in VERSIONS]
    withheld = row(BOTH, NO_CONTROL, LATER)
    used = uses(PLACE, START)
    for version in VERSIONS:
        answer = found(record(*fine, withheld), used, version)
        assert answer == Unverified(
            (Reason.WITHHELD,), frozenset(), (WithheldCase(withheld, NO_CONTROL.reason),)
        )


def test_by_design_a_confirmed_version_does_not_clear_a_withheld_one_of_its_binary() -> None:
    """A withheld row is a try without an answer, and that version is tried again. `CONFIRMED` proves only
    the version that has its row, where it stands before the withheld one."""
    fine = [row(ONLY_START, Confirmed(), version) for version in VERSIONS]
    for rows in permutations((row(BOTH, NO_CONTROL, LATER), row(BOTH, Confirmed()))):
        known = record(*fine, *rows)
        assert found(known, uses(PLACE, START)) == Validated()
        for version in (VERSIONS[0], LATER):
            assert reasons(known, uses(PLACE, START), version) == (Reason.WITHHELD,)


def test_the_longer_records_have_each_version_first_in_both_ways() -> None:
    """Forward and backward, and by version and mixed, do not hang on each other for two versions."""
    for versions in (VERSIONS[:2], VERSIONS):
        blocks = [
            [row(case, Confirmed(), each) for each in order for case in (BOTH, ONLY_START, "other")]
            for order in permutations(versions)
        ]
        orders = [[each.subject.version for each in order] for order in orders_of(blocks)]
        whole = [each for each in orders if each[0] == each[1]]
        mixed = [each for each in orders if each[0] != each[1]]
        for part in (whole, mixed):
            assert {each[0] for each in part} == {*versions}


def test_the_regression_of_another_binary_is_not_what_a_contradiction_holds() -> None:
    """Binary 1 contradicted the row of binary 2 at one version. So binary 1 is in doubt at each of its
    versions, and the regression stays with binary 2."""
    lost, by = row(BOTH, NO_STOP, LATER, binary="2"), row(BOTH, CONTRADICTED, LATER)
    for rows in permutations((lost, by, row(ONLY_START, Confirmed()))):
        for features in USES:
            answer = found(record(*rows), uses(*features))
            assert isinstance(answer, Unverified)
            assert answer.doubts == (ContradictedCase(Held.NONE, by),)
        assert found(record(*rows), uses(PLACE, STOP), LATER) == HostRegressed((hit(lost, STOP),))
        there = found(record(*rows), uses(PLACE, START), LATER)
        assert isinstance(there, Unverified)
        assert there.doubts == (
            ContradictedCase(Held.REGRESSED, by),
            ContradictedCase(Held.NONE, by),
        )


def test_two_binaries_can_be_withheld_for_one_case() -> None:
    first, second = row(BOTH, NO_CONTROL), row(BOTH, CHANGED, LATER, binary="2")
    again = row(ONLY_START, TIMED_OUT, binary="2")
    answer = found(record(first, again, second), uses(PLACE, START))
    assert isinstance(answer, Unverified)
    assert answer.doubts == (
        WithheldCase(first, NO_CONTROL.reason),
        WithheldCase(second, CHANGED.reason),
    )


def test_each_binary_of_a_version_counts() -> None:
    """A version that was published again has rows with two binaries. The record takes them for two
    cases, or for one case when at most one of them has an outcome."""
    lost = row(BOTH, replace(NO_STOP, scope=frozenset({STOP, PLACE})), LATER, binary="2")
    fine = row(ONLY_START, Confirmed())
    used = uses(PLACE, START)
    assert found(record(fine, lost), used) == Validated()
    for case, outcome in product((BOTH, ONLY_START), (TIMED_OUT, NO_CONTROL)):
        again = row(case, outcome, binary="2")
        assert found(record(fine, again, lost), used) == HostRegressed((hit(lost, PLACE),))
    # Each of the two lost something else in one case, so the answer has both rows.
    other = row(BOTH, replace(NO_START, scope=frozenset({START, PLACE})), Version("0.183.0"))
    again = row(ONLY_START, TIMED_OUT, binary="2")
    both = found(record(row(BOTH, TIMED_OUT), fine, lost, again, other), used)
    assert both == HostRegressed((hit(other, START, PLACE), hit(lost, PLACE)))


def test_an_artifact_without_a_key_is_no_binary_of_another_version() -> None:
    """The limit of the law: nothing tells that the two versions are the same file. In its own version,
    its conclusive row stands before a withheld one like any other."""
    no_key = Unidentified(Gap.EXECUTABLE_MISSING)
    for one, other in permutations((Confirmed(), NO_CONTROL)):
        mixed = record(replace(row(BOTH, one), artifact=no_key), row(BOTH, other))
        assert found(mixed, uses(PLACE, STOP)) == Validated()
    # The regression of a binary that the version shows too does not stand before its withheld row.
    mine = [
        replace(row(case, each), artifact=no_key)
        for case, each in ((ONLY_START, Confirmed()), (BOTH, NO_CONTROL))
    ]
    for shown in ((), (row(ONLY_START, TIMED_OUT),)):
        known = record(*mine, *shown, row(BOTH, NO_STOP, LATER))
        assert Reason.WITHHELD in reasons(known, uses(PLACE, START))
    for by in (row(BOTH, CONTRADICTED), replace(row(BOTH, CONTRADICTED), artifact=no_key)):
        known = record(by, row(BOTH, NO_CONTROL), row(ONLY_START, Confirmed()))
        assert reasons(known, uses(PLACE, START)) == (Reason.CONTRADICTED,)
    lost = row(BOTH, NO_STOP, LATER)
    for artifact in (no_key, lost.artifact):
        fine = replace(row(BOTH, Confirmed()), artifact=no_key)
        known = record(fine, replace(lost, artifact=artifact))
        assert found(known, uses(PLACE, STOP)) == Validated()


def test_an_answer_has_one_fact_of_a_binary_once() -> None:
    """Its own row goes before the one of another version."""
    mine, theirs = row(BOTH, NO_STOP), row(BOTH, NO_STOP, Version("0.180.0"))
    known = record(theirs, mine)
    assert found(known, uses(PLACE, STOP)) == HostRegressed((hit(mine, STOP),))
    unstable, first = row(BOTH, LOST_STOP), row(BOTH, LOST_STOP, Version("0.180.0"))
    answer = found(record(first, unstable), uses(PLACE, STOP))
    assert answer == Unverified(
        (Reason.UNSTABLE,), frozenset(), (UnstableCase(unstable, LOST_STOP),)
    )
    by = row(BOTH, CONTRADICTED)
    doubted = found(record(theirs, mine, by), uses(PLACE, START))
    assert isinstance(doubted, Unverified)
    assert doubted.doubts == (ContradictedCase(Held.REGRESSED, by),)


def test_of_two_withheld_rows_the_newest_stands() -> None:
    """The order of two rows of a case changes no other verdict."""
    for pair, features in product((each for each in STATES if len(each) == 2), USES):
        one, two = (
            found(record(*rows_in(BOTH, each), row(ONLY_START, Confirmed())), uses(*features))
            for each in (pair, pair[::-1])
        )
        if {*pair} != WITHHELD:
            assert one == two, pair
            continue
        for answer, state in ((one, pair), (two, pair[::-1])):
            assert isinstance(answer, Unverified)
            (doubt,) = answer.doubts
            assert isinstance(doubt, WithheldCase)
            assert doubt.row == rows_in(BOTH, state)[-1]


def test_a_version_with_only_a_contradiction_has_the_outcome_of_its_binary() -> None:
    """The record holds that outcome at another version. `NONE` is for a binary without one."""
    low = Version("0.180.0")
    by = row(BOTH, CONTRADICTED)
    lost = row(BOTH, NO_STOP, low)
    assert found(record(lost, by), uses(PLACE, STOP)) == HostRegressed((hit(lost, STOP),))
    other = replace(lost, artifact=row(BOTH, NO_STOP, low, binary="2").artifact)
    for known, held in (
        (record(row(BOTH, Confirmed(), low), by), Held.CONFIRMED),
        (record(row(BOTH, LOST_STOP, low), by), Held.UNSTABLE),
        (record(other, by), Held.NONE),
    ):
        answer = found(known, uses(PLACE, STOP))
        assert isinstance(answer, Unverified)
        assert ContradictedCase(held, by) in answer.doubts
    # A regression in no used feature stays in the answer, also beside a confirmed case.
    beside = found(record(lost, by, row(ONLY_START, Confirmed())), uses(PLACE, START))
    assert beside == Unverified(
        (Reason.CONTRADICTED, Reason.REGRESSED_ELSEWHERE),
        frozenset(),
        (ContradictedCase(Held.REGRESSED, by),),
    )


@pytest.mark.parametrize(
    "cases",
    [
        BASES.cases[1:],
        (*BASES.cases, replace(BASES.cases[0], basis=OLD)),
    ],
    ids=["a host without a case", "one case twice"],
)
def test_a_table_that_cannot_answer_rejects(cases: tuple[CaseBasis, ...]) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = Bases(cases)
    assert rejection.value.code == "INVALID_BASES"


@pytest.mark.parametrize(
    ("why", "parts"),
    [
        ((), frozenset[Unproven]()),
        ((Reason.UNPROVEN_FEATURES,), frozenset[Unproven]()),
        ((Reason.NOT_RUN,), frozenset({Unproven.SKILL})),
        ((Reason.INCONCLUSIVE, Reason.NOT_RUN), frozenset[Unproven]()),
        ((Reason.NOT_RUN, Reason.NOT_RUN), frozenset[Unproven]()),
    ],
)
def test_an_unverified_version_says_why(
    why: tuple[Reason, ...], parts: frozenset[Unproven]
) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = Unverified(why, parts)
    assert rejection.value.code == "INVALID_VERDICT"


def test_a_reason_about_a_doubt_names_the_case() -> None:
    doubt = WithheldCase(row(BOTH, Withheld(WithheldReason.NO_CONTROL)), WithheldReason.NO_CONTROL)
    for why, doubts in (
        ((Reason.WITHHELD,), ()),
        ((Reason.UNSTABLE,), (doubt,)),
        ((Reason.NOT_RUN,), (doubt,)),
    ):
        with pytest.raises(Rejected) as rejection:
            _ = Unverified(why, frozenset(), doubts)
        assert rejection.value.code == "INVALID_VERDICT"


def test_a_regression_names_a_row_and_a_feature() -> None:
    with pytest.raises(Rejected):
        _ = HostRegressed(())
    with pytest.raises(Rejected):
        _ = hit(row(BOTH, NO_STOP))
    with pytest.raises(Rejected):
        _ = hit(row(BOTH, NO_STOP), START)
