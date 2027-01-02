"""The MCP file of a plugin in the output of a projection, and the findings about it."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from test_project_hooks import (
    MANIFEST,
    PLUGIN,
    document,
    files,
    kit,
    registered,
    with_component,
    with_values,
)

from xchg import ir
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected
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


SHARED: dict[str, tuple[HookHost, HookHost, JsonObject]] = {
    "a server with the name of the field": (
        CLAUDE,
        CODEX,
        {"mcpServers": {"hooks": {"command": "x"}}},
    ),
    "servers without a field of their own": (COPILOT, CLAUDE, {"s": {"command": "x"}}),
}


@pytest.mark.parametrize("name", SHARED)
def test_the_hooks_of_a_file_stay_beside_its_servers(name: str, tmp_path: Path) -> None:
    origin, target, servers = SHARED[name]
    source = kit(
        tmp_path, origin, {"kit.json": {**document(origin, "true"), **servers}}, "kit.json"
    )
    source = with_component(source, ir.Mcp("mcp", "kit.json"))
    (written,) = registered(HOSTS[target].project(source, tmp_path), target)
    assert isinstance(written, dict)
    assert written["hooks"] == document(target, "true")["hooks"]


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b'{"mcpServers": {"s": {"command": "a", "x": NaN}}}', "NON_FINITE_NUMBER"),
        (rb'{"mcpServers": {"s": {"command": "\ud800"}}}', "LONE_SURROGATE"),
    ],
)
def test_a_file_that_xchg_cannot_check(data: bytes, code: str, tmp_path: Path) -> None:
    """No run shows what a host does with it, so xchg rejects."""
    source = with_servers(tmp_path, CLAUDE, {})
    _ = (tmp_path / PLUGIN[CLAUDE].format("kit") / "servers.json").write_bytes(data)
    with pytest.raises(Rejected) as refused:
        _ = HOSTS["codex"].project(source, tmp_path)
    assert refused.value.code == code


def test_copilot_reads_the_default_file_and_not_the_one_that_its_manifest_names(
    tmp_path: Path,
) -> None:
    _ = with_servers(tmp_path, COPILOT, {"s": {"command": "a"}})
    place = tmp_path / PLUGIN[COPILOT].format("kit")
    _ = (place / MANIFEST[COPILOT]).write_text(
        json.dumps({"name": "kit", "mcpServers": "./servers.json"})
    )
    (plugin,) = HOSTS["copilot"].ingest(tmp_path).plugins
    assert [component.path for component in plugin.of(ir.Mcp)] == ["servers.json"]
    _ = (place / ".mcp.json").write_text("{}")
    (plugin,) = HOSTS["copilot"].ingest(tmp_path).plugins
    assert plugin.of(ir.Mcp) == ()


@pytest.mark.parametrize("origin", [CLAUDE, CODEX])
def test_copilot_would_read_the_default_file_in_place_of_the_named_one(
    origin: HookHost, tmp_path: Path
) -> None:
    source = with_servers(tmp_path, origin, {"s": {"command": "a"}})
    _ = (tmp_path / PLUGIN[origin].format("kit") / ".mcp.json").write_text("{}")
    with pytest.raises(Rejected) as refused:
        _ = HOSTS["copilot"].project(source, tmp_path)
    assert refused.value.code == "STORED_SERVERS"


def test_codex_says_what_an_unset_variable_does(tmp_path: Path) -> None:
    source = with_servers(
        tmp_path,
        CLAUDE,
        {
            "s": {"command": "a", "env": {"T": "${T}"}},
            "r": {"type": "http", "url": "https://a", "headers": {"authorization": "Bearer ${T}"}},
            "h": {"type": "http", "url": "https://a", "headers": {"X": "${T}"}},
        },
    )
    projection = HOSTS["codex"].project(source, tmp_path)
    (found,) = [f for f in projection.findings if f.subject == "servers.json"]
    _, _, *unset = found.detail.split("; ")
    assert [text.split(", ")[1] for text in unset] == [
        "Codex does not pass it",
        "Codex leaves the header out",
        "Codex does not open the server",
    ]
    assert all("Claude uses the text ${NAME}" in text for text in unset)
