"""Each host's hook file reads as bindings, and what a binding cannot state is named."""

from __future__ import annotations

import json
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
    SessionStart,
    Status,
    Stop,
    Tool,
)
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected, array, load, obj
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
    NotWritten,
    Payload,
    PayloadDiffers,
    Respelled,
    SpellingOnly,
    Spellings,
    Unmodeled,
    Variable,
    cited_rows,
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


COPILOT_BASH: JsonObject = {"host": "copilot", "native": "preToolUse"}
COPILOT_CLAUDE_BASH: JsonObject = {"host": "copilot", "native": "PreToolUse", "tool": "SHELL"}
COPILOT_EDIT: JsonObject = {"host": "copilot", "tool": "FILE_EDIT"}
WRITTEN: JsonObject = {"written": True}
READ_ONLY: JsonObject = {"written": False}


@pytest.mark.parametrize(
    ("document", "stated"),
    [
        (edited(NameTable.TOOLS, COPILOT_CLAUDE_BASH, WRITTEN), "two written rows for SHELL"),
        (edited(NameTable.TOOLS, COPILOT_EDIT, WRITTEN), "but render writes nothing"),
        (edited(NameTable.TOOLS, COPILOT_BASH, READ_ONLY), "writes SHELL on copilot as nothing"),
        (edited(NameTable.TOOLS, COPILOT_BASH, {"matcher": "sh"}), "('preToolUse', 'sh')"),
        (edited(NameTable.TOOLS, COPILOT_BASH, {"native": "PreToolUse"}), "writes SHELL"),
        (
            edited(NameTable.EVENTS, {"host": "copilot", "native": "Stop"}, WRITTEN),
            "two written rows for STOP",
        ),
        (edited(NameTable.EVENTS, STOP, {"native": "Halt"}), "writes STOP on claude"),
        (
            edited(NameTable.ROOTS, {"variable": "COPILOT_PLUGIN_ROOT"}, WRITTEN),
            "two written rows for ROOT",
        ),
        (
            edited(NameTable.SOURCES, {"host": "codex", "matcher": "*"}, WRITTEN),
            "two written rows for every session source",
        ),
        (
            edited(NameTable.SOURCES, {"host": "codex", "matcher": "startup|resume"}, READ_ONLY),
            "the session sources STARTUP, RESUME on codex as nothing",
        ),
        (
            edited(NameTable.STATUS, {"host": "codex"}, READ_ONLY),
            "writes STATUS on codex as nothing",
        ),
        (
            edited(NameTable.SOURCES, {"matcher": "startup|resume"}, {"host": "claude"}),
            "on claude as (None, 'startup|resume'), but render writes nothing",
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
        (names_document(FILE, schemaVersion=True), "UNSUPPORTED_NATIVE_NAMES"),
        (names_document(FILE, type="OTHER"), "UNSUPPORTED_NATIVE_NAMES"),
        (names_document(FILE, other=[]), "UNKNOWN_FIELD"),
        (names_document(FILE, roots=None), "INVALID_SHAPE"),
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


def test_a_lookup_of_an_event_gives_the_payload_of_each_spelling() -> None:
    for host in (CLAUDE, CODEX):
        stated = [name.payload for event in Event for name in names(host).event(event).all]
        assert stated == [Payload.SNAKE_CASE] * len(Event)
    for event in Event:
        camel, pascal = names(COPILOT).event(event).all
        assert (camel.native[0].islower(), camel.payload) == (True, Payload.CAMEL_CASE)
        assert (pascal.native[0].isupper(), pascal.payload) == (True, Payload.SNAKE_CASE)


def test_a_lookup_of_a_tool_gives_the_coverage_of_each_matcher() -> None:
    shell = names(COPILOT).pre_tool.written.shell
    assert isinstance(shell, Spellings)
    assert (shell.written.native, shell.written.coverage) == ("bash", Coverage.NARROWER)
    (pascal,) = names(COPILOT).pre_tool.also_read
    assert [(name.native, name.coverage) for name in pascal.shell] == [("Bash", Coverage.EXACT)]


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
        command=Command('"${XCHG_PLUGIN_ROOT}/a" "$XCHG_PLUGIN_ROOT"', "test"),
        timeout=Seconds(10, "test"),
        status=Status("Loading", "test"),
    )
    assert parse(HookHost.CLAUDE, data) == (Exact(binding),)


def test_codex_entries_keep_the_order_of_the_file() -> None:
    document = {
        "hooks": {
            "Stop": [{"hooks": [run("a")]}, {"hooks": [run("b")]}],
            "PostToolUse": [{"hooks": [run()]}],
            "UserPromptSubmit": [{"hooks": [run("$PLUGIN_ROOT/c")]}],
            "PreToolUse": [{"matcher": EDIT, "hooks": [run("d")]}],
        }
    }
    shared = {"timeout": None, "status": None}
    assert parse(HookHost.CODEX, json.dumps(document).encode()) == (
        Exact(Stop(command=Command("a", "test"), **shared)),
        Exact(Stop(command=Command("b", "test"), **shared)),
        Unmodeled(Feature.UNKNOWN_EVENT, "PostToolUse[0]"),
        Exact(PromptSubmit(command=Command("$XCHG_PLUGIN_ROOT/c", "test"), **shared)),
        Exact(PreTool(tool=Tool.FILE_EDIT, command=Command("d", "test"), **shared)),
    )


def test_a_copilot_file_reads_as_a_binding() -> None:
    assert parse(HookHost.COPILOT, flat("preToolUse", matcher="bash", timeoutSec=5)) == (
        Exact(PreTool(tool=Tool.SHELL, command=TRUE, timeout=Seconds(5, "test"), status=None)),
    )


@pytest.mark.parametrize(
    ("host", "data"),
    [
        (HookHost.CLAUDE, grouped("SessionStart", run())),
        (HookHost.CODEX, grouped("SessionStart", run())),
        (HookHost.COPILOT, flat("sessionStart")),
    ],
)
def test_an_entry_without_a_matcher_means_every_source(host: HookHost, data: bytes) -> None:
    assert parse(host, data) == (
        Exact(SessionStart(sources=EVERY, command=TRUE, timeout=None, status=None)),
    )


def test_a_matcher_that_lists_sources_leaves_out_every_other_one() -> None:
    (entry,) = parse(HookHost.CODEX, grouped("SessionStart", run(), matcher=FOUR_BY_NAME))
    assert entry == Exact(SessionStart(sources=FOUR, command=TRUE, timeout=None, status=None))


BOUND = {"timeout": None, "status": None}


def only(*sources: SessionSource) -> OnlySources:
    return OnlySources(frozenset(sources), "test")


EACH_SOURCE = tuple((source.value.lower(), only(source)) for source in SessionSource)
READ = [
    *(
        (host, "SessionStart", m, SessionStart(sources=s, command=TRUE, **BOUND))
        for host in (CLAUDE, CODEX)
        for m, s in (*EACH_SOURCE, ("*", EVERY), ("", EVERY))
    ),
    *(
        (CODEX, "SessionStart", m, SessionStart(sources=s, command=TRUE, **BOUND))
        for m, s in (
            ("startup|resume", only(SessionSource.STARTUP, SessionSource.RESUME)),
            ("^compact$", only(SessionSource.COMPACT)),
            ("startup|resume|clear|compact|fork", only(*SessionSource)),
        )
    ),
    *(
        (host, event, None, kind(command=TRUE, **BOUND))
        for host, event, kind in (
            (CLAUDE, "UserPromptSubmit", PromptSubmit),
            (CLAUDE, "Stop", Stop),
            (CODEX, "UserPromptSubmit", PromptSubmit),
            (CODEX, "Stop", Stop),
            (COPILOT, "userPromptSubmitted", PromptSubmit),
            (COPILOT, "UserPromptSubmit", PromptSubmit),
            (COPILOT, "agentStop", Stop),
            (COPILOT, "Stop", Stop),
        )
    ),
    (COPILOT, "SessionStart", None, SessionStart(sources=EVERY, command=TRUE, **BOUND)),
    *(
        (host, "PreToolUse", m, PreTool(tool=Tool.SHELL, command=TRUE, **BOUND))
        for host, m in (
            (CLAUDE, "Bash"),
            (CLAUDE, "^Bash$"),
            (CODEX, "Bash"),
            (CODEX, "^Bash$"),
            (COPILOT, "Bash"),
        )
    ),
    *(
        (host, "PreToolUse", m, PreTool(tool=Tool.FILE_EDIT, command=TRUE, **BOUND))
        for host, m in (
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
    assert parse(host, data) == (SpellingOnly(Stop(command=command, timeout=None, status=None)),)


SHELL = PreTool(tool=Tool.SHELL, command=TRUE, **BOUND)
EDITS = PreTool(tool=Tool.FILE_EDIT, command=TRUE, **BOUND)
START = SessionStart(sources=EVERY, command=TRUE, **BOUND)
TO_CAMEL = PayloadDiffers(Payload.SNAKE_CASE, Payload.CAMEL_CASE)
CHANGED: list[tuple[HookHost, bytes, Binding, tuple[Difference, ...]]] = [
    (
        COPILOT,
        flat("PreToolUse", matcher="Bash"),
        SHELL,
        (CoverageDiffers(Coverage.EXACT, Coverage.NARROWER), TO_CAMEL),
    ),
    (COPILOT, flat("SessionStart"), START, (TO_CAMEL,)),
    (
        COPILOT,
        flat("PreToolUse", matcher="Edit|Write"),
        EDITS,
        (NotWritten(Tool.FILE_EDIT),),
    ),
    (
        CODEX,
        grouped("PreToolUse", run(), matcher="^Bash$"),
        SHELL,
        (CoverageDiffers(Coverage.EXACT, Coverage.NOT_STATED),),
    ),
    (CODEX, grouped("PreToolUse", run(), matcher="Write"), EDITS, (CoverageNotStated(),)),
]


@pytest.mark.parametrize(("host", "data", "binding", "stated"), CHANGED)
def test_a_spelling_that_render_would_change_is_reported_with_each_difference(
    host: HookHost, data: bytes, binding: Binding, stated: tuple[Difference, ...]
) -> None:
    (entry,) = parse(host, data)
    assert isinstance(entry, Respelled), entry
    assert (entry.binding, entry.differences) == (binding, stated)


@pytest.mark.parametrize(
    ("host", "data", "binding"),
    [
        (COPILOT, flat("preToolUse", matcher="bash"), SHELL),
        (COPILOT, flat("sessionStart"), START),
        # A matcher without a stated coverage changes nothing when it is written as it was.
        (CODEX, grouped("PreToolUse", run(), matcher="Bash"), SHELL),
    ],
)
def test_the_written_spelling_reads_as_exact(host: HookHost, data: bytes, binding: Binding) -> None:
    assert parse(host, data) == (Exact(binding),)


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
            (CLAUDE, "SessionStart", "resume|clear"),
            (CLAUDE, "PreToolUse", "Bash|PowerShell"),
            (CLAUDE, "PreToolUse", "Edit"),
            (CLAUDE, "PreToolUse", "Write|Edit"),
            (CLAUDE, "PreToolUse", "bash"),
            (CLAUDE, "PreToolUse", "*"),
            (CLAUDE, "Stop", "x"),
            (CLAUDE, "SessionStart", "^startup$"),
            (CLAUDE, "SessionStart", "compact|clear|resume|startup"),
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
    (CODEX, grouped("Stop", run("a"), run("b")), Feature.SEVERAL_COMMANDS, "Stop[0].hooks"),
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
    assert parse(host, data) == (
        Exact(
            SessionStart(sources=EVERY, command=Command(text, "test"), timeout=None, status=None)
        ),
    )


def test_every_feature_has_a_native_entry_that_shows_it() -> None:
    assert {feature for _, _, feature, _ in UNMODELED} == set(Feature)


def test_a_file_level_field_is_named_beside_the_entries() -> None:
    document = {"description": "x", "hooks": {"Stop": [{"hooks": [run()]}]}}
    assert parse(HookHost.CODEX, json.dumps(document).encode()) == (
        Unmodeled(Feature.EXTRA_FIELD, "description"),
        Exact(Stop(command=TRUE, timeout=None, status=None)),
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
