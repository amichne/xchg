"""What a projected tree relies on, read from the tree alone."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from support import CASES, ROOT, market

from xchg import discovery
from xchg.discovery import HostName
from xchg.hostrecord import EventFeature, PlaceFeature, event_feature
from xchg.hosts import HOSTS
from xchg.hostverdict import FilePlace, Unproven, Used, used_features
from xchg.ir import Kind
from xchg.jsonvalue import JsonObject, Rejected, dumps
from xchg.paths import File, Memory, read_tree
from xchglive.directory import Directory
from xchglive.livecase import load_cases

if TYPE_CHECKING:
    from xchg.jsonvalue import Json
    from xchglive.livecase import Case

LIVE = load_cases(Directory(ROOT / "conformance/live"))
START, PROMPT, TOOL, STOP = EventFeature
DEFAULT = PlaceFeature.HOOKS_DEFAULT_PLACE
NAMED = PlaceFeature.HOOKS_DEFAULT_PLACE_NAMED
REPLACED = PlaceFeature.HOOKS_DEFAULT_PLACE_REPLACED
OWN = PlaceFeature.HOOKS_MANIFEST_FILE
SNAKE = PlaceFeature.HOOKS_SNAKE_CASE_EVENTS
CAMEL = PlaceFeature.HOOKS_CAMEL_CASE_EVENTS
COMMAND: JsonObject = {"type": "command", "command": "true"}
GROUP: JsonObject = {"hooks": [COMMAND]}
FLAT: JsonObject = {"type": "command", "bash": "true"}
SKILL = b"---\nname: read\ndescription: Read.\n---\nRead.\n"
AGENT = b"---\nname: helper\ndescription: Helps.\n---\nHelp.\n"
PLACES = {
    HostName.CLAUDE: (".claude-plugin", "plugins/kit", ".claude-plugin/plugin.json"),
    HostName.CODEX: (".agents/plugins", "plugins/kit", ".codex-plugin/plugin.json"),
    HostName.COPILOT: (".github/plugin", "plugins/kit", "plugin.json"),
}


def hooks(*events: str) -> JsonObject:
    return {"hooks": {event: [GROUP] for event in events}}


def flat(*events: str) -> JsonObject:
    return {"version": 1, "hooks": {event: [FLAT] for event in events}}


def tree(
    host: HostName,
    files: dict[str, JsonObject | bytes],
    manifest: JsonObject | None = None,
    entry: JsonObject | None = None,
) -> dict[str, File]:
    """A marketplace of the host with one plugin `kit`."""
    catalog, plugin, named = PLACES[host]
    source: Json = f"./{plugin}"
    if host is HostName.CODEX:
        source = {"source": "local", "path": source}
    document: JsonObject = {
        "name": "market",
        "owner": {"name": "me"},
        "plugins": [{"name": "kit", "source": source, **(entry or {})}],
    }
    found: dict[str, JsonObject | bytes] = {
        f"{catalog}/marketplace.json": document,
        f"{plugin}/{named}": {"name": "kit", **(manifest or {})},
        **{f"{plugin}/{path}": data for path, data in files.items()},
    }
    return {
        path: File(data if isinstance(data, bytes) else dumps(data), 0o644)
        for path, data in found.items()
    }


def parts(used: Used) -> set[object]:
    return {*used.features, *used.unproven}


@pytest.mark.parametrize("case", LIVE, ids=lambda c: c.name)
def test_a_live_tree_uses_what_its_case_proves(case: Case) -> None:
    """The table of the cases and the reading of a tree are two authors. They must agree."""
    root = case.input.path
    source = HOSTS[case.origin].ingest(root)
    for host, proof in case.proves.items():
        name = HostName(host.value)
        if host is case.origin:
            files = read_tree(root.parent, root.name)
        else:
            files = HOSTS[host].project(source, root).files
        events = {event_feature(run.event) for run in proof.expected.runs}
        used = used_features(name, files)
        assert used.host is name
        assert used.features == proof.places | events, host


def test_every_projection_of_the_conformance_cases_can_be_read() -> None:
    seen: set[Unproven] = set()
    for case in CASES:
        for host in HostName:
            try:
                files = HOSTS[host].project(market(case), case / "input").files
            except Rejected:
                continue
            seen |= used_features(host, files).unproven
    assert seen >= {
        Unproven.SKILL,
        Unproven.AGENT,
        Unproven.COMMAND,
        Unproven.MCP,
        Unproven.INSTRUCTION,
        Unproven.HOOKS,
        Unproven.REMOTE_PLUGIN,
    }


def test_each_kind_besides_hooks_is_unproven_on_each_host() -> None:
    """A new kind, or one that a live case starts to prove, must change this list."""
    assert {kind.value for kind in Kind} <= {part.value for part in Unproven}
    assert [part.value for part in Unproven] == [
        "SKILL",
        "AGENT",
        "COMMAND",
        "MCP",
        "INSTRUCTION",
        "HOOKS",
        "HOOK_BINDINGS",
        "HOOK_PART",
        "HOOKS_VALUE",
        "HOOKS_FIXED_PLACE",
        "HOOKS_SECOND_PLACE",
        "HOST_FIELD",
        "HOOK_COMBINATION",
        "REMOTE_PLUGIN",
        "UNKNOWN_FILE",
        "TREE_SHAPE",
    ]


CLAUDE, CODEX, COPILOT = HostName.CLAUDE, HostName.CODEX, HostName.COPILOT
NEITHER = {"type": "prompt", "prompt": "Is it done?"}
AGENT_PLUGINS = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"


@pytest.mark.parametrize(
    ("host", "files", "manifest", "entry", "expected"),
    [
        (CLAUDE, {"hooks/hooks.json": hooks("SessionStart")}, {}, {}, {DEFAULT, START}),
        (
            CLAUDE,
            {"hooks/hooks.json": hooks("Stop")},
            {"hooks": "./hooks/hooks.json"},
            {},
            {NAMED, STOP},
        ),
        (
            CLAUDE,
            {"hooks/hooks.json": hooks("Stop"), "own.json": hooks("PreToolUse")},
            {"hooks": "./own.json"},
            {},
            {DEFAULT, OWN, STOP, Unproven.HOOK_PART, TOOL},
        ),
        (
            CODEX,
            {"hooks/hooks.json": hooks("Stop"), "own.json": hooks("SessionStart")},
            {"hooks": ["./own.json"]},
            {},
            {REPLACED, OWN, START, Unproven.HOOK_PART},
        ),
        (
            CODEX,
            {"hooks/hooks.json": hooks("Stop"), "own.json": hooks("SessionStart")},
            {"hooks": ["./own.json", "./hooks/hooks.json"]},
            {},
            {NAMED, OWN, START, STOP},
        ),
        (COPILOT, {"hooks.json": flat("agentStop")}, {}, {}, {DEFAULT, CAMEL, STOP}),
        (
            COPILOT,
            {"own.json": flat("SessionStart"), "hooks/hooks.json": flat("Stop")},
            {"hooks": "own.json"},
            {},
            {OWN, REPLACED, SNAKE, START, Unproven.HOOK_PART},
        ),
        (
            COPILOT,
            {"com.github.copilot/hooks/hooks.json": flat("Stop")},
            {"$schema": AGENT_PLUGINS},
            {},
            {Unproven.HOOKS_FIXED_PLACE, SNAKE, STOP},
        ),
        (
            CLAUDE,
            {"hooks/hooks.json": hooks("SessionEnd")},
            {},
            {},
            {DEFAULT, Unproven.HOOK_PART},
        ),
        (
            CLAUDE,
            {"hooks/hooks.json": {"hooks": {"Stop": [{"hooks": [NEITHER]}]}}},
            {},
            {},
            {DEFAULT, STOP, Unproven.HOOK_PART},
        ),
        (
            CLAUDE,
            {"hooks/hooks.json": {"hooks": {"Stop": []}}},
            {},
            {},
            {DEFAULT, STOP},
        ),
        (CLAUDE, {"hooks/hooks.json": b"[]"}, {}, {}, {DEFAULT, Unproven.HOOK_PART}),
        (CLAUDE, {}, {"hooks": {"Stop": [GROUP]}}, {}, {Unproven.HOOKS_VALUE}),
        (CLAUDE, {}, {}, {"hooks": {"Stop": [GROUP]}}, {Unproven.HOOKS_VALUE}),
        (CLAUDE, {}, {}, {"hooks": "./own.json"}, {Unproven.HOOKS_VALUE}),
        (CLAUDE, {}, {}, {"hooks": ["./own.json"]}, {Unproven.HOOKS_VALUE}),
        (CLAUDE, {}, {}, {"hooks": {}}, set[object]()),
        (
            COPILOT,
            {"hooks/hooks.json": flat("Stop")},
            {},
            {},
            {Unproven.HOOKS_SECOND_PLACE, SNAKE, STOP},
        ),
        (COPILOT, {}, {"$schema": AGENT_PLUGINS, "hooks": "a.json"}, {}, {Unproven.HOOKS_VALUE}),
        (COPILOT, {}, {"hooks": flat("Stop")}, {}, {Unproven.HOOKS_VALUE}),
        (COPILOT, {}, {}, {"hooks": "x.json"}, {Unproven.HOOKS_VALUE}),
        (CLAUDE, {"skills/read/SKILL.md": SKILL}, {}, {}, {Unproven.SKILL}),
        (CLAUDE, {"agents/helper.md": AGENT}, {}, {}, {Unproven.AGENT}),
        (CLAUDE, {"agents/deep/helper.md": AGENT}, {}, {}, {Unproven.AGENT}),
        (CLAUDE, {"agents/deep/helper.md": AGENT}, {"agents": []}, {}, {Unproven.AGENT}),
        (CLAUDE, {"commands/go.md": b"Go."}, {}, {}, {Unproven.COMMAND}),
        (CLAUDE, {".mcp.json": {"mcpServers": {}}}, {}, {}, {Unproven.MCP}),
        (CLAUDE, {}, {"mcpServers": {"a": {"command": "b"}}}, {}, {Unproven.MCP}),
        (
            CODEX,
            {"notes.md": b"Notes."},
            {"interface": {"displayName": "Kit"}, "version": "1.0.0"},
            {"policy": {"installation": "AVAILABLE"}, "category": "Productivity"},
            {Unproven.UNKNOWN_FILE},
        ),
        (
            CLAUDE,
            {},
            {},
            {"source": {"source": "github", "repo": "a/b"}},
            {Unproven.REMOTE_PLUGIN, Unproven.UNKNOWN_FILE},
        ),
    ],
)
def test_a_tree_uses(
    host: HostName,
    files: dict[str, JsonObject | bytes],
    manifest: JsonObject,
    entry: JsonObject,
    expected: set[object],
) -> None:
    assert parts(used_features(host, tree(host, files, manifest, entry))) == expected


def test_the_layout_follows_the_places_of_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """An ingest and a verdict ask one module where a host looks, so they cannot disagree."""

    def places(path: str) -> set[FilePlace]:
        used = used_features(HostName.CODEX, tree(HostName.CODEX, {path: hooks("Stop")}))
        return {file.place for hook in used.hooks for file in hook.layout.files}

    assert places("hooks/hooks.json") == {FilePlace.HOOKS}
    monkeypatch.setattr(discovery, "CODEX_HOOKS", "hooks.json")
    assert places("hooks.json") == {FilePlace.ROOT}


def test_the_plugins_of_one_marketplace_add_up() -> None:
    case = next(case for case in LIVE if case.name == "codex-own-file")
    files = dict(read_tree(case.input.path.parent, case.input.path.name))
    used = used_features(HostName.CODEX, files)
    assert used.features == {OWN, START, PROMPT, TOOL, STOP}
    assert used.unproven == {Unproven.SKILL, Unproven.UNKNOWN_FILE}  # `hooks/spare.json`
    assert HOSTS["codex"].ingest(Memory(files)).plugins
