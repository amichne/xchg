"""A host's file that is written from bindings reads back as the same bindings."""

from __future__ import annotations

import json
from itertools import combinations, product
from random import Random
from typing import TYPE_CHECKING

import pytest

from xchg.hookbinding import (
    Command,
    Event,
    EverySource,
    OnlySources,
    PreTool,
    PromptSubmit,
    Seconds,
    SessionSource,
    SessionSources,
    SessionStart,
    Status,
    Stop,
    Tool,
)
from xchg.jsonvalue import dumps
from xchg.nativehooks import (
    Field,
    HookHost,
    MissingRows,
    NoRow,
    Row,
    SplitEvent,
    names,
    parse,
    render,
)

if TYPE_CHECKING:
    from xchg.jsonvalue import JsonObject

type Binding = SessionStart | PromptSubmit | PreTool | Stop

COMMANDS = tuple(
    Command(text, "sample")
    for text in (
        "true",
        '"${XCHG_PLUGIN_ROOT}/hooks/a.sh" --x "${XCHG_PLUGIN_ROOT}"',
        "python3 ${XCHG_PLUGIN_ROOT}/hooks/a.py",
        'A="${HOME}" $PLUGIN_DIR/a "$ROOT"\n\t"',
        "echo '$HOME' $$ \\1 \\g<0>",
    )
)
TIMEOUTS = (None, Seconds(1, "sample"), Seconds(2**31 - 1, "sample"))
STATUSES = (None, Status("Loading … é", "sample"))
SOURCES: tuple[SessionSources, ...] = (
    EverySource(),
    *(
        OnlySources(frozenset(chosen), "sample")
        for size in range(1, len(SessionSource) + 1)
        for chosen in combinations(SessionSource, size)
    ),
)


def of_event(event: Event) -> list[Binding]:
    """Every binding of an event over the sample values."""
    result: list[Binding] = []
    for command, timeout, status in product(COMMANDS, TIMEOUTS, STATUSES):
        match event:
            case Event.SESSION_START:
                result += [
                    SessionStart(sources=sources, command=command, timeout=timeout, status=status)
                    for sources in SOURCES
                ]
            case Event.PROMPT_SUBMIT:
                result.append(PromptSubmit(command=command, timeout=timeout, status=status))
            case Event.PRE_TOOL:
                result += [
                    PreTool(tool=tool, command=command, timeout=timeout, status=status)
                    for tool in Tool
                ]
            case Event.STOP:
                result.append(Stop(command=command, timeout=timeout, status=status))
    return result


BINDINGS = {event: of_event(event) for event in Event}


def missing(host: HookHost, binding: Binding) -> tuple[Row, ...]:
    """The rows that a binding needs and the host's table does not have."""
    table = names(host)
    rows: list[Row] = []
    match binding:
        case SessionStart():
            if binding.sources not in [row.sources for row in table.sources]:
                rows.append(binding.sources)
        case PreTool():
            if table.pre_tool.written.tool(binding.tool) is NoRow.NO_ROW:
                rows.append(binding.tool)
        case PromptSubmit() | Stop():
            pass
    if binding.status is not None and table.status is NoRow.NO_ROW:
        rows.append(Field.STATUS)
    return tuple(rows)


@pytest.mark.parametrize("host", HookHost)
def test_every_binding_reads_back_or_names_what_the_host_cannot_state(host: HookHost) -> None:
    stated = 0
    for binding in (binding for event in Event for binding in BINDINGS[event]):
        rows, written = missing(host, binding), render(host, [binding])
        if rows:
            assert written == MissingRows(host, rows)
            continue
        assert isinstance(written, bytes), written
        assert parse(host, written) == (binding,)
        stated += 1
    assert stated


@pytest.mark.parametrize("host", HookHost)
def test_a_list_of_bindings_reads_back_in_its_order(host: HookHost) -> None:
    random = Random(20261231)  # noqa: S311 - a fixed seed gives every run the same lists.
    pools = {event: [b for b in BINDINGS[event] if not missing(host, b)] for event in Event}
    lengths: set[int] = set()
    for _ in range(300):
        events = [event for event in Event if pools[event]]
        random.shuffle(events)
        listed = tuple(
            binding
            for event in events
            for binding in random.choices(pools[event], k=random.randrange(4))
        )
        written = render(host, listed)
        assert isinstance(written, bytes), written
        assert parse(host, written) == listed
        lengths.add(len(listed))
    assert {0, 1, 2} < lengths


def session_file(matcher: str | None) -> bytes:
    """A Codex file, in the layout that `render` writes."""
    stated: JsonObject = {} if matcher is None else {"matcher": matcher}
    group: JsonObject = {**stated, "hooks": [{"type": "command", "command": "true"}]}
    return dumps({"hooks": {"SessionStart": [group]}})


@pytest.mark.parametrize("matcher", [None, "^(startup|resume|clear|compact)$"])
def test_a_codex_session_matcher_is_written_back_byte_for_byte(matcher: str | None) -> None:
    data = session_file(matcher)
    (entry,) = parse(HookHost.CODEX, data)
    assert isinstance(entry, SessionStart), entry
    assert render(HookHost.CODEX, [entry]) == data


@pytest.mark.parametrize("sources", SOURCES[1:])
def test_copilot_has_no_file_for_a_list_of_sources(sources: SessionSources) -> None:
    binding = SessionStart(sources=sources, command=COMMANDS[0], timeout=None, status=None)
    assert render(HookHost.COPILOT, [binding]) == MissingRows(HookHost.COPILOT, (sources,))


WRITTEN = {
    HookHost.CLAUDE: ("SessionStart", "UserPromptSubmit", "PreToolUse", "Stop"),
    HookHost.CODEX: ("SessionStart", "UserPromptSubmit", "PreToolUse", "Stop"),
    HookHost.COPILOT: ("sessionStart", "userPromptSubmitted", "preToolUse", "agentStop"),
}


@pytest.mark.parametrize("host", HookHost)
def test_render_writes_one_spelling_of_each_event(host: HookHost) -> None:
    shell = [
        PreTool(tool=Tool.SHELL, command=COMMANDS[0], timeout=None, status=None),
        Stop(command=COMMANDS[0], timeout=None, status=None),
    ]
    start = SessionStart(sources=EverySource(), command=COMMANDS[0], timeout=None, status=None)
    prompt = PromptSubmit(command=COMMANDS[0], timeout=None, status=None)
    written = render(host, [start, prompt, *shell])
    assert isinstance(written, bytes), written
    assert tuple(json.loads(written)["hooks"]) == WRITTEN[host]


def test_an_event_around_another_one_is_refused() -> None:
    stop, prompt = BINDINGS[Event.STOP][0], BINDINGS[Event.PROMPT_SUBMIT][0]
    assert render(HookHost.CODEX, [stop, prompt, stop]) == SplitEvent(HookHost.CODEX, Event.STOP)


def test_missing_rows_of_several_bindings_are_named_once() -> None:
    edit = PreTool(tool=Tool.FILE_EDIT, command=COMMANDS[0], timeout=None, status=None)
    stop = Stop(command=COMMANDS[0], timeout=None, status=STATUSES[1])
    assert render(HookHost.COPILOT, [edit, edit, stop]) == MissingRows(
        HookHost.COPILOT, (Tool.FILE_EDIT, Field.STATUS)
    )


SAMPLE = SessionStart(
    sources=EverySource(), command=COMMANDS[1], timeout=Seconds(5, "sample"), status=None
)


def test_claude_gets_its_native_shape() -> None:
    root = "${CLAUDE_PLUGIN_ROOT}"
    startup = SessionStart(
        sources=OnlySources(frozenset({SessionSource.STARTUP}), "sample"),
        command=COMMANDS[0],
        timeout=None,
        status=Status("Checking", "sample"),
    )
    written = render(HookHost.CLAUDE, [SAMPLE, startup])
    assert isinstance(written, bytes)
    command = f'"{root}/hooks/a.sh" --x "{root}"'
    hook = {"type": "command", "command": "true", "statusMessage": "Checking"}
    assert json.loads(written) == {
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": command, "timeout": 5}]},
                {"matcher": "startup", "hooks": [hook]},
            ],
        }
    }


def test_copilot_gets_its_native_shape() -> None:
    root = "${PLUGIN_ROOT}"
    guard = PreTool(tool=Tool.SHELL, command=COMMANDS[0], timeout=None, status=None)
    written = render(HookHost.COPILOT, [SAMPLE, guard])
    assert isinstance(written, bytes)
    command = f'"{root}/hooks/a.sh" --x "{root}"'
    assert json.loads(written) == {
        "version": 1,
        "hooks": {
            "sessionStart": [{"type": "command", "bash": command, "timeoutSec": 5}],
            "preToolUse": [{"type": "command", "bash": "true", "matcher": "bash"}],
        },
    }
