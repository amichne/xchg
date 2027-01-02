"""What each host starts from its MCP file, and what of it a server on Pi can have."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from xchg.discovery import HostName
from xchg.jsonvalue import dumps, load
from xchg.mcpservers import Left, Lost, NoServers, Read, distinct, encode, read
from xchg.piextension import Http, Inside, PluginRoot, Stdio, Unstated

if TYPE_CHECKING:
    from xchg.jsonvalue import Json, JsonObject

CLAUDE, CODEX, PI = HostName.CLAUDE, HostName.CODEX, HostName.PI
ROOT = "${XCHG_PLUGIN_ROOT}"
RUN: JsonObject = {"command": "index-server"}
WEB: JsonObject = {"type": "http", "url": "https://example.com/mcp"}


def read_one(host: HostName, server: Json, name: str = "index") -> Read:
    found = read(host, dumps({"mcpServers": {name: server}}))
    assert isinstance(found, Read), found
    return found


def stdio(found: Read) -> Stdio:
    (server,) = found.servers
    assert isinstance(server, Stdio)
    return server


@pytest.mark.parametrize("host", [CLAUDE, CODEX])
def test_a_host_reads_the_servers_with_and_without_the_outer_name(host: HostName) -> None:
    outer = read_one(host, RUN)
    assert read(host, dumps({"index": RUN})) == outer
    assert outer.losses == ()
    assert stdio(outer).cwd == Unstated()


def test_other_names_beside_the_outer_one_are_no_servers() -> None:
    found = read(CLAUDE, dumps({"mcpServers": {"index": RUN}, "other": RUN}))
    assert isinstance(found, Read)
    assert [server.name.text for server in found.servers] == ["index"]
    assert [loss.subject for loss in found.losses] == [".other"]


@pytest.mark.parametrize("host", [HostName.COPILOT, HostName.AMP])
def test_xchg_reads_no_file_of_a_host_whose_ir_has_none(host: HostName) -> None:
    assert isinstance(read(host, dumps({"index": RUN})), NoServers)


@pytest.mark.parametrize("data", [b"// a comment\n{}", b"[]", b'{"mcpServers": []}', b"\xff"])
def test_a_file_that_is_no_object_of_servers_has_none(data: bytes) -> None:
    assert isinstance(read(CLAUDE, data), NoServers)


def test_the_root_variable_of_claude_becomes_the_neutral_one() -> None:
    native: JsonObject = {
        "command": "${CLAUDE_PLUGIN_ROOT}/bin/x",
        "args": ["--at=$${CLAUDE_PLUGIN_ROOT}{A}", "$HOME", "!x"],
        "env": {"DATA": "${CLAUDE_PLUGIN_ROOT}/data", "PRICE": "$5"},
    }
    found = read_one(CLAUDE, native)
    assert found.losses == ()
    server = stdio(found)
    assert server.command.text == f"{ROOT}/bin/x"
    assert [arg.text for arg in server.args] == ["--at=$" + ROOT + "{A}", "$HOME", "!x"]
    assert {(name.text, value.text) for name, value in server.env.entries} == {
        ("DATA", f"{ROOT}/data"),
        ("PRICE", "$5"),
    }


@pytest.mark.parametrize("kind", ["http", "streamable-http"])
def test_a_claude_server_at_a_url(kind: str) -> None:
    found = read_one(CLAUDE, {**WEB, "type": kind, "headers": {"X-Team": "a $b"}})
    (server,) = found.servers
    assert isinstance(server, Http)
    assert found.losses == ()
    assert [(name.text, value.text) for name, value in server.headers.entries] == [
        ("X-Team", "a $b")
    ]


@pytest.mark.parametrize("field", ["cwd", "disabled", "enabled", "timeout", "description"])
def test_a_claude_server_runs_without_a_field_that_says_nothing_of_it(field: str) -> None:
    found = read_one(CLAUDE, {**RUN, field: True})
    assert found.servers == read_one(CLAUDE, RUN).servers
    (left,) = found.losses
    assert isinstance(left, Left)
    assert left.subject == f":index.{field}"


CLAUDE_LOST: list[tuple[JsonObject, str]] = [
    ({"type": "local", **RUN}, "no server that xchg knows"),
    ({"type": "sse", "url": "https://example.com/sse"}, "no server that xchg knows"),
    ({"url": "https://example.com/mcp"}, "no server that xchg knows"),
    ({**RUN, "oauth": {}}, "'oauth'"),
    ({**RUN, "args": ["${TOKEN}"]}, "${"),
    ({**RUN, "env": {"A": "${B:-c}"}}, "${"),
    ({**WEB, "headers": {"A": "${CLAUDE_PLUGIN_ROOT}"}}, "${"),
    ({**WEB, "url": "https://example.com/${A}"}, "${"),
    ({"command": "~/bin/x"}, "INVALID_TEXT"),
    ({**RUN, "args": ["~"]}, "INVALID_TEXT"),
    ({**RUN, "args": [1]}, "WRONG_TYPE"),
    ({**RUN, "env": {"PLUGIN_ROOT": "x"}}, "RESERVED_NAME"),
    ({}, "no server that xchg knows"),
]


@pytest.mark.parametrize(("server", "detail"), CLAUDE_LOST)
def test_a_claude_server_that_pi_cannot_have_is_lost_with_the_reason(
    server: JsonObject, detail: str
) -> None:
    found = read_one(CLAUDE, server)
    assert found.servers == ()
    (loss,) = found.losses
    assert isinstance(loss, Lost)
    assert loss.subject == ":index"
    assert detail in loss.detail


@pytest.mark.parametrize("server", [[], "x", None])
def test_a_server_that_is_no_object_is_lost(server: Json) -> None:
    assert [type(loss) for loss in read_one(CLAUDE, server).losses] == [Lost]


@pytest.mark.parametrize("name", ["review index", "a.b", ""])
def test_a_name_that_pi_refuses_loses_the_server(name: str) -> None:
    (loss,) = read_one(CLAUDE, RUN, name).losses
    assert isinstance(loss, Lost)
    assert "INVALID_NAME" in loss.detail


@pytest.mark.parametrize(
    ("cwd", "directory"),
    [(".", "ROOT"), ("./", "ROOT"), ("hooks", "hooks"), ("./hooks/a", "hooks/a")],
)
def test_codex_starts_a_server_in_a_directory_of_the_plugin(cwd: str, directory: str) -> None:
    found = read_one(CODEX, {**RUN, "cwd": cwd})
    assert found.losses == ()
    match stdio(found).cwd:
        case PluginRoot():
            assert directory == "ROOT"
        case Inside(path=path):
            assert path.text == directory
        case Unstated():
            pytest.fail("the directory is lost")


def test_codex_sends_only_its_own_field_of_headers() -> None:
    raw: JsonObject = {"url": "https://example.com/mcp", "http_headers": {"A": "1"}}
    found = read_one(CODEX, {**raw, "headers": {"B": "2"}})
    (server,) = found.servers
    assert isinstance(server, Http)
    assert [(name.text, value.text) for name, value in server.headers.entries] == [("A", "1")]
    assert [loss.subject for loss in found.losses] == [":index.headers"]


CODEX_LOST: list[tuple[JsonObject, str]] = [
    ({**RUN, "enabled": False}, "does not start"),
    ({**RUN, "enabled": "no"}, "enabled"),
    ({**RUN, "cwd": "/srv"}, "UNSAFE_PATH"),
    ({**RUN, "cwd": "../x"}, "UNSAFE_PATH"),
    ({**RUN, "cwd": 1}, "cwd"),
    ({"command": "${PLUGIN_ROOT}/x"}, "${"),
    ({**RUN, "args": ["${CLAUDE_PLUGIN_ROOT}"]}, "${"),
    ({**RUN, "env_vars": ["TOKEN"]}, "'env_vars'"),
    ({**RUN, "disabled_tools": ["x"]}, "'disabled_tools'"),
    ({**RUN, "type": "local"}, "no server that xchg knows"),
    ({"url": "https://example.com", "bearer_token_env_var": "T"}, "'bearer_token_env_var'"),
]


@pytest.mark.parametrize(("server", "detail"), CODEX_LOST)
def test_a_codex_server_that_pi_cannot_have_is_lost_with_the_reason(
    server: JsonObject, detail: str
) -> None:
    found = read_one(CODEX, server)
    assert found.servers == ()
    (loss,) = found.losses
    assert isinstance(loss, Lost)
    assert detail in loss.detail


def test_codex_starts_a_server_that_says_enabled_or_disabled() -> None:
    assert read_one(CODEX, {**RUN, "enabled": True}) == read_one(CODEX, RUN)
    found = read_one(CODEX, {**RUN, "disabled": True, "startup_timeout_sec": 5})
    assert len(found.servers) == 1
    assert [loss.subject for loss in found.losses] == [
        ":index.disabled",
        ":index.startup_timeout_sec",
    ]


def test_the_file_in_a_package_gives_the_same_servers_back() -> None:
    native: JsonObject = {
        "root": {**RUN, "cwd": ".", "args": ["a", ""], "env": {"B": "$x", "A": "!y"}},
        "inside": {**RUN, "cwd": "servers/a b"},
        "web": {"url": "https://example.com/mcp", "http_headers": {"A": "$1"}},
    }
    found = read(CODEX, dumps(native))
    assert isinstance(found, Read)
    assert found.losses == ()
    data = encode(found.servers)
    assert read(PI, data) == found
    assert load(data, "file") == {
        "mcpServers": {
            "root": {
                "command": "index-server",
                "args": ["a", ""],
                "env": {"A": "!y", "B": "$x"},
                "cwd": "${PLUGIN_ROOT}",
            },
            "inside": {
                "command": "index-server",
                "args": [],
                "env": {},
                "cwd": "${PLUGIN_ROOT}/servers/a b",
            },
            "web": {"type": "http", "url": "https://example.com/mcp", "headers": {"A": "$1"}},
        }
    }


def test_the_root_variable_survives_the_file_in_a_package() -> None:
    found = read_one(CLAUDE, {"command": "${CLAUDE_PLUGIN_ROOT}/x"})
    data = encode(found.servers)
    assert b'"${PLUGIN_ROOT}/x"' in data
    assert read(PI, data) == found


def test_servers_that_pi_would_give_one_name_are_all_lost() -> None:
    def named(*names: str) -> Read:
        found = read(CLAUDE, dumps(dict.fromkeys(names, RUN)))
        assert isinstance(found, Read)
        return found

    kept = distinct({"a.json": named("x-1", "y"), "b.json": named("x_1", "z")})
    assert {
        path: [server.name.text for server in found.servers] for path, found in kept.items()
    } == {"a.json": ["y"], "b.json": ["z"]}
    assert [loss.subject for found in kept.values() for loss in found.losses] == [":x-1", ":x_1"]
    alone = {"a.json": named("x", "y")}
    assert distinct(alone) == alone
