"""What the hook files show: each native name at its place, and the table in docs/evaluation.md."""

from __future__ import annotations

import ast
import json
import re
from collections import Counter
from enum import StrEnum
from itertools import takewhile
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest
from support import ROOT, case_spec

from xchg.hookbinding import Event
from xchg.hookformat import Format
from xchg.jsonvalue import Rejected, array, load, obj
from xchg.nativehooks import HookHost, Unmodeled, names, parse

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject

CASES = ROOT / "conformance/cases"
HEADER = "| File | Entries | Bindings | Unmodeled |\n| --- | --- | --- | --- |\n"


class Table(StrEnum):
    """A table of `native-names.json`, which decides where a file must hold the name."""

    ROOTS = "roots"
    EVENTS = "events"
    TOOLS = "tools"
    SOURCES = "sources"
    STATUS = "status"


class Kind(StrEnum):
    """A file that can be evidence, by its suffix. Another suffix is not a member."""

    HOOK_FILE = ".json"
    GENERATOR = ".py"


def shows(table: Table, host: HookHost, name: str | None, source: str, text: str) -> bool:
    """Whether a cited file states a native name. None is an entry without a matcher."""
    match Kind(PurePosixPath(source).suffix):
        case Kind.HOOK_FILE:
            return hook_file_shows(table, host, name, obj(load(text.encode(), source), source))
        case Kind.GENERATOR:
            constants = (
                node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Constant)
            )
            return name in {node.value for node in constants if isinstance(node.value, str)}


def hook_file_shows(table: Table, host: HookHost, name: str | None, raw: JsonObject) -> bool:
    hooks = {event: groups(items) for event, items in obj(raw.get("hooks"), "hooks").items()}
    runs = [run for entries in hooks.values() for entry in entries for run in started(entry, host)]
    match table:
        case Table.ROOTS:
            variable = re.compile(rf"\$\{{{name}\}}|\${name}(?![A-Za-z0-9_])")
            stated = [run[field] for run in runs for field in ("command", "bash") if field in run]
            return any(isinstance(text, str) and variable.search(text) for text in stated)
        case Table.EVENTS:
            return any(event == name and entries for event, entries in hooks.items())
        case Table.TOOLS:
            return name in matchers(hooks, host, Event.PRE_TOOL)
        case Table.SOURCES:
            return name in matchers(hooks, host, Event.SESSION_START)
        case Table.STATUS:
            return any(field == name for run in runs for field in run)


def groups(items: Json) -> list[JsonObject]:
    return [obj(item, "entry") for item in array(items, "entries")]


def started(entry: JsonObject, host: HookHost) -> list[JsonObject]:
    """The hooks that an entry starts."""
    match names(host).form:
        case Format.CLAUDE:
            return groups(entry.get("hooks"))
        case Format.COPILOT:
            return [entry]


def matchers(hooks: dict[str, list[JsonObject]], host: HookHost, event: Event) -> list[Json]:
    """The matcher of each entry of an event, or None for an entry without one."""
    native = names(host).event(event)
    entries = [entry for key, listed in hooks.items() if key == native for entry in listed]
    assert all(entry.get("matcher", "") is not None for entry in entries), "a null matcher"
    return [entry.get("matcher") for entry in entries]


def rows_of(repository: str) -> Iterable[tuple[Table, HookHost, str | None, str]]:
    """Each row of a repository: its table, host, native name, and cited file."""
    tables = json.loads((ROOT / "conformance/hooks/native-names.json").read_bytes())
    for table in Table:
        for row in tables[table.value]:
            if row["repository"] == repository:
                keys = ("variable", "native", "matcher", "field")
                name = next(row[key] for key in keys if key in row)
                yield table, HookHost(row["host"]), name, row["source"]


def test_a_row_of_this_repository_cites_an_input_that_states_the_name_for_its_host() -> None:
    """A projection passes event names through, so a golden proves no name of its host."""
    rows = list(rows_of("xchg"))
    assert rows
    for table, host, name, source in rows:
        conformance, cases, case, tree, *_ = source.split("/")
        assert (conformance, cases, tree) == ("conformance", "cases", "input"), source
        assert case_spec(ROOT / conformance / cases / case)[0] == host.value, source
        assert shows(table, host, name, source, (ROOT / source).read_text()), (table, name, source)


def grouped(
    event: str, command: str = "true", *, matcher: str = "x", field: str = "timeout"
) -> str:
    """A Codex file with one entry."""
    run = {"type": "command", "command": command, field: 1}
    return json.dumps({"hooks": {event: [{"matcher": matcher, "hooks": [run]}]}})


def flat(event: str, **fields: str) -> str:
    """A Copilot file with one entry."""
    return json.dumps({"version": 1, "hooks": {event: [{"type": "command", **fields}]}})


CODEX, COPILOT = HookHost.CODEX, HookHost.COPILOT
EVIDENCE = [
    (Table.EVENTS, CODEX, "Stop", "a.json", grouped("Stop")),
    (Table.EVENTS, COPILOT, "preToolUse", "a.json", flat("preToolUse")),
    (Table.TOOLS, CODEX, "Edit|Write", "a.json", grouped("PreToolUse", matcher="Edit|Write")),
    (Table.TOOLS, COPILOT, "bash", "a.json", flat("preToolUse", matcher="bash")),
    (Table.SOURCES, CODEX, "startup", "a.json", grouped("SessionStart", matcher="startup")),
    (Table.SOURCES, COPILOT, None, "a.json", flat("sessionStart")),
    (Table.ROOTS, CODEX, "PLUGIN_ROOT", "a.json", grouped("Stop", '"$PLUGIN_ROOT/a"')),
    (Table.ROOTS, COPILOT, "PLUGIN_ROOT", "a.json", flat("preToolUse", bash="${PLUGIN_ROOT}/a")),
    (Table.STATUS, CODEX, "statusMessage", "a.json", grouped("Stop", field="statusMessage")),
    (Table.STATUS, CODEX, "statusMessage", "a.py", "for key in ('timeout', 'statusMessage'): ..."),
]
NO_EVIDENCE = [
    (Table.EVENTS, CODEX, "Stop", "a.json", grouped("SubagentStop")),
    (Table.EVENTS, CODEX, "Stop", "a.json", grouped("PreToolUse", "echo Stop", matcher="Stop")),
    (Table.EVENTS, CODEX, "Stop", "a.json", '{"description": "Stop", "hooks": {"Stop": []}}'),
    (Table.EVENTS, CODEX, "Stop", "a.py", "# Stop\nevents = 'SubagentStop', 'Stop it'; Stop = 1"),
    (Table.TOOLS, CODEX, "Edit", "a.json", grouped("PreToolUse", matcher="Edit|Write")),
    (Table.TOOLS, CODEX, "Edit", "a.json", grouped("PostToolUse", matcher="Edit")),
    (Table.TOOLS, COPILOT, "bash", "a.json", flat("preToolUse", bash="true")),
    (Table.SOURCES, CODEX, "startup", "a.json", grouped("SessionStart", matcher="^startup$")),
    (Table.SOURCES, CODEX, "startup", "a.json", grouped("Stop", matcher="startup")),
    (Table.SOURCES, CODEX, None, "a.json", grouped("SessionStart", matcher="startup")),
    (Table.SOURCES, CODEX, None, "a.py", "matcher = None"),
    (Table.ROOTS, CODEX, "PLUGIN_ROOT", "a.json", grouped("Stop", '"$CLAUDE_PLUGIN_ROOT/a"')),
    (Table.ROOTS, CODEX, "PLUGIN_ROOT", "a.json", grouped("Stop", '"$PLUGIN_ROOT_X/a"')),
    (Table.ROOTS, CODEX, "PLUGIN_ROOT", "a.json", grouped("Stop", "printenv PLUGIN_ROOT")),
    (Table.STATUS, CODEX, "statusMessage", "a.json", grouped("Stop", "echo statusMessage")),
    (Table.STATUS, CODEX, "statusMessage", "a.json", grouped("statusMessage")),
]


@pytest.mark.parametrize(("table", "host", "name", "source", "text"), EVIDENCE)
def test_a_name_at_its_place_is_evidence(
    table: Table, host: HookHost, name: str | None, source: str, text: str
) -> None:
    assert shows(table, host, name, source, text)


@pytest.mark.parametrize(("table", "host", "name", "source", "text"), NO_EVIDENCE)
def test_a_name_in_another_place_or_word_is_no_evidence(
    table: Table, host: HookHost, name: str | None, source: str, text: str
) -> None:
    assert not shows(table, host, name, source, text)


def hook_files() -> list[Path]:
    """Every JSON file that states hooks, whatever its name is."""
    found: list[Path] = []
    for path in sorted(CASES.rglob("*.json")):
        document = load(path.read_bytes(), path.name)
        if isinstance(document, dict) and isinstance(document.get("hooks"), dict):
            found.append(path)
    return found


def host_of(path: Path) -> str:
    """The host whose tree holds a file. An input tree belongs to the origin of its case."""
    case, tree, *rest = path.relative_to(CASES).parts
    return rest[0] if tree == "expected" else case_spec(CASES / case)[0]


def row(path: Path, host: HookHost) -> str:
    name = f"`{path.relative_to(CASES).as_posix()}`"
    try:
        entries = parse(host, path.read_bytes())
    except Rejected as rejection:
        return f"| {name} | none | none | rejects with `{rejection.code}` |\n"
    features = Counter(e.feature.value for e in entries if isinstance(e, Unmodeled))
    shown = ", ".join(f"`{name}` {count}" for name, count in sorted(features.items()))
    bound = len(entries) - features.total()
    return f"| {name} | {len(entries)} | {bound} | {shown or 'none'} |\n"


def test_the_documented_table_has_the_outcome_of_every_hook_file() -> None:
    hosts = {host.value: host for host in HookHost}
    rows = [row(path, hosts[name]) for path in hook_files() if (name := host_of(path)) in hosts]
    _, header, rest = (ROOT / "docs/evaluation.md").read_text().partition(HEADER)
    assert header, "docs/evaluation.md has no table of hook files"
    table = takewhile(lambda line: line.startswith("|"), rest.splitlines(keepends=True))
    assert list(table) == rows


def test_the_document_counts_the_hook_files_of_the_hosts_outside_this_model() -> None:
    outside = Counter(map(host_of, hook_files()))
    document = (ROOT / "docs/evaluation.md").read_text()
    for host in ("Amp", "Pi"):
        assert f"{host}'s {outside[host.lower()]} hook files" in document
