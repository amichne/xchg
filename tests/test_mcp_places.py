"""Which MCP files a host loads, by the manifest of a plugin and by their place.

The runs are in `docs/evaluation.md`, in "MCP servers".
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from test_project_hooks import MANIFEST, PLUGIN, files, kit

from xchg import ir
from xchg.hosts import HOSTS
from xchg.jsonvalue import Json, JsonObject, Rejected
from xchg.nativehooks import HookHost
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection

CLAUDE, CODEX, COPILOT = HookHost
DEFAULT = ".mcp.json"
OTHER = "servers.json"


def servers(*names: str) -> str:
    return json.dumps(
        {"mcpServers": {name: {"type": "http", "url": "https://a"} for name in names}}
    )


def plugin(
    root: Path, host: HookHost, fields: JsonObject, stored: dict[str, str]
) -> ir.Marketplace:
    """A plugin with these fields in its manifest and these files."""
    _ = kit(root, host, {})
    place = root / PLUGIN[host].format("kit")
    _ = (place / MANIFEST[host]).write_text(json.dumps({"name": "kit", **fields}))
    for path, data in stored.items():
        _ = (place / path).write_text(data)
    return HOSTS[host].ingest(root)


def paths(market: ir.Marketplace) -> set[str]:
    return {mcp.path for each in market.plugins for mcp in each.of(ir.Mcp)}


BOTH = {DEFAULT: servers("a"), OTHER: servers("b")}
NAMED: JsonObject = {"mcpServers": f"./{OTHER}"}
LOADED: dict[str, tuple[HookHost, JsonObject, dict[str, str], set[str]]] = {
    "no name, Claude": (CLAUDE, {}, BOTH, {DEFAULT}),
    "no name, Codex": (CODEX, {}, BOTH, {DEFAULT}),
    "no name, Copilot": (COPILOT, {}, BOTH, {DEFAULT}),
    "a name, Claude": (CLAUDE, NAMED, BOTH, {DEFAULT, OTHER}),
    "a name, Codex": (CODEX, NAMED, BOTH, {OTHER}),
    "a name, Copilot": (COPILOT, NAMED, BOTH, {DEFAULT}),
    "a name alone, Copilot": (COPILOT, NAMED, {OTHER: servers("b")}, {OTHER}),
    "a name without ./ alone, Copilot": (
        COPILOT,
        {"mcpServers": OTHER},
        {OTHER: servers("b")},
        {OTHER},
    ),
    "a name without ./, Codex": (CODEX, {"mcpServers": OTHER}, BOTH, {DEFAULT}),
    "a name with .., Codex": (CODEX, {"mcpServers": f"./a/../{OTHER}"}, BOTH, {DEFAULT}),
    "a list, Codex": (CODEX, {"mcpServers": [f"./{OTHER}"]}, BOTH, {DEFAULT}),
    "an object, Codex": (CODEX, {"mcpServers": {}}, BOTH, set()),
    "an object, Copilot": (COPILOT, {"mcpServers": {}}, BOTH, {DEFAULT}),
    "a default without a server, Copilot": (COPILOT, NAMED, {**BOTH, DEFAULT: "{}"}, {DEFAULT}),
    "a default that is no JSON, Copilot": (COPILOT, NAMED, {**BOTH, DEFAULT: "no"}, {OTHER}),
    "a default with a wrong entry, Copilot": (
        COPILOT,
        NAMED,
        {**BOTH, DEFAULT: '{"mcpServers": {"a": {"type": "local"}}}'},
        {OTHER},
    ),
}


@pytest.mark.parametrize("name", LOADED)
def test_an_ingest_takes_the_files_that_the_host_loads(name: str, tmp_path: Path) -> None:
    host, fields, stored, expected = LOADED[name]
    assert paths(plugin(tmp_path, host, fields, stored)) == expected


@pytest.mark.parametrize("name", LOADED)
def test_the_output_for_the_same_host_loads_the_same_files(name: str, tmp_path: Path) -> None:
    host, fields, stored, expected = LOADED[name]
    written = HOSTS[host].project(plugin(tmp_path, host, fields, stored), tmp_path)
    assert paths(HOSTS[host].ingest(Memory(written.files))) == expected
    kept = files(written, host, "kit")
    assert {path: kept[path].decode() for path in stored} == stored


@pytest.mark.parametrize("target", [CODEX, COPILOT])
def test_two_files_of_claude_become_one(target: HookHost, tmp_path: Path) -> None:
    stored = {DEFAULT: servers("a", "both"), OTHER: servers("b", "both").replace("//a", "//b")}
    source = plugin(tmp_path, CLAUDE, NAMED, stored)
    projection = HOSTS[target].project(source, tmp_path)
    written = files(projection, target, "kit")
    assert json.loads(written[MANIFEST[target]])["mcpServers"] == f"./{DEFAULT}"
    found: Json = json.loads(written[DEFAULT])["mcpServers"]
    assert isinstance(found, dict)
    urls = {name: entry["url"] for name, entry in found.items() if isinstance(entry, dict)}
    assert urls == {"a": "https://a", "both": "https://b", "b": "https://b"}
    assert paths(HOSTS[target].ingest(Memory(projection.files))) == {DEFAULT}
    details = [f.detail for f in projection.findings if f.subject == OTHER]
    assert any("one file" in detail for detail in details)


STORED: dict[str, tuple[HookHost, JsonObject, HookHost]] = {
    "beside a name, for Claude": (CODEX, NAMED, CLAUDE),
    "beside a name, for Copilot": (CODEX, NAMED, COPILOT),
    "beside an empty object, for Claude": (CODEX, {"mcpServers": {}}, CLAUDE),
    "beside an empty object, for Copilot": (CODEX, {"mcpServers": {}}, COPILOT),
}


@pytest.mark.parametrize("name", STORED)
def test_a_server_that_only_the_target_would_start_rejects(name: str, tmp_path: Path) -> None:
    origin, fields, target = STORED[name]
    source = plugin(tmp_path, origin, fields, BOTH)
    with pytest.raises(Rejected) as refused:
        _ = HOSTS[target].project(source, tmp_path)
    assert refused.value.code == "STORED_SERVERS"
    assert DEFAULT in refused.value.message


@pytest.mark.parametrize("target", [CODEX, COPILOT])
def test_two_files_at_other_places_reject(target: HookHost, tmp_path: Path) -> None:
    source = plugin(tmp_path, CLAUDE, NAMED, {OTHER: servers("a"), "more.json": servers("b")})
    (each,) = source.plugins
    both = replace(each, components=(*each.components, ir.Mcp("more", "more.json")))
    with pytest.raises(Rejected) as refused:
        _ = HOSTS[target].project(replace(source, plugins=(both,)), tmp_path)
    assert refused.value.code == "INVALID_SHAPE"


def joined(projection: Projection, target: HookHost) -> JsonObject:
    found: Json = json.loads(files(projection, target, "kit")[DEFAULT])["mcpServers"]
    assert isinstance(found, dict)
    return found


@pytest.mark.parametrize("target", [CODEX, COPILOT])
def test_a_server_that_claude_replaces_does_not_come_back(target: HookHost, tmp_path: Path) -> None:
    """Claude starts the one of the named file, and that one has no form on the target."""
    lost: JsonObject = {"command": "x", "args": ["${CLAUDE_PROJECT_DIR}"]}
    stored = {DEFAULT: servers("a", "both"), OTHER: json.dumps({"mcpServers": {"both": lost}})}
    projection = HOSTS[target].project(plugin(tmp_path, CLAUDE, NAMED, stored), tmp_path)
    assert set(joined(projection, target)) == {"a"}


@pytest.mark.parametrize("target", [CODEX, COPILOT])
@pytest.mark.parametrize("empty", ["{}", '{"note": "x"}', "no"])
def test_a_named_file_without_servers_adds_none(
    empty: str, target: HookHost, tmp_path: Path
) -> None:
    stored = {DEFAULT: servers("a"), OTHER: empty}
    projection = HOSTS[target].project(plugin(tmp_path, CLAUDE, NAMED, stored), tmp_path)
    assert set(joined(projection, target)) == {"a"}


@pytest.mark.parametrize("origin", [CODEX, COPILOT])
def test_only_claude_reads_two_files(origin: HookHost, tmp_path: Path) -> None:
    (each,) = (source := plugin(tmp_path, origin, {}, BOTH)).plugins
    both = replace(each, components=(*each.components, ir.Mcp("more", OTHER)))
    target = COPILOT if origin is CODEX else CODEX
    with pytest.raises(Rejected) as refused:
        _ = HOSTS[target].project(replace(source, plugins=(both,)), tmp_path)
    assert refused.value.code == "INVALID_SHAPE"


def authored(root: Path, origin: str, mcp: str | None, kept: JsonObject) -> Rejected:
    """What refuses a composed plugin with both files for Codex."""
    (root / "kit").mkdir()
    for path, data in BOTH.items():
        _ = (root / "kit" / path).write_text(data)
    components = () if mcp is None else (ir.Mcp("mcp", mcp),)
    each = ir.Plugin("kit", ir.LocalSource("kit"), components=components, extensions=kept)
    with pytest.raises(Rejected) as refused:
        _ = HOSTS["codex"].project(ir.Marketplace(origin, "tools", (each,)), root)
    return refused.value


@pytest.mark.parametrize("value", [f"./{OTHER}", {}])
def test_a_mark_that_the_kept_manifest_contradicts_rejects(value: Json, tmp_path: Path) -> None:
    kept: JsonObject = {"mcpServers": "DEFAULT", "manifest": {"mcpServers": value}}
    assert authored(tmp_path, "codex", DEFAULT, {"codex": kept}).code == "INVALID_EXTENSION"


def test_a_kept_name_of_the_default_file_does_not_start_it(tmp_path: Path) -> None:
    kept: JsonObject = {"manifest": {"mcpServers": f"./{DEFAULT}"}}
    assert authored(tmp_path, "pi", None, {"codex": kept}).code == "STORED_SERVERS"


def test_a_file_that_the_origin_reads_and_no_component_names_rejects(tmp_path: Path) -> None:
    """Otherwise its servers are lost without a finding."""
    assert authored(tmp_path, "claude", OTHER, {}).code == "STORED_SERVERS"


TWICE = json.dumps(
    {
        "mcpServers": {
            "a": {"command": "x"},
            "t": {"type": "http", "url": "https://a", "headers": {"X": "1", "x": "2"}},
        }
    }
)


def test_copilot_reads_a_file_with_a_header_in_two_cases(tmp_path: Path) -> None:
    """Copilot 1.0.129 started the other server of such a file, and none of the named one."""
    source = plugin(tmp_path, COPILOT, NAMED, {**BOTH, DEFAULT: TWICE})
    assert paths(source) == {DEFAULT}
    projection = HOSTS["codex"].project(source, tmp_path)
    assert set(joined(projection, CODEX)) == {"a"}
    (why,) = [f.detail for f in projection.findings if f.subject == f"{DEFAULT}:t"]
    assert "wrong entry" not in why
