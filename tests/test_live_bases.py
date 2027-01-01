"""The table of the bases, which the runtime reads because it cannot run `xchglive`."""

from __future__ import annotations

import json
from dataclasses import replace
from itertools import combinations, product

import pytest
from support import ROOT
from test_host_verdict import record, row

from xchg.discovery import HostName
from xchg.hookbinding import Event
from xchg.hostrecord import (
    Confirmed,
    LiveHost,
    Observation,
    PlaceFeature,
    Record,
    Regressed,
    Row,
    Run,
    Version,
)
from xchg.hostverdict import (
    FilePlace,
    FileState,
    Frame,
    Hook,
    HookFile,
    HostRegressed,
    Layout,
    ManifestHooks,
    Reason,
    Unverified,
    Used,
    Validated,
    Verdict,
    judge,
)
from xchg.jsonvalue import Rejected, dumps
from xchglive.bases import bases_of, check_current, document
from xchglive.directory import Directory
from xchglive.livecase import load_cases
from xchglive.recording import read_sides
from xchglive.scope import scope_of

CASES = load_cases(Directory(ROOT / "conformance/live"))
START = Event.SESSION_START
DEFAULT, OWN = PlaceFeature.HOOKS_DEFAULT_PLACE, PlaceFeature.HOOKS_MANIFEST_FILE
NAMED, SNAKE = PlaceFeature.HOOKS_DEFAULT_PLACE_NAMED, PlaceFeature.HOOKS_SNAKE_CASE_EVENTS
CAMEL = PlaceFeature.HOOKS_CAMEL_CASE_EVENTS
FILE = ROOT / "conformance/live/bases.json"


def test_the_golden_table_of_the_bases_is_current(update: bool) -> None:  # noqa: FBT001
    if update:
        _ = FILE.write_bytes(document(CASES))
    check_current(FILE.read_bytes(), CASES)


def test_a_stale_table_names_its_command() -> None:
    first, *others = CASES
    renamed = (replace(first, name="renamed"), *others)
    for data in (document(renamed), document(CASES) + b"\n", b""):
        with pytest.raises(Rejected) as rejection:
            check_current(data, CASES)
        assert rejection.value.code == "STALE_BASES"
        assert "uv run pytest -k golden" in rejection.value.message


def test_a_table_that_is_stale_in_one_value_rejects() -> None:
    """Each basis, and each digest of each frame, holds its case to the tree that xchg writes now."""
    table = json.loads(document(CASES))
    other = "sha256:" + "0" * 64
    for each in table["cases"]:
        for fields, key in ((each, "basis"), *((each["frame"], part) for part in Frame.__slots__)):
            kept, fields[key] = fields[key], other
            with pytest.raises(Rejected) as rejection:
                check_current(dumps(table), CASES)
            assert rejection.value.code == "STALE_BASES"
            fields[key] = kept
    check_current(dumps(table), CASES)


def test_the_table_has_each_side_of_each_case() -> None:
    table = bases_of(CASES)
    sides = {(s.proof.host, s.case, s.basis) for case in CASES for s in read_sides(case)}
    assert {(each.host, each.case, each.basis) for each in table.cases} == sides
    assert len(table.cases) == len(sides)
    (own,) = (each for each in table.of(LiveHost.CLAUDE) if each.case == "copilot-camel-case-event")
    assert {(hook.event, hook.places, hook.layout) for hook in own.proves} == {
        (
            Event.SESSION_START,
            frozenset({OWN}),
            Layout(ManifestHooks.ONE_PATH, (HookFile(FilePlace.ELSEWHERE, FileState.LOADED),)),
        )
    }
    (mixed,) = (each for each in table.of(LiveHost.COPILOT) if each.case == "copilot-basic")
    root = Layout(ManifestHooks.ONE_PATH, (HookFile(FilePlace.ROOT, FileState.LOADED),))
    assert {(hook.event, hook.places, hook.layout) for hook in mixed.proves} == {
        (Event.SESSION_START, frozenset({NAMED, CAMEL}), root),
        (Event.PRE_TOOL, frozenset({NAMED, CAMEL}), root),
        (Event.STOP, frozenset({NAMED, SNAKE}), root),
    }


def test_the_hooks_of_a_case_have_exactly_the_places_that_it_proves() -> None:
    """`proves` of the case is written by hand, and the hooks come from the tree."""
    table = {(each.host, each.case): each.proves for each in bases_of(CASES).cases}
    for case in CASES:
        for host, proof in case.proves.items():
            hooks = table[host, case.name]
            assert {place for hook in hooks for place in hook.places} == proof.places
            assert {hook.event for hook in hooks} == {run.event for run in proof.expected.runs}


def test_an_expected_run_without_its_hook_in_the_tree_rejects() -> None:
    first, *others = CASES
    lost = Observation((Run(Event.STOP, "no-such-marker"),))
    proof = replace(first.proves[first.origin], expected=lost)
    changed = replace(first, proves={**first.proves, first.origin: proof})
    with pytest.raises(Rejected) as rejection:
        _ = bases_of((changed, *others))
    assert rejection.value.code == "UNCLEAR_PROOF"


@pytest.mark.parametrize("host", LiveHost)
def test_each_hook_of_a_validated_verdict_is_equal_to_one_of_a_case(host: LiveHost) -> None:
    """Every event at every set of places in every shipped layout, with every case confirmed."""
    shown_hooks = {hook for each in bases_of(CASES).of(host) for hook in each.proves}
    shown = {(hook, each.frame) for each in bases_of(CASES).of(host) for hook in each.proves}
    layouts = {hook.layout for each in bases_of(CASES).cases for hook in each.proves}
    frames = {each.frame for each in bases_of(CASES).of(host)}
    known, table, version = all_confirmed(host), bases_of(CASES), Version("9.0.0")
    validated: set[tuple[Hook, Frame]] = set()
    forms = {hook.event: hook.form for hook in shown_hooks}
    for size in (1, 2):
        for event, some, layout in product(Event, combinations(PlaceFeature, size), layouts):
            hook = Hook(event, frozenset(some), layout, forms[event])
            for each, frame in product({hook, *shown_hooks}, frames):
                used = Used(
                    HostName(host.value), frozenset({each}), each.places, frame, frozenset()
                )
                if judge(known, table, version, used).verdict == Validated():
                    validated.add((each, frame))
    assert validated == shown


def lost_stop(host: LiveHost) -> Record:
    """A record of the shipped table in which the host runs no `Stop` hook any more."""
    version = Version("9.0.0")
    rows: list[Row] = []
    for case in CASES:
        for side in read_sides(case):
            if side.proof.host is not host:
                continue
            kept = Observation(tuple(r for r in side.proof.expected.runs if r.event != Event.STOP))
            missing = side.proof.expected.without(kept)
            scope = scope_of(side.proof, kept)
            outcome = Regressed(missing, (), scope) if missing else Confirmed()
            seen = row(side.case, outcome, version, side.basis)
            rows.append(replace(seen, subject=replace(seen.subject, host=host)))
    return record(*rows)


def after_a_lost_stop(host: LiveHost, *places: PlaceFeature) -> Verdict:
    """What a tree with one `SessionStart` hook gets."""
    found_at = frozenset(places)
    hook, frame = next(
        (hook, each.frame)
        for each in bases_of(CASES).of(host)
        for hook in each.proves
        if (hook.event, hook.places) == (START, found_at)
    )
    used = Used(HostName(host.value), frozenset({hook}), found_at, frame, frozenset())
    return judge(lost_stop(host), bases_of(CASES), Version("9.0.0"), used).verdict


@pytest.mark.parametrize("host", [LiveHost.CLAUDE, LiveHost.CODEX])
def test_with_the_shipped_cases_a_lost_stop_does_not_reject_a_session_start(host: LiveHost) -> None:
    """Every shipped case for the default place has a `Stop` hook, so none is confirmed."""
    found = after_a_lost_stop(host, DEFAULT)
    assert found == Unverified((Reason.REGRESSED_ELSEWHERE,), frozenset())


@pytest.mark.parametrize(
    ("host", "places", "met", "cases"),
    [
        (LiveHost.CLAUDE, {OWN}, OWN, {"copilot-basic"}),
        (LiveHost.CODEX, {OWN}, OWN, {"copilot-basic"}),
        (
            LiveHost.COPILOT,
            {NAMED, SNAKE},
            SNAKE,
            {case.name for case in CASES if LiveHost.COPILOT in case.proves}
            - {"copilot-camel-case-event"},
        ),
    ],
    ids=str,
)
def test_what_the_shipped_cases_cannot_tell_from_a_lost_stop(
    host: LiveHost,
    places: set[PlaceFeature],
    met: PlaceFeature,
    cases: set[str],
) -> None:
    """On Claude and Codex, `copilot-basic` has only a `Stop` hook. Without it nothing runs, and that
    puts the place in doubt. On Copilot, `scope_of` cannot tell a lost event from a lost spelling.
    """
    found = after_a_lost_stop(host, *places)
    assert isinstance(found, HostRegressed)
    assert {hit.regression.row.subject.case for hit in found.hits} == cases
    assert {feature for hit in found.hits for feature in hit.features} == {met}


def all_confirmed(host: LiveHost) -> Record:
    """A record in which one version of the host confirmed each shipped case."""
    return record(
        *(
            replace(seen, subject=replace(seen.subject, host=host))
            for each in bases_of(CASES).of(host)
            if (seen := row(each.case, Confirmed(), Version("9.0.0"), each.basis))
        )
    )
