"""Each host's hook file reads as bindings, and what a binding cannot state is named."""

from __future__ import annotations

import json
from dataclasses import replace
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
    SessionStart,
    Status,
    Stop,
    Tool,
)
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected, array, dumps, load, obj
from xchg.nativehooks import (
    Coverage,
    CoverageDiffers,
    CoverageNotStated,
    EvidenceKind,
    Exact,
    Feature,
    Field,
    HookHost,
    NameTable,
    NoRow,
    NoTool,
    Respelled,
    SpellingOnly,
    Unmodeled,
    Variable,
    cited_names,
    cited_rows,
    located,
    names,
    parse,
)

if TYPE_CHECKING:
    from xchg.hookbinding import Binding
    from xchg.jsonvalue import Json, JsonObject
    from xchg.nativehooks import Difference, Meaning

NAMES = (ROOT / "conformance/hooks/native-names.json").read_bytes()
EDIT = "Edit|Write|MultiEdit|NotebookEdit|apply_patch"
FOUR_BY_NAME = "^(startup|resume|clear|compact)$"
EVERY = EverySource()
STARTUP = OnlySources(frozenset({SessionSource.STARTUP}), "test")
FOUR = OnlySources(frozenset(SessionSource) - {SessionSource.FORK}, "test")
TRUE = Command("true", "test")
CLAUDE, CODEX, COPILOT = HookHost
SNAKE, CAMEL = Payload
SHELL = PreTool(tool=Tool.SHELL, payload=SNAKE, command=TRUE, timeout=None, status=None)
EDITS = PreTool(tool=Tool.FILE_EDIT, payload=SNAKE, command=TRUE, timeout=None, status=None)
START = SessionStart(sources=EVERY, payload=SNAKE, command=TRUE, timeout=None, status=None)
PROMPT = PromptSubmit(payload=SNAKE, command=TRUE, timeout=None, status=None)
NO_TOOL = NoTool.NO_TOOL
STOPPED = Stop(payload=SNAKE, command=TRUE, timeout=None, status=None)


def grouped(event: str, *hooks: JsonObject, **group: Json) -> bytes:
    """A Claude or Codex file with one group."""
    return json.dumps({"hooks": {event: [{**group, "hooks": list(hooks)}]}}).encode()


def run(command: str = "true", **fields: Json) -> JsonObject:
    return {"type": "command", "command": command, **fields}


def flat(event: str, **fields: Json) -> bytes:
    """A Copilot file with one entry."""
    entry = {"type": "command", "bash": "true", **fields}
    return json.dumps({"version": 1, "hooks": {event: [entry]}}).encode()


@pytest.mark.parametrize("table", NameTable)
def test_python_states_exactly_the_rows_that_have_evidence(table: NameTable) -> None:
    rows = cited_rows(load(NAMES, "names"), "names")[table]
    cited = [(row.host, row.name, row.evidence.kind) for row in rows]
    assert cited == [
        (host, name, kind)
        for host in HookHost
        for name, kind in names(host).rows()
        if table_of(name.meaning) is table
    ]


def test_python_states_exactly_the_variables_that_have_evidence() -> None:
    cited = [
        (row.host, row.variable) for row in cited_names(load(NAMES, "names"), "names").environment
    ]
    assert cited == [(host, found) for host in HookHost for found in names(host).environment]
    assert len(cited) == len(set(cited))


def test_python_states_exactly_the_lists_that_have_evidence() -> None:
    cited = cited_names(load(NAMES, "names"), "names").source_lists
    assert [(row.host, row.form) for row in cited] == [
        (host, named.form)
        for host in HookHost
        if not isinstance(named := names(host).named_sources, NoRow)
    ]


def test_a_root_variable_is_rewritten_and_never_only_compared() -> None:
    roots = {name.native for host in HookHost for name in names(host).root.all}
    for host in HookHost:
        assert {names(host).scope_of(root) for root in roots} == {NoRow.NO_ROW}


def table_of(meaning: Meaning) -> NameTable:
    match meaning:
        case Variable():
            return NameTable.ROOTS
        case Event():
            return NameTable.EVENTS
        case Tool():
            return NameTable.TOOLS
        case EverySource() | OnlySources():
            return NameTable.SOURCES
        case Field():
            return NameTable.STATUS


FILE: JsonObject = {"type": "FILE", "repository": "xchg", "source": "a.json"}
PAGE: JsonObject = {
    "type": "DOCUMENTATION",
    "url": "https://code.claude.com/docs/en/hooks.md",
    "quotation": "| `Stop` | When Claude finishes responding |",
    "retrieved": "2026-12-31",
}


def edited(table: NameTable, spelled: JsonObject, change: JsonObject) -> JsonObject:
    """The real table, with other fields in the one row that has the stated ones."""
    document = obj(load(NAMES, "names"), "names")
    rows = [obj(row, "row") for row in array(document[table], "rows")]
    (found,) = [row for row in rows if spelled.items() <= row.items()]
    listed: list[Json] = [{**row, **change} if row is found else row for row in rows]
    return {**document, table.value: listed}


BARE: JsonObject = {"host": "claude", "written": True, "evidence": FILE}
"""What every row has, and nothing that it states."""
SET: JsonObject = {
    "host": "claude",
    "variable": "A",
    "extent": "NAME",
    "scope": "EVERY_HOOK",
    "evidence": PAGE,
}
"""A variable that a host sets."""
AB: JsonObject = {**SET, "variable": "AB"}
UNSCOPED: JsonObject = {field: value for field, value in SET.items() if field != "scope"}
STOP: JsonObject = {"host": "claude", "native": "Stop"}


def names_document(evidence: Json, **fields: Json) -> Json:
    """The real table, with other evidence in one event row."""
    return {**edited(NameTable.EVENTS, STOP, {"evidence": evidence}), **fields}


@pytest.mark.parametrize(
    ("evidence", "kind"), [(FILE, EvidenceKind.FILE), (PAGE, EvidenceKind.DOCUMENTATION)]
)
def test_a_row_has_evidence_of_one_of_two_kinds(evidence: Json, kind: EvidenceKind) -> None:
    rows = cited_rows(names_document(evidence), "names")[NameTable.EVENTS]
    (row,) = [row for row in rows if (row.host, row.name.native) == (CLAUDE, "Stop")]
    assert row.evidence.kind is kind


CLAUDE_LIST: JsonObject = {"host": "claude", "form": "BAR_OR_COMMA", "evidence": [PAGE]}
CODEX_LIST: JsonObject = {"host": "codex", "form": "BAR", "evidence": [PAGE]}
LISTS: list[Json] = [CLAUDE_LIST, CODEX_LIST]
ILLEGAL_LISTS: list[tuple[JsonObject, str]] = [
    ({"form": "COMMA"}, "INVALID_SHAPE"),
    ({"form": None}, "INVALID_SHAPE"),
    ({"host": "amp"}, "INVALID_SHAPE"),
    ({"evidence": []}, "INVALID_SHAPE"),
    ({"evidence": PAGE}, "INVALID_SHAPE"),
    ({"evidence": [FILE]}, "INVALID_SHAPE"),
    ({"written": True}, "UNKNOWN_FIELD"),
]
"""A change to the list of Codex, and the code of its rejection."""
COPILOT_BASH: JsonObject = {"host": "copilot", "native": "preToolUse"}
COPILOT_STOP: JsonObject = {"host": "copilot", "native": "Stop"}
COPILOT_EDIT: JsonObject = {"host": "copilot", "tool": "FILE_EDIT"}
WRITTEN: JsonObject = {"written": True}
READ_ONLY: JsonObject = {"written": False}


def codex_list(change: JsonObject) -> Json:
    """The lists of both hosts, with other fields in the one of Codex."""
    return [CLAUDE_LIST, {**CODEX_LIST, **change}]


@pytest.mark.parametrize(
    ("document", "stated"),
    [
        (
            edited(NameTable.TOOLS, {"host": "codex", "matcher": "^Bash$"}, WRITTEN),
            "two written rows for SHELL with SNAKE_CASE on codex",
        ),
        (
            edited(NameTable.TOOLS, COPILOT_EDIT, READ_ONLY),
            "writes FILE_EDIT with SNAKE_CASE on copilot as nothing",
        ),
        (
            edited(NameTable.TOOLS, COPILOT_BASH, READ_ONLY),
            "writes SHELL with CAMEL_CASE on copilot as nothing",
        ),
        (edited(NameTable.TOOLS, COPILOT_BASH, {"matcher": "sh"}), "('preToolUse', 'sh')"),
        (
            edited(NameTable.TOOLS, COPILOT_BASH, {"native": "PreToolUse"}),
            "two written rows for SHELL with SNAKE_CASE",
        ),
        (
            edited(NameTable.TOOLS, COPILOT_EDIT, {"native": "preToolUse"}),
            "writes FILE_EDIT with CAMEL_CASE on copilot as ('preToolUse', 'Edit|Write'), "
            "but render writes nothing",
        ),
        (
            edited(NameTable.EVENTS, COPILOT_STOP, {"payload": "CAMEL_CASE"}),
            "two written rows for STOP with CAMEL_CASE",
        ),
        (
            edited(NameTable.EVENTS, COPILOT_STOP, READ_ONLY),
            "writes STOP with SNAKE_CASE on copilot as nothing",
        ),
        (
            edited(NameTable.EVENTS, STOP, {"payload": "CAMEL_CASE"}),
            "writes STOP with CAMEL_CASE on claude as (None, 'Stop'), but render writes nothing",
        ),
        (edited(NameTable.EVENTS, STOP, {"native": "Halt"}), "writes STOP with SNAKE_CASE"),
        (
            edited(NameTable.ROOTS, {"variable": "COPILOT_PLUGIN_ROOT"}, WRITTEN),
            "two written rows for ROOT",
        ),
        (
            edited(NameTable.SOURCES, {"host": "codex", "matcher": "*"}, WRITTEN),
            "two written rows for every session source",
        ),
        (
            edited(NameTable.SOURCES, {"host": "codex", "matcher": FOUR_BY_NAME}, READ_ONLY),
            "the session sources STARTUP, RESUME, CLEAR, COMPACT on codex as nothing",
        ),
        (
            edited(NameTable.STATUS, {"host": "codex"}, READ_ONLY),
            "writes STATUS on codex as nothing",
        ),
        (
            edited(NameTable.SOURCES, {"matcher": FOUR_BY_NAME}, {"host": "claude"}),
            "on claude as (None, '^(startup|resume|clear|compact)$'), but render writes nothing",
        ),
        (names_document(FILE, sourceLists=[CLAUDE_LIST]), "has nothing for codex"),
        (
            names_document(FILE, sourceLists=codex_list({"form": "BAR_OR_COMMA"})),
            "has BAR_OR_COMMA for codex, but parse and render use BAR",
        ),
        (
            names_document(FILE, sourceLists=[*LISTS, {**CODEX_LIST, "host": "copilot"}]),
            "has BAR for copilot, but parse and render use nothing",
        ),
    ],
)
def test_a_table_whose_written_rows_are_not_those_of_render_rejects(
    document: Json, stated: str
) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = cited_rows(document, "names")
    assert rejection.value.code == "WRITTEN_NAME_CONFLICT"
    assert stated in rejection.value.message


@pytest.mark.parametrize(
    ("document", "code"),
    [
        (names_document(FILE, schemaVersion=1), "UNSUPPORTED_NATIVE_NAMES"),
        (names_document(FILE, schemaVersion=2), "UNSUPPORTED_NATIVE_NAMES"),
        (names_document(FILE, schemaVersion=3), "UNSUPPORTED_NATIVE_NAMES"),
        (names_document(FILE, schemaVersion=4), "UNSUPPORTED_NATIVE_NAMES"),
        (names_document(FILE, schemaVersion=True), "UNSUPPORTED_NATIVE_NAMES"),
        (names_document(FILE, type="OTHER"), "UNSUPPORTED_NATIVE_NAMES"),
        (names_document(FILE, other=[]), "UNKNOWN_FIELD"),
        (names_document(FILE, roots=None), "INVALID_SHAPE"),
        (names_document(FILE, environment=None), "INVALID_SHAPE"),
        (names_document(FILE, environment=[{**SET, "evidence": FILE}]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[{**SET, "variable": "A-B"}]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[{**SET, "extent": "TEMPLATE"}]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[{**SET, "variable": "{{a}}"}]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[SET, SET]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[{**SET, "extent": "PREFIX"}, AB]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[AB, {**SET, "extent": "PREFIX"}]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[{**SET, "extent": "ANY"}]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[{**SET, "host": "amp"}]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[{**SET, "scope": "SOME"}]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[UNSCOPED]), "INVALID_SHAPE"),
        (names_document(FILE, environment=[{**SET, "written": False}]), "UNKNOWN_FIELD"),
        (names_document(FILE, sourceLists=None), "INVALID_SHAPE"),
        (names_document(FILE, sourceLists=[*LISTS, CODEX_LIST]), "INVALID_SHAPE"),
        *(
            (names_document(FILE, sourceLists=codex_list(change)), code)
            for change, code in ILLEGAL_LISTS
        ),
        (names_document(None), "INVALID_SHAPE"),
        (names_document({**FILE, "type": "HEARSAY"}), "INVALID_SHAPE"),
        (names_document({**FILE, "repository": "other"}), "INVALID_SHAPE"),
        (names_document({**FILE, "source": ""}), "INVALID_SHAPE"),
        (names_document({**FILE, "url": PAGE["url"]}), "UNKNOWN_FIELD"),
        (names_document({**PAGE, "source": "a.json"}), "UNKNOWN_FIELD"),
        (names_document({**PAGE, "url": "http://code.claude.com/docs"}), "INVALID_SHAPE"),
        (names_document({**PAGE, "url": "https://["}), "INVALID_SHAPE"),
        (names_document({**PAGE, "quotation": ""}), "INVALID_SHAPE"),
        (names_document({**PAGE, "retrieved": "2026-02-30"}), "INVALID_SHAPE"),
        (names_document({**PAGE, "retrieved": "20261231"}), "INVALID_SHAPE"),
        (names_document({**PAGE, "retrieved": None}), "INVALID_SHAPE"),
        (edited(NameTable.EVENTS, STOP, {"written": None}), "INVALID_SHAPE"),
        (edited(NameTable.EVENTS, STOP, {"written": 1}), "INVALID_SHAPE"),
        (edited(NameTable.EVENTS, STOP, {"matcher": "x"}), "UNKNOWN_FIELD"),
        (edited(NameTable.EVENTS, STOP, {"event": "HALT"}), "INVALID_SHAPE"),
        (edited(NameTable.TOOLS, COPILOT_BASH, {"tool": "Bash"}), "INVALID_SHAPE"),
        (edited(NameTable.TOOLS, COPILOT_BASH, {"coverage": None}), "INVALID_SHAPE"),
        (edited(NameTable.TOOLS, COPILOT_BASH, {"coverage": "UNKNOWN"}), "INVALID_SHAPE"),
        (edited(NameTable.EVENTS, STOP, {"coverage": "EXACT"}), "UNKNOWN_FIELD"),
        (edited(NameTable.TOOLS, COPILOT_BASH, {"native": "Nope"}), "INVALID_SHAPE"),
        (edited(NameTable.TOOLS, COPILOT_BASH, {"native": "agentStop"}), "INVALID_SHAPE"),
        (
            names_document(PAGE, sources=[{**BARE, "sources": {"type": "EVERY"}}]),
            "INVALID_SHAPE",
        ),
    ],
)
def test_a_table_of_another_shape_rejects(document: Json, code: str) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = cited_rows(document, "names")
    assert rejection.value.code == code


def test_a_repeated_variable_is_named_with_its_host() -> None:
    other: JsonObject = {**SET, "host": "codex"}
    assert cited_names(names_document(FILE, environment=[SET, other, AB]), "names")
    with pytest.raises(Rejected) as rejection:
        _ = cited_names(names_document(FILE, environment=[SET, other, SET]), "names")
    assert "names.environment[2] states 'A' of claude again" in rejection.value.message


@pytest.mark.parametrize("host", HookHost)
def test_one_native_name_has_one_meaning(host: HookHost) -> None:
    """A matcher of a tool belongs to one spelling of its event, so both together are the name."""
    spelled = [(table_of(name.meaning), name.spelling) for name, _ in names(host).rows()]
    assert len(spelled) == len(set(spelled))


def without(field: str) -> Json:
    """The real table, with an event row that lacks one field."""
    document = obj(load(NAMES, "names"), "names")
    first, *rest = [obj(row, "row") for row in array(document["events"], "rows")]
    return {**document, "events": [{k: v for k, v in first.items() if k != field}, *rest]}


@pytest.mark.parametrize(
    ("document", "code", "message"),
    [
        (without("payload"), "INVALID_SHAPE", "names.events[0] has no field 'payload'"),
        (
            edited(NameTable.EVENTS, STOP, {"payload": "KEBAB_CASE"}),
            "INVALID_SHAPE",
            "names.events[3].payload",
        ),
        (
            edited(NameTable.EVENTS, STOP, {"payload": None}),
            "INVALID_SHAPE",
            "names.events[3].payload",
        ),
        (
            edited(NameTable.TOOLS, COPILOT_BASH, {"payload": "CAMEL_CASE"}),
            "UNKNOWN_FIELD",
            "payload",
        ),
    ],
)
def test_an_event_row_and_no_other_states_its_payload(
    document: Json, code: str, message: str
) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = cited_rows(document, "names")
    assert rejection.value.code == code
    assert message in rejection.value.message


def test_each_payload_has_its_own_spelling_of_every_event() -> None:
    for host in (CLAUDE, CODEX):
        assert names(host).events(CAMEL) is NoRow.NO_ROW
    for payload, lower in ((CAMEL, True), (SNAKE, False)):
        events = names(COPILOT).events(payload)
        assert not isinstance(events, NoRow)
        assert {events.event(event).native[0].islower() for event in Event} == {lower}


@pytest.mark.parametrize(
    ("payload", "stated"), [(CAMEL, ("bash", Coverage.NARROWER)), (SNAKE, ("Bash", Coverage.EXACT))]
)
def test_a_lookup_of_a_tool_gives_the_coverage_of_each_matcher(
    payload: Payload, stated: tuple[str, Coverage]
) -> None:
    events = names(COPILOT).events(payload)
    assert not isinstance(events, NoRow)
    shell = events.tool(Tool.SHELL)
    assert not isinstance(shell, NoRow)
    assert [(name.native, name.coverage) for name in shell.all] == [stated]


@pytest.mark.parametrize("host", HookHost)
def test_a_root_variable_is_the_one_that_projections_write(host: HookHost) -> None:
    assert names(host).root.written.native == HOSTS[host].convention.root_name


def test_a_claude_file_reads_as_a_binding() -> None:
    data = grouped(
        "SessionStart",
        run('"${CLAUDE_PLUGIN_ROOT}/a" "$CLAUDE_PLUGIN_ROOT"', timeout=10, statusMessage="Loading"),
        matcher="startup",
    )
    binding = SessionStart(
        sources=STARTUP,
        payload=SNAKE,
        command=Command('"${XCHG_PLUGIN_ROOT}/a" "$XCHG_PLUGIN_ROOT"', "test"),
        timeout=Seconds(10, "test"),
        status=Status("Loading", "test"),
    )
    assert parse(HookHost.CLAUDE, data) == (Exact(binding, NO_TOOL),)


def test_codex_entries_keep_the_order_of_the_file() -> None:
    document = {
        "hooks": {
            "Stop": [{"hooks": [run("a")]}, {"hooks": [run("b")]}],
            "PostToolUse": [{"hooks": [run()]}],
            "UserPromptSubmit": [{"hooks": [run("$PLUGIN_ROOT/c")]}],
            "PreToolUse": [{"matcher": EDIT, "hooks": [run("d")]}],
        }
    }
    assert parse(HookHost.CODEX, json.dumps(document).encode()) == (
        Exact(replace(STOPPED, command=Command("a", "test")), NO_TOOL),
        Exact(replace(STOPPED, command=Command("b", "test")), NO_TOOL),
        Unmodeled(Feature.UNKNOWN_EVENT, "PostToolUse[0]"),
        Exact(replace(PROMPT, command=Command("$XCHG_PLUGIN_ROOT/c", "test")), NO_TOOL),
        Exact(replace(EDITS, command=Command("d", "test")), Coverage.NOT_STATED),
    )


def test_a_copilot_file_reads_as_a_binding() -> None:
    assert parse(HookHost.COPILOT, flat("preToolUse", matcher="bash", timeoutSec=5)) == (
        Exact(
            PreTool(
                tool=Tool.SHELL,
                payload=CAMEL,
                command=TRUE,
                timeout=Seconds(5, "test"),
                status=None,
            ),
            Coverage.NARROWER,
        ),
    )


@pytest.mark.parametrize(
    ("host", "data", "payload"),
    [
        (HookHost.CLAUDE, grouped("SessionStart", run()), SNAKE),
        (HookHost.CODEX, grouped("SessionStart", run()), SNAKE),
        (HookHost.COPILOT, flat("sessionStart"), CAMEL),
        (HookHost.COPILOT, flat("SessionStart"), SNAKE),
    ],
)
def test_an_entry_without_a_matcher_means_every_source(
    host: HookHost, data: bytes, payload: Payload
) -> None:
    assert parse(host, data) == (Exact(replace(START, payload=payload), NO_TOOL),)


def test_a_matcher_that_lists_sources_leaves_out_every_other_one() -> None:
    (entry,) = parse(HookHost.CODEX, grouped("SessionStart", run(), matcher=FOUR_BY_NAME))
    assert entry == Exact(replace(START, sources=FOUR), NO_TOOL)


def only(*sources: SessionSource) -> OnlySources:
    return OnlySources(frozenset(sources), "test")


EACH_SOURCE = tuple((source.value.lower(), only(source)) for source in SessionSource)
READ = [
    *(
        (host, "SessionStart", m, replace(START, sources=s))
        for host in (CLAUDE, CODEX)
        for m, s in (*EACH_SOURCE, ("*", EVERY), ("", EVERY))
    ),
    *(
        (CODEX, "SessionStart", m, replace(START, sources=s))
        for m, s in (
            ("startup|resume", only(SessionSource.STARTUP, SessionSource.RESUME)),
            ("^compact$", only(SessionSource.COMPACT)),
            ("startup|resume|clear|compact|fork", only(*SessionSource)),
        )
    ),
    *(
        (host, event, None, binding)
        for host, event, binding in (
            (CLAUDE, "UserPromptSubmit", PROMPT),
            (CLAUDE, "Stop", STOPPED),
            (CODEX, "UserPromptSubmit", PROMPT),
            (CODEX, "Stop", STOPPED),
            (COPILOT, "UserPromptSubmit", PROMPT),
            (COPILOT, "Stop", STOPPED),
        )
    ),
    (COPILOT, "userPromptSubmitted", None, replace(PROMPT, payload=CAMEL)),
    (COPILOT, "agentStop", None, replace(STOPPED, payload=CAMEL)),
    (COPILOT, "SessionStart", None, START),
    *(
        (host, "PreToolUse", m, SHELL)
        for host, m in (
            (CLAUDE, "Bash"),
            (CLAUDE, "^Bash$"),
            (CODEX, "Bash"),
            (CODEX, "^Bash$"),
            (COPILOT, "Bash"),
        )
    ),
    *(
        (host, "PreToolUse", m, EDITS)
        for host, m in (
            (CLAUDE, "Edit|Write|NotebookEdit"),
            (CLAUDE, "Edit|Write"),
            (CLAUDE, "Edit, Write"),
            (CODEX, "Edit|Write"),
            (CODEX, "apply_patch"),
            (CODEX, "^apply_patch$"),
            (CODEX, "Edit"),
            (CODEX, "Write"),
            (COPILOT, "Edit|Write"),
        )
    ),
]


@pytest.mark.parametrize(("host", "event", "matcher", "binding"), READ)
def test_each_documented_spelling_reads_as_its_binding(
    host: HookHost, event: str, matcher: str | None, binding: object
) -> None:
    stated: JsonObject = {} if matcher is None else {"matcher": matcher}
    data = flat(event, **stated) if host is COPILOT else grouped(event, run(), **stated)
    (entry,) = parse(host, data)
    assert not isinstance(entry, Unmodeled), entry
    assert entry.binding == binding


@pytest.mark.parametrize(
    ("host", "variable"),
    [
        (CODEX, "CLAUDE_PLUGIN_ROOT"),
        (COPILOT, "CLAUDE_PLUGIN_ROOT"),
        (COPILOT, "COPILOT_PLUGIN_ROOT"),
    ],
)
def test_each_documented_root_variable_reads_as_the_neutral_one(
    host: HookHost, variable: str
) -> None:
    text = f'"${{{variable}}}/a" $PLUGIN_ROOT/b'
    data = flat("agentStop", bash=text) if host is COPILOT else grouped("Stop", run(text))
    command = Command('"${XCHG_PLUGIN_ROOT}/a" $XCHG_PLUGIN_ROOT/b', "test")
    payload = CAMEL if host is COPILOT else SNAKE
    binding = replace(STOPPED, payload=payload, command=command)
    assert parse(host, data) == (SpellingOnly(binding, NO_TOOL),)


CHANGED: list[tuple[HookHost, bytes, Binding, tuple[Difference, ...]]] = [
    (
        CODEX,
        grouped("PreToolUse", run(), matcher="^Bash$"),
        SHELL,
        (CoverageDiffers(Coverage.EXACT, Coverage.NOT_STATED),),
    ),
    (CODEX, grouped("PreToolUse", run(), matcher="Write"), EDITS, (CoverageNotStated(),)),
    *(
        (
            CLAUDE,
            grouped("PreToolUse", run(), matcher=matcher),
            EDITS,
            (CoverageDiffers(Coverage.NARROWER, Coverage.EXACT),),
        )
        for matcher in ("Edit|Write", "Edit, Write")
    ),
]


@pytest.mark.parametrize(("host", "data", "binding", "stated"), CHANGED)
def test_a_spelling_that_render_would_change_is_reported_with_each_difference(
    host: HookHost, data: bytes, binding: Binding, stated: tuple[Difference, ...]
) -> None:
    (entry,) = parse(host, data)
    assert isinstance(entry, Respelled), entry
    assert (entry.binding, entry.differences) == (binding, stated)


@pytest.mark.parametrize(
    ("host", "data", "binding", "coverage"),
    [
        (
            COPILOT,
            flat("preToolUse", matcher="bash"),
            replace(SHELL, payload=CAMEL),
            Coverage.NARROWER,
        ),
        (COPILOT, flat("PreToolUse", matcher="Bash"), SHELL, Coverage.EXACT),
        (COPILOT, flat("PreToolUse", matcher="Edit|Write"), EDITS, Coverage.EXACT),
        (
            CLAUDE,
            grouped("PreToolUse", run(), matcher="Edit|Write|NotebookEdit"),
            EDITS,
            Coverage.EXACT,
        ),
        (COPILOT, flat("SessionStart"), START, NO_TOOL),
        (COPILOT, flat("UserPromptSubmit"), PROMPT, NO_TOOL),
        (COPILOT, flat("Stop"), STOPPED, NO_TOOL),
        # A matcher without a stated coverage changes nothing when it is written as it was.
        (CODEX, grouped("PreToolUse", run(), matcher="Bash"), SHELL, Coverage.NOT_STATED),
    ],
)
def test_the_written_spelling_reads_as_exact(
    host: HookHost, data: bytes, binding: Binding, coverage: Coverage | NoTool
) -> None:
    assert parse(host, data) == (Exact(binding, coverage),)


UNMODELED = [
    (CLAUDE, grouped("sessionStart", run()), Feature.UNKNOWN_EVENT, "sessionStart[0]"),
    (
        CLAUDE,
        grouped("PostToolUse", run(), matcher="Bash"),
        Feature.UNKNOWN_EVENT,
        "PostToolUse[0]",
    ),
    (CODEX, grouped("sessionStart", run()), Feature.UNKNOWN_EVENT, "sessionStart[0]"),
    (COPILOT, flat("stop"), Feature.UNKNOWN_EVENT, "stop[0]"),
    *(
        (host, grouped(event, run(), matcher=matcher), Feature.MATCHER, f"{event}[0].matcher")
        for host, event, matcher in (
            (CLAUDE, "SessionStart", FOUR_BY_NAME),
            (CLAUDE, "PreToolUse", "Bash|PowerShell"),
            (CLAUDE, "PreToolUse", "Edit"),
            (CLAUDE, "PreToolUse", "Write|Edit"),
            (CLAUDE, "PreToolUse", "bash"),
            (CLAUDE, "PreToolUse", "*"),
            (CLAUDE, "Stop", "x"),
            (CLAUDE, "SessionStart", "^startup$"),
            (CLAUDE, "SessionStart", " "),
            (CODEX, "SessionStart", "^startup$"),
            (CODEX, "PreToolUse", "Edit|Write|Read"),
            (CODEX, "PreToolUse", EDIT + "|Bash"),
            (CODEX, "PreToolUse", "bash"),
            (CODEX, "PreToolUse", ""),
            (CODEX, "Stop", "*"),
            (CODEX, "UserPromptSubmit", "x"),
        )
    ),
    *(
        (host, grouped(event, run(), matcher=None), Feature.MATCHER, f"{event}[0].matcher")
        for host, event in (
            (CLAUDE, "SessionStart"),
            (CODEX, "SessionStart"),
            (CODEX, "UserPromptSubmit"),
            (CODEX, "PreToolUse"),
            (CODEX, "Stop"),
        )
    ),
    (COPILOT, flat("sessionStart", matcher=None), Feature.MATCHER, "sessionStart[0].matcher"),
    (CODEX, grouped("Other", run(), matcher=None), Feature.UNKNOWN_EVENT, "Other[0]"),
    (CODEX, grouped("PreToolUse", run()), Feature.MATCHER, "PreToolUse[0].matcher"),
    *(
        (COPILOT, flat(event, matcher=matcher), Feature.MATCHER, f"{event}[0].matcher")
        for event, matcher in (
            ("preToolUse", EDIT),
            # The matchers of one spelling of the event mean nothing under the other one.
            ("preToolUse", "Bash"),
            ("preToolUse", "Edit|Write"),
            ("PreToolUse", "bash"),
            ("SessionStart", "startup"),
        )
    ),
    (COPILOT, flat("sessionStart", matcher="startup"), Feature.MATCHER, "sessionStart[0].matcher"),
    (
        CODEX,
        grouped("Stop", run(additionalContextLimit=1)),
        Feature.EXTRA_FIELD,
        "Stop[0].hooks[0].additionalContextLimit",
    ),
    (CODEX, grouped("Stop", run(), once=True), Feature.EXTRA_FIELD, "Stop[0].once"),
    (
        COPILOT,
        flat("preToolUse", matcher="bash", statusMessage="x"),
        Feature.EXTRA_FIELD,
        "preToolUse[0].statusMessage",
    ),
    (
        CODEX,
        grouped("Stop", {"type": "prompt", "prompt": "x"}),
        Feature.HOOK_TYPE,
        "Stop[0].hooks[0]",
    ),
    (COPILOT, flat("sessionStart", type="prompt"), Feature.HOOK_TYPE, "sessionStart[0]"),
    (
        COPILOT,
        flat("sessionStart", powershell="x"),
        Feature.POWERSHELL,
        "sessionStart[0].powershell",
    ),
    # A reason that is about the whole entry comes once, whatever the number of its commands is.
    (CODEX, grouped("Other", run("a"), run("b")), Feature.UNKNOWN_EVENT, "Other[0]"),
    (CODEX, grouped("Stop", run("a"), run("b"), once=True), Feature.EXTRA_FIELD, "Stop[0].once"),
    (CODEX, grouped("Stop", run("a"), run("b"), matcher="x"), Feature.MATCHER, "Stop[0].matcher"),
    (CODEX, grouped("Stop"), Feature.NO_COMMAND, "Stop[0].hooks"),
    *(
        (host, grouped(event, run(command)), Feature.ROOT_VARIABLE, f"{event}[0].hooks[0].command")
        for host, event, command in (
            (CLAUDE, "SessionStart", "$PLUGIN_ROOT/a"),
            (CLAUDE, "SessionStart", "${CLAUDE_PLUGIN_ROOT%/}/a"),
            (CODEX, "Stop", "${COPILOT_PLUGIN_ROOT}/a"),
            (CODEX, "Stop", "${XCHG_PLUGIN_ROOT}/a"),
            (CODEX, "Stop", "$XCHG_PLUGIN_ROOT/a"),
            (CODEX, "Stop", "echo $$PLUGIN_ROOT"),
            (CODEX, "Stop", "echo '$PLUGIN_ROOT'"),
            (CODEX, "Stop", "echo '${PLUGIN_ROOT}'"),
            (CODEX, "Stop", 'echo "\\$PLUGIN_ROOT"'),
            (CLAUDE, "SessionStart", "echo '$CLAUDE_PLUGIN_ROOT'"),
            (CLAUDE, "SessionStart", "echo $$CLAUDE_PLUGIN_ROOT ${CLAUDE_PLUGIN_ROOT}"),
            (CLAUDE, "SessionStart", 'CLAUDE_PLUGIN_ROOT=/opt/x; "$CLAUDE_PLUGIN_ROOT/a"'),
            (CODEX, "Stop", 'PLUGIN_ROOT=/opt/x; "$PLUGIN_ROOT/a"'),
            (CLAUDE, "SessionStart", 'cat <<"EOF"\n$CLAUDE_PLUGIN_ROOT\nEOF'),
            (CODEX, "Stop", 'cat <<"EOF"\n$PLUGIN_ROOT\nEOF'),
            (CLAUDE, "SessionStart", "'${CLAUDE_PLUGIN_ROOT}/a'"),
            (CODEX, "Stop", '"$PLUGIN_ROOT/a" "$HOME"'),
            (CODEX, "Stop", "printenv PLUGIN_ROOT"),
            (CLAUDE, "SessionStart", "env | grep CLAUDE_PLUGIN_ROOT"),
            (CODEX, "Stop", '"$MY_PLUGIN_ROOT/a"'),
            (CODEX, "Stop", '"$PLUGIN_\\\nROOT/a"'),
            (CLAUDE, "SessionStart", '"$CLAUDE_PLUGIN_\\\nROOT/a"'),
            (CODEX, "Stop", 'printenv PLUGIN_"ROOT"'),
        )
    ),
    *(
        (COPILOT, flat("sessionStart", bash=bash), Feature.ROOT_VARIABLE, "sessionStart[0].bash")
        for bash in (
            "echo '$PLUGIN_ROOT'",
            'PLUGIN_ROOT=/opt/x; "$PLUGIN_ROOT/a"',
            'cat <<"EOF"\n$PLUGIN_ROOT\nEOF',
            '"$PLUGIN_\\\nROOT/a"',
        )
    ),
    *(
        (CODEX, grouped("Stop", run(timeout=value)), Feature.TIMEOUT, "Stop[0].hooks[0].timeout")
        for value in (0, -1, 1.5, 10.0, 2**31, None)
    ),
    (
        CLAUDE,
        grouped("SessionStart", run(timeout=None)),
        Feature.TIMEOUT,
        "SessionStart[0].hooks[0].timeout",
    ),
    (COPILOT, flat("sessionStart", timeoutSec=None), Feature.TIMEOUT, "sessionStart[0].timeoutSec"),
    *(
        (
            host,
            grouped(event, run(statusMessage=status)),
            Feature.STATUS,
            f"{event}[0].hooks[0].statusMessage",
        )
        for host, event, status in (
            (CODEX, "Stop", "a\nb"),
            (CODEX, "Stop", None),
            (CLAUDE, "SessionStart", None),
        )
    ),
]


@pytest.mark.parametrize(("host", "data", "feature", "where"), UNMODELED)
def test_what_a_binding_cannot_state_is_named(
    host: HookHost, data: bytes, feature: Feature, where: str
) -> None:
    assert parse(host, data) == (Unmodeled(feature, where),)


@pytest.mark.parametrize("host", HookHost)
@pytest.mark.parametrize(
    "text",
    ["echo '$HOME' $$ \\a", 'A=1; $PLUGIN_DIR/a "$ROOT"\n#', 'lint \\\n  --all "$PLUGIN_\\\nDIR"'],
)
def test_a_command_without_a_root_variable_reads_as_its_own_text(host: HookHost, text: str) -> None:
    data = (
        flat("sessionStart", bash=text) if host is COPILOT else grouped("SessionStart", run(text))
    )
    payload = CAMEL if host is COPILOT else SNAKE
    binding = replace(START, payload=payload, command=Command(text, "test"))
    assert parse(host, data) == (Exact(binding, NO_TOOL),)


def test_every_feature_has_a_native_entry_that_shows_it() -> None:
    # A repeated command stands beside the first one, so no entry has it alone.
    alone = {feature for _, _, feature, _ in UNMODELED}
    assert alone | {Feature.REPEATED_COMMAND, Feature.REFUSED_EVENT} == set(Feature)


def test_a_file_level_field_is_named_beside_the_entries() -> None:
    document = {"description": "x", "hooks": {"Stop": [{"hooks": [run()]}]}}
    assert parse(HookHost.CODEX, json.dumps(document).encode()) == (
        Unmodeled(Feature.EXTRA_FIELD, "description"),
        Exact(STOPPED, NO_TOOL),
    )


@pytest.mark.parametrize(
    ("host", "document", "code"),
    [
        (CLAUDE, b"{", "INVALID_JSON"),
        (CLAUDE, b"[]", "INVALID_SHAPE"),
        (CLAUDE, b"{}", "INVALID_SHAPE"),
        (CLAUDE, b'{"hooks": []}', "INVALID_SHAPE"),
        (CLAUDE, b'{"hooks": {"Stop": {}}}', "INVALID_SHAPE"),
        (CLAUDE, b'{"hooks": {"Stop": [{}]}}', "INVALID_SHAPE"),
        (CLAUDE, b'{"hooks": {"Stop": [{"hooks": [{}]}]}}', "INVALID_SHAPE"),
        (CLAUDE, grouped("Stop", {"type": "command"}), "INVALID_SHAPE"),
        (CLAUDE, grouped("Stop", run("")), "INVALID_SHAPE"),
        (CLAUDE, grouped("Stop", run(timeout="1")), "INVALID_SHAPE"),
        (CLAUDE, grouped("Stop", run(statusMessage=1)), "INVALID_SHAPE"),
        (CLAUDE, grouped("Stop", run(), matcher=1), "INVALID_SHAPE"),
        (CLAUDE, flat("sessionStart"), "INVALID_SHAPE"),
        (COPILOT, grouped("Stop", run()), "INVALID_SHAPE"),
        (COPILOT, b'{"version": 2, "hooks": {}}', "INVALID_SHAPE"),
        (COPILOT, b'{"version": true, "hooks": {}}', "INVALID_SHAPE"),
        (COPILOT, b'{"version": 1, "hooks": {"Stop": [{"type": "command"}]}}', "INVALID_SHAPE"),
    ],
)
def test_a_file_of_another_shape_rejects(host: HookHost, document: bytes, code: str) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = parse(host, document)
    assert rejection.value.code == code
    assert host.value in rejection.value.message


def test_only_the_last_of_equal_commands_in_an_entry_is_a_binding_of_claude() -> None:
    first = Unmodeled(Feature.REPEATED_COMMAND, "Stop[0].hooks[0].command")
    found = parse(CLAUDE, grouped("Stop", run("same", timeout=1), run("other"), run("same")))
    assert found == (first, *parse(CLAUDE, grouped("Stop", run("other"), run("same"))))


def test_codex_runs_each_of_equal_commands() -> None:
    found = parse(CODEX, grouped("Stop", run("same"), run("other"), run("same")))
    assert [type(entry) for entry in found] == [SpellingOnly] * 3


REPEATED = Unmodeled(Feature.REPEATED_COMMAND, "PreToolUse[0].hooks[0].command")


def entries(event: str, *groups: tuple[str | None, JsonObject]) -> bytes:
    """One native entry for each matcher and command. None is an entry without a matcher."""
    native: list[Json] = [
        {**({} if matcher is None else {"matcher": matcher}), "hooks": [hook]}
        for matcher, hook in groups
    ]
    return dumps({"hooks": {event: native}})


def kinds(host: HookHost, data: bytes) -> list[str]:
    return [
        entry.feature if isinstance(entry, Unmodeled) else "binding" for entry in parse(host, data)
    ]


@pytest.mark.parametrize(
    ("event", "first", "last", "expected"),
    [
        ("Stop", None, None, ["REPEATED_COMMAND", "binding"]),
        ("PreToolUse", "Bash", "Bash", ["REPEATED_COMMAND", "binding"]),
        ("PreToolUse", "Bash", "^Bash$", ["REPEATED_COMMAND", "binding"]),
        ("PreToolUse", "Bash", "Edit|Write", ["binding", "binding"]),
        ("SessionStart", "startup", "startup|resume", ["REPEATED_COMMAND", "binding"]),
        ("SessionStart", "startup|resume", "resume", ["binding", "REPEATED_COMMAND"]),
        ("SessionStart", None, "startup|resume", ["binding", "REPEATED_COMMAND"]),
        ("SessionStart", "startup|resume", "resume|clear", ["REPEATED_COMMAND", "binding"]),
        ("SessionStart", "startup", None, ["REPEATED_COMMAND", "binding"]),
        ("SessionStart", "startup", "resume", ["binding", "binding"]),
        # The last one runs for a shell command too. So the first one still starts once there.
        ("PreToolUse", "Bash", None, ["binding", "MATCHER"]),
    ],
)
def test_one_of_equal_commands_that_one_event_can_start_is_a_binding_of_claude(
    event: str, first: str | None, last: str | None, expected: list[str]
) -> None:
    data = entries(event, (first, run("same", timeout=1)), (last, run("same")))
    assert kinds(CLAUDE, data) == expected


HOOK_TYPES: dict[str, JsonObject] = {
    "command": run("other"),
    "prompt": {"type": "prompt", "prompt": "x"},
    "agent": {"type": "agent", "prompt": "x"},
    "http": {"type": "http", "url": "http://127.0.0.1:9/x"},
    "mcp_tool": {"type": "mcp_tool", "server": "s", "tool": "t"},
}
EVERY_TYPE = {"if", "timeout", "statusMessage", "once"}
CHECKED: dict[str, set[str]] = {
    "command": {
        *("shell", "args", "async", "asyncRewake", "rewakeMessage", "rewakeSummary", "onFailure")
    },
    "prompt": {"model", "continueOnBlock"},
    "agent": {"model"},
    "http": {"headers", "allowedEnvVars", "onFailure"},
    "mcp_tool": {"input"},
}
"""The other optional fields whose null value stopped the event. Claude 2.1.358 ran each pair."""
FIELDS = sorted(EVERY_TYPE.union(*CHECKED.values()))
NULLS = [(kind, field) for kind in HOOK_TYPES for field in FIELDS]


def changed(kind: str, **fields: Json) -> JsonObject:
    return {**HOOK_TYPES[kind], **fields}


REFUSED: dict[str, Json] = {
    **{
        f"{kind} with a null {field}": changed(kind, **{field: None})
        for kind, field in NULLS
        if field in EVERY_TYPE | CHECKED[kind]
    },
    "if is a number": run("bad", **{"if": 5}),
    "async is a text": run("bad", **{"async": "yes"}),
    "args has a number": run("bad", args=[5]),
    "another shell": {**run("bad"), "shell": "zsh"},
    "another onFailure": run("bad", onFailure="allow"),
    "timeout 0": run("bad", timeout=0),
    "timeout below 0": run("bad", timeout=-1),
    "another type": {"type": "strange"},
    "prompt without its text": {"type": "prompt"},
    "continueOnBlock is a text": changed("prompt", continueOnBlock="x"),
    "agent without its text": {"type": "agent"},
    "http without a URL": {"type": "http"},
    "headers with a number": changed("http", headers={"a": 5}),
    "headers as a list": changed("http", headers=[]),
    "allowedEnvVars with a number": changed("http", allowedEnvVars=[5]),
    "MCP tool without a name": {"type": "mcp_tool"},
    "input as a list": changed("mcp_tool", input=[]),
    **{
        f"URL {url!r}": changed("http", url=url)
        for url in (
            *("no url", "https://", "http://a b/", "ftp:", "//h/x", "http://h:99999/", "${X}/hook"),
        )
    },
}
"""Hooks beside which Claude 2.1.358 started no hook of the same event."""
TAKEN: dict[str, Json] = {
    **{
        f"{kind} with a null {field}": changed(kind, **{field: None})
        for kind, field in NULLS
        if field not in EVERY_TYPE | CHECKED[kind]
    },
    "unknown field": run("other", strange=None),
    "every field": {
        **run("other", args=["x"], once=True, statusMessage="s", timeout=5, onFailure="continue"),
        "shell": "bash",
        "async": True,
        "if": "Bash(ls *)",
    },
    "powershell": {**run("other"), "shell": "powershell"},
    "part of a second": run("other", timeout=0.5),
    "input": changed("mcp_tool", input={"a": None}),
    **{
        f"URL {url!r}": changed("http", url=url)
        for url in (
            *("http://127.0.0.1:9/x", "HTTP://127.0.0.1:9/x", "ftp://h/x", "mailto:a@b", "x:"),
            *(" http://h/x", "http://h/a b", "http:h", "http://${X}/hook"),
        )
    },
}
"""Hooks beside which it started the others. A binding holds none of them."""


@pytest.mark.parametrize("natives", [1, 2])
@pytest.mark.parametrize(
    ("hook", "expected"),
    [
        *((hook, "REFUSED_EVENT") for hook in REFUSED.values()),
        *((hook, "binding") for hook in TAKEN.values()),
    ],
    ids=[*REFUSED, *TAKEN],
)
def test_claude_starts_no_hook_beside_one_that_it_refuses(
    hook: Json, expected: str, natives: int
) -> None:
    native: Json = [{"hooks": [run("good"), hook]}]
    if natives == 2:
        native = [{"hooks": [run("good")]}, {"hooks": [hook]}]
    data = dumps({"hooks": {"Stop": native, "UserPromptSubmit": [{"hooks": [run("good")]}]}})
    good, other, prompt = kinds(CLAUDE, data)
    assert good == expected
    assert other not in {"binding", "REFUSED_EVENT"}
    assert prompt == "binding"


CODEX_REFUSED: dict[str, Json] = {
    "another type": {"type": "strange"},
    "http": changed("http"),
    "null async": run("bad", **{"async": None}),
    "async is a text": run("bad", **{"async": "yes"}),
    "timeout below 0": run("bad", timeout=-1),
    "part of a second": run("bad", timeout=0.5),
    "timeout past 64 bits": run("bad", timeout=2**64),
    "timeout as a float": run("bad", timeout=1e6),
    "another onFailure": run("bad", onFailure="allow"),
    "MCP tool without a name": {"type": "mcp_tool"},
    "MCP tool with a null server": changed("mcp_tool", server=None),
    "null input": changed("mcp_tool", input=None),
    "input as a list": changed("mcp_tool", input=[]),
    "input with a null": changed("mcp_tool", input={"a": None}),
    "MCP tool with a number as status": changed("mcp_tool", statusMessage=5),
}
"""Hooks beside which Codex 0.180.0 started no hook of the file."""
CODEX_TAKEN: dict[str, Json] = {
    **{
        f"null {field}": run("other", **{field: None})
        for field in (
            *("if", "args", "shell", "once", "asyncRewake", "rewakeMessage", "rewakeSummary"),
            *("onFailure", "statusMessage", "timeout", "strange"),
        )
    },
    "if is a number": run("other", **{"if": 5}),
    "another shell": {**run("other"), "shell": "zsh"},
    "timeout 0": run("other", timeout=0),
    "long timeout": run("other", timeout=10**12),
    "prompt without its text": {"type": "prompt"},
    "prompt with a text as timeout": changed("prompt", timeout="5"),
    "agent without its text": {"type": "agent"},
    "MCP tool": changed("mcp_tool"),
    "MCP tool with a text as async": changed("mcp_tool", **{"async": "x"}),
    "input": changed("mcp_tool", input={"a": {"b": 1}}),
}
"""Hooks beside which it started the others. A binding holds none of them."""


@pytest.mark.parametrize(
    ("hook", "expected"),
    [
        *((hook, "REFUSED_EVENT") for hook in CODEX_REFUSED.values()),
        *((hook, "binding") for hook in CODEX_TAKEN.values()),
    ],
    ids=[*CODEX_REFUSED, *CODEX_TAKEN],
)
@pytest.mark.parametrize("event", ["Stop", "UserPromptSubmit", "PostToolUse"])
def test_codex_starts_no_hook_of_a_file_with_one_that_it_refuses(
    hook: Json, expected: str, event: str
) -> None:
    native: dict[str, list[Json]] = {"Stop": [{"hooks": [run("good")]}]}
    native.setdefault(event, []).append({"hooks": [hook]})
    good, other = kinds(CODEX, dumps({"hooks": {name: [*each] for name, each in native.items()}}))
    assert good == expected
    assert other not in {"binding", "REFUSED_EVENT"}


@pytest.mark.parametrize(
    ("value", "kind"), [("text", "binding"), (None, "binding"), (5, "REFUSED_EVENT")]
)
def test_codex_starts_no_hook_of_a_file_with_another_description(value: Json, kind: str) -> None:
    data = dumps({"description": value, "hooks": {"Stop": [{"hooks": [run("good")]}]}})
    assert kinds(CODEX, data) == ["EXTRA_FIELD", kind]


@pytest.mark.parametrize(
    "url",
    [
        *("http://999.1.1.1/hook", "http://1.2.3/", "http://a.0x10/", "http://1.2.3.4./"),
        *("http://01.2.3.4/", "http://[::1]/", "http://user@h/", "http://a%20b/", "http://h\\x"),
        *(
            "http://xn--a/",
            "foo://a b/",
            "foo://h/",
            "ws://h/",
            "file:///x",
            "http://h/a\nb",
            "x:a b",
        ),
    ],
)
def test_a_url_of_a_form_without_a_run_counts_as_refused(url: str) -> None:
    data = entries("Stop", (None, run("good")), (None, changed("http", url=url)))
    assert kinds(CLAUDE, data)[0] == "REFUSED_EVENT"


def test_claude_starts_no_hook_beside_a_null_matcher() -> None:
    native: Json = [{"hooks": [run("good")]}, {"matcher": None, "hooks": [run("bad")]}]
    data = dumps({"hooks": {"Stop": native}})
    assert kinds(CLAUDE, data) == ["REFUSED_EVENT", "MATCHER"]


@pytest.mark.parametrize(
    ("value", "kind"), [("text", "binding"), (None, "REFUSED_EVENT"), (5, "REFUSED_EVENT")]
)
def test_claude_starts_no_hook_of_a_file_with_another_description(value: Json, kind: str) -> None:
    data = dumps({"description": value, "hooks": {"Stop": [{"hooks": [run("good")]}]}})
    assert kinds(CLAUDE, data) == ["EXTRA_FIELD", kind]


def test_other_arguments_make_another_command() -> None:
    """Claude 2.1.358 ran both. xchg reads no `args`, so only the first converts."""
    data = entries("Stop", (None, run("same")), (None, {**run("same"), "args": ["x"]}))
    assert kinds(CLAUDE, data) == ["binding", "EXTRA_FIELD"]


def test_a_command_gives_way_only_to_one_that_converts() -> None:
    """The second one meets both others, which do not meet each other."""
    matchers = ("startup", "startup|resume", "resume|clear")
    data = entries("SessionStart", *((matcher, run("same")) for matcher in matchers))
    assert kinds(CLAUDE, data) == ["binding", "REPEATED_COMMAND", "binding"]


def test_the_last_of_equal_commands_counts_when_no_binding_states_it() -> None:
    data = entries("PreToolUse", ("Bash", run("same")), ("Bash", run("same", other=1)))
    assert parse(CLAUDE, data) == (
        REPEATED,
        Unmodeled(Feature.EXTRA_FIELD, "PreToolUse[1].hooks[0].other"),
    )


def test_codex_runs_equal_commands_of_two_entries_and_each_one_converts() -> None:
    data = entries("Stop", (None, run("same")), (None, run("same")))
    assert kinds(CODEX, data) == ["binding", "binding"]


def test_equal_commands_for_two_events_are_two_hooks() -> None:
    data = dumps({"hooks": {name: [{"hooks": [run("same")]}] for name in ("Stop", "SessionStart")}})
    assert kinds(CLAUDE, data) == ["binding", "binding"]


def test_equal_commands_with_another_condition_are_two_hooks() -> None:
    found = parse(CLAUDE, grouped("Stop", run("same"), run("same", **{"if": "Bash(*)"})))
    assert [type(entry) for entry in found] == [SpellingOnly, Unmodeled]


@pytest.mark.parametrize(
    ("host", "event", "group"), [(CLAUDE, "PreToolUse", {"matcher": "Bash"}), (CODEX, "Stop", {})]
)
def test_an_entry_with_several_commands_is_one_binding_for_each(
    host: HookHost, event: str, group: JsonObject
) -> None:
    both = parse(host, grouped(event, run("a"), run("b", timeout=5), **group))
    alone = [
        parse(host, grouped(event, hook, **group))[0] for hook in (run("a"), run("b", timeout=5))
    ]
    assert all(isinstance(entry, Exact) for entry in alone)
    # `render` writes an entry for each command, so the file of the author is not the one it writes.
    assert both == tuple(
        SpellingOnly(entry.binding, entry.coverage) for entry in alone if isinstance(entry, Exact)
    )


def test_one_lost_command_of_an_entry_does_not_lose_the_others() -> None:
    first, second, third = parse(
        CODEX, grouped("Stop", run("a"), {"type": "prompt", "prompt": "x"}, run("b", other=1))
    )
    assert isinstance(first, SpellingOnly)
    assert first.binding.command.text == "a"
    assert second == Unmodeled(Feature.HOOK_TYPE, "Stop[0].hooks[1]")
    assert third == Unmodeled(Feature.EXTRA_FIELD, "Stop[0].hooks[2].other")


def test_each_entry_has_its_place_and_its_own_part_of_the_file() -> None:
    one, two = run("a"), run("b")
    data = json.dumps({"hooks": {"Stop": [{"hooks": [one]}, {"hooks": [one, two]}]}}).encode()
    found = located(CODEX, data)
    assert [(each.spot, each.item) for each in found] == [
        ("Stop[0]", {"hooks": [one]}),
        ("Stop[1].hooks[0]", {"hooks": [one]}),
        ("Stop[1].hooks[1]", {"hooks": [two]}),
    ]
    assert tuple(each.entry for each in found) == parse(CODEX, data)


@pytest.mark.parametrize(
    ("event", "group", "feature", "where"),
    [
        ("Other", {}, Feature.UNKNOWN_EVENT, "Other[0]"),
        ("Stop", {"matcher": "x"}, Feature.MATCHER, "Stop[0].matcher"),
        ("Stop", {"matcher": None}, Feature.MATCHER, "Stop[0].matcher"),
    ],
)
def test_a_reason_about_the_whole_entry_comes_once_beside_one_about_a_command(
    event: str, group: JsonObject, feature: Feature, where: str
) -> None:
    prompt: JsonObject = {"type": "prompt", "prompt": "x"}
    assert parse(CODEX, grouped(event, run("a"), prompt, run("b"), **group)) == (
        Unmodeled(feature, where),
        Unmodeled(Feature.HOOK_TYPE, f"{event}[0].hooks[1]"),
    )
