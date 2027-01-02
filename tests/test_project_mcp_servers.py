"""The MCP file of a plugin in the output of a projection, and the findings about it."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from test_project_hooks import MANIFEST, PLUGIN, files, kit, with_component, with_values

from xchg import ir
from xchg.hosts import HOSTS
from xchg.nativehooks import HookHost
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject

CLAUDE, CODEX, COPILOT = HookHost
AGENT_PLUGINS = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"


def with_servers(root: Path, origin: HookHost, entries: JsonObject) -> ir.Marketplace:
    source = with_component(kit(root, origin, {}), ir.Mcp("mcp", "servers.json"))
    file = root / PLUGIN[origin].format("kit") / "servers.json"
    _ = file.write_text(json.dumps({"mcpServers": entries}))
    return source


def test_codex_says_which_variables_a_server_gets_also_when_the_file_stays(tmp_path: Path) -> None:
    source = with_servers(tmp_path, CLAUDE, {"s": {"command": "npx", "args": ["-y", "x"]}})
    projection = HOSTS["codex"].project(source, tmp_path)
    (found,) = [f for f in projection.findings if f.subject == "servers.json"]
    assert found.code.value == "REWRITTEN"
    assert found.detail.startswith("Codex passes a server only a few variables")


@pytest.mark.parametrize("target", [CLAUDE, COPILOT])
def test_a_file_that_holds_one_form_for_both_hosts_has_no_finding(
    target: HookHost, tmp_path: Path
) -> None:
    origin = CODEX if target is CLAUDE else CLAUDE
    entry: JsonObject = {"type": "http", "url": "https://a.example"}
    entry = {"url": "https://a.example"} if origin is CODEX else entry
    source = with_servers(tmp_path, origin, {"s": entry})
    projection = HOSTS[target].project(source, tmp_path)
    details = [f.detail for f in projection.findings if f.subject == "servers.json"]
    assert details == ([] if origin is CLAUDE else ["States the servers in the form of claude"])


@pytest.mark.parametrize("host", HookHost)
def test_a_projection_to_the_origin_copies_the_file(host: HookHost, tmp_path: Path) -> None:
    source = with_servers(tmp_path, host, {"a b": {"cwd": 1, "x": "$PLUGIN_ROOT"}})
    before = (tmp_path / PLUGIN[host].format("kit") / "servers.json").read_bytes()
    written = files(HOSTS[host].project(source, tmp_path), host, "kit")
    assert written["servers.json"] == before


def test_copilot_loads_the_file_that_its_manifest_names(tmp_path: Path) -> None:
    source = with_servers(tmp_path, CLAUDE, {"s": {"command": "a"}})
    projection = HOSTS["copilot"].project(source, tmp_path)
    manifest: Json = json.loads(files(projection, COPILOT, "kit")[MANIFEST[COPILOT]])
    assert isinstance(manifest, dict)
    assert manifest["mcpServers"] == "./servers.json"
    (plugin,) = HOSTS["copilot"].ingest(Memory(projection.files)).plugins
    assert [component.path for component in plugin.of(ir.Mcp)] == ["servers.json"]


def test_copilot_loads_no_named_file_with_an_agent_plugins_manifest(tmp_path: Path) -> None:
    source = with_servers(tmp_path, CLAUDE, {"s": {"command": "a"}})
    source = with_values(source, COPILOT, **{"$schema": AGENT_PLUGINS})
    projection = HOSTS["copilot"].project(source, tmp_path)
    manifest: Json = json.loads(files(projection, COPILOT, "kit")[MANIFEST[COPILOT]])
    assert isinstance(manifest, dict)
    assert "mcpServers" not in manifest
    codes = [f.code.value for f in projection.findings if f.subject == "servers.json"]
    assert "REFERENCE_ONLY" in codes


def test_the_servers_of_an_agent_plugins_manifest_are_no_component(tmp_path: Path) -> None:
    _ = with_servers(tmp_path, COPILOT, {"s": {"command": "a"}})
    fields: JsonObject = {
        "$schema": AGENT_PLUGINS,
        "name": "kit",
        "version": "1.0.0",
        "mcpServers": "./servers.json",
    }
    _ = (tmp_path / PLUGIN[COPILOT].format("kit") / MANIFEST[COPILOT]).write_text(
        json.dumps(fields)
    )
    (plugin,) = HOSTS["copilot"].ingest(tmp_path).plugins
    assert plugin.of(ir.Mcp) == ()
