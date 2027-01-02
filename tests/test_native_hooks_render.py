"""A host's file that is written from bindings reads back as the same bindings."""

from __future__ import annotations

import json
from dataclasses import replace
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
    Payload,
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
    CoverageNote,
    Exact,
    Field,
    HookHost,
    MissingRows,
    NoRow,
    NoTool,
    OfTool,
    Placed,
    Rendered,
    RepeatedCommand,
    Respelled,
    Row,
    SpellingOnly,
    SplitEvent,
    Starts,
    ToolWithPayload,
    Unmodeled,
    Variable,
    Writer,
    cited_names,
    differences,
    names,
    parse,
    render,
    row_of,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xchg.jsonvalue import JsonObject
    from xchg.nativehooks import CitedRow, Difference, Meaning, NameRow

CLAUDE, CODEX, COPILOT = HookHost
SNAKE, CAMEL = Payload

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


def of_event(event: Event, payload: Payload) -> list[Binding]:
    """Every binding of an event and a payload over the sample values."""
    result: list[Binding] = []
    for command, timeout, status in product(COMMANDS, TIMEOUTS, STATUSES):
        match event:
            case Event.SESSION_START:
                result += [
                    SessionStart(
                        sources=sources,
                        payload=payload,
                        command=command,
                        timeout=timeout,
                        status=status,
                    )
                    for sources in SOURCES
                ]
            case Event.PROMPT_SUBMIT:
                result.append(
                    PromptSubmit(payload=payload, command=command, timeout=timeout, status=status)
                )
            case Event.PRE_TOOL:
                result += [
                    PreTool(
                        tool=tool, payload=payload, command=command, timeout=timeout, status=status
                    )
                    for tool in Tool
                ]
            case Event.STOP:
                result.append(
                    Stop(payload=payload, command=command, timeout=timeout, status=status)
                )
    return result


KEYS = tuple(product(Event, Payload))
BINDINGS = {(event, payload): of_event(event, payload) for event, payload in KEYS}


def apart(binding: Binding, i: int) -> Binding:
    """The binding with a command of its own, because Claude runs equal ones once."""
    return replace(binding, command=Command(f"{binding.command.text} {i}", "sample"))


def start(payload: Payload, sources: SessionSources = SOURCES[0]) -> SessionStart:
    return SessionStart(
        sources=sources, payload=payload, command=COMMANDS[0], timeout=None, status=None
    )


def before(tool: Tool, payload: Payload) -> PreTool:
    return PreTool(tool=tool, payload=payload, command=COMMANDS[0], timeout=None, status=None)


def stop(payload: Payload) -> Stop:
    return Stop(payload=payload, command=COMMANDS[0], timeout=None, status=None)


def prompt(payload: Payload) -> PromptSubmit:
    return PromptSubmit(payload=payload, command=COMMANDS[0], timeout=None, status=None)


SERVED = tuple(
    (host, payload)
    for host, payload in product(HookHost, Payload)
    if names(host).events(payload) is not NoRow.NO_ROW
)


def test_only_copilot_sends_a_camel_case_payload() -> None:
    assert SERVED == ((CLAUDE, SNAKE), (CODEX, SNAKE), (COPILOT, SNAKE), (COPILOT, CAMEL))


def missing(host: HookHost, binding: Binding) -> tuple[Row, ...]:
    """The rows that a binding needs and the host's table does not have."""
    table = names(host)
    rows: list[Row] = []
    events = table.events(binding.payload)
    if isinstance(events, NoRow):
        rows.append(binding.payload)
    match binding:
        case SessionStart():
            if isinstance(binding.sources, OnlySources) and table.named_sources is NoRow.NO_ROW:
                rows.append(binding.sources)
        case PreTool():
            if isinstance(events, NoRow) or events.tool(binding.tool) is NoRow.NO_ROW:
                rows.append(ToolWithPayload(binding.tool, binding.payload))
        case PromptSubmit() | Stop():
            pass
    if binding.status is not None and table.status is NoRow.NO_ROW:
        rows.append(Field.STATUS)
    return tuple(rows)


def exact(host: HookHost, binding: Binding) -> Exact:
    """What a written binding reads as, with the coverage of the written matcher of its tool."""
    match binding:
        case SessionStart() | PromptSubmit() | Stop():
            return Exact(binding, NoTool.NO_TOOL)
        case PreTool():
            events = names(host).events(binding.payload)
            assert not isinstance(events, NoRow)
            found = events.tool(binding.tool)
            assert not isinstance(found, NoRow)
            return Exact(binding, found.written.coverage)


@pytest.mark.parametrize("host", HookHost)
def test_every_binding_reads_back_or_names_what_the_host_cannot_state(host: HookHost) -> None:
    stated = 0
    for binding in (binding for key in KEYS for binding in BINDINGS[key]):
        rows, written = missing(host, binding), render(host, [binding])
        if rows:
            assert written == MissingRows(host, rows)
            continue
        assert isinstance(written, Rendered), written
        assert parse(host, written.data) == (exact(host, binding),)
        stated += 1
    assert stated


@pytest.mark.parametrize("host", HookHost)
def test_a_list_of_bindings_reads_back_in_its_order(host: HookHost) -> None:
    random = Random(20261231)  # noqa: S311 - a fixed seed gives every run the same lists.
    pools = {key: [b for b in BINDINGS[key] if not missing(host, b)] for key in KEYS}
    lengths: set[int] = set()
    for _ in range(300):
        keys = [key for key in KEYS if pools[key]]
        keys = random.sample(keys, k=random.randrange(len(keys) + 1))
        listed = tuple(
            apart(binding, i)
            for key in keys
            for i, binding in enumerate(random.choices(pools[key], k=random.randrange(4)))
        )
        written = render(host, listed)
        assert isinstance(written, Rendered), written
        assert parse(host, written.data) == tuple(exact(host, binding) for binding in listed)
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
    assert render(HookHost.CODEX, [entry.binding]) == Rendered(data, ())


@pytest.mark.parametrize("sources", SOURCES[1:])
def test_copilot_has_no_file_for_a_list_of_sources(sources: SessionSources) -> None:
    for payload in Payload:
        assert render(COPILOT, [start(payload, sources)]) == MissingRows(COPILOT, (sources,))


MEANINGS: tuple[Meaning, ...] = (*Variable, *Event, *Tool, *SOURCES, *Field)


def needing(meaning: Meaning, payload: Payload) -> Binding:
    """A binding that needs a name for one neutral value, and else only names of every host."""
    match meaning:
        case Variable():
            return replace(stop(payload), command=Command("${XCHG_PLUGIN_ROOT}", "sample"))
        case Field():
            return replace(stop(payload), status=Status("x", "sample"))
        case Tool():
            return before(meaning, payload)
        case EverySource() | OnlySources():
            return start(payload, meaning)
        case Event():
            return simplest(meaning, payload)


def simplest(event: Event, payload: Payload) -> Binding:
    match event:
        case Event.SESSION_START:
            return start(payload)
        case Event.PROMPT_SUBMIT:
            return prompt(payload)
        case Event.PRE_TOOL:
            return before(Tool.SHELL, payload)
        case Event.STOP:
            return stop(payload)


def rendered(
    host: HookHost, meaning: Meaning, payload: Payload
) -> tuple[str | None, str | None] | None:
    """How a file from `render` spells a neutral value, or None when `render` refuses it."""
    written = render(host, [needing(meaning, payload)])
    return shown(host, meaning, written.data) if isinstance(written, Rendered) else None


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


def cited_payload(rows: Sequence[CitedRow], row: CitedRow) -> Payload | None:
    """The payload of a row in the file: of an event itself, or of the event of a tool."""
    match row.name.detail:
        case Payload() as payload:
            return payload
        case OfTool(event=event):
            (found,) = [
                other.name.detail
                for other in rows
                if (other.host, other.name.meaning, other.name.native)
                == (row.host, Event.PRE_TOOL, event)
            ]
            assert isinstance(found, Payload)
            return found
        case None:
            return None


def test_a_value_and_a_payload_have_one_written_row_exactly_where_render_writes_them() -> None:
    """A set of several sources without a row is written as the list of their written rows."""
    data = (ROOT / "conformance/hooks/native-names.json").read_bytes()
    cited = cited_names(load(data, "names"), "names")
    rows = [row for table in cited.rows.values() for row in table]
    lists = {listed.host for listed in cited.source_lists}
    sent = {(row.host, cited_payload(rows, row)) for row in rows}
    for host, meaning, payload in product(HookHost, MEANINGS, Payload):
        if (host, payload) not in sent:
            binding = needing(meaning, payload)
            absent = missing(host, binding)
            assert absent[0] is payload
            assert render(host, [binding]) == MissingRows(host, absent), (host, meaning)
            continue
        spelled = rendered(host, meaning, payload)
        written = [
            row.name.spelling
            for row in rows
            if (row.host, row.name.meaning, row.name.written) == (host, meaning, True)
            and cited_payload(rows, row) in (payload, None)
        ]
        if isinstance(meaning, OnlySources) and host in lists and not written:
            single = {
                source: row.name.native
                for row in rows
                for source in SessionSource
                if row.host is host and row.name.meaning == OnlySources(frozenset({source}), "x")
                if row.name.written
            }
            names_in_order = [
                single[source] for source in SessionSource if source in meaning.members
            ]
            assert len(names_in_order) > 1
            written = [(None, "|".join(name or "" for name in names_in_order))]
        assert written == ([] if spelled is None else [spelled]), (host, meaning, payload)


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


def of_row(host: HookHost, row: NameRow) -> tuple[Payload, ...]:
    """Each payload that a file which uses the row can send."""
    sent = [payload for at, payload in SERVED if at is host]
    match row.detail:
        case Payload():
            return (row.detail,)
        case OfTool(event=event):
            return tuple(
                payload
                for payload in sent
                if not isinstance(events := names(host).events(payload), NoRow)
                and events.pre_tool.native == event
            )
        case None:
            return tuple(sent)


@pytest.mark.parametrize("host", HookHost)
def test_a_read_only_spelling_is_written_back_as_the_written_one(host: HookHost) -> None:
    rows = [name for name, _ in names(host).rows()]
    read_only = [name for name in rows if not name.written]
    assert read_only
    for name in read_only:
        (after,) = [
            row
            for row in rows
            if (row.meaning, row.event, row.written) == (name.meaning, name.event, True)
        ]
        for payload in of_row(host, name):
            binding = needing(name.meaning, payload)
            written = render(host, [binding])
            assert isinstance(written, Rendered)
            read = respelled(written.data, after, name)
            assert shown(host, name.meaning, read) == name.spelling
            (entry,) = parse(host, read)
            assert isinstance(entry, SpellingOnly | Respelled), entry
            assert entry.binding == binding
            assert render(host, [entry.binding]) == written


TABLE = [(host, row) for host in HookHost for row, _ in names(host).rows()]


def spelled_event(host: HookHost, event: Event, payload: Payload) -> str:
    events = names(host).events(payload)
    assert not isinstance(events, NoRow)
    return events.event(event).native


def smallest(host: HookHost, row: NameRow, payload: Payload) -> bytes:
    """The smallest file that uses one row, in the layout that `render` writes."""
    event, matcher, command = spelled_event(host, Event.STOP, payload), None, "true"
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
            event, matcher = spelled_event(host, Event.SESSION_START, payload), row.native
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
    """A matcher of a tool that `render` writes, under one spelling of the event."""
    rows = (row for row, _ in names(host).rows())
    return next(row for row in rows if row.written and row.event == event.native)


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
    stated, payloads = expected(host, row), of_row(host, row)
    read = matcher_under(host, row) if row.meaning is Event.PRE_TOOL else row
    assert payloads
    for payload in payloads:
        data = smallest(host, row, payload)
        (entry,) = parse(host, data)
        assert not isinstance(entry, Unmodeled), entry
        assert entry.binding.payload is payload
        assert entry.coverage is covered(read)
        again = render(host, [entry.binding])
        assert isinstance(again, Rendered), again
        assert (again.data == data) is row.written
        match entry:
            case Exact():
                assert (row.written, stated) == (True, ())
            case SpellingOnly():
                assert (row.written, stated) == (False, ())
            case Respelled():
                assert not row.written
                assert entry.differences == stated


@pytest.mark.parametrize("host", HookHost)
def test_every_coverage_that_changes_is_a_difference(host: HookHost) -> None:
    """Compares the rows themselves, so that `differences` cannot leave one out."""
    written = {(row.meaning, row.event): row for at, row in TABLE if at is host and row.written}
    for rewrite in names(host).rewrites():
        row, _ = row_of(rewrite)
        read, after = covered(row), covered(written[row.meaning, row.event])
        reported = [
            (found.read, found.written)
            for found in differences(rewrite)
            if isinstance(found, CoverageDiffers)
        ]
        assert reported == ([] if read is after else [(read, after)]), row


def covered(row: NameRow) -> Coverage | NoTool:
    return row.detail.coverage if isinstance(row.detail, OfTool) else NoTool.NO_TOOL


@pytest.mark.parametrize(("host", "payload"), SERVED)
def test_render_notes_a_matcher_exactly_when_its_row_is_not_exact(
    host: HookHost, payload: Payload
) -> None:
    """Every binding comes after two others, so that its position is not the first one."""
    stated = json.loads((ROOT / "conformance/hooks/native-names.json").read_bytes())["tools"]
    before_it = [apart(start(payload), i) for i in range(2)]
    for tool in Tool:
        if (spelled := rendered(host, tool, payload)) is None:
            continue
        (coverage,) = [
            row["coverage"]
            for row in stated
            if (row["host"], row["tool"], row["native"], row["matcher"]) == (host, tool, *spelled)
        ]
        written = render(host, [*before_it, before(tool, payload)])
        assert isinstance(written, Rendered)
        assert [(note.position, note.tool, note.coverage) for note in written.notes] == (
            [] if coverage == "EXACT" else [(2, tool, coverage)]
        )
    others = [m for m in MEANINGS if not isinstance(m, Tool) and m is not Event.PRE_TOOL]
    for meaning in others:
        written = render(host, [*before_it, needing(meaning, payload)])
        assert not isinstance(written, Rendered) or written.notes == (), meaning


def test_each_binding_with_an_inexact_matcher_has_its_own_note() -> None:
    edit, shell = (before(tool, SNAKE) for tool in Tool)
    narrow = render(CLAUDE, [edit, shell])
    assert isinstance(narrow, Rendered)
    assert narrow.notes == (CoverageNote(1, Tool.SHELL, Coverage.NARROWER),)
    several = render(CODEX, [start(SNAKE), shell, edit, shell, stop(SNAKE)])
    assert isinstance(several, Rendered)
    assert several.notes == (
        CoverageNote(1, Tool.SHELL, Coverage.NOT_STATED),
        CoverageNote(2, Tool.FILE_EDIT, Coverage.NOT_STATED),
        CoverageNote(3, Tool.SHELL, Coverage.NOT_STATED),
    )
    mixed = render(COPILOT, [edit, shell, before(Tool.SHELL, CAMEL)])
    assert isinstance(mixed, Rendered)
    assert mixed.notes == (CoverageNote(2, Tool.SHELL, Coverage.NARROWER),)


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
NOT_ON_COPILOT: set[Meaning] = {Field.STATUS, *NO_SOURCE_FILTER}
REFUSED: dict[tuple[HookHost, Payload], set[Meaning]] = {
    (CLAUDE, SNAKE): set(),
    (CODEX, SNAKE): set(),
    (COPILOT, SNAKE): NOT_ON_COPILOT,
    (COPILOT, CAMEL): {Tool.FILE_EDIT, *NOT_ON_COPILOT},
}
"""What each host has no written row for, besides a list of several session sources."""


@pytest.mark.parametrize(("host", "payload"), SERVED)
def test_every_neutral_value_has_a_decision_for_every_host(
    host: HookHost, payload: Payload
) -> None:
    """A new neutral value fails here until it gets a written row or stands in `REFUSED`."""
    single = [m for m in MEANINGS if not isinstance(m, OnlySources) or len(m.members) == 1]
    refused = {meaning for meaning in single if rendered(host, meaning, payload) is None}
    assert refused == REFUSED[host, payload]


PASCAL = ("SessionStart", "UserPromptSubmit", "PreToolUse", "Stop")
WRITTEN = {
    (CLAUDE, SNAKE): PASCAL,
    (CODEX, SNAKE): PASCAL,
    (COPILOT, SNAKE): PASCAL,
    (COPILOT, CAMEL): ("sessionStart", "userPromptSubmitted", "preToolUse", "agentStop"),
}


@pytest.mark.parametrize(("host", "payload"), SERVED)
def test_render_writes_the_spelling_of_each_event_that_sends_the_payload(
    host: HookHost, payload: Payload
) -> None:
    listed = [start(payload), prompt(payload), before(Tool.SHELL, payload), stop(payload)]
    written = render(host, listed)
    assert isinstance(written, Rendered), written
    assert tuple(json.loads(written.data)["hooks"]) == WRITTEN[host, payload]


@pytest.mark.parametrize("host", [CLAUDE, CODEX])
@pytest.mark.parametrize(
    ("binding", "others"),
    [
        (start(CAMEL), ()),
        (start(CAMEL, SOURCES[-2]), ()),
        (prompt(CAMEL), ()),
        *((before(tool, CAMEL), (ToolWithPayload(tool, CAMEL),)) for tool in Tool),
    ],
)
def test_a_host_that_never_sends_the_payload_refuses_it_by_name(
    host: HookHost, binding: Binding, others: tuple[Row, ...]
) -> None:
    """The payload comes first, and each other part without a row stands beside it."""
    assert render(host, [stop(SNAKE), binding]) == MissingRows(host, (CAMEL, *others))


def test_a_missing_payload_hides_no_other_missing_part() -> None:
    tool = ToolWithPayload(Tool.SHELL, CAMEL)
    for host in (CLAUDE, CODEX):
        assert render(host, [before(Tool.SHELL, CAMEL)]) == MissingRows(host, (CAMEL, tool))
        # Both hosts can list the two sources, so there only the payload is missing.
        sources = OnlySources(frozenset({SessionSource.STARTUP, SessionSource.RESUME}), "sample")
        assert render(host, [start(CAMEL, sources)]) == MissingRows(host, (CAMEL,))


def test_copilot_has_a_matcher_for_file_edits_under_one_payload_only() -> None:
    assert rendered(COPILOT, Tool.FILE_EDIT, SNAKE) == ("PreToolUse", "Edit|Write")
    assert render(COPILOT, [before(Tool.FILE_EDIT, CAMEL)]) == MissingRows(
        COPILOT, (ToolWithPayload(Tool.FILE_EDIT, CAMEL),)
    )


@pytest.mark.parametrize(("host", "payload"), SERVED)
def test_an_event_around_another_one_is_refused(host: HookHost, payload: Payload) -> None:
    listed = [stop(payload), prompt(payload), stop(payload)]
    assert render(host, listed) == SplitEvent(host, Event.STOP, payload)


def test_a_file_can_hold_both_spellings_of_an_event_but_neither_one_twice() -> None:
    both = [stop(SNAKE), stop(SNAKE), stop(CAMEL)]
    written = render(COPILOT, both)
    assert isinstance(written, Rendered), written
    assert [(event, len(runs)) for event, runs in json.loads(written.data)["hooks"].items()] == [
        ("Stop", 2),
        ("agentStop", 1),
    ]
    assert parse(COPILOT, written.data) == tuple(exact(COPILOT, binding) for binding in both)
    split = SplitEvent(COPILOT, Event.STOP, SNAKE)
    assert render(COPILOT, [*both, stop(SNAKE)]) == split


def test_a_refused_binding_leaves_the_file_of_a_writer_as_it_was() -> None:
    kept = [stop(SNAKE), before(Tool.SHELL, CAMEL), prompt(SNAKE)]
    writer = Writer(COPILOT)
    assert [
        writer.add(position, binding, Starts.AS_READ) for position, binding in enumerate(kept)
    ] == [
        Placed(()),
        Placed((CoverageNote(1, Tool.SHELL, Coverage.NARROWER),)),
        Placed(()),
    ]
    assert writer.add(3, stop(SNAKE), Starts.AS_READ) == SplitEvent(COPILOT, Event.STOP, SNAKE)
    assert writer.add(4, start(SNAKE, SOURCES[1]), Starts.AS_READ) == MissingRows(
        COPILOT, (SOURCES[1],)
    )
    written = render(COPILOT, kept)
    assert isinstance(written, Rendered)
    assert writer.data() == written.data


def test_claude_gets_an_equal_command_once_for_each_start() -> None:
    first, again = replace(stop(SNAKE), timeout=Seconds(1, "sample")), stop(SNAKE)
    writer = Writer(CLAUDE)
    assert isinstance(writer.add(0, first, Starts.AS_READ), Placed)
    held = writer.data()
    assert writer.add(1, again, Starts.AS_READ) == RepeatedCommand(CLAUDE, Event.STOP)
    assert writer.data() == held
    assert render(CLAUDE, [first, again]) == RepeatedCommand(CLAUDE, Event.STOP)
    # Nothing starts two of these, so Claude runs each one.
    others = [start(SNAKE), *(before(tool, SNAKE) for tool in Tool), again]
    assert isinstance(render(CLAUDE, others), Rendered)


@pytest.mark.parametrize("host", [CODEX, COPILOT])
def test_another_host_gets_an_equal_command_each_time(host: HookHost) -> None:
    written = render(host, [stop(SNAKE), stop(SNAKE)])
    assert isinstance(written, Rendered)
    assert [type(entry) for entry in parse(host, written.data)] == [Exact, Exact]


def test_missing_rows_of_several_bindings_are_named_once() -> None:
    edit = before(Tool.FILE_EDIT, CAMEL)
    shown = replace(stop(CAMEL), status=STATUSES[1])
    assert render(COPILOT, [edit, edit, shown]) == MissingRows(
        COPILOT, (ToolWithPayload(Tool.FILE_EDIT, CAMEL), Field.STATUS)
    )


SAMPLE = SessionStart(
    sources=EverySource(),
    payload=SNAKE,
    command=COMMANDS[1],
    timeout=Seconds(5, "sample"),
    status=None,
)


def test_claude_gets_its_native_shape() -> None:
    root = "${CLAUDE_PLUGIN_ROOT}"
    startup = SessionStart(
        sources=OnlySources(frozenset({SessionSource.STARTUP}), "sample"),
        payload=SNAKE,
        command=COMMANDS[0],
        timeout=None,
        status=Status("Checking", "sample"),
    )
    written = render(HookHost.CLAUDE, [SAMPLE, startup])
    assert isinstance(written, Rendered)
    command = f'"{root}/hooks/a.sh" --x "{root}"'
    hook = {"type": "command", "command": "true", "statusMessage": "Checking"}
    assert json.loads(written.data) == {
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": command, "timeout": 5}]},
                {"matcher": "startup", "hooks": [hook]},
            ],
        }
    }


def test_copilot_gets_its_native_shape() -> None:
    root = "${PLUGIN_ROOT}"
    listed = [SAMPLE, before(Tool.SHELL, CAMEL), before(Tool.FILE_EDIT, SNAKE)]
    written = render(HookHost.COPILOT, listed)
    assert isinstance(written, Rendered)
    command = f'"{root}/hooks/a.sh" --x "{root}"'
    assert json.loads(written.data) == {
        "version": 1,
        "hooks": {
            "SessionStart": [{"type": "command", "bash": command, "timeoutSec": 5}],
            "preToolUse": [{"type": "command", "bash": "true", "matcher": "bash"}],
            "PreToolUse": [{"type": "command", "bash": "true", "matcher": "Edit|Write"}],
        },
    }
