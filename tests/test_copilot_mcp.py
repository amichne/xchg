"""Which servers Copilot CLI starts from a plugin, and what another host can have of them.

docs/evaluation.md has the runs behind each rule, under "Default places of MCP files" and "MCP
servers between Claude, Codex, and Pi".
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from xchg import ir
from xchg.discovery import HostName
from xchg.hosts import HOSTS
from xchg.jsonvalue import Json, JsonObject, Rejected, dumps, load
from xchg.mcpservers import Http, Lost, Read, Stdio, Writable, read, write
from xchg.piextension import Inside, PluginRoot, Unstated

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection

COPILOT = HostName.COPILOT
RUN: JsonObject = {"command": "index-server"}
WEB: JsonObject = {"type": "http", "url": "https://example.com/mcp"}
ONE: JsonObject = {"mcpServers": {"one": RUN}}
TWO: JsonObject = {"mcpServers": {"two": RUN}}
SCHEMA = "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json"


def copilot_market(root: Path, manifest: JsonObject, files: dict[str, bytes]) -> Path:
    catalog: JsonObject = {
        "name": "tools",
        "owner": {"name": "Tools"},
        "plugins": [{"name": "kit", "source": "./kit"}],
    }
    for path, data in {
        ".github/plugin/marketplace.json": dumps(catalog),
        "kit/plugin.json": dumps({"name": "kit", **manifest}),
        **{f"kit/{path}": data for path, data in files.items()},
    }.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / path).write_bytes(data)
    return root


def started(market: ir.Marketplace) -> list[str]:
    (plugin,) = market.plugins
    return [mcp.path for mcp in plugin.of(ir.Mcp)]


PLACES: list[tuple[str, JsonObject, dict[str, bytes], list[str]]] = [
    ("default", {}, {".mcp.json": dumps(ONE)}, [".mcp.json"]),
    ("flat", {}, {".mcp.json": dumps({"one": RUN})}, [".mcp.json"]),
    ("github", {}, {".github/mcp.json": dumps(ONE)}, [".github/mcp.json"]),
    ("named", {"mcpServers": "./a.json"}, {"a.json": dumps(ONE)}, ["a.json"]),
    ("bare", {"mcpServers": "a.json"}, {"a.json": dumps(ONE)}, ["a.json"]),
    (
        "the default one wins",
        {"mcpServers": "./a.json"},
        {".mcp.json": dumps(ONE), ".github/mcp.json": dumps(TWO), "a.json": dumps(TWO)},
        [".mcp.json"],
    ),
    (
        "an empty one wins",
        {"mcpServers": "./a.json"},
        {".mcp.json": b"{}", "a.json": dumps(TWO)},
        [".mcp.json"],
    ),
    *(
        (
            f"{data!r} is passed over",
            {"mcpServers": "./a.json"},
            {".mcp.json": data, "a.json": dumps(TWO)},
            ["a.json"],
        )
        for data in (b"{", b"[]", b"null", b'{"mcpServers": null}', b'{"mcpServers": []}')
    ),
    (
        "one bad server spoils the file",
        {},
        {
            ".mcp.json": dumps({"mcpServers": {"one": RUN, "bad": {**RUN, "args": [5]}}}),
            ".github/mcp.json": dumps(TWO),
        },
        [".github/mcp.json"],
    ),
    ("absent", {"mcpServers": "./a.json"}, {}, []),
    ("a list", {"mcpServers": ["./a.json"]}, {"a.json": dumps(ONE)}, []),
    ("outside", {"mcpServers": "../a.json"}, {}, []),
    ("inline", {"mcpServers": {"one": RUN}}, {}, []),
]


@pytest.mark.parametrize(
    ("manifest", "files", "paths"), [p[1:] for p in PLACES], ids=[p[0] for p in PLACES]
)
def test_the_ir_has_the_file_that_copilot_starts(
    manifest: JsonObject, files: dict[str, bytes], paths: list[str], tmp_path: Path
) -> None:
    root = copilot_market(tmp_path, manifest, files)
    market = HOSTS["copilot"].ingest(root)
    assert started(market) == paths
    again = HOSTS["copilot"].project(market, root)
    written = load(again.files["kit/plugin.json"].data, "plugin.json")
    assert isinstance(written, dict)
    assert written.get("mcpServers") == manifest.get("mcpServers")


def test_an_agent_plugins_manifest_starts_no_mcp_file(tmp_path: Path) -> None:
    files = {".mcp.json": dumps(ONE), ".github/mcp.json": dumps(ONE), "a.json": dumps(ONE)}
    root = copilot_market(tmp_path, {"$schema": SCHEMA, "mcpServers": "./a.json"}, files)
    assert started(HOSTS["copilot"].ingest(root)) == []


def one(server: Json, target: HostName = HostName.PI) -> Read:
    match target:
        case HostName.CLAUDE | HostName.CODEX | HostName.COPILOT | HostName.PI:
            found = read(COPILOT, dumps({"mcpServers": {"index": server}}), target)
        case HostName.AMP:
            pytest.fail("no host for servers")
    assert isinstance(found, Read)
    return found


@pytest.mark.parametrize(
    ("stated", "cwd"),
    [
        ({}, "ROOT"),
        ({"cwd": "${PLUGIN_ROOT}"}, "ROOT"),
        ({"cwd": "$CLAUDE_PLUGIN_ROOT/"}, "ROOT"),
        ({"cwd": "."}, "SESSION"),
        ({"cwd": "${COPILOT_PLUGIN_ROOT}/a/b"}, "a/b"),
    ],
)
def test_copilot_starts_a_server_in_the_directory_of_the_plugin(
    stated: JsonObject, cwd: str
) -> None:
    (server,) = one({**RUN, **stated}).servers
    assert isinstance(server, Stdio)
    match server.cwd:
        case PluginRoot():
            assert cwd == "ROOT"
        case Unstated():
            assert cwd == "SESSION"
        case Inside(path=path):
            assert path.text == cwd


def test_copilot_expands_a_variable_with_and_without_braces() -> None:
    args: list[Json] = [
        *("$KEY", "${KEY:-d}", "$$KEY", "$5", "a$", "$PLUGIN_ROOT/x", "${CLAUDE_PLUGIN_ROOT:-d}"),
    ]
    found = one({**RUN, "args": args, "env": {"A": "$KEY-b", "B": "!x"}})
    (server,) = found.servers
    assert isinstance(server, Stdio)
    root = "${XCHG_PLUGIN_ROOT}"
    assert [arg.text for arg in server.args] == [
        *("${KEY:-$KEY}", "${KEY:-d}", "$${KEY:-$KEY}", "$5", "a$", f"{root}/x", root),
    ]
    assert {n.text: v.text for n, v in server.env.entries} == {"A": "${KEY}-b", "B": "!x"}
    (web,) = one({**WEB, "url": "https://example.com/$KEY", "headers": {"A": "$KEY"}}).servers
    assert isinstance(web, Http)
    assert web.url.text == "https://example.com/${KEY}"


@pytest.mark.parametrize("kind", [{}, {"type": "local"}, {"type": "stdio"}])
@pytest.mark.parametrize("field", [{}, {"tools": ["*"]}, {"disabled": False}])
def test_a_field_with_its_usual_value_says_nothing(kind: JsonObject, field: JsonObject) -> None:
    found = one({**RUN, **kind, **field})
    assert found == one(RUN)
    assert found.losses == ()


COPILOT_LOST: list[tuple[JsonObject, str]] = [
    ({**RUN, "disabled": True}, "disabled"),
    ({**RUN, "tools": ["look"]}, "tools"),
    ({**RUN, "tools": []}, "tools"),
    ({**RUN, "cwd": "bin"}, "cwd"),
    ({**RUN, "cwd": ""}, "cwd"),
    ({**RUN, "cwd": "/srv"}, "cwd"),
    ({**RUN, "args": ["${CLAUDE_PLUGIN_DATA}"]}, "${"),
    ({**RUN, "args": ["${CLAUDE_PROJECT_DIR}"]}, "${"),
    ({**RUN, "args": ["${XCHG_PLUGIN_ROOT}"]}, "${"),
    ({**RUN, "args": ["$XCHG_PLUGIN_ROOT"]}, "${"),
    ({**RUN, "oauth": {}}, "'oauth'"),
    ({"type": "sse", "url": "https://example.com"}, "no server that xchg knows"),
]


@pytest.mark.parametrize(("server", "detail"), COPILOT_LOST)
def test_a_copilot_server_that_pi_cannot_have_is_lost(server: JsonObject, detail: str) -> None:
    (loss,) = one(server).losses
    assert isinstance(loss, Lost)
    assert detail in loss.detail


def test_copilot_gets_a_server_in_its_own_form() -> None:
    native: JsonObject = {
        "session": {"command": "${CLAUDE_PLUGIN_ROOT}/x", "args": ["${KEY:-$5}", "$5"]},
        "web": {**WEB, "headers": {"A": "Bearer ${KEY}"}},
    }
    found = read(HostName.CLAUDE, dumps(native), COPILOT)
    assert isinstance(found, Read)
    written = write(COPILOT, found.servers, HostName.CLAUDE)
    assert written.losses == ()
    assert load(written.data, "x") == {
        "mcpServers": {
            "session": {
                "command": "${PLUGIN_ROOT}/x",
                "args": ["${KEY:-$5}", "$5"],
                "cwd": ".",
            },
            "web": {**WEB, "headers": {"A": "Bearer ${KEY}"}},
        }
    }
    again = read(COPILOT, written.data, HostName.CLAUDE)
    assert isinstance(again, Read)
    assert again.servers == found.servers


def test_copilot_gets_the_directory_of_a_codex_server() -> None:
    native: JsonObject = {"root": {**RUN, "cwd": "."}, "inside": {**RUN, "cwd": "./bin"}}
    found = read(HostName.CODEX, dumps(native), COPILOT)
    assert isinstance(found, Read)
    written = write(COPILOT, found.servers, HostName.CODEX)
    assert load(written.data, "x") == {
        "mcpServers": {"root": RUN, "inside": {**RUN, "cwd": "${PLUGIN_ROOT}/bin"}}
    }


@pytest.mark.parametrize(
    "server",
    [
        {**RUN, "args": ["$HOME"]},
        {**RUN, "env": {"A": "a$KEY"}},
        {**RUN, "args": ["${CLAUDE_PROJECT_DIR}"]},
        {**WEB, "url": "https://example.com/$KEY"},
        {"command": "sh", "args": ["-c", "x CLAUDE_PROJECT_DIR"]},
    ],
)
def test_copilot_gets_no_server_with_a_text_that_it_would_change(server: JsonObject) -> None:
    found = read(HostName.CLAUDE, dumps({"index": server}), COPILOT)
    assert isinstance(found, Read)
    written = write(COPILOT, found.servers, HostName.CLAUDE)
    assert load(written.data, "x") == {"mcpServers": {}}
    assert len(found.losses) + len(written.losses) == 1


def servers_in(found: Projection, end: str) -> tuple[JsonObject, list[str]]:
    (path,) = (path for path in found.files if path.endswith(end))
    lost = [f.subject for f in found.findings if f.code == "DROPPED" and f"{end}:" in f.subject]
    return json.loads(found.files[path].data)["mcpServers"], lost


MIXED: JsonObject = {
    "here": {**RUN, "cwd": "."},
    "rooted": RUN,
    "off": {**RUN, "disabled": True},
    "web": {**WEB, "headers": {"X-Key": "$KEY"}},
}


@pytest.mark.parametrize(
    ("target", "servers", "lost"),
    [
        (
            "claude",
            {"here": RUN, "web": {**WEB, "headers": {"X-Key": "${KEY}"}}},
            [".mcp.json:off", ".mcp.json:rooted"],
        ),
        (
            "codex",
            {
                "here": RUN,
                "rooted": {**RUN, "cwd": "."},
                "web": {"url": WEB["url"], "env_http_headers": {"X-Key": "KEY"}},
            },
            [".mcp.json:off"],
        ),
    ],
)
def test_each_host_gets_the_servers_of_copilot_that_it_starts_alike(
    target: str, servers: JsonObject, lost: list[str], tmp_path: Path
) -> None:
    root = copilot_market(tmp_path, {}, {".mcp.json": dumps({"mcpServers": MIXED})})
    found = HOSTS[target].project(HOSTS["copilot"].ingest(root), root)
    assert servers_in(found, ".mcp.json") == (servers, lost)


def claude_market(root: Path, files: dict[str, JsonObject]) -> Path:
    catalog: JsonObject = {
        "name": "tools",
        "owner": {"name": "Tools"},
        "plugins": [{"name": "kit", "source": "./kit"}],
    }
    for path, value in {
        ".claude-plugin/marketplace.json": catalog,
        **{f"kit/{path}": value for path, value in files.items()},
    }.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / path).write_bytes(dumps(value))
    return root


def test_copilot_starts_the_file_that_the_manifest_of_claude_names(tmp_path: Path) -> None:
    manifest: JsonObject = {"name": "kit", "mcpServers": "./a.json"}
    root = claude_market(tmp_path, {".claude-plugin/plugin.json": manifest, "a.json": ONE})
    found = HOSTS["copilot"].project(HOSTS["claude"].ingest(root), root)
    (path,) = (path for path in found.files if path.endswith("kit/plugin.json"))
    assert json.loads(found.files[path].data)["mcpServers"] == "./a.json"
    assert servers_in(found, "a.json") == ({"one": {**RUN, "cwd": "."}}, [])


def test_copilot_starts_one_of_two_files_and_the_other_has_a_finding(tmp_path: Path) -> None:
    manifest: JsonObject = {"name": "kit", "mcpServers": "./a.json"}
    files = {".claude-plugin/plugin.json": manifest, "a.json": ONE, ".mcp.json": TWO}
    root = claude_market(tmp_path, files)
    found = HOSTS["copilot"].project(HOSTS["claude"].ingest(root), root)
    (path,) = (path for path in found.files if path.endswith("kit/plugin.json"))
    assert "mcpServers" not in json.loads(found.files[path].data)
    assert ("REFERENCE_ONLY", "a.json") in {(f.code.value, f.subject) for f in found.findings}


@pytest.mark.parametrize("path", [".github/mcp.json"])
def test_a_file_that_only_copilot_would_start_rejects(path: str, tmp_path: Path) -> None:
    root = claude_market(tmp_path, {".claude-plugin/plugin.json": {"name": "kit"}, path: ONE})
    market = HOSTS["claude"].ingest(root)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].project(market, root)
    assert outcome.value.code == "STORED_SERVERS"


@pytest.mark.parametrize("target", ["claude", "codex"])
def test_a_file_that_copilot_passes_over_starts_on_no_other_host(
    target: str, tmp_path: Path
) -> None:
    bad: JsonObject = {"mcpServers": {"one": RUN, "bad": {**RUN, "args": [5]}}}
    root = copilot_market(tmp_path, {}, {".mcp.json": dumps(bad)})
    market = HOSTS["copilot"].ingest(root)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(market, root)
    assert outcome.value.code == "STORED_SERVERS"


def test_an_ir_of_copilot_names_the_file_that_copilot_starts(tmp_path: Path) -> None:
    root = copilot_market(tmp_path, {}, {".mcp.json": dumps(ONE)})
    market = ir.Marketplace("copilot", "tools", (ir.Plugin("kit", ir.LocalSource("kit")),))
    for target in ("claude", "codex", "copilot", "pi"):
        with pytest.raises(Rejected) as outcome:
            _ = HOSTS[target].project(market, root)
        assert outcome.value.code == "STORED_SERVERS"


@pytest.mark.parametrize("host", [HostName.CLAUDE, HostName.CODEX, HostName.COPILOT])
def test_a_host_reads_back_what_is_written_for_it_from_copilot(host: Writable) -> None:
    found = read(COPILOT, dumps({"mcpServers": MIXED}), host)
    assert isinstance(found, Read)
    written = write(host, found.servers, COPILOT)
    lost = {loss.subject.removeprefix(":") for loss in written.losses}
    kept = tuple(server for server in found.servers if server.name.text not in lost)
    again = read(host, written.data)
    assert isinstance(again, Read)
    assert {s.name.text for s in again.servers} == {s.name.text for s in kept}


def test_an_empty_file_that_copilot_takes_first_rejects(tmp_path: Path) -> None:
    """Codex starts the file that its manifest names, and Copilot would stop at the empty one."""
    source: JsonObject = {"source": "local", "path": "./kit"}
    catalog: JsonObject = {"name": "tools", "plugins": [{"name": "kit", "source": source}]}
    files: dict[str, JsonObject] = {
        ".agents/plugins/marketplace.json": catalog,
        "kit/.codex-plugin/plugin.json": {"name": "kit", "mcpServers": "./a.json"},
        "kit/a.json": ONE,
        "kit/.mcp.json": {"mcpServers": {}},
    }
    for path, value in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (tmp_path / path).write_bytes(dumps(value))
    market = HOSTS["codex"].ingest(tmp_path)
    assert started(market) == ["a.json"]
    with pytest.raises(Rejected, match=r"a\.json") as outcome:
        _ = HOSTS["copilot"].project(market, tmp_path)
    assert outcome.value.code == "STORED_SERVERS"


GOOD: JsonObject = {"command": "good"}


def varied(base: JsonObject, field: str, *values: Json) -> list[tuple[str, Json]]:
    return [(f"{field} {value!r}", {**base, field: value}) for value in values]


SPOILS: list[tuple[str, Json]] = [
    ("a number", 5),
    ("null", None),
    ("a list", []),
    ("a text", "x"),
    ("neither", {}),
    ("only args", {"args": []}),
    ("no url", {"type": "http"}),
    *varied({}, "command", 5, ["x"]),
    *varied(RUN, "args", [5], "x", None),
    *varied(RUN, "cwd", 5, None),
    *varied(RUN, "env", "x", None, [], {"A": 5}, {"A": True}, {"A": None}),
    *varied(RUN, "type", "strange", None, "http"),
    *varied(WEB, "type", "ws", "stdio"),
    *varied(WEB, "url", 5, "", "nope", "${NOPE}", "${BASE}/x", "$BASE/x", "${NOPE:-http://h}/x"),
    *varied(WEB, "headers", "x", None, {"A": 5}),
    *varied(RUN, "disabled", "x", None),
    *varied(RUN, "tools", "x", [5], None),
    *varied(RUN, "timeout", 0, 1.5, -1, "x"),
    *varied(RUN, "filterMapping", "x"),
    *(one for name in ("disabled", "tools", "timeout", "auth") for one in varied(WEB, name, "x")),
]


@pytest.mark.parametrize("server", [s[1] for s in SPOILS], ids=[s[0] for s in SPOILS])
def test_one_server_with_a_wrong_field_spoils_the_file(server: Json, tmp_path: Path) -> None:
    """Each of these ran beside a good server, and Copilot started that of the next file."""
    data = dumps({"mcpServers": {"good": GOOD, "bad": server}})
    files = {".mcp.json": data, ".github/mcp.json": dumps(ONE)}
    market = HOSTS["copilot"].ingest(copilot_market(tmp_path, {}, files))
    assert started(market) == [".github/mcp.json"]


TAKEN: list[JsonObject] = [
    {**RUN, "zzz": {"a": 1}, "enabled": 5, "description": 5, "oauth": 5, "source": 5},
    {"command": ""},
    {"type": "http", "url": "http://${NOPE}/x"},
    {**WEB, "url": "http://h/a b"},
    {**WEB, "command": 5, "args": 5, "cwd": 5},
    {**RUN, "url": 5, "headers": 5},
    {**RUN, "type": "http", "url": "https://h/x"},
    {**RUN, "timeout": 5000},
    {**RUN, "filterMapping": {}},
    {**WEB, "auth": {}},
]


@pytest.mark.parametrize("server", TAKEN, ids=str)
def test_a_field_that_copilot_passes_over_spoils_nothing(
    server: JsonObject, tmp_path: Path
) -> None:
    data = dumps({"mcpServers": {"good": GOOD, "other": server}, "note": "x"})
    files = {".mcp.json": data, ".github/mcp.json": dumps(ONE)}
    market = HOSTS["copilot"].ingest(copilot_market(tmp_path, {}, files))
    assert started(market) == [".mcp.json"]


@pytest.mark.parametrize(
    "data",
    [
        b'{"mcpServers": {"": {"command": "x"}}}',
        b'{"good": {"command": "x"}, "note": "x"}',
        b'// c\n{"mcpServers": {}}',
        b'{"mcpServers": {},}',
        b'{"mcpServers": {}, "x": NaN}',
        b'{"mcpServers": {}, "x": 1e999}',
        b'{"mcpServers": {}, "x": "\\ud800"}',
    ],
    ids=str,
)
def test_copilot_passes_over_a_file_that_it_cannot_parse(data: bytes, tmp_path: Path) -> None:
    files = {".mcp.json": data, ".github/mcp.json": dumps(ONE)}
    market = HOSTS["copilot"].ingest(copilot_market(tmp_path, {}, files))
    assert started(market) == [".github/mcp.json"]


@pytest.mark.parametrize(
    "data",
    [
        b'{"mcpServers": {}, "x": "\xe9"}',
        b'\xef\xbb\xbf{"mcpServers": {}}',
        b'{"mcpServers": {"a": {"command": "x", "command": "y"}}}',
        dumps({"mcpServers": {"a": {**RUN, "filterMapping": {"a": "b"}}}}),
        dumps({"mcpServers": {"a": {**WEB, "url": "http://user@h/x"}}}),
    ],
    ids=str,
)
def test_a_file_of_which_xchg_does_not_know_what_copilot_does_rejects(
    data: bytes, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(copilot_market(tmp_path, {}, {".mcp.json": data}))
    assert outcome.value.code == "UNSUPPORTED_SERVERS"


def test_copilot_gets_no_url_that_would_spoil_the_file() -> None:
    native: JsonObject = {"web": {**WEB, "url": "${BASE}/mcp"}, "good": GOOD}
    found = read(HostName.CLAUDE, dumps(native), COPILOT)
    assert isinstance(found, Read)
    written = write(COPILOT, found.servers, HostName.CLAUDE)
    assert load(written.data, "x") == {"mcpServers": {"good": {**GOOD, "cwd": "."}}}
    assert [loss.subject for loss in written.losses] == [":web"]


def test_a_program_gets_its_own_dollar_when_no_variable_has_the_name() -> None:
    (server,) = one({"command": "awk", "args": ["{print $NF}"], "cwd": "."}).servers
    assert isinstance(server, Stdio)
    assert server.args[0].text == "{print ${NF:-$NF}}"


@pytest.mark.parametrize("target", ["codex", "copilot"])
def test_a_file_with_servers_that_xchg_cannot_read_is_not_copied(
    target: str, tmp_path: Path
) -> None:
    root = claude_market(tmp_path, {".claude-plugin/plugin.json": {"name": "kit"}})
    data = b'{"mcpServers": {"a": {"command": "x", "command": "y"}}}'
    _ = (root / "kit/.mcp.json").write_bytes(data)
    market = HOSTS["claude"].ingest(root)
    with pytest.raises(Rejected, match="twice") as outcome:
        _ = HOSTS[target].project(market, root)
    assert outcome.value.code == "DUPLICATE_FIELD"


def test_copilot_starts_the_named_file_when_the_default_one_is_broken(tmp_path: Path) -> None:
    manifest: JsonObject = {"name": "kit", "mcpServers": "./a.json"}
    root = claude_market(tmp_path, {".claude-plugin/plugin.json": manifest, "a.json": ONE})
    _ = (root / "kit/.mcp.json").write_bytes(b"{")
    found = HOSTS["copilot"].project(HOSTS["claude"].ingest(root), root)
    (path,) = (path for path in found.files if path.endswith("kit/plugin.json"))
    assert json.loads(found.files[path].data)["mcpServers"] == "./a.json"
    assert ("REFERENCE_ONLY", ".mcp.json") in {(f.code.value, f.subject) for f in found.findings}


def by_hand(root: Path, origin: str, manifest: JsonObject, *paths: str) -> ir.Marketplace:
    """An IR document with MCP components, and what it keeps for the manifest of Copilot."""
    (root / "kit").mkdir()
    for path in paths:
        _ = (root / "kit" / path).write_bytes(dumps(ONE))
    servers = tuple(ir.Mcp(path.strip(".").partition(".")[0], path) for path in paths)
    extensions: JsonObject = {"copilot": {"manifest": manifest}}
    plugin = ir.Plugin("kit", ir.LocalSource("kit"), components=servers, extensions=extensions)
    return ir.Marketplace(origin, "tools", (plugin,))


@pytest.mark.parametrize("stated", ["./gone.json", ["./a.json"], {"b": RUN}], ids=str)
def test_the_component_wins_over_a_kept_field(stated: Json, tmp_path: Path) -> None:
    market = by_hand(tmp_path, "claude", {"mcpServers": stated}, "a.json")
    found = HOSTS["copilot"].project(market, tmp_path)
    (path,) = (path for path in found.files if path.endswith("kit/plugin.json"))
    assert json.loads(found.files[path].data)["mcpServers"] == "./a.json"
    assert ("DROPPED", "copilot.manifest.mcpServers") in {
        (f.code.value, f.subject) for f in found.findings
    }


@pytest.mark.parametrize(
    ("manifest", "paths"),
    [({"$schema": SCHEMA}, [".mcp.json"]), ({}, [".mcp.json", "a.json"])],
    ids=["Agent Plugins", "two files"],
)
@pytest.mark.parametrize("target", ["claude", "codex", "pi"])
def test_a_component_that_copilot_does_not_start_rejects(
    target: str, manifest: JsonObject, paths: list[str], tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(by_hand(tmp_path, "copilot", manifest, *paths), tmp_path)
    assert outcome.value.code == "STORED_SERVERS"
