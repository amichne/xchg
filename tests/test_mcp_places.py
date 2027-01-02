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
from xchg.findings import Code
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
GITHUB = ".github/mcp.json"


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
        (place / path).parent.mkdir(exist_ok=True)
        _ = (place / path).write_text(data)
    return HOSTS[host].ingest(root)


def paths(market: ir.Marketplace) -> set[str]:
    return {mcp.path for each in market.plugins for mcp in each.of(ir.Mcp)}


BOTH = {DEFAULT: servers("a"), OTHER: servers("b")}
UNUSABLE = '{"mcpServers": {"a": {"type": "local"}}}'
THREE = {**BOTH, GITHUB: servers("c")}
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
    "a name with .., Claude": (CLAUDE, {"mcpServers": f"./a/../{OTHER}"}, BOTH, {DEFAULT}),
    "a name with .., Copilot": (COPILOT, {"mcpServers": f"./a/../{OTHER}"}, BOTH, {DEFAULT}),
    "a default with a field twice, Copilot": (
        COPILOT,
        {},
        {DEFAULT: '{"mcpServers": {"a": {"command": "x", "command": "y"}}}'},
        {DEFAULT},
    ),
    "a default with a field twice beside an object, Copilot": (
        COPILOT,
        {"mcpServers": {"i": {"command": "x"}}},
        {DEFAULT: '{"mcpServers": {"a": {"command": "x", "command": "y"}}}'},
        {DEFAULT},
    ),
    "a list, Codex": (CODEX, {"mcpServers": [f"./{OTHER}"]}, BOTH, {DEFAULT}),
    "an object, Codex": (CODEX, {"mcpServers": {}}, BOTH, set()),
    "an object, Copilot": (COPILOT, {"mcpServers": {}}, BOTH, {DEFAULT}),
    "an object beside a default that is no JSON, Copilot": (
        COPILOT,
        {"mcpServers": {}},
        {**BOTH, DEFAULT: "no"},
        {DEFAULT},
    ),
    "a list beside a default without a server, Codex": (
        CODEX,
        {"mcpServers": []},
        {DEFAULT: "{}"},
        {DEFAULT},
    ),
    "a default without a server, Copilot": (COPILOT, NAMED, {**BOTH, DEFAULT: "{}"}, {DEFAULT}),
    "a default that is no JSON, Copilot": (COPILOT, NAMED, {**BOTH, DEFAULT: "no"}, {OTHER}),
    "a default with a wrong entry, Copilot": (
        COPILOT,
        NAMED,
        {**BOTH, DEFAULT: UNUSABLE},
        {OTHER},
    ),
    "the second default alone, Copilot": (COPILOT, {}, {GITHUB: servers("c")}, {GITHUB}),
    "both defaults, Copilot": (COPILOT, {}, THREE, {DEFAULT}),
    "a name beside the second default, Copilot": (
        COPILOT,
        NAMED,
        {OTHER: servers("b"), GITHUB: servers("c")},
        {GITHUB},
    ),
    "a name of the second default, Copilot": (
        COPILOT,
        {"mcpServers": f"./{GITHUB}"},
        {GITHUB: servers("c")},
        {GITHUB},
    ),
    "a wrong entry in the first default, Copilot": (
        COPILOT,
        NAMED,
        {**THREE, DEFAULT: UNUSABLE},
        {GITHUB},
    ),
    "a first default without a server beside the second, Copilot": (
        COPILOT,
        {},
        {**THREE, DEFAULT: "{}"},
        {DEFAULT},
    ),
    "a wrong entry in the second default, Copilot": (
        COPILOT,
        NAMED,
        {OTHER: servers("b"), GITHUB: UNUSABLE},
        {OTHER},
    ),
    "a wrong entry in both defaults, Copilot": (
        COPILOT,
        NAMED,
        {**THREE, DEFAULT: UNUSABLE, GITHUB: UNUSABLE},
        {OTHER},
    ),
    "an object beside the second default, Copilot": (
        COPILOT,
        {"mcpServers": {}},
        {GITHUB: servers("c")},
        {GITHUB},
    ),
    "the second default, Codex": (CODEX, {}, {GITHUB: servers("c")}, set()),
    "the second default, Claude": (CLAUDE, {}, {GITHUB: servers("c")}, set()),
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


@pytest.mark.parametrize("target", [CLAUDE, CODEX])
@pytest.mark.parametrize("fields", [{}, NAMED, {"mcpServers": json.loads(servers("i"))}])
def test_each_host_starts_the_servers_of_the_second_default_of_copilot(
    target: HookHost, fields: JsonObject, tmp_path: Path
) -> None:
    stored = {OTHER: servers("b"), GITHUB: servers("c")}
    projection = HOSTS[target].project(plugin(tmp_path, COPILOT, fields, stored), tmp_path)
    market = HOSTS[target].ingest(Memory(projection.files))
    assert paths(market) == {GITHUB}
    kept = files(projection, target, "kit")
    assert json.loads(kept[GITHUB])["mcpServers"].keys() == {"c"}


@pytest.mark.parametrize(
    ("fields", "stored"),
    [({}, {}), (NAMED, {OTHER: servers("b")})],
    ids=["alone", "beside a name"],
)
@pytest.mark.parametrize("origin", [CLAUDE, CODEX])
def test_copilot_starts_no_second_default_that_the_origin_ignores(
    origin: HookHost, fields: JsonObject, stored: dict[str, str], tmp_path: Path
) -> None:
    source = plugin(tmp_path, origin, fields, {**stored, GITHUB: servers("c")})
    with pytest.raises(Rejected) as refused:
        _ = HOSTS[COPILOT].project(source, tmp_path)
    assert refused.value.code == "STORED_SERVERS"
    assert GITHUB in refused.value.message


@pytest.mark.parametrize("origin", [CLAUDE, CODEX])
def test_the_first_default_keeps_copilot_from_the_second(origin: HookHost, tmp_path: Path) -> None:
    source = plugin(tmp_path, origin, {}, {DEFAULT: servers("a"), GITHUB: servers("c")})
    projection = HOSTS[COPILOT].project(source, tmp_path)
    assert paths(HOSTS[COPILOT].ingest(Memory(projection.files))) == {DEFAULT}


@pytest.mark.parametrize("target", [CLAUDE, CODEX, COPILOT])
@pytest.mark.parametrize("first", ["no", UNUSABLE])
def test_an_ir_that_names_the_unusable_first_default_loses_no_server(
    first: str, target: HookHost, tmp_path: Path
) -> None:
    """Copilot starts the servers of the second one, and no component names it."""
    source = plugin(tmp_path, COPILOT, {}, {DEFAULT: first, GITHUB: servers("c")})
    (each,) = source.plugins
    named = replace(each, components=(ir.Mcp("mcp", DEFAULT),), extensions={})
    wrong = replace(source, plugins=(named,))
    with pytest.raises(Rejected) as refused:
        _ = HOSTS[target].project(wrong, tmp_path)
    assert refused.value.code == "STORED_SERVERS"
    assert GITHUB in refused.value.message


def test_copilot_gives_no_answer_for_an_empty_name(tmp_path: Path) -> None:
    with pytest.raises(Rejected) as refused:
        _ = plugin(tmp_path, COPILOT, {"mcpServers": ""}, {})
    assert refused.value.code == "UNSAFE_PATH"


STORED: dict[str, tuple[HookHost, JsonObject, HookHost]] = {
    "beside a name, for Claude": (CODEX, NAMED, CLAUDE),
    "beside a name, for Copilot": (CODEX, NAMED, COPILOT),
}


@pytest.mark.parametrize("name", STORED)
def test_a_server_that_only_the_target_would_start_rejects(name: str, tmp_path: Path) -> None:
    origin, fields, target = STORED[name]
    source = plugin(tmp_path, origin, fields, BOTH)
    with pytest.raises(Rejected) as refused:
        _ = HOSTS[target].project(source, tmp_path)
    assert refused.value.code == "STORED_SERVERS"
    assert DEFAULT in refused.value.message


@pytest.mark.parametrize("target", [CLAUDE, COPILOT])
def test_an_empty_object_of_codex_starts_no_server(target: HookHost, tmp_path: Path) -> None:
    source = plugin(tmp_path, CODEX, {"mcpServers": {}}, {DEFAULT: servers("a")})
    assert joined(HOSTS[target].project(source, tmp_path), target) == {}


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


WRONG: dict[str, tuple[JsonObject, str]] = {
    "no command": ({"type": "local"}, OTHER),
    "a number in env": ({"command": "x", "env": {"N": 1}}, OTHER),
    "args that are a string": ({"command": "x", "args": "y"}, OTHER),
    "an unknown type": ({"command": "x", "type": "weird"}, OTHER),
    "a timeout that is a string": ({"command": "x", "timeout": "y"}, OTHER),
    "tools that are a string": ({"command": "x", "tools": "y"}, OTHER),
    **{
        f"null for {field}": ({"command": "x", field: None}, OTHER)
        for field in ("args", "env", "cwd", "disabled", "timeout", "tools")
    },
    "a timeout of 0": ({"command": "x", "timeout": 0}, OTHER),
    "a tool that is a number": ({"command": "x", "tools": [1]}, OTHER),
    "an empty URL": ({"type": "http", "url": ""}, OTHER),
    "a URL without a scheme": ({"type": "http", "url": "a.example"}, OTHER),
    "a timeout with a fraction": ({"command": "x", "timeout": 1.5}, OTHER),
    "a timeout of 5.0": ({"command": "x", "timeout": 5.0}, DEFAULT),
    "a variable before the scheme": ({"type": "http", "url": "${BASE}/mcp"}, OTHER),
    "a default in the host": ({"type": "http", "url": "http://${HOST:-a}:80/x"}, OTHER),
    "a variable in the port": ({"type": "http", "url": "http://a:${PORT}/x"}, OTHER),
    "a variable in the host": ({"type": "http", "url": "http://${HOST}:80/x"}, DEFAULT),
    "another scheme": ({"type": "http", "url": "ftp://a.example/x"}, DEFAULT),
    "a variable in the path": ({"type": "http", "url": "http://a.example/${NAME}"}, DEFAULT),
    "an empty command": ({"command": ""}, DEFAULT),
    "an empty cwd": ({"command": "x", "cwd": ""}, DEFAULT),
    "a timeout and tools": ({"command": "x", "timeout": 5, "tools": ["*"]}, DEFAULT),
}
"""One entry of `.mcp.json`, and the file that Copilot 1.0.129 then starts servers of."""


@pytest.mark.parametrize("name", WRONG)
def test_one_wrong_entry_makes_copilot_read_the_named_file(name: str, tmp_path: Path) -> None:
    entry, read = WRONG[name]
    default = json.dumps({"mcpServers": {"a": {"command": "x"}, "odd": entry}})
    source = plugin(tmp_path, COPILOT, NAMED, {**BOTH, DEFAULT: default})
    assert paths(source) == {read}


def test_copilot_starts_the_servers_beside_one_with_an_empty_command(tmp_path: Path) -> None:
    default = json.dumps({"mcpServers": {"a": {"command": "x"}, "odd": {"command": ""}}})
    source = plugin(tmp_path, COPILOT, {}, {DEFAULT: default})
    assert set(joined(HOSTS["claude"].project(source, tmp_path), CLAUDE)) == {"a"}


def test_copilot_starts_a_server_with_an_empty_cwd_in_the_session(tmp_path: Path) -> None:
    default = json.dumps({"mcpServers": {"a": {"command": "x", "cwd": ""}}})
    source = plugin(tmp_path, COPILOT, {}, {DEFAULT: default})
    assert joined(HOSTS["claude"].project(source, tmp_path), CLAUDE) == {"a": {"command": "x"}}


@pytest.mark.parametrize("target", [CODEX, COPILOT])
@pytest.mark.parametrize("named", [{"url": "https://b"}, {"command": "x", "type": "y"}, {}, 5])
def test_claude_falls_back_when_it_cannot_start_the_named_server(
    named: Json, target: HookHost, tmp_path: Path
) -> None:
    stored = {DEFAULT: servers("a"), OTHER: json.dumps({"mcpServers": {"a": named}})}
    projection = HOSTS[target].project(plugin(tmp_path, CLAUDE, NAMED, stored), tmp_path)
    assert set(joined(projection, target)) == {"a"}
    assert not [f for f in projection.findings if f.subject == OTHER and "one file" in f.detail]


@pytest.mark.parametrize(
    "entry",
    [
        {"type": "ws", "url": "wss://a.example"},
        {"type": "http", "url": ""},
        {"type": "sse", "url": ""},
    ],
    ids=["ws", "empty http", "empty sse"],
)
@pytest.mark.parametrize("target", [CODEX, COPILOT])
def test_a_server_that_claude_replaces_is_named(
    target: HookHost, entry: Json, tmp_path: Path
) -> None:
    """Claude accepts the type `ws` and an empty URL, so it does not start the one of `.mcp.json`."""
    named: Json = {"mcpServers": {"a": entry}}
    stored = {DEFAULT: servers("a", "b"), OTHER: json.dumps(named)}
    projection = HOSTS[target].project(plugin(tmp_path, CLAUDE, NAMED, stored), tmp_path)
    assert set(joined(projection, target)) == {"b"}
    lost = {f.subject for f in projection.findings if f.code is Code.DROPPED}
    assert {f"{DEFAULT}:a", f"{OTHER}:a"} <= lost


def test_a_mark_rejects_when_copilot_passes_over_the_default_file(tmp_path: Path) -> None:
    """Copilot would read the file that the kept manifest names, which no component has."""
    (tmp_path / "kit").mkdir()
    for path, data in {DEFAULT: '{"mcpServers": {"a": {"type": "local"}}}', OTHER: "{}"}.items():
        _ = (tmp_path / "kit" / path).write_text(data)
    each = ir.Plugin(
        "kit",
        ir.LocalSource("kit"),
        components=(ir.Mcp("mcp", DEFAULT),),
        extensions={"copilot": {"mcpServers": "DEFAULT", "manifest": NAMED}},
    )
    with pytest.raises(Rejected) as refused:
        _ = HOSTS["copilot"].project(ir.Marketplace("copilot", "tools", (each,)), tmp_path)
    assert refused.value.code == "INVALID_EXTENSION"


@pytest.mark.parametrize(
    "url", ["${BASE}/mcp", "https://${HOST:-a}/mcp", "https://a:${PORT}/mcp", "http://xn--/mcp"]
)
def test_copilot_gets_no_url_that_stops_the_other_servers(url: str, tmp_path: Path) -> None:
    entry: JsonObject = {"type": "http", "url": url}
    data = json.dumps({"mcpServers": {"a": {"command": "x"}, "b": entry}})
    projection = HOSTS["copilot"].project(plugin(tmp_path, CLAUDE, {}, {DEFAULT: data}), tmp_path)
    assert set(joined(projection, COPILOT)) == {"a"}
    assert [f.code.value for f in projection.findings if f.subject == f"{DEFAULT}:b"] == ["DROPPED"]


def test_a_mark_for_a_component_that_is_a_directory_rejects(tmp_path: Path) -> None:
    (tmp_path / "kit" / DEFAULT).mkdir(parents=True)
    _ = (tmp_path / "kit" / DEFAULT / "a.json").write_text("{}")
    each = ir.Plugin(
        "kit",
        ir.LocalSource("kit"),
        components=(ir.Mcp("mcp", DEFAULT),),
        extensions={"codex": {"mcpServers": "DEFAULT"}},
    )
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["codex"].project(ir.Marketplace("codex", "tools", (each,)), tmp_path)
    assert outcome.value.code == "INVALID_EXTENSION"


def test_pi_gets_no_server_beside_an_address_that_xchg_cannot_read(tmp_path: Path) -> None:
    servers = json.dumps({"mcpServers": {"a": {"command": "x"}}})
    fields: JsonObject = {"mcpServers": "https://a.example/b/../c.mcpb"}
    source = plugin(tmp_path, CLAUDE, fields, {DEFAULT: servers})
    projection = HOSTS["pi"].project(source, tmp_path)
    (data,) = (f.data for path, f in projection.files.items() if path.endswith(DEFAULT))
    assert json.loads(data)["mcpServers"] == {}


def test_pi_gets_the_servers_beside_a_path_that_claude_passes_over(tmp_path: Path) -> None:
    servers = json.dumps({"mcpServers": {"a": {"command": "x"}}})
    source = plugin(tmp_path, CLAUDE, {"mcpServers": f"./a/../{OTHER}"}, {DEFAULT: servers})
    projection = HOSTS["pi"].project(source, tmp_path)
    (data,) = (f.data for path, f in projection.files.items() if path.endswith(DEFAULT))
    assert set(json.loads(data)["mcpServers"]) == {"a"}


def test_pi_gets_no_server_beside_a_path_of_the_catalog_entry_that_had_no_run(
    tmp_path: Path,
) -> None:
    servers = json.dumps({"mcpServers": {"a": {"command": "x"}}})
    source = plugin(tmp_path, CLAUDE, {}, {DEFAULT: servers})
    (each,) = source.plugins
    extensions: JsonObject = {
        "claude": {"manifestless": True, "entry": {"mcpServers": f"./a/../{OTHER}"}}
    }
    source = replace(source, plugins=(replace(each, extensions=extensions),))
    projection = HOSTS["pi"].project(source, tmp_path)
    (data,) = (f.data for path, f in projection.files.items() if path.endswith(DEFAULT))
    assert json.loads(data)["mcpServers"] == {}


def test_a_copilot_url_that_xchg_cannot_check_rejects(tmp_path: Path) -> None:
    """Which of the two files Copilot starts depends on it."""
    data = json.dumps({"mcpServers": {"a": {"type": "http", "url": "http://xn--/mcp"}}})
    with pytest.raises(Rejected) as outcome:
        _ = plugin(tmp_path, COPILOT, NAMED, {DEFAULT: data, OTHER: servers("b")})
    assert outcome.value.code == "UNSUPPORTED_SERVERS"
