"""The two comparisons of a live case, without a host."""

from __future__ import annotations

from xchg.findings import Code, Finding
from xchg.hookbinding import Event
from xchglive.compare import (
    Missing,
    NotObserved,
    NotReported,
    Unannounced,
    Unexpected,
    against_expected,
    against_origin,
)
from xchglive.livecase import Difference, FindingName, Side
from xchglive.observation import LiveHost, Observation, Run

START = Run(Event.SESSION_START, "start")
TOOL = Run(Event.PRE_TOOL, "tool")
CLAUDE = LiveHost.CLAUDE
NAME = FindingName("kit", Code.DROPPED, "hooks.json:preToolUse[0]")
REPORT = (Finding("kit", Code.DROPPED, "hooks.json:preToolUse[0]", "any detail"),)
LOST = Difference(CLAUDE, Side.ORIGIN_ONLY, TOOL, NAME)
BOTH, ONE = Observation((START, TOOL)), Observation((START,))


def test_the_expected_hooks_pass() -> None:
    assert against_expected(CLAUDE, BOTH, BOTH) == ()


def test_a_hook_that_does_not_run_and_one_that_nobody_expects_both_fail() -> None:
    observed = Observation((TOOL,))
    assert against_expected(CLAUDE, ONE, observed) == (
        Missing(CLAUDE, START),
        Unexpected(CLAUDE, TOOL),
    )


def test_equal_peers_pass() -> None:
    assert against_origin(CLAUDE, BOTH, BOTH, (), ()) == ()


def test_a_difference_that_a_reported_finding_announces_passes() -> None:
    assert against_origin(CLAUDE, BOTH, ONE, (LOST,), REPORT) == ()


def test_a_difference_without_a_name_fails_even_when_xchg_reports_a_finding() -> None:
    assert against_origin(CLAUDE, BOTH, ONE, (), REPORT) == (
        Unannounced(CLAUDE, Side.ORIGIN_ONLY, TOOL),
    )
    assert against_origin(CLAUDE, ONE, BOTH, (), REPORT) == (
        Unannounced(CLAUDE, Side.TARGET_ONLY, TOOL),
    )


def test_a_name_on_the_other_side_announces_nothing() -> None:
    assert against_origin(CLAUDE, ONE, BOTH, (LOST,), REPORT) == (
        NotObserved(LOST),
        Unannounced(CLAUDE, Side.TARGET_ONLY, TOOL),
    )


def test_a_finding_that_xchg_does_not_report_fails() -> None:
    assert against_origin(CLAUDE, BOTH, ONE, (LOST,), ()) == (NotReported(LOST),)


def test_a_named_difference_that_the_hosts_do_not_show_fails() -> None:
    assert against_origin(CLAUDE, BOTH, BOTH, (LOST,), REPORT) == (NotObserved(LOST),)


def test_one_name_announces_one_run() -> None:
    twice = Observation((START, TOOL, TOOL))
    assert against_origin(CLAUDE, twice, ONE, (LOST,), REPORT) == (
        Unannounced(CLAUDE, Side.ORIGIN_ONLY, TOOL),
    )


def test_a_name_for_another_target_does_not_count() -> None:
    other = Difference(LiveHost.CODEX, Side.ORIGIN_ONLY, TOOL, NAME)
    assert against_origin(CLAUDE, BOTH, ONE, (other,), REPORT) == (
        Unannounced(CLAUDE, Side.ORIGIN_ONLY, TOOL),
    )
