"""The one answer to what a host registers by location, compared with what each ingest finds."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from xchg.discovery import (
    COPILOT_AGENT_PLUGINS_HOOKS,
    CopilotAgents,
    FixedHooks,
    HooksKey,
    HostName,
    McpPlace,
    Named,
    component_at,
    copilot_agents,
    copilot_registers,
    hook_places,
)
from xchg.hosts import HOSTS, amp
from xchg.ir import Kind
from xchg.paths import File, Memory

if TYPE_CHECKING:
    from xchg.jsonvalue import Json, JsonObject

COPILOT = ".github/plugin/kit/"
SKILL = b"---\nname: x\ndescription: X.\n---\n"
DIRECTORIES = (
    "",
    "skills/",
    "abilities/",
    "agents/",
    "helpers/",
    "commands/",
    "hooks/",
    "prompts/",
)
NAMES = ("x.md", "x.txt", "SKILL.md", "x/SKILL.md", "x/y.md", "x/y/SKILL.md")
CANDIDATES = [
    *(directory + name for directory in DIRECTORIES for name in NAMES),
    *(directory + "hooks.json" for directory in DIRECTORIES),
    *(directory + ".mcp.json" for directory in DIRECTORIES),
    "hooks/x.hooks.json",
    "com.github.copilot/hooks/hooks.json",
    "com.github.copilot/agents/x.md",
    "com.github.copilot/agents/x/y.md",
    "mcp.json",
    "AGENTS.md",
]
"""Files at, beside, and below every place where some host looks."""

BELOW_COMMANDS = {
    "commands/x.md",
    "commands/SKILL.md",
    "commands/x/SKILL.md",
    "commands/x/y.md",
    "commands/x/y/SKILL.md",
}
CLAUDE_FINDS = {
    Kind.SKILL: {"skills/x"},
    Kind.AGENT: {"agents/x.md", "agents/SKILL.md"},
    Kind.COMMAND: BELOW_COMMANDS,
    Kind.HOOKS: {"hooks/hooks.json"},
    Kind.MCP: {".mcp.json"},
}
CODEX_HOOKS = {Kind.HOOKS: {"hooks/hooks.json"}}
DEFAULT_MCP = {Kind.MCP: {".mcp.json"}}
CODEX_LOADS = {**CODEX_HOOKS, **DEFAULT_MCP}
COPILOT_SCANS = {Kind.AGENT: {"agents/x.md", "agents/SKILL.md"}}
COPILOT_LOADS = {Kind.HOOKS: {"hooks.json", "hooks/hooks.json"}}
AGENT_PLUGIN: JsonObject = {"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"}
NAMED = {"hooks": "./hooks/x.hooks.json"}
REPLACED = Named(hooks=HooksKey.REPLACES)
ELSEWHERE = Named(skills="abilities")

FINDS: list[tuple[HostName, JsonObject, Named, dict[Kind, set[str]]]] = [
    (HostName.CLAUDE, {}, Named(), CLAUDE_FINDS),
    (
        HostName.CLAUDE,
        {"skills": "./abilities", "agents": "./helpers", "mcpServers": "./mcp.json"},
        ELSEWHERE,
        CLAUDE_FINDS,
    ),
    (HostName.CODEX, {}, Named(), CODEX_LOADS),
    (HostName.CODEX, {**NAMED}, REPLACED, DEFAULT_MCP),
    (HostName.CODEX, {"mcpServers": "./mcp.json"}, Named(mcp=McpPlace.REPLACED), CODEX_HOOKS),
    (HostName.CODEX, {"mcpServers": None}, Named(), CODEX_LOADS),
    (HostName.CODEX, {"mcpServers": 5}, Named(), CODEX_LOADS),
    (HostName.CODEX, {"mcpServers": ["./mcp.json"]}, Named(), CODEX_LOADS),
    (
        HostName.CODEX,
        {"skills": "./abilities"},
        ELSEWHERE,
        {Kind.SKILL: {"abilities/x"}, **CODEX_LOADS},
    ),
    (HostName.COPILOT, {}, Named(), {**COPILOT_SCANS, **COPILOT_LOADS, **DEFAULT_MCP}),
    (HostName.COPILOT, {**NAMED}, REPLACED, {**COPILOT_SCANS, **DEFAULT_MCP}),
    (
        HostName.COPILOT,
        {"agents": ["./helpers/x/y.md", "./agents/x.md"]},
        Named(),
        {Kind.AGENT: {"helpers/x/y.md", "agents/x.md"}, **COPILOT_LOADS, **DEFAULT_MCP},
    ),
    (
        HostName.COPILOT,
        AGENT_PLUGIN,
        Named(hooks=FixedHooks((COPILOT_AGENT_PLUGINS_HOOKS,)), mcp=McpPlace.REPLACED),
        {
            Kind.HOOKS: {"com.github.copilot/hooks/hooks.json"},
            Kind.AGENT: {"com.github.copilot/agents/x.md"},
        },
    ),
    (
        HostName.COPILOT,
        {"skills": "./abilities", "agents": "./helpers"},
        ELSEWHERE,
        {
            Kind.SKILL: {"abilities/x"},
            Kind.AGENT: {"helpers/x.md", "helpers/SKILL.md"},
            **COPILOT_LOADS,
            **DEFAULT_MCP,
        },
    ),
    (HostName.AMP, {}, ELSEWHERE, {}),
    (HostName.PI, {}, ELSEWHERE, {}),
]
"""For each manifest, the component paths that the host finds among the candidates."""


def native(host: HostName, manifest: JsonObject) -> dict[str, bytes]:
    """A marketplace of the host whose plugin `kit` holds every candidate."""
    path: Json = "kit"
    files: dict[str, Json | bytes] = {}
    named: JsonObject = {"name": "kit", **manifest}
    match host:
        case HostName.CLAUDE:
            catalog, tree, path = ".claude-plugin/", "plugins/kit/", "./plugins/kit"
            files[tree + ".claude-plugin/plugin.json"] = named
        case HostName.CODEX:
            catalog, tree = ".agents/plugins/", ".agents/plugins/kit/"
            path = {"source": "local", "path": "./" + tree}
            files[tree + ".codex-plugin/plugin.json"] = named
        case HostName.COPILOT:
            catalog, tree, path = ".github/plugin/", COPILOT, "./.github/plugin/kit"
            files[tree + "plugin.json"] = named
        case HostName.AMP:
            catalog, tree = ".amp/plugins/", ".amp/plugins/kit/"
            files[tree + "package.json"] = {"type": "module"}
            files[tree + "index.js"] = amp.entrypoint("kit", "Kit.", [], [], amp.Options())
        case HostName.PI:
            catalog, tree = ".pi/tools/", ".pi/tools/kit/"
            resources: Json = {"skills": [], "prompts": [], "extensions": []}
            files[catalog + "package.json"] = {"name": "tools-pi"}
            files[tree + "package.json"] = {"name": "tools-pi-kit", "pi": resources}
    entry: JsonObject = {"name": "kit", "source": path, "path": path}
    files[catalog + "marketplace.json"] = {"name": "tools", "plugins": [entry]}
    files |= {tree + key: SKILL for key in CANDIDATES}
    return {
        key: value if isinstance(value, bytes) else json.dumps(value).encode()
        for key, value in files.items()
    }


def _ids(value: object) -> str | None:
    return value.value if isinstance(value, HostName) else None


@pytest.mark.parametrize(("host", "manifest", "named", "finds"), FINDS, ids=_ids)
def test_the_function_names_exactly_these_places(
    host: HostName, manifest: JsonObject, named: Named, finds: dict[Kind, set[str]]
) -> None:
    if host is HostName.COPILOT:  # the files of the plugin decide what Copilot registers
        files = {key: File(SKILL, 0o644) for key in CANDIDATES}
        agents = copilot_agents(manifest)
        assert isinstance(agents, CopilotAgents)
        registered = copilot_registers(agents, files)
        assert isinstance(registered, tuple)
        named = replace(named, copilot_agents=registered)
    answers = {
        kind: {path for key in CANDIDATES if (path := component_at(host, kind, key, named))}
        for kind in Kind
    }
    assert answers == {kind: finds.get(kind, set()) for kind in Kind}


@pytest.mark.parametrize(
    ("host", "manifest", "finds"),
    [(host, manifest, finds) for host, manifest, _, finds in FINDS],
    ids=_ids,
)
def test_ingest_finds_exactly_what_the_function_names(
    host: HostName, manifest: JsonObject, finds: dict[Kind, set[str]]
) -> None:
    files = {key: File(data, 0o644) for key, data in native(host, manifest).items()}
    if len(finds.get(Kind.HOOKS, ())) > 1:  # an ingest rejects both default files of Copilot
        del files[COPILOT + "hooks.json"]
        finds = {**finds, Kind.HOOKS: {"hooks/hooks.json"}}
    (plugin,) = HOSTS[host].ingest(Memory(files)).plugins
    by_path = {
        (kind, str(manifest[key]).removeprefix("./"))
        for key, kind in (("mcpServers", Kind.MCP), ("hooks", Kind.HOOKS))
        if key in manifest
    }
    assert {(c.kind, c.path) for c in plugin.components} - by_path == {
        (kind, path) for kind, paths in finds.items() for path in paths
    }


def test_every_host_has_a_row() -> None:
    assert {host for host, *_ in FINDS} == set(HostName) == set(HOSTS)


@pytest.mark.parametrize("host", HostName)
def test_each_host_has_its_places_for_a_hook_file_that_nothing_names(host: HostName) -> None:
    """Amp and Pi have none: neither loads a hook file for its place. An extension of Pi can run one."""
    places = {
        HostName.CLAUDE: {"hooks/hooks.json"},
        HostName.CODEX: {"hooks/hooks.json"},
        HostName.COPILOT: {"hooks/hooks.json", "hooks.json", "com.github.copilot/hooks/hooks.json"},
        HostName.AMP: set[str](),
        HostName.PI: set[str](),
    }
    assert {place.value for place in hook_places(host)} == places[host]
