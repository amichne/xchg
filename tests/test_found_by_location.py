"""A host may register a stored file only because of where the file is in the plugin.

Each pair below is a target host and a component kind that its ingest finds by location. The
origin stores the file and does not register it; the target registers it after a projection.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from xchg import ir
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected
from xchg.paths import Memory

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from xchg.hosts.base import Projection
    from xchg.jsonvalue import Json, JsonObject

type Origin = Callable[[Path, str], ir.Marketplace]
"""Builds the smallest marketplace whose plugin `kit` stores one file and does not register it."""

SKILL = "---\nname: stored\ndescription: Stored.\n---\n"


def write(root: Path, name: str, value: Json) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(value if isinstance(value, str) else json.dumps(value))


def codex(root: Path, stored: str) -> ir.Marketplace:
    """A Codex plugin that registers nothing."""
    source: Json = {"source": "local", "path": "./.agents/plugins/kit"}
    write(
        root,
        ".agents/plugins/marketplace.json",
        {"name": "tools", "plugins": [{"name": "kit", "source": source}]},
    )
    write(root, ".agents/plugins/kit/.codex-plugin/plugin.json", {"name": "kit"})
    write(root, f".agents/plugins/kit/{stored}", SKILL)
    return HOSTS["codex"].ingest(root)


def copilot(root: Path, stored: str) -> ir.Marketplace:
    """A Copilot plugin that registers nothing by a path."""
    plugin = ir.Plugin("kit", ir.LocalSource("kit"))
    write(root, f"kit/{stored}", SKILL)
    return ir.Marketplace("copilot", "tools", (plugin,))


def pi(root: Path, stored: str) -> ir.Marketplace:
    """A Pi plugin that registers one skill by its path, so a target scans that directory."""
    write(
        root,
        ".pi/tools/marketplace.json",
        {"name": "tools", "plugins": [{"name": "kit", "path": "kit"}]},
    )
    write(root, ".pi/tools/package.json", {"name": "tools-pi"})
    resources: Json = {"skills": ["./skills/used"], "prompts": [], "extensions": []}
    write(
        root,
        ".pi/tools/kit/package.json",
        {"name": "tools-pi-kit", "version": "1.0.0", "pi": resources},
    )
    write(root, ".pi/tools/kit/skills/used/SKILL.md", SKILL)
    write(root, f".pi/tools/kit/{stored}", SKILL)
    return HOSTS["pi"].ingest(root)


def claude(root: Path, stored: str) -> ir.Marketplace:
    """A Claude plugin with one more agent, so that Copilot gets a list of agent files."""
    write(
        root,
        ".claude-plugin/marketplace.json",
        {
            "name": "tools",
            "owner": {"name": "Tools"},
            "plugins": [{"name": "kit", "source": "./plugins/kit"}],
        },
    )
    write(root, "plugins/kit/.claude-plugin/plugin.json", {"name": "kit"})
    write(root, "plugins/kit/agents/used.md", SKILL)
    write(root, f"plugins/kit/{stored}", SKILL)
    return HOSTS["claude"].ingest(root)


def composed(root: Path, stored: str) -> ir.Marketplace:
    """A composed plugin that registers one agent and stores a file beside it."""
    write(root, "source/agent.md", SKILL)
    plugin = ir.Plugin(
        "kit",
        ir.ComposedSource(),
        components=(
            ir.Agent(
                "used",
                "agents/used.md",
                "source/agent.md",
                description="Works.",
                tools=ir.EveryTool(),
                model=ir.InheritedModel(),
                skills=(),
                apps=ir.Apps.HOST_DEFAULT,
            ),
        ),
        files=(ir.FileRef(stored, "source/agent.md"),),
    )
    return ir.Marketplace("claude", "tools", (plugin,))


def activated(target: str, market: ir.Marketplace, projection: Projection) -> set[tuple[str, str]]:
    """The kind and path of each component that only the target's own ingest registers."""
    known = {(c.kind, c.path) for plugin in market.plugins for c in plugin.components}
    return {
        (component.kind.value, component.path)
        for plugin in HOSTS[target].ingest(Memory(projection.files)).plugins
        for component in plugin.components
        if (component.kind, component.path) not in known
    }


PAIRS: list[tuple[str, Origin, str, str, str]] = [
    ("claude", codex, "skills/stored/SKILL.md", "SKILL", "skills/stored"),
    ("claude", codex, "agents/stored.md", "AGENT", "agents/stored.md"),
    ("claude", codex, "commands/deep/stored.md", "COMMAND", "commands/deep/stored.md"),
    ("claude", copilot, ".mcp.json", "MCP", ".mcp.json"),
    ("codex", pi, "skills/stored/SKILL.md", "SKILL", "skills/stored"),
    ("codex", copilot, ".mcp.json", "MCP", ".mcp.json"),
    ("copilot", pi, "skills/stored/SKILL.md", "SKILL", "skills/stored"),
]


def _ids(value: object) -> str:
    return value if isinstance(value, str) else getattr(value, "__name__", str(value))


@pytest.mark.parametrize(("target", "origin", "stored", "kind", "path"), PAIRS, ids=_ids)
def test_the_target_registers_a_file_that_the_origin_only_stores(  # noqa: PLR0913
    target: str, origin: Origin, stored: str, kind: str, path: str, tmp_path: Path
) -> None:
    market = origin(tmp_path, stored)
    projection = HOSTS[target].project(market, tmp_path)
    assert activated(target, market, projection) == {(kind, path)}


@pytest.mark.parametrize(("target", "origin", "stored", "kind", "path"), PAIRS, ids=_ids)
def test_a_finding_names_the_file_that_only_the_target_registers(  # noqa: PLR0913
    target: str, origin: Origin, stored: str, kind: str, path: str, tmp_path: Path
) -> None:
    findings = HOSTS[target].project(origin(tmp_path, stored), tmp_path).findings
    subject = path if kind == "SKILL" else f"{kind} {path}"
    assert [(f.plugin, f.code.value) for f in findings if f.subject == subject] == [
        ("kit", "DERIVED")
    ]


def test_a_registered_hook_file_does_not_keep_claude_from_the_stored_one(tmp_path: Path) -> None:
    """Claude runs `hooks/hooks.json` beside the hook file that its manifest names."""
    write(tmp_path, "kit/hooks/hooks.json", {"hooks": {}})
    write(tmp_path, "kit/hooks/used.json", {"hooks": {}})
    plugin = ir.Plugin(
        "kit", ir.LocalSource("kit"), components=(ir.Hooks("used", "hooks/used.json"),)
    )
    market = ir.Marketplace("codex", "tools", (plugin,))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["claude"].project(market, tmp_path)
    assert outcome.value.code == "STORED_HOOKS"


def test_claude_gets_no_mcp_file_that_codex_does_not_start(tmp_path: Path) -> None:
    """Claude starts `.mcp.json` beside each file that its manifest names."""
    write(tmp_path, "kit/.mcp.json", {"mcpServers": {"x": {"command": "x"}}})
    write(tmp_path, "kit/servers.json", {"mcpServers": {}})
    plugin = ir.Plugin(
        "kit", ir.LocalSource("kit"), components=(ir.Mcp("servers", "servers.json"),)
    )
    with pytest.raises(Rejected, match="codex does not start them") as outcome:
        _ = HOSTS["claude"].project(ir.Marketplace("codex", "tools", (plugin,)), tmp_path)
    assert outcome.value.code == "STORED_SERVERS"


@pytest.mark.parametrize("target", ["claude", "codex"])
@pytest.mark.parametrize("origin", ["amp", "pi"])
def test_no_target_gets_an_mcp_file_of_a_host_that_starts_none(
    origin: str, target: str, tmp_path: Path
) -> None:
    write(tmp_path, "kit/.mcp.json", {"mcpServers": {"x": {"command": "x"}}})
    market = ir.Marketplace(origin, "tools", (ir.Plugin("kit", ir.LocalSource("kit")),))
    with pytest.raises(Rejected, match=f"{origin} does not start them") as outcome:
        _ = HOSTS[target].project(market, tmp_path)
    assert outcome.value.code == "STORED_SERVERS"


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("origin", ["claude", "codex"])
def test_a_default_mcp_file_of_the_origin_needs_a_component(
    origin: str, target: str, tmp_path: Path
) -> None:
    """The servers would be lost without a finding, because nothing in the IR names the file."""
    write(tmp_path, "kit/.mcp.json", {"mcpServers": {}})
    plugin = ir.Plugin("kit", ir.LocalSource("kit"))
    with pytest.raises(Rejected, match="has no MCP component there") as outcome:
        _ = HOSTS[target].project(ir.Marketplace(origin, "tools", (plugin,)), tmp_path)
    assert outcome.value.code == "STORED_SERVERS"


def test_a_directory_that_the_ir_names_for_copilot_registers_no_stored_file(tmp_path: Path) -> None:
    """The IR has no agent, so the value would make Copilot register one that nothing states."""
    write(tmp_path, "kit/helpers/stored.md", SKILL)
    plugin = ir.Plugin(
        "kit",
        ir.LocalSource("kit"),
        extensions={"copilot": {"manifest": {"agents": "./helpers/"}}},
    )
    market = ir.Marketplace("codex", "tools", (plugin,))
    projection = HOSTS["copilot"].project(market, tmp_path)
    assert activated("copilot", market, projection) == set()
    assert [(f.code.value, f.subject) for f in projection.findings if f.plugin == "kit"] == [
        ("DROPPED", "copilot.manifest.agents")
    ]


@pytest.mark.parametrize("origin", [claude, composed], ids=_ids)
def test_a_list_keeps_copilot_from_a_file_beside_an_agent(origin: Origin, tmp_path: Path) -> None:
    market = origin(tmp_path, "agents/stored.md")
    assert activated("copilot", market, HOSTS["copilot"].project(market, tmp_path)) == set()


@pytest.mark.parametrize(
    ("target", "stored"),
    [
        (target, stored)
        for target in ("codex", "copilot", "amp", "pi")
        for stored in ("agents/stored.md", "commands/stored.md", "hooks/stored.json", ".mcp.json")
        if (target, stored) != ("codex", ".mcp.json")
    ],
)
def test_other_targets_leave_a_stored_file_unregistered(
    stored: str, target: str, tmp_path: Path
) -> None:
    market = pi(tmp_path, stored)
    assert activated(target, market, HOSTS[target].project(market, tmp_path)) == set()


def two_files(tmp_path: Path, manifest: str) -> ir.Marketplace:
    """A plugin of Claude with a default MCP file and the one that its manifest names."""
    write(tmp_path, ".claude-plugin/marketplace.json", catalog("./kit"))
    write(tmp_path, "kit/.claude-plugin/plugin.json", {"name": "kit", "mcpServers": manifest})
    write(tmp_path, "kit/.mcp.json", {"mcpServers": {"one": {"command": "one"}}})
    write(tmp_path, "kit/servers.json", {"mcpServers": {"two": {"command": "two"}}})
    return HOSTS["claude"].ingest(tmp_path)


def catalog(source: Json) -> JsonObject:
    return {"name": "tools", "owner": {"name": "o"}, "plugins": [{"name": "kit", "source": source}]}


def test_claude_starts_the_default_mcp_file_and_the_one_that_the_manifest_names(
    tmp_path: Path,
) -> None:
    market = two_files(tmp_path, "./servers.json")
    (plugin,) = market.plugins
    assert [mcp.path for mcp in plugin.of(ir.Mcp)] == [".mcp.json", "servers.json"]
    projection = HOSTS["claude"].project(market, tmp_path)
    (again,) = HOSTS["claude"].ingest(Memory(projection.files)).plugins
    assert again.of(ir.Mcp) == plugin.of(ir.Mcp)


def test_a_manifest_that_names_the_default_mcp_file_has_one_component(tmp_path: Path) -> None:
    (plugin,) = two_files(tmp_path, "./.mcp.json").plugins
    assert [mcp.path for mcp in plugin.of(ir.Mcp)] == [".mcp.json"]


def test_codex_gets_the_named_mcp_file_and_a_finding_for_the_other(tmp_path: Path) -> None:
    """Codex starts one MCP file, and the servers of the named one win on Claude."""
    projection = HOSTS["codex"].project(two_files(tmp_path, "./servers.json"), tmp_path)
    (plugin,) = HOSTS["codex"].ingest(Memory(projection.files)).plugins
    assert [mcp.path for mcp in plugin.of(ir.Mcp)] == ["servers.json"]
    codes = [f.code.value for f in projection.findings if f.subject == ".mcp.json"]
    assert "REFERENCE_ONLY" in codes


def test_copilot_gets_the_default_mcp_file_and_a_finding_for_the_named_one(tmp_path: Path) -> None:
    """Copilot starts the servers of `.mcp.json` in place of the named file."""
    projection = HOSTS["copilot"].project(two_files(tmp_path, "./servers.json"), tmp_path)
    (plugin,) = HOSTS["copilot"].ingest(Memory(projection.files)).plugins
    assert [mcp.path for mcp in plugin.of(ir.Mcp)] == [".mcp.json"]
    codes = [f.code.value for f in projection.findings if f.subject == "servers.json"]
    assert "REFERENCE_ONLY" in codes


@pytest.mark.parametrize("wrapped", [True, False])
def test_copilot_gets_no_server_that_claude_replaces(wrapped: bool, tmp_path: Path) -> None:  # noqa: FBT001
    """Claude starts the `both` of the named file. Copilot would start the other one."""
    market = two_files(tmp_path, "./servers.json")
    for path, others in ((".mcp.json", ["one", "both"]), ("servers.json", ["both", "two"])):
        servers: JsonObject = {name: {"command": path} for name in others}
        write(tmp_path, f"kit/{path}", {"mcpServers": servers} if wrapped else servers)
    projection = HOSTS["copilot"].project(market, tmp_path)
    written = json.loads(projection.files[".github/plugin/kit/.mcp.json"].data)
    assert list(written["mcpServers"]) == ["one"]
    assert [f.code.value for f in projection.findings if f.subject == ".mcp.json:both"] == [
        "DROPPED"
    ]


@pytest.mark.parametrize("named", [{"url": "https://b.example"}, {}, 5])
def test_copilot_keeps_a_server_when_claude_cannot_start_the_one_that_replaces_it(
    named: Json, tmp_path: Path
) -> None:
    market = two_files(tmp_path, "./servers.json")
    write(tmp_path, "kit/servers.json", {"mcpServers": {"one": named}})
    projection = HOSTS["copilot"].project(market, tmp_path)
    written = json.loads(projection.files[".github/plugin/kit/.mcp.json"].data)
    assert list(written["mcpServers"]) == ["one"]


@pytest.mark.parametrize("value", [{"x": {"command": "x"}}, "./servers.json"])
def test_codex_starts_no_default_mcp_file_beside_one_of_its_manifest(
    value: Json, tmp_path: Path
) -> None:
    write(
        tmp_path, ".agents/plugins/marketplace.json", catalog({"source": "local", "path": "./kit"})
    )
    write(tmp_path, "kit/.codex-plugin/plugin.json", {"name": "kit", "mcpServers": value})
    for path in (".mcp.json", "servers.json"):
        write(tmp_path, f"kit/{path}", {"mcpServers": {}})
    (plugin,) = HOSTS["codex"].ingest(tmp_path).plugins
    assert ".mcp.json" not in {mcp.path for mcp in plugin.of(ir.Mcp)}


def marked(manifest: JsonObject, *paths: str, mark: Json = "DEFAULT") -> ir.Marketplace:
    plugin = ir.Plugin(
        "kit",
        ir.LocalSource("kit"),
        components=tuple(ir.Mcp("mcp", path) for path in paths),
        extensions={"codex": {"mcpServers": mark, "manifest": manifest}},
    )
    return ir.Marketplace("codex", "tools", (plugin,))


@pytest.mark.parametrize(
    "market",
    [
        marked({}),
        marked({}, "servers.json"),
        marked({"mcpServers": {}}, ".mcp.json"),
        marked({"mcpServers": "./x.json"}, ".mcp.json"),
        marked({}, ".mcp.json", mark="STATED"),
    ],
)
def test_a_mark_that_the_ir_contradicts_rejects(market: ir.Marketplace, tmp_path: Path) -> None:
    for path in (".mcp.json", "servers.json"):
        write(tmp_path, f"kit/{path}", {"mcpServers": {}})
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["codex"].project(market, tmp_path)
    assert outcome.value.code == "INVALID_EXTENSION"


def test_a_value_that_codex_passes_over_comes_back(tmp_path: Path) -> None:
    write(tmp_path, "kit/.mcp.json", {"mcpServers": {}})
    projection = HOSTS["codex"].project(marked({"mcpServers": None}, ".mcp.json"), tmp_path)
    (path,) = (path for path in projection.files if path.endswith(".codex-plugin/plugin.json"))
    assert '"mcpServers": null' in projection.files[path].data.decode()


def test_claude_installs_no_plugin_with_a_path_without_a_dot(tmp_path: Path) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = two_files(tmp_path, "servers.json")
    assert outcome.value.code == "UNSUPPORTED_SERVERS"


@pytest.mark.parametrize("data", [None, "{"])
def test_claude_passes_over_a_named_mcp_file_that_it_cannot_read(
    data: str | None, tmp_path: Path
) -> None:
    _ = two_files(tmp_path, "./other.json")
    if data is not None:
        write(tmp_path, "kit/other.json", data)
    market = HOSTS["claude"].ingest(tmp_path)
    (plugin,) = market.plugins
    assert [mcp.path for mcp in plugin.of(ir.Mcp)] == [".mcp.json"]
    projection = HOSTS["codex"].project(market, tmp_path)
    assert ("DROPPED", "claude.manifest.mcpServers") in {
        (f.code.value, f.subject) for f in projection.findings
    }


def test_a_named_mcp_file_with_a_repeated_field_stays_a_component(tmp_path: Path) -> None:
    """Claude starts its servers, and a copy needs no reading."""
    _ = two_files(tmp_path, "./servers.json")
    write(tmp_path, "kit/servers.json", '{"mcpServers": {"x": {"command": "a", "command": "b"}}}')
    (plugin,) = HOSTS["claude"].ingest(tmp_path).plugins
    assert [mcp.path for mcp in plugin.of(ir.Mcp)] == [".mcp.json", "servers.json"]


def test_no_projection_writes_a_path_without_a_dot_for_claude(tmp_path: Path) -> None:
    (tmp_path / "kit").mkdir()
    extensions: JsonObject = {"claude": {"manifest": {"mcpServers": "servers.json"}}}
    plugin = ir.Plugin("kit", ir.LocalSource("kit"), extensions=extensions)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["claude"].project(ir.Marketplace("claude", "tools", (plugin,)), tmp_path)
    assert outcome.value.code == "UNSUPPORTED_SERVERS"


@pytest.mark.parametrize("target", ["claude", "codex"])
@pytest.mark.parametrize("origin", HOSTS)
def test_a_composed_plugin_needs_a_component_for_its_mcp_file(
    origin: str, target: str, tmp_path: Path
) -> None:
    write(tmp_path, "source/mcp.json", {"mcpServers": {"x": {"command": "x"}}})
    plugin = ir.Plugin(
        "kit", ir.ComposedSource(), files=(ir.FileRef(".mcp.json", "source/mcp.json"),)
    )
    with pytest.raises(Rejected, match="no component names it") as outcome:
        _ = HOSTS[target].project(ir.Marketplace(origin, "tools", (plugin,)), tmp_path)
    assert outcome.value.code == "STORED_SERVERS"
