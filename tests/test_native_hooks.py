"""Each host's hook file reads as bindings, and what a binding cannot state is named."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from support import ROOT, case_spec

from xchg.hookbinding import (
    Command,
    Event,
    PreTool,
    PromptSubmit,
    Seconds,
    SessionSource,
    SessionSources,
    SessionStart,
    Status,
    Stop,
    Tool,
    in_order,
)
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected
from xchg.nativehooks import Feature, HookHost, NoRow, Unmodeled, names, parse

if TYPE_CHECKING:
    from xchg.jsonvalue import Json, JsonObject

NAMES = json.loads((ROOT / "conformance/hooks/native-names.json").read_bytes())
TABLES = ("roots", "events", "tools", "sources", "status")
EDIT = "Edit|Write|MultiEdit|NotebookEdit|apply_patch"
EVERY_BY_NAME = "^(startup|resume|clear|compact)$"
EVERY = SessionSources(frozenset(SessionSource), "test")
STARTUP = SessionSources(frozenset({SessionSource.STARTUP}), "test")
TRUE = Command("true", "test")


def grouped(event: str, *hooks: JsonObject, **group: Json) -> bytes:
    """A Claude or Codex file with one group."""
    return json.dumps({"hooks": {event: [{**group, "hooks": list(hooks)}]}}).encode()


def run(command: str = "true", **fields: Json) -> JsonObject:
    return {"type": "command", "command": command, **fields}


def flat(event: str, **fields: Json) -> bytes:
    """A Copilot file with one entry."""
    entry = {"type": "command", "bash": "true", **fields}
    return json.dumps({"version": 1, "hooks": {event: [entry]}}).encode()


def table_rows(host: HookHost) -> dict[str, list[JsonObject]]:
    """What Python states for a host, in the form of the data file and without its evidence."""
    table = names(host)
    named: JsonObject = {"host": host.value}
    sources: list[JsonObject] = []
    for row in table.sources:
        shared: JsonObject = {**named, "sources": [s.value for s in in_order(row.sources)]}
        sources.append({**shared, "matcher": row.written, "written": True})
        sources += [{**shared, "matcher": spelling, "written": False} for spelling in row.also_read]
    return {
        "roots": [{**named, "variable": table.root}],
        "events": [
            {**named, "event": event.value, "native": native}
            for event in Event
            if not isinstance(native := table.event(event), NoRow)
        ],
        "tools": [
            {**named, "tool": tool.value, "matcher": native}
            for tool in Tool
            if not isinstance(native := table.tool(tool), NoRow)
        ],
        "sources": sources,
        "status": [] if isinstance(table.status, NoRow) else [{**named, "field": table.status}],
    }


@pytest.mark.parametrize("table", TABLES)
def test_python_states_exactly_the_rows_that_have_evidence(table: str) -> None:
    evidence = {"repository", "source"}
    rows = [{k: v for k, v in row.items() if k not in evidence} for row in NAMES[table]]
    assert rows == [row for host in HookHost for row in table_rows(host)[table]]


def test_the_data_file_has_no_table_that_python_lacks() -> None:
    assert set(NAMES) == {"type", "schemaVersion", *TABLES}


@pytest.mark.parametrize("table", TABLES)
def test_every_row_names_its_repository_and_source(table: str) -> None:
    for row in NAMES[table]:
        assert row.get("repository") in {"xchg", "slopsentral", "kast"}, row
        assert row.get("source"), row


def test_a_row_of_this_repository_cites_an_input_that_states_the_name_for_its_host() -> None:
    """A projection passes event names through, so a golden proves no name of its host."""
    rows = [row for table in TABLES for row in NAMES[table] if row.get("repository") == "xchg"]
    assert rows
    for row in rows:
        conformance, cases, case, tree, *_ = row["source"].split("/")
        assert (conformance, cases, tree) == ("conformance", "cases", "input"), row
        assert case_spec(ROOT / conformance / cases / case)[0] == row["host"], row
        text = (ROOT / row["source"]).read_text()
        native = next(row[key] for key in ("variable", "native", "matcher", "field") if key in row)
        if native is None:
            entries = json.loads(text)["hooks"][names(HookHost(row["host"])).session_start]
            assert any("matcher" not in entry for entry in entries), row
        else:
            assert native in text, row


@pytest.mark.parametrize("host", HookHost)
def test_one_native_name_has_one_meaning(host: HookHost) -> None:
    rows = table_rows(host)
    for table, key in (("events", "native"), ("tools", "matcher"), ("sources", "matcher")):
        native = [row[key] for row in rows[table]]
        assert len(native) == len(set(native))


@pytest.mark.parametrize("host", HookHost)
def test_a_root_variable_is_the_one_that_projections_write(host: HookHost) -> None:
    assert names(host).root == HOSTS[host].convention.root_name


def test_a_claude_file_reads_as_a_binding() -> None:
    data = grouped(
        "SessionStart",
        run('"${CLAUDE_PLUGIN_ROOT}/a" "$CLAUDE_PLUGIN_ROOT"', timeout=10, statusMessage="Loading"),
        matcher="startup",
    )
    assert parse(HookHost.CLAUDE, data) == (
        SessionStart(
            sources=STARTUP,
            command=Command('"${XCHG_PLUGIN_ROOT}/a" "$XCHG_PLUGIN_ROOT"', "test"),
            timeout=Seconds(10, "test"),
            status=Status("Loading", "test"),
        ),
    )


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
        Stop(command=Command("a", "test"), **shared),
        Stop(command=Command("b", "test"), **shared),
        Unmodeled(Feature.UNKNOWN_EVENT, "PostToolUse[0]"),
        PromptSubmit(command=Command("$XCHG_PLUGIN_ROOT/c", "test"), **shared),
        PreTool(tool=Tool.FILE_EDIT, command=Command("d", "test"), **shared),
    )


def test_a_copilot_file_reads_as_a_binding() -> None:
    assert parse(HookHost.COPILOT, flat("preToolUse", matcher="bash", timeoutSec=5)) == (
        PreTool(tool=Tool.SHELL, command=TRUE, timeout=Seconds(5, "test"), status=None),
    )


@pytest.mark.parametrize(
    ("host", "data"),
    [
        (HookHost.CLAUDE, grouped("SessionStart", run())),
        (HookHost.CODEX, grouped("SessionStart", run())),
        (HookHost.CODEX, grouped("SessionStart", run(), matcher=EVERY_BY_NAME)),
        (HookHost.COPILOT, flat("sessionStart")),
    ],
)
def test_every_spelling_of_every_source_reads_the_same(host: HookHost, data: bytes) -> None:
    assert parse(host, data) == (
        SessionStart(sources=EVERY, command=TRUE, timeout=None, status=None),
    )


CLAUDE, CODEX, COPILOT = HookHost
UNMODELED = [
    (CLAUDE, grouped("sessionStart", run()), Feature.UNKNOWN_EVENT, "sessionStart[0]"),
    (CLAUDE, grouped("UserPromptSubmit", run()), Feature.UNKNOWN_EVENT, "UserPromptSubmit[0]"),
    (CLAUDE, grouped("PreToolUse", run(), matcher="Bash"), Feature.UNKNOWN_EVENT, "PreToolUse[0]"),
    (COPILOT, flat("SessionStart"), Feature.UNKNOWN_EVENT, "SessionStart[0]"),
    *(
        (host, grouped(event, run(), matcher=matcher), Feature.MATCHER, f"{event}[0].matcher")
        for host, event, matcher in (
            (CLAUDE, "SessionStart", EVERY_BY_NAME),
            (CLAUDE, "SessionStart", "resume"),
            (CLAUDE, "SessionStart", "^startup$"),
            (CLAUDE, "SessionStart", "compact|clear|resume|startup"),
            (CLAUDE, "SessionStart", ""),
            (CODEX, "SessionStart", "startup"),
            (CODEX, "PreToolUse", "Edit|Write"),
            (CODEX, "PreToolUse", EDIT + "|Bash"),
            (CODEX, "PreToolUse", "Bash"),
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
    (COPILOT, flat("preToolUse", matcher=EDIT), Feature.MATCHER, "preToolUse[0].matcher"),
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
            (CODEX, "Stop", "${CLAUDE_PLUGIN_ROOT}/a"),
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
        SessionStart(sources=EVERY, command=Command(text, "test"), timeout=None, status=None),
    )


def test_every_feature_has_a_native_entry_that_shows_it() -> None:
    assert {feature for _, _, feature, _ in UNMODELED} == set(Feature)


def test_a_file_level_field_is_named_beside_the_entries() -> None:
    document = {"description": "x", "hooks": {"Stop": [{"hooks": [run()]}]}}
    assert parse(HookHost.CODEX, json.dumps(document).encode()) == (
        Unmodeled(Feature.EXTRA_FIELD, "description"),
        Stop(command=TRUE, timeout=None, status=None),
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
