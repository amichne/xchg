"""The log lines of a live run, parsed into the hooks that the host ran."""

from __future__ import annotations

import pytest

from xchg.hookbinding import Event
from xchg.hostrecord import LiveHost, Observation, Run
from xchg.jsonvalue import Rejected
from xchglive.observation import parse_log
from xchglive.runhost import RUN_HOSTS, RunHost, UnrecordedHost


def line(marker: str, payload: str) -> bytes:
    return f"{marker}\t{payload}\n".encode()


@pytest.mark.parametrize("host", RUN_HOSTS)
@pytest.mark.parametrize(
    ("native", "event"),
    [
        ("SessionStart", Event.SESSION_START),
        ("UserPromptSubmit", Event.PROMPT_SUBMIT),
        ("PreToolUse", Event.PRE_TOOL),
        ("Stop", Event.STOP),
    ],
)
def test_the_event_is_the_one_that_the_host_names(host: RunHost, native: str, event: Event) -> None:
    log = line("kit", f'{{"hook_event_name": "{native}"}}')
    assert parse_log(host, log) == Observation((Run(event, "kit"),))


@pytest.mark.parametrize(
    ("payload", "event"),
    [
        ('{"sessionId": "1", "source": "new", "initialPrompt": "go"}', Event.SESSION_START),
        ('{"sessionId": "1", "prompt": "go"}', Event.PROMPT_SUBMIT),
        ('{"sessionId": "1", "toolName": "bash", "toolArgs": {}}', Event.PRE_TOOL),
        ('{"sessionId": "1", "stopReason": "end_turn"}', Event.STOP),
    ],
)
def test_a_camel_case_payload_of_copilot_names_its_event_by_its_fields(
    payload: str, event: Event
) -> None:
    assert parse_log(LiveHost.COPILOT, line("pair", payload)) == Observation((Run(event, "pair"),))


@pytest.mark.parametrize(
    ("host", "log", "code"),
    [
        (LiveHost.CLAUDE, b"no tab\n", "UNREADABLE_LOG"),
        (LiveHost.CLAUDE, b'\t{"hook_event_name": "Stop"}\n', "UNREADABLE_LOG"),
        (LiveHost.CLAUDE, b'kit\t{"hook_event_name": "Stop"}', "UNREADABLE_LOG"),
        (LiveHost.CLAUDE, b"kit\t\n", "INVALID_JSON"),
        (LiveHost.CLAUDE, line("kit", '{"hook_event_name": "PostToolUse"}'), "UNKNOWN_EVENT"),
        (LiveHost.CODEX, line("kit", '{"sessionId": "1", "prompt": "go"}'), "UNKNOWN_EVENT"),
        (UnrecordedHost.PI, line("kit", '{"sessionId": "1", "prompt": "go"}'), "UNKNOWN_EVENT"),
        (
            LiveHost.COPILOT,
            line("kit", '{"stopReason": "end_turn", "agentName": "navigator"}'),
            "UNKNOWN_EVENT",
        ),
        (
            LiveHost.COPILOT,
            line("kit", '{"toolName": "bash", "toolArgs": {}, "toolResult": {}}'),
            "UNKNOWN_EVENT",
        ),
    ],
)
def test_a_line_that_states_no_known_event_rejects(host: RunHost, log: bytes, code: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = parse_log(host, log)
    assert outcome.value.code == code


def test_an_empty_log_is_an_observation_without_runs() -> None:
    assert parse_log(LiveHost.CODEX, b"") == Observation(())


def test_the_order_of_runs_does_not_count_and_their_number_does() -> None:
    start, stop = Run(Event.SESSION_START, "kit"), Run(Event.STOP, "kit")
    assert Observation((start, stop)) == Observation((stop, start))
    assert Observation((start, start)) != Observation((start,))
    assert Observation((start, start, stop)).without(Observation((start,))) == (start, stop)
