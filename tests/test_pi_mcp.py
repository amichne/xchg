"""The MCP servers of a plugin in a Pi package, and what a package says about them."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from support import ROOT, market

from xchg import piextension
from xchg.discovery import PI_DATA, HostName
from xchg.findings import Code
from xchg.hosts import HOSTS, pientry
from xchg.hosts.pientry import ServersOf, Written
from xchg.ir import Mcp
from xchg.jsonvalue import Rejected, dumps
from xchg.mcpservers import Read, encode, read
from xchg.paths import File
from xchg.piextension import PiExtension

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from xchg.hosts.base import Projection
    from xchg.ir import Marketplace
    from xchg.jsonvalue import Json, JsonObject

CASES = ROOT / "conformance/cases"
RUN: JsonObject = {"command": "index-server"}


def servers(name: str, path: str, *names: str) -> ServersOf:
    found = read(HostName.CLAUDE, dumps(dict.fromkeys(names, RUN)))
    assert isinstance(found, Read)
    return ServersOf(name, path, found.servers)


def package(*served: ServersOf) -> dict[str, File]:
    files = {one.path: File(encode(one.servers), 0o644) for one in served}
    found = pientry.write("kit", (), (), served, files)
    assert isinstance(found, Written)
    return {**files, **found.files}


def test_the_data_file_has_each_mcp_file_by_its_path_and_gives_it_back() -> None:
    files = package(servers("mcp", "b.json", "y"), servers("mcp", ".mcp.json", "x"))
    data = piextension.decode(files[PI_DATA].data)
    assert isinstance(data, PiExtension)
    assert [(one.name.text, one.source.text) for one in data.mcp] == [
        ("mcp", ".mcp.json"),
        ("mcp-2", "b.json"),
    ]
    assert pientry.read("kit", files, "here") == (Mcp("mcp", ".mcp.json"), Mcp("mcp-2", "b.json"))


@pytest.mark.parametrize(
    "change",
    [
        None,
        dumps({"mcpServers": {}}),
        dumps({"mcpServers": {"x": {**RUN, "args": ["a"]}}}),
        dumps({"x": RUN}),
    ],
    ids=["absent", "no server", "another server", "another layout"],
)
def test_a_package_rejects_when_its_mcp_file_is_not_what_pi_starts(change: bytes | None) -> None:
    files = package(servers("mcp", ".mcp.json", "x"))
    if change is None:
        del files[".mcp.json"]
    else:
        files[".mcp.json"] = File(change, 0o644)
    with pytest.raises(Rejected) as rejected:
        _ = pientry.read("kit", files, "here")
    assert rejected.value.code == "UNSUPPORTED_PI_EXTENSION"
    assert ".mcp.json" in rejected.value.message


def claude_market(root: Path, *plugins: tuple[str, Json]) -> Path:
    """A marketplace of Claude with one MCP file for each plugin."""
    entries: list[Json] = []
    for name, file in plugins:
        directory = root / name
        (directory / ".claude-plugin").mkdir(parents=True)
        _ = (directory / ".claude-plugin/plugin.json").write_bytes(dumps({"name": name}))
        _ = (directory / ".mcp.json").write_bytes(dumps(file))
        entries.append({"name": name, "source": f"./{name}"})
    (root / ".claude-plugin").mkdir()
    catalog: JsonObject = {"name": "tools", "owner": {"name": "A"}, "plugins": entries}
    _ = (root / ".claude-plugin/marketplace.json").write_bytes(dumps(catalog))
    return root


def test_two_plugins_with_one_server_name_have_a_finding(tmp_path: Path) -> None:
    root = claude_market(tmp_path, ("a", {"my-index": RUN}), ("b", {"my_index": RUN, "x": RUN}))
    found = HOSTS["pi"].project(HOSTS["claude"].ingest(root), root)
    (same,) = (one for one in found.findings if one.code is Code.DUPLICATE_NAME)
    assert (same.plugin, same.subject) == ("b", ".mcp.json:my_index")
    assert "'a'" in same.detail


def test_a_file_without_a_server_for_pi_has_none_in_the_package(tmp_path: Path) -> None:
    root = claude_market(tmp_path, ("a", {"web": {"type": "sse", "url": "https://example.com"}}))
    found = HOSTS["pi"].project(HOSTS["claude"].ingest(root), root)
    place = ".pi/tools/a/"
    assert PI_DATA not in {path.removeprefix(place) for path in found.files}
    assert json.loads(found.files[place + ".mcp.json"].data) == {"mcpServers": {}}
    codes = {(one.code, one.subject) for one in found.findings}
    assert {(Code.DROPPED, ".mcp.json:web"), (Code.REFERENCE_ONLY, ".mcp.json")} <= codes


def test_a_file_that_another_component_reads_too_is_not_rewritten(tmp_path: Path) -> None:
    root = claude_market(tmp_path, ("a", {"index": RUN}))
    skill = root / "a/skills/tool"
    skill.mkdir(parents=True)
    _ = (skill / "SKILL.md").write_text("---\nname: tool\ndescription: Use it.\n---\n")
    _ = shutil.copy(root / "a/.mcp.json", skill / "servers.json")
    ir = HOSTS["claude"].ingest(root)
    (root / "a/.mcp.json").unlink()
    (plugin,) = ir.plugins
    components = tuple(
        replace(one, path="skills/tool/servers.json") if isinstance(one, Mcp) else one
        for one in plugin.components
    )
    found = HOSTS["pi"].project(
        replace(ir, plugins=(replace(plugin, components=components),)), root
    )
    (kept,) = (one for one in found.findings if one.code is Code.REFERENCE_ONLY)
    assert kept.subject == "skills/tool/servers.json"
    assert "another component" in kept.detail


def test_every_server_of_the_cases_is_in_the_package_or_has_a_finding() -> None:
    seen = 0
    for name in ("claude-mcp-to-pi", "codex-mcp-to-pi"):
        case = CASES / name
        ir = market(case)
        (plugin,) = ir.plugins
        found = HOSTS[HostName.PI].project(ir, case / "input")
        (data,) = (file.data for path, file in found.files.items() if path.endswith(PI_DATA))
        decoded = piextension.decode(data)
        assert isinstance(decoded, PiExtension)
        served = {one.name.text for file in decoded.mcp for one in file.servers}
        for mcp in plugin.of(Mcp):
            (source,) = (case / "input").rglob(mcp.path)
            stated = read(HostName(ir.origin), source.read_bytes())
            assert isinstance(stated, Read)
            lost = {
                one.subject.removeprefix(f"{mcp.path}:")
                for one in found.findings
                if one.code is Code.DROPPED
            }
            for server in {one.name.text for one in stated.servers} | {
                one.subject[1:] for one in stated.losses if one.subject.startswith(":")
            }:
                assert (server.split(".")[0] in served) or server in lost, server
                seen += 1
    assert seen


def test_a_server_that_the_manifest_of_claude_states_too_is_lost(tmp_path: Path) -> None:
    root = claude_market(tmp_path, ("a", {"x": RUN, "y": RUN}))
    manifest: JsonObject = {"name": "a", "mcpServers": {"x": {"command": "other"}}}
    _ = (root / "a/.claude-plugin/plugin.json").write_bytes(dumps(manifest))
    found = HOSTS["pi"].project(HOSTS["claude"].ingest(root), root)
    (lost,) = (one for one in found.findings if one.subject == ".mcp.json:x")
    assert lost.code is Code.DROPPED
    assert "`mcpServers` field" in lost.detail
    assert list(json.loads(found.files[".pi/tools/a/.mcp.json"].data)["mcpServers"]) == ["y"]


@pytest.mark.parametrize("named", [False, True], ids=["object", "path"])
def test_a_catalog_entry_replaces_a_server_when_there_is_no_manifest(
    tmp_path: Path, *, named: bool
) -> None:
    """Claude then reads `mcpServers` of the entry beside `.mcp.json`, and the entry wins."""
    root = claude_market(tmp_path, ("a", {"x": {**RUN, "cwd": "bin"}, "y": RUN}))
    (root / "a/.claude-plugin/plugin.json").unlink()
    _ = (root / "a/more.json").write_bytes(dumps({"mcpServers": {"x": RUN}}))
    path = root / ".claude-plugin/marketplace.json"
    market = json.loads(path.read_bytes())
    market["plugins"][0]["mcpServers"] = "./more.json" if named else {"x": {"command": "other"}}
    _ = path.write_bytes(dumps(market))
    found = HOSTS["pi"].project(HOSTS["claude"].ingest(root), root)
    assert list(json.loads(found.files[".pi/tools/a/.mcp.json"].data)["mcpServers"]) == ["y"]
    assert [f.subject for f in found.findings if f.subject.startswith(".mcp.json:")] == [
        ".mcp.json:x"
    ]


def test_a_catalog_entry_says_nothing_beside_a_manifest(tmp_path: Path) -> None:
    root = claude_market(tmp_path, ("a", {"x": RUN}))
    path = root / ".claude-plugin/marketplace.json"
    market = json.loads(path.read_bytes())
    market["plugins"][0]["mcpServers"] = {"x": {"command": "other"}}
    _ = path.write_bytes(dumps(market))
    found = HOSTS["pi"].project(HOSTS["claude"].ingest(root), root)
    assert list(json.loads(found.files[".pi/tools/a/.mcp.json"].data)["mcpServers"]) == ["x"]


def test_an_mcp_file_that_the_data_file_cannot_name_stays_a_file(tmp_path: Path) -> None:
    root = claude_market(tmp_path, ("a", {"x": RUN}))
    _ = (root / "a/.mcp.json").rename(root / "a/servers#1.json")
    manifest: JsonObject = {"name": "a", "mcpServers": "./servers#1.json"}
    _ = (root / "a/.claude-plugin/plugin.json").write_bytes(dumps(manifest))
    found = HOSTS["pi"].project(HOSTS["claude"].ingest(root), root)
    (kept,) = (one for one in found.findings if one.subject == "servers#1.json")
    assert kept.code is Code.REFERENCE_ONLY


def test_an_executable_mcp_file_loses_the_bit_with_a_finding(tmp_path: Path) -> None:
    root = claude_market(tmp_path, ("a", {"x": RUN}))
    path = root / "a/.mcp.json"
    found = read(HostName.CLAUDE, path.read_bytes())
    assert isinstance(found, Read)
    _ = path.write_bytes(encode(found.servers))
    path.chmod(0o755)
    projection = HOSTS["pi"].project(HOSTS["claude"].ingest(root), root)
    assert projection.files[".pi/tools/a/.mcp.json"].mode == 0o644
    assert Code.REWRITTEN in {f.code for f in projection.findings if f.subject == ".mcp.json"}


def codex_market(root: Path, manifest: JsonObject, files: dict[str, JsonObject]) -> Marketplace:
    """A Codex plugin with MCP files, each named by what comes before `.json`."""
    source: JsonObject = {"source": "local", "path": "./a"}
    market: JsonObject = {"name": "m", "plugins": [{"name": "a", "source": source}]}
    documents: dict[str, JsonObject] = {
        ".agents/plugins/marketplace.json": market,
        "a/.codex-plugin/plugin.json": {"name": "a", **manifest},
        **{f"a/{name}.json": {"mcpServers": servers} for name, servers in files.items()},
    }
    for path, document in documents.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / path).write_bytes(dumps(document))
    return HOSTS["codex"].ingest(root)


def stored(root: Path, files: Mapping[str, File]) -> Path:
    for path, file in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / path).write_bytes(file.data)
    return root


@pytest.mark.parametrize(
    "server", [{**RUN, "enabled": False}, {**RUN, "cwd": "/"}], ids=["off", "outside"]
)
@pytest.mark.parametrize("target", ["claude", "codex"])
def test_a_server_that_pi_does_not_get_starts_on_no_later_host(
    server: JsonObject, target: str, tmp_path: Path
) -> None:
    """Claude passes over `enabled` and `cwd`, so the file of the origin would start it there."""
    market = codex_market(tmp_path, {}, {".mcp": {"off": server}})
    package = stored(tmp_path / "pi", HOSTS["pi"].project(market, tmp_path).files)
    found = HOSTS[target].project(HOSTS["pi"].ingest(package), package)
    (path,) = (path for path in found.files if path.endswith("/.mcp.json"))
    assert json.loads(found.files[path].data) == {"mcpServers": {}}


def servers_of(found: Projection) -> tuple[JsonObject, list[str]]:
    """The servers in the one MCP file of a projection, and the places of the values it lost."""
    (path,) = (path for path in found.files if path.endswith("/.mcp.json"))
    lost = [f.subject for f in found.findings if f.subject.startswith(".mcp.json:")]
    return json.loads(found.files[path].data)["mcpServers"], lost


def test_claude_gets_only_the_servers_that_codex_starts_there_alike(tmp_path: Path) -> None:
    """Codex obeys `cwd` and `enabled`, and sends only `http_headers`."""
    web: JsonObject = {"url": "https://h/mcp", "http_headers": {"A": "1"}, "headers": {"B": "2"}}
    servers: JsonObject = {
        "plain": {"command": "x", "args": ["a"]},
        "off": {**RUN, "enabled": False},
        "inside": {"command": "./x", "cwd": "."},
        "web": web,
    }
    market = codex_market(tmp_path, {}, {".mcp": servers})
    written, lost = servers_of(HOSTS["claude"].project(market, tmp_path))
    assert written == {
        "plain": {"command": "x", "args": ["a"]},
        "web": {"type": "http", "url": "https://h/mcp", "headers": {"A": "1"}},
    }
    assert sorted(lost) == [".mcp.json:inside", ".mcp.json:off", ".mcp.json:web.headers"]


def test_codex_gets_only_the_servers_that_claude_starts_there_alike(tmp_path: Path) -> None:
    """Codex expands nothing, and Claude passes over `cwd`."""
    root = claude_market(
        tmp_path,
        (
            "a",
            {
                "plain": {"command": "x", "cwd": "bin", "enabled": False},
                "rooted": {"command": "${CLAUDE_PLUGIN_ROOT}/x"},
                "token": {"command": "x", "args": ["${API_TOKEN}"]},
                "shell": {"command": "sh", "args": ["-c", "x $API_TOKEN"]},
                "web": {"type": "http", "url": "https://h/mcp", "headers": {"A": "1"}},
                "stream": {"type": "sse", "url": "https://h/sse"},
            },
        ),
    )
    written, lost = servers_of(HOSTS["codex"].project(HOSTS["claude"].ingest(root), root))
    assert written == {
        "plain": {"command": "x"},
        "web": {"url": "https://h/mcp", "http_headers": {"A": "1"}},
    }
    assert sorted(lost) == [
        f".mcp.json:{name}"
        for name in ("plain.cwd", "plain.enabled", "rooted", "shell", "stream", "token")
    ]


@pytest.mark.parametrize("value", [{"x": {"command": "new"}}, [{"x": {"command": "new"}}]])
@pytest.mark.parametrize("entry", [False, True], ids=["manifest", "entry"])
def test_codex_gets_no_server_that_claude_replaces(
    value: Json, tmp_path: Path, *, entry: bool
) -> None:
    """Claude starts the other server of this name, which does not convert."""
    root = claude_market(tmp_path, ("a", {"x": {**RUN, "cwd": "bin"}, "y": RUN}))
    manifest = root / "a/.claude-plugin/plugin.json"
    if entry:
        manifest.unlink()
        path = root / ".claude-plugin/marketplace.json"
        market = json.loads(path.read_bytes())
        market["plugins"][0]["mcpServers"] = value
        _ = path.write_bytes(dumps(market))
    else:
        _ = manifest.write_bytes(dumps({"name": "a", "mcpServers": value}))
    written, lost = servers_of(HOSTS["codex"].project(HOSTS["claude"].ingest(root), root))
    assert written == {"y": RUN}
    assert lost == [".mcp.json:x"]


def test_a_file_that_codex_does_not_start_has_no_finding_for_a_field(tmp_path: Path) -> None:
    root = claude_market(tmp_path, ("a", {"x": {**RUN, "cwd": "bin"}}))
    manifest: JsonObject = {"name": "a", "mcpServers": "./more.json"}
    _ = (root / "a/.claude-plugin/plugin.json").write_bytes(dumps(manifest))
    _ = (root / "a/more.json").write_bytes(dumps({"mcpServers": {"z": RUN}}))
    found = HOSTS["codex"].project(HOSTS["claude"].ingest(root), root)
    (left,) = (f for f in found.findings if f.subject.startswith(".mcp.json"))
    assert left.code is Code.REFERENCE_ONLY


def test_an_mcp_file_that_codex_does_not_start_reaches_no_claude(tmp_path: Path) -> None:
    files: dict[str, JsonObject] = {".mcp": {"stored": RUN}, "servers": {"named": RUN}}
    market = codex_market(tmp_path, {"mcpServers": "./servers.json"}, files)
    package = stored(tmp_path / "pi", HOSTS["pi"].project(market, tmp_path).files)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["claude"].project(HOSTS["pi"].ingest(package), package)
    assert outcome.value.code == "STORED_SERVERS"


def test_the_manifest_of_claude_says_nothing_of_a_codex_server(tmp_path: Path) -> None:
    market = codex_market(tmp_path, {}, {".mcp": {"x": RUN}})
    (plugin,) = market.plugins
    extensions: JsonObject = {
        **plugin.extensions,
        "claude": {"manifest": {"mcpServers": {"x": RUN}}},
    }
    market = replace(market, plugins=(replace(plugin, extensions=extensions),))
    found = HOSTS["pi"].project(market, tmp_path)
    (path,) = (path for path in found.files if path.endswith("/.mcp.json"))
    assert list(json.loads(found.files[path].data)["mcpServers"]) == ["x"]


def test_both_mcp_files_of_a_claude_plugin_start(tmp_path: Path) -> None:
    root = claude_market(tmp_path, ("a", {"x": RUN, "y": RUN}))
    manifest: JsonObject = {"name": "a", "mcpServers": "./more.json"}
    _ = (root / "a/.claude-plugin/plugin.json").write_bytes(dumps(manifest))
    _ = (root / "a/more.json").write_bytes(dumps({"mcpServers": {"x": RUN, "z": RUN}}))
    found = HOSTS["pi"].project(HOSTS["claude"].ingest(root), root)
    names = {
        name: list(json.loads(found.files[f".pi/tools/a/{name}"].data)["mcpServers"])
        for name in (".mcp.json", "more.json")
    }
    assert names == {".mcp.json": ["y"], "more.json": ["x", "z"]}
    assert [f.subject for f in found.findings if f.code is Code.DROPPED and f.plugin] == [
        ".mcp.json:x"
    ]


@pytest.mark.parametrize(
    ("value", "data", "kept"),
    [
        ("./more.json", None, True),
        ("./more.json", b"{", False),
        ("./more.mcpb", b"PK", False),
        (["./more.json"], None, False),
    ],
    ids=["absent", "broken", "bundle", "in a list"],
)
def test_only_an_absent_file_that_the_manifest_names_replaces_no_server(
    value: Json, data: bytes | None, tmp_path: Path, *, kept: bool
) -> None:
    root = claude_market(tmp_path, ("a", {"x": RUN}))
    manifest: JsonObject = {"name": "a", "mcpServers": value}
    _ = (root / "a/.claude-plugin/plugin.json").write_bytes(dumps(manifest))
    if data is not None:
        name = value if isinstance(value, str) else ""
        _ = (root / "a" / name).write_bytes(data)
    source = HOSTS["claude"].ingest(root)
    for target in ("pi", "codex"):
        written, _ = servers_of(HOSTS[target].project(source, root))
        assert list(written) == (["x"] if kept else [])


def test_a_named_file_that_claude_owns_puts_the_servers_in_doubt(tmp_path: Path) -> None:
    root = claude_market(tmp_path, ("a", {"x": RUN}))
    path = "./.claude-plugin/servers.json"
    manifest: JsonObject = {"name": "a", "mcpServers": [path]}
    _ = (root / "a/.claude-plugin/plugin.json").write_bytes(dumps(manifest))
    _ = (root / "a/.claude-plugin/servers.json").write_bytes(dumps({"x": RUN}))
    found = HOSTS["pi"].project(HOSTS["claude"].ingest(root), root)
    (lost,) = (f for f in found.findings if f.subject == ".mcp.json:x")
    assert "cannot read" in lost.detail
