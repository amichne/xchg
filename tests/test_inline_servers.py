"""The servers that a plugin states in its manifest and not in a file."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.ir import Hooks, Mcp
from xchg.jsonvalue import Json, JsonObject, Rejected, dumps
from xchg.nativehooks import HookHost

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection
    from xchg.ir import Marketplace

CLAUDE, CODEX, COPILOT = HookHost.CLAUDE, HookHost.CODEX, HookHost.COPILOT
CATALOG = {
    CLAUDE: ".claude-plugin/marketplace.json",
    CODEX: ".agents/plugins/marketplace.json",
    COPILOT: ".github/plugin/marketplace.json",
}
MANIFEST = {
    CLAUDE: ".claude-plugin/plugin.json",
    CODEX: ".codex-plugin/plugin.json",
    COPILOT: "plugin.json",
}
WS: JsonObject = {"type": "ws", "url": "wss://a.example"}


def run(command: str) -> JsonObject:
    return {"command": command}


def market(
    root: Path, host: HookHost, stated: Json, files: dict[str, Json], *, entry: bool = False
) -> Marketplace:
    """A plugin with `mcpServers` in its manifest, or in its catalog entry without a manifest."""
    source: Json = {"source": "local", "path": "./kit"} if host is CODEX else "./kit"
    fields: JsonObject = {"mcpServers": stated}
    listed: JsonObject = {"name": "kit", "source": source, **(fields if entry else {})}
    documents: dict[str, Json] = {
        CATALOG[host]: {"name": "m", "owner": {"name": "A"}, "plugins": [listed]},
        **{f"kit/{path}": document for path, document in files.items()},
    }
    if not entry:
        documents[f"kit/{MANIFEST[host]}"] = {"name": "kit", **fields}
    for path, document in documents.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / path).write_bytes(dumps(document))
    return HOSTS[host.value].ingest(root)


def commands(found: Projection) -> dict[str, str]:
    """The command of each server in the one MCP file of the output."""
    (path,) = (path for path in found.files if path.endswith("/.mcp.json"))
    servers = json.loads(found.files[path].data)["mcpServers"]
    return {name: server["command"] for name, server in servers.items()}


def servers(**named: str) -> JsonObject:
    return {"mcpServers": {name: run(command) for name, command in named.items()}}


@pytest.mark.parametrize("target", ["codex", "copilot", "pi"])
@pytest.mark.parametrize("entry", [False, True], ids=["manifest", "entry"])
def test_inline_servers_of_claude_start_beside_the_default_file(
    target: str, tmp_path: Path, *, entry: bool
) -> None:
    files: dict[str, Json] = {".mcp.json": servers(both="default", stored="default")}
    source = market(
        tmp_path, CLAUDE, {"both": run("inline"), "own": run("inline")}, files, entry=entry
    )
    found = HOSTS[target].project(source, tmp_path)
    assert commands(found) == {"both": "inline", "stored": "default", "own": "inline"}
    subjects = lost(found, Code.REWRITTEN)
    assert ".mcp.json:both" in subjects
    assert not [subject for subject in lost(found) if "mcp" in subject]


@pytest.mark.parametrize("target", ["codex", "copilot", "pi"])
def test_a_list_of_claude_gives_each_item_and_the_later_one_wins(
    target: str, tmp_path: Path
) -> None:
    files: dict[str, Json] = {
        ".mcp.json": servers(a="default", b="default"),
        ".claude-plugin/named.json": servers(b="file", c="file", d="file"),
        "broken.json": 5,
    }
    stated: Json = [
        {"c": run("first")},
        "././.claude-plugin/named.json",
        "./gone.json",
        "./broken.json",
        {"d": run("last")},
    ]
    found = HOSTS[target].project(market(tmp_path, CLAUDE, stated, files), tmp_path)
    assert commands(found) == {"a": "default", "b": "file", "c": "file", "d": "last"}


@pytest.mark.parametrize("target", ["codex", "copilot", "pi"])
def test_an_inline_server_that_xchg_does_not_model_takes_its_name(
    target: str, tmp_path: Path
) -> None:
    files: dict[str, Json] = {".mcp.json": servers(both="default", stored="default")}
    found = HOSTS[target].project(market(tmp_path, CLAUDE, {"both": WS}, files), tmp_path)
    assert commands(found) == {"stored": "default"}


def test_codex_starts_only_the_inline_servers(tmp_path: Path) -> None:
    files: dict[str, Json] = {".mcp.json": servers(stored="default")}
    source = market(tmp_path, CODEX, {"own": run("inline")}, files)
    found = HOSTS["claude"].project(source, tmp_path)
    assert commands(found) == {"own": "inline"}
    assert ".mcp.json:stored" in lost(found, Code.REWRITTEN)


def test_copilot_starts_no_inline_servers_beside_a_usable_second_default(tmp_path: Path) -> None:
    stored: dict[str, Json] = {".github/mcp.json": servers(stored="default")}
    source = market(tmp_path, COPILOT, {"own": run("inline")}, stored)
    found = HOSTS["codex"].project(source, tmp_path)
    assert not [path for path in found.files if path.endswith("/.mcp.json")]
    assert [mcp.path for plugin in source.plugins for mcp in plugin.of(Mcp)] == [".github/mcp.json"]


def test_an_unusable_second_default_beside_inline_servers_is_named(tmp_path: Path) -> None:
    stored: dict[str, Json] = {".github/mcp.json": {"mcpServers": {"stored": {}}}}
    source = market(tmp_path, COPILOT, {"own": run("inline")}, stored)
    found = HOSTS["codex"].project(source, tmp_path)
    assert commands(found) == {"own": "inline"}
    assert ".github/mcp.json:stored" in lost(found, Code.REWRITTEN)


@pytest.mark.parametrize(
    ("files", "started"),
    [({}, {"own": "inline"}), ({".mcp.json": servers(stored="default")}, {"stored": "default"})],
    ids=["alone", "beside"],
)
def test_copilot_starts_the_inline_servers_only_without_a_default_file(
    files: dict[str, Json], started: dict[str, str], tmp_path: Path
) -> None:
    source = market(tmp_path, COPILOT, {"own": run("inline")}, files)
    assert commands(HOSTS["codex"].project(source, tmp_path)) == started


@pytest.mark.parametrize(
    "entry",
    [
        {"url": "https://a.example"},
        {"type": "odd", "command": "x"},
        {"type": "local", "command": "x"},
        {"command": ""},
        {"command": "x", "args": "y"},
        {"command": "x", "env": {"A": 1}},
        {},
        5,
        {"command": "x", "args": [1]},
        {"command": "x", "args": None},
        {"command": "x", "env": None},
        {"type": None, "command": "x"},
        {"type": "stdio", "url": "https://a.example"},
        {"type": "http"},
        {"type": "http", "url": 5},
        {"type": "http", "url": "https://a.example", "headers": {"A": 1}},
        {"type": "http", "url": "https://a.example", "headers": None},
    ],
)
@pytest.mark.parametrize("listed", [False, True], ids=["object", "list"])
@pytest.mark.parametrize("catalog", [False, True], ids=["manifest", "entry"])
def test_claude_installs_no_plugin_with_a_wrong_inline_server(
    entry: Json, tmp_path: Path, *, listed: bool, catalog: bool
) -> None:
    """Claude 2.1.358 says `mcpServers: Invalid input` for each in an object of the manifest."""
    inline: JsonObject = {"a": entry, "b": run("x")}
    stored: dict[str, Json] = {".mcp.json": servers(c="x")}
    with pytest.raises(Rejected) as outcome:
        _ = market(tmp_path, CLAUDE, [inline] if listed else inline, stored, entry=catalog)
    assert outcome.value.code == "UNSUPPORTED_SERVERS"
    assert "'a'" in outcome.value.message


def test_claude_keeps_its_inline_servers(tmp_path: Path) -> None:
    stated: Json = [{"own": run("inline")}, "./named.json"]
    source = market(tmp_path, CLAUDE, stated, {"named.json": servers(a="file")})
    found = HOSTS["claude"].project(source, tmp_path)
    (path,) = (path for path in found.files if path.endswith("/plugin.json"))
    assert json.loads(found.files[path].data)["mcpServers"] == stated
    assert not [path for path in found.files if path.endswith("/.mcp.json")]


def test_a_list_with_an_item_that_xchg_cannot_read_gives_no_server(tmp_path: Path) -> None:
    """A bundle such as `./a.mcpb` can have any server, so the finding says that it is lost."""
    stated: Json = [{"own": run("inline")}, "./a.mcpb"]
    source = market(tmp_path, CLAUDE, stated, {"a.mcpb": 1})
    found = HOSTS["codex"].project(source, tmp_path)
    assert "claude.manifest.mcpServers" in {f.subject for f in found.findings}
    assert not [path for path in found.files if path.endswith("/.mcp.json")]


def lost(found: Projection, code: Code = Code.DROPPED) -> list[str]:
    return [f.subject for f in found.findings if f.code is code and f.plugin]


@pytest.mark.parametrize("files", [{}, {".mcp.json": servers(stored="default")}])
def test_an_agent_plugins_manifest_of_copilot_starts_no_inline_server(
    files: dict[str, Json], tmp_path: Path
) -> None:
    source = market(tmp_path, COPILOT, {"own": run("inline")}, {})
    (plugin,) = source.plugins
    schema = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    manifest: JsonObject = {"$schema": schema, "mcpServers": {"own": run("inline")}}
    plugin = replace(plugin, extensions={"copilot": {"manifest": manifest}})
    for path, document in files.items():
        _ = (tmp_path / "kit" / path).write_bytes(dumps(document))
    source = replace(source, plugins=(plugin,))
    if files:
        with pytest.raises(Rejected) as outcome:
            _ = HOSTS["claude"].project(source, tmp_path)
        assert outcome.value.code == "STORED_SERVERS"
    else:
        found = HOSTS["claude"].project(source, tmp_path)
        assert "copilot.manifest.mcpServers" in lost(found)
        assert not [path for path in found.files if path.endswith("/.mcp.json")]


@pytest.mark.parametrize("host", [CLAUDE, COPILOT])
def test_a_stored_file_without_a_component_still_rejects(host: HookHost, tmp_path: Path) -> None:
    """Only an IR by hand has it. The host starts the servers of the file."""
    files: dict[str, Json] = {".mcp.json": servers(stored="default")}
    source = market(tmp_path, host, {"own": run("inline")}, files)
    source = replace(source, plugins=(replace(source.plugins[0], components=()),))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["codex"].project(source, tmp_path)
    assert outcome.value.code == "STORED_SERVERS"


def test_a_list_can_name_the_default_file(tmp_path: Path) -> None:
    files: dict[str, Json] = {".mcp.json": servers(a="default")}
    source = market(tmp_path, CLAUDE, ["./.mcp.json", {"own": run("inline")}], files)
    found = HOSTS["codex"].project(source, tmp_path)
    assert commands(found) == {"a": "default", "own": "inline"}
    assert not [subject for subject in lost(found) if "mcp" in subject]


@pytest.mark.parametrize(
    "stored", [5, {"mcpServers": {"a": {"type": "odd"}}}], ids=["no object", "a wrong entry"]
)
def test_copilot_starts_the_inline_servers_beside_an_unusable_default_file(
    stored: Json, tmp_path: Path
) -> None:
    source = market(tmp_path, COPILOT, {"own": run("inline")}, {".mcp.json": stored})
    assert commands(HOSTS["codex"].project(source, tmp_path)) == {"own": "inline"}


@pytest.mark.parametrize("path", ["./../x.json", "./a/../../x.json", "./a/../x.json"])
def test_a_list_with_a_path_that_goes_up_is_lost(path: str, tmp_path: Path) -> None:
    source = market(tmp_path, CLAUDE, [{"own": run("inline")}, path], {"x.json": {}})
    found = HOSTS["codex"].project(source, tmp_path)
    assert "claude.manifest.mcpServers" in lost(found)


def test_only_claude_reads_what_says_that_it_has_no_manifest(tmp_path: Path) -> None:
    source = market(tmp_path, CODEX, {"own": run("inline")}, {})
    (plugin,) = source.plugins
    extensions: JsonObject = {**plugin.extensions, "claude": {"manifestless": True}}
    source = replace(source, plugins=(replace(plugin, extensions=extensions),))
    assert commands(HOSTS["copilot"].project(source, tmp_path)) == {"own": "inline"}


def test_a_component_at_another_place_contradicts_the_inline_servers(tmp_path: Path) -> None:
    """An IR by hand. Codex starts only the servers of one of them, so the inline ones are lost."""
    source = market(tmp_path, CODEX, {"own": run("inline")}, {"servers.json": servers(a="file")})
    plugin = replace(source.plugins[0], components=(Mcp("mcp", "servers.json"),))
    found = HOSTS["claude"].project(replace(source, plugins=(plugin,)), tmp_path)
    assert not [path for path in found.files if path.endswith("/.mcp.json")]
    assert "codex.manifest.mcpServers" in lost(found)


def test_each_server_and_file_that_claude_passes_over_has_a_finding(tmp_path: Path) -> None:
    files: dict[str, Json] = {".mcp.json": 5, "named.json": servers(x="file"), "bad.json": 6}
    stated: Json = [{"x": run("first")}, "./named.json", "./bad.json", {"x": run("last")}]
    found = HOSTS["codex"].project(market(tmp_path, CLAUDE, stated, files), tmp_path)
    assert commands(found) == {"x": "last"}
    assert {".mcp.json", "bad.json"} <= set(lost(found))
    replaced = {"claude.manifest.mcpServers[0]:x", "named.json:x"}
    assert replaced <= set(lost(found, Code.REWRITTEN))


def test_a_hook_file_does_not_get_the_inline_servers(tmp_path: Path) -> None:
    """One more field would stop its hooks on Codex, so this rejects as without the servers."""
    hooks: Json = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x"}]}]}}
    source = market(tmp_path, CODEX, {"own": run("inline")}, {".mcp.json": hooks})
    plugin = replace(source.plugins[0], components=(Hooks("h", ".mcp.json"),))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].project(replace(source, plugins=(plugin,)), tmp_path)
    assert outcome.value.code == "STORED_SERVERS"


def test_an_empty_value_adds_no_file(tmp_path: Path) -> None:
    found = HOSTS["codex"].project(market(tmp_path, CLAUDE, {}, {"a.txt": 1}), tmp_path)
    assert not [path for path in found.files if path.endswith("/.mcp.json")]


def test_claude_installs_a_plugin_with_an_empty_url(tmp_path: Path) -> None:
    """Claude 2.1.358 takes it, also in place of a stored server with its name."""
    files: dict[str, Json] = {".mcp.json": servers(a="default", b="default")}
    source = market(tmp_path, CLAUDE, {"a": {"type": "http", "url": ""}}, files)
    assert commands(HOSTS["codex"].project(source, tmp_path)) == {"b": "default"}


@pytest.mark.parametrize(
    "entry",
    [
        {"command": "x", "url": "https://a.example"},
        {"command": " "},
        {"type": "streamable-http", "url": "https://a.example"},
        {"type": "http", "url": ""},
    ],
)
def test_claude_installs_a_plugin_with_an_unusual_inline_server(
    entry: Json, tmp_path: Path
) -> None:
    """Claude 2.1.358 installs each and starts the other server."""
    source = market(tmp_path, CLAUDE, {"a b.c": entry, "b": run("x")}, {})
    assert "b" in commands(HOSTS["codex"].project(source, tmp_path))
