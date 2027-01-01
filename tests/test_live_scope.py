"""Which features a difference on one host compromises, without a host."""

from __future__ import annotations

import pytest

from xchg.hookbinding import Event
from xchglive.feature import EventFeature, PlaceFeature, Proof
from xchglive.observation import LiveHost, Observation, Run
from xchglive.scope import scope_of

START = Run(Event.SESSION_START, "start")
PROMPT = Run(Event.PROMPT_SUBMIT, "prompt")
TOOL = Run(Event.PRE_TOOL, "tool")
STOP = Run(Event.STOP, "stop")
PLACES = frozenset({PlaceFeature.HOOKS_MANIFEST_FILE, PlaceFeature.HOOKS_DEFAULT_PLACE_REPLACED})


def proof(*expected: Run) -> Proof:
    return Proof(LiveHost.CODEX, PLACES, Observation(expected))


ALL = proof(START, PROMPT, TOOL, STOP)
EVENTS = {
    START: EventFeature.HOOK_EVENT_SESSION_START,
    PROMPT: EventFeature.HOOK_EVENT_PROMPT_SUBMIT,
    TOOL: EventFeature.HOOK_EVENT_PRE_TOOL,
    STOP: EventFeature.HOOK_EVENT_STOP,
}


def test_the_expected_hooks_compromise_nothing() -> None:
    assert scope_of(ALL, ALL.expected) == frozenset()


@pytest.mark.parametrize("lost", EVENTS, ids=str)
def test_a_missing_hook_beside_others_compromises_only_its_event(lost: Run) -> None:
    observed = Observation(tuple(run for run in EVENTS if run != lost))
    assert scope_of(ALL, observed) == {EVENTS[lost]}


def test_two_missing_hooks_compromise_both_events() -> None:
    assert scope_of(ALL, Observation((START, TOOL))) == {EVENTS[PROMPT], EVENTS[STOP]}


def test_when_nothing_ran_the_places_are_compromised_too() -> None:
    assert scope_of(ALL, Observation(())) == {*EVENTS.values(), *PLACES}


def test_a_case_with_one_hook_that_did_not_run_compromises_the_places() -> None:
    assert scope_of(proof(STOP), Observation(())) == {EVENTS[STOP], *PLACES}


def test_an_unexpected_hook_compromises_its_event_and_the_places() -> None:
    assert scope_of(proof(START), Observation((START, STOP))) == {EVENTS[STOP], *PLACES}


def test_a_hook_that_runs_twice_is_unexpected() -> None:
    assert scope_of(ALL, Observation((*ALL.expected.runs, STOP))) == {EVENTS[STOP], *PLACES}


def test_another_hook_in_place_of_the_expected_one_compromises_both_events() -> None:
    assert scope_of(proof(START), Observation((STOP,))) == {EVENTS[START], EVENTS[STOP], *PLACES}
