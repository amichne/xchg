"""A host's file that is written from bindings reads back as the same bindings."""

from __future__ import annotations

import json
from itertools import combinations, product
from random import Random
from typing import TYPE_CHECKING

import pytest
from support import ROOT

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
from xchg.hookformat import Format
from xchg.jsonvalue import dumps, load
from xchg.nativehooks import (
    Coverage,
    CoverageDiffers,
    Exact,
    Field,
    HookHost,
    MissingRows,
    NoRow,
    NotWritten,
    OfTool,
    Payload,
    PayloadDiffers,
    Respelled,
    Row,
    SpellingOnly,
    SplitEvent,
    Unmodeled,
    Variable,
    cited_rows,
    differences,
    names,
    parse,
    render,
    row_of,
)

if TYPE_CHECKING:
    from xchg.jsonvalue import JsonObject
    from xchg.nativehooks import Difference, Meaning, NameRow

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
        assert parse(host, written) == (Exact(binding),)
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
        assert parse(host, written) == tuple(map(Exact, listed))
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
    assert isinstance(entry, Exact), entry
    assert render(HookHost.CODEX, [entry.binding]) == data


@pytest.mark.parametrize("sources", SOURCES[1:])
def test_copilot_has_no_file_for_a_list_of_sources(sources: SessionSources) -> None:
    binding = SessionStart(sources=sources, command=COMMANDS[0], timeout=None, status=None)
    assert render(HookHost.COPILOT, [binding]) == MissingRows(HookHost.COPILOT, (sources,))


MEANINGS: tuple[Meaning, ...] = (*Variable, *Event, *Tool, *SOURCES, *Field)


def needing(meaning: Meaning) -> Binding:
    """A binding that needs a name for one neutral value, and else only names of every host."""
    true = COMMANDS[0]
    match meaning:
        case Variable():
            return Stop(command=Command("${XCHG_PLUGIN_ROOT}", "sample"), timeout=None, status=None)
        case Field():
            return Stop(command=true, timeout=None, status=Status("x", "sample"))
        case Tool():
            return PreTool(tool=meaning, command=true, timeout=None, status=None)
        case EverySource() | OnlySources():
            return SessionStart(sources=meaning, command=true, timeout=None, status=None)
        case Event():
            stated = (b for b in BINDINGS[meaning] if b.timeout is None and b.status is None)
            return next(b for b in stated if not isinstance(b, PreTool) or b.tool is Tool.SHELL)


def rendered(host: HookHost, meaning: Meaning) -> tuple[str | None, str | None] | None:
    """How a file from `render` spells a neutral value, or None when `render` refuses it."""
    data = render(host, [needing(meaning)])
    return shown(host, meaning, data) if isinstance(data, bytes) else None


def shown(host: HookHost, meaning: Meaning, data: bytes) -> tuple[str | None, str | None]:
    """How a file with one entry spells a neutral value."""
    ((event, (entry,)),) = json.loads(data)["hooks"].items()
    match names(host).form:
        case Format.CLAUDE:
            (run,) = entry["hooks"]
            command = run["command"]
        case Format.COPILOT:
            run, command = entry, entry["bash"]
    match meaning:
        case Variable():
            return None, command.removeprefix("${").removesuffix("}")
        case Event():
            return None, event
        case Tool():
            return event, entry["matcher"]
        case EverySource() | OnlySources():
            return None, entry.get("matcher")
        case Field():
            (field,) = [key for key, value in run.items() if value == "x"]
            return None, field


def test_a_value_has_one_written_row_exactly_where_render_writes_it() -> None:
    data = (ROOT / "conformance/hooks/native-names.json").read_bytes()
    rows = [row for table in cited_rows(load(data, "names"), "names").values() for row in table]
    for host, meaning in product(HookHost, MEANINGS):
        spelled = rendered(host, meaning)
        written = [
            row.name.spelling
            for row in rows
            if row.host is host and row.name.meaning == meaning and row.name.written
        ]
        assert written == ([] if spelled is None else [spelled]), (host, meaning)


def respelled(data: bytes, before: NameRow, after: NameRow) -> bytes:
    """A file with one entry, with another spelling of one neutral value."""
    document = json.loads(data)
    ((event, (entry,)),) = document["hooks"].items()
    match before.meaning:
        case Variable():
            old, new = (f"${{{name.native}}}" for name in (before, after))
            return data.replace(json.dumps(old).encode(), json.dumps(new).encode())
        case Event():
            event = after.native
        case Tool():
            event, entry["matcher"] = after.spelling
        case EverySource() | OnlySources():
            entry["matcher"] = after.native
        case Field():
            pytest.fail("no host reads a second name of a field")
    return json.dumps({**document, "hooks": {event: [entry]}}).encode()


@pytest.mark.parametrize("host", HookHost)
def test_a_read_only_spelling_is_written_back_as_the_written_one(host: HookHost) -> None:
    rows = [name for name, _ in names(host).rows()]
    written = {name.meaning: name for name in rows if name.written}
    # The matcher of a tool belongs to its event, so the rows of the tools cover `PRE_TOOL`.
    read_only = [name for name in rows if not name.written and name.meaning is not Event.PRE_TOOL]
    assert read_only
    for name in read_only:
        binding = needing(name.meaning)
        after = written.get(name.meaning)
        # A value that the host refuses gets its file from another one with the same fields.
        base = after or written[Tool.SHELL]
        data = render(host, [needing(base.meaning)])
        assert isinstance(data, bytes)
        read = respelled(data, base, name)
        assert shown(host, name.meaning, read) == name.spelling
        (entry,) = parse(host, read)
        assert isinstance(entry, SpellingOnly | Respelled), entry
        assert entry.binding == binding
        again = render(host, [binding])
        assert again == (data if after else MissingRows(host, (Tool.FILE_EDIT,))), name


TABLE = [(host, row) for host in HookHost for row, _ in names(host).rows()]


def spelled_event(host: HookHost, event: Event) -> str:
    return names(host).event(event).written.native


def smallest(host: HookHost, row: NameRow) -> bytes:
    """The smallest file that uses one row, in the layout that `render` writes."""
    event, matcher, command = spelled_event(host, Event.STOP), None, "true"
    status: JsonObject = {}
    match row.meaning:
        case Variable():
            command = f"${{{row.native}}}"
        case Field():
            assert row.native is not None
            status = {row.native: "x"}
        case Tool():
            assert row.event is not None
            event, matcher = row.event, row.native
        case EverySource() | OnlySources():
            event, matcher = spelled_event(host, Event.SESSION_START), row.native
        case Event():
            assert row.native is not None
            event = row.native
            if row.meaning is Event.PRE_TOOL:
                matcher = matcher_under(host, row).native
    filtered: JsonObject = {} if matcher is None else {"matcher": matcher}
    match names(host).form:
        case Format.CLAUDE:
            run: JsonObject = {"type": "command", "command": command, **status}
            return dumps({"hooks": {event: [{**filtered, "hooks": [run]}]}})
        case Format.COPILOT:
            run = {"type": "command", "bash": command, **filtered, **status}
            return dumps({"version": 1, "hooks": {event: [run]}})


def matcher_under(host: HookHost, event: NameRow) -> NameRow:
    """A matcher of a tool that `render` can write, under one spelling of the event."""
    rows = [row for row, _ in names(host).rows()]
    written = [row.meaning for row in rows if row.written]
    return next(row for row in rows if row.event == event.native and row.meaning in written)


def expected(host: HookHost, row: NameRow) -> tuple[Difference, ...]:
    """What the smallest file for a row must report. A tool's row decides for its event too."""
    if isinstance(row.meaning, Field):
        assert row.written, "no host reads a second name of a field"
        return ()
    decides = matcher_under(host, row) if row.meaning is Event.PRE_TOOL else row
    (rewrite,) = [found for found in names(host).rewrites() if row_of(found)[0] == decides]
    return differences(rewrite)


@pytest.mark.parametrize(
    ("host", "row"), TABLE, ids=[f"{host}-{row.native}-{row.event}" for host, row in TABLE]
)
def test_what_parse_says_of_each_row_is_what_render_does(host: HookHost, row: NameRow) -> None:
    data, stated = smallest(host, row), expected(host, row)
    (entry,) = parse(host, data)
    assert not isinstance(entry, Unmodeled), entry
    again = render(host, [entry.binding])
    match entry:
        case Exact():
            assert (row.written, stated) == (True, ())
            assert again == data
        case SpellingOnly():
            assert (row.written, stated) == (False, ())
            assert isinstance(again, bytes)
            assert again != data
        case Respelled():
            assert not row.written
            assert entry.differences == stated
            refused = tuple(found.row for found in stated if isinstance(found, NotWritten))
            assert again != data
            assert again == MissingRows(host, refused) if refused else isinstance(again, bytes)


@pytest.mark.parametrize("host", HookHost)
def test_every_payload_and_coverage_that_changes_is_a_difference(host: HookHost) -> None:
    """Compares the rows themselves, so that `differences` cannot leave out one of the facts."""
    written = {row.meaning: row for at, row in TABLE if at is host and row.written}
    for rewrite in names(host).rewrites():
        row, _ = row_of(rewrite)
        if row.meaning not in written:
            assert differences(rewrite) == (NotWritten(Tool.FILE_EDIT),)
            continue
        pairs = zip(facts(host, row), facts(host, written[row.meaning]), strict=True)
        reported = [
            (found.read, found.written)
            for found in differences(rewrite)
            if isinstance(found, CoverageDiffers | PayloadDiffers)
        ]
        assert reported == [(before, after) for before, after in pairs if before is not after], row


def facts(host: HookHost, row: NameRow) -> tuple[Coverage | Payload, ...]:
    """The coverage and the payload that a row states, in the order of a report."""
    match row.detail:
        case None:
            return ()
        case Payload():
            return (row.detail,)
        case OfTool():
            payloads = [
                name.payload
                for name in names(host).pre_tool.event.all
                if name.native == row.detail.event
            ]
            return (row.detail.coverage, *payloads)


NO_SOURCE_FILTER = [
    OnlySources(frozenset({source}), "sample")
    for source in (
        SessionSource.STARTUP,
        SessionSource.RESUME,
        SessionSource.CLEAR,
        SessionSource.COMPACT,
        SessionSource.FORK,
    )
]
"""Each source by name, so that a new one is not refused here without a decision."""
REFUSED: dict[HookHost, set[Meaning]] = {
    HookHost.CLAUDE: set(),
    HookHost.CODEX: set(),
    HookHost.COPILOT: {Tool.FILE_EDIT, Field.STATUS, *NO_SOURCE_FILTER},
}
"""What each host has no written row for, besides a list of several session sources."""


@pytest.mark.parametrize("host", HookHost)
def test_every_neutral_value_has_a_decision_for_every_host(host: HookHost) -> None:
    """A new neutral value fails here until it gets a written row or stands in `REFUSED`."""
    single = [m for m in MEANINGS if not isinstance(m, OnlySources) or len(m.members) == 1]
    assert {meaning for meaning in single if rendered(host, meaning) is None} == REFUSED[host]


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
