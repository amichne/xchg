"""What each host starts from its MCP file, and what of it a server on Pi can have."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from xchg.discovery import HostName
from xchg.jsonvalue import dumps, load
from xchg.mcpservers import (
    Idle,
    Left,
    Lost,
    NoServers,
    Read,
    distinct,
    encode,
    read,
    replaced,
    states_none,
    write,
)
from xchg.piextension import Http, Inside, PluginRoot, Stdio, Unstated

if TYPE_CHECKING:
    from xchg.jsonvalue import Json, JsonObject
    from xchg.mcpservers import Writable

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
    found = read(CLAUDE, dumps({"mcpServers": {"index": RUN}, "other": RUN, "index": RUN}))
    assert isinstance(found, Read)
    assert [server.name.text for server in found.servers] == ["index"]
    assert [loss.subject for loss in found.losses] == [".other", ".index"]


def test_xchg_reads_no_file_of_a_host_whose_ir_has_none() -> None:
    assert isinstance(read(HostName.AMP, dumps({"index": RUN})), NoServers)


@pytest.mark.parametrize("host", [CLAUDE, CODEX, HostName.COPILOT, PI])
@pytest.mark.parametrize(
    "data",
    [b"// a comment\n{}", b"[]", b'{"mcpServers": []}', b"\xff", b'{"x": {}, "x": {}}'],
)
def test_a_file_that_is_no_object_of_servers_has_none(host: HostName, data: bytes) -> None:
    assert isinstance(read(host, data), NoServers)


def test_a_copilot_file_with_a_url_that_xchg_cannot_check_has_no_server() -> None:
    odd: JsonObject = {"url": "http://xn--/mcp"}
    found = read(HostName.COPILOT, dumps({"mcpServers": {"a": RUN, "b": odd}}))
    assert isinstance(found, NoServers)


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
    ({"type": "local", **RUN}, "does not run"),
    ({"type": "sse", "url": "https://example.com/sse"}, "sse"),
    ({"url": "https://example.com/mcp"}, "without a type"),
    ({**RUN, "oauth": {}}, "'oauth'"),
    ({**RUN, "args": ["${TOKEN}"]}, "variable TOKEN"),
    ({**RUN, "env": {"A": "${B:-c}"}}, "variable B"),
    ({**WEB, "headers": {"A": "${CLAUDE_PLUGIN_ROOT}"}}, "directory of the plugin"),
    ({**WEB, "url": "https://example.com/${A}"}, "variable A"),
    ({"command": "~/bin/x"}, "INVALID_TEXT"),
    ({**RUN, "args": ["~"]}, "INVALID_TEXT"),
    ({**RUN, "args": [1]}, "must be a string"),
    ({**RUN, "env": {"PLUGIN_ROOT": "x"}}, "RESERVED_NAME"),
    ({}, "command"),
]


@pytest.mark.parametrize(("server", "detail"), CLAUDE_LOST)
def test_a_claude_server_that_pi_cannot_have_is_lost_with_the_reason(
    server: JsonObject, detail: str
) -> None:
    found = read_one(CLAUDE, server)
    assert found.servers == ()
    (loss,) = found.losses
    assert isinstance(loss, Lost | Idle)
    assert loss.subject == ":index"
    assert detail in loss.detail


@pytest.mark.parametrize("server", [[], "x", None])
def test_a_server_that_is_no_object_is_lost(server: Json) -> None:
    assert [type(loss) for loss in read_one(CLAUDE, server).losses] == [Idle]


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
    ({**RUN, "cwd": "/srv"}, "no directory of the plugin"),
    ({**RUN, "cwd": "/"}, "no directory of the plugin"),
    ({**RUN, "cwd": "~"}, "no directory of the plugin"),
    ({**RUN, "cwd": "~/x"}, "no directory of the plugin"),
    ({**RUN, "cwd": "../"}, "no directory of the plugin"),
    ({**RUN, "cwd": "../x"}, "no directory of the plugin"),
    ({**RUN, "cwd": 1}, "cwd"),
    ({"command": "${PLUGIN_ROOT}/x"}, "${"),
    ({**RUN, "args": ["${CLAUDE_PLUGIN_ROOT}"]}, "${"),
    ({**RUN, "disabled_tools": ["x"]}, "'disabled_tools'"),
    ({"url": "https://example.com", "bearer_token_env_var": "T"}, "variable T"),
]


@pytest.mark.parametrize(("server", "detail"), CODEX_LOST)
def test_a_codex_server_that_pi_cannot_have_is_lost_with_the_reason(
    server: JsonObject, detail: str
) -> None:
    found = read_one(CODEX, server)
    assert found.servers == ()
    (loss,) = found.losses
    assert isinstance(loss, Lost | Idle)
    assert detail in loss.detail


def test_pi_gives_a_codex_server_the_variables_that_it_names() -> None:
    """Pi gives each server its whole environment, and Codex only what the file names."""
    native: JsonObject = {"command": "sh", "args": ["-c", "exec x $TOKEN"]}
    assert read_one(CODEX, native).servers == ()
    found = read_one(CODEX, {**native, "env_vars": ["TOKEN"]})
    assert [loss.subject for loss in found.losses] == [":index.env_vars"]
    assert [arg.text for arg in stdio(found).args] == ["-c", "exec x $TOKEN"]


def test_codex_starts_a_command_whatever_its_type_says() -> None:
    assert read_one(CODEX, {**RUN, "type": "local"}) == read_one(CODEX, RUN)


@pytest.mark.parametrize("name", ["CODEX_HOME", "PLUGIN_ROOT", "XCHG_PLUGIN_ROOT"])
def test_pi_gets_no_codex_server_that_names_a_variable_of_one_host(name: str) -> None:
    (loss,) = read_one(CODEX, {**RUN, "env_vars": [name]}).losses
    assert isinstance(loss, Lost)
    assert name in loss.detail


@pytest.mark.parametrize(
    ("host", "name"), [(CLAUDE, "CLAUDE_CODE_X"), (HostName.COPILOT, "COPILOT_X")]
)
def test_pi_passes_no_variable_that_only_the_origin_sets(host: HostName, name: str) -> None:
    assert read_one(host, {**RUN, "env": {name: f"${{{name}}}"}}).servers == ()
    assert read_one(host, {**RUN, "args": [f"printenv ${name}"]}).servers == ()


COPILOT = HostName.COPILOT


@pytest.mark.parametrize("host", [CLAUDE, COPILOT])
def test_pi_passes_a_variable_that_a_server_takes_from_the_environment(host: HostName) -> None:
    found = read_one(host, {"command": "sh", "args": ["a"], "env": {"TOKEN": "${TOKEN}"}})
    assert stdio(found).env.entries == frozenset()
    (left,) = found.losses
    assert isinstance(left, Left)
    assert left.subject == ":index.env.TOKEN"


@pytest.mark.parametrize("value", ["${TOKEN:-d}", "${OTHER}", "x${TOKEN}", "${CLAUDE_PLUGIN_DATA}"])
def test_pi_passes_no_other_text_with_a_variable(value: str) -> None:
    name = "CLAUDE_PLUGIN_DATA" if "DATA" in value else "TOKEN"
    assert read_one(CLAUDE, {**RUN, "env": {name: value}}).servers == ()


@pytest.mark.parametrize(
    ("fields", "directory"),
    [
        ({}, PluginRoot()),
        ({"cwd": "."}, Unstated()),
        ({"cwd": "${PLUGIN_ROOT}"}, PluginRoot()),
        ({"cwd": "$CLAUDE_PLUGIN_ROOT/bin"}, "bin"),
    ],
)
def test_pi_starts_a_copilot_server_in_its_directory(
    fields: JsonObject, directory: PluginRoot | Unstated | str
) -> None:
    """Without `cwd`, Copilot starts a server in the plugin and not in the session."""
    found = read_one(COPILOT, {**RUN, **fields})
    assert found.losses == ()
    match stdio(found).cwd:
        case Inside(path=path):
            assert path.text == directory
        case PluginRoot() | Unstated() as cwd:
            assert cwd == directory


@pytest.mark.parametrize("root", ["$PLUGIN_ROOT", "${COPILOT_PLUGIN_ROOT}", "$CLAUDE_PLUGIN_ROOT"])
def test_each_root_variable_of_copilot_becomes_the_neutral_one(root: str) -> None:
    found = read_one(COPILOT, {"command": f"{root}/x", "args": [f"--at={root}"]})
    assert found.losses == ()
    assert stdio(found).command.text == f"{ROOT}/x"
    assert [arg.text for arg in stdio(found).args] == [f"--at={ROOT}"]


@pytest.mark.parametrize(
    ("server", "detail"),
    [
        ({**RUN, "args": ["$TOKEN"]}, "variable TOKEN"),
        ({**RUN, "env": {"A": "${B}"}}, "variable B"),
        ({**RUN, "args": ["printenv COPILOT_PLUGIN_ROOT"]}, "COPILOT_PLUGIN_ROOT"),
        ({**RUN, "disabled": True}, "off"),
        ({**RUN, "cwd": "/srv"}, "no directory of the plugin"),
        ({**RUN, "tools": ["a"]}, "'tools'"),
        ({"type": "sse", "url": "https://example.com/sse"}, "sse"),
        ({"command": ""}, "command is empty"),
    ],
)
def test_a_copilot_server_that_pi_cannot_have_is_lost_with_the_reason(
    server: JsonObject, detail: str
) -> None:
    found = read_one(COPILOT, server)
    assert found.servers == ()
    (loss,) = found.losses
    assert isinstance(loss, Lost | Idle)
    assert detail in loss.detail


def test_a_copilot_server_runs_without_a_field_that_says_nothing_of_it() -> None:
    found = read_one(COPILOT, {**RUN, "tools": ["*"], "timeout": 5})
    assert len(found.servers) == 1
    assert [loss.subject for loss in found.losses] == [":index.timeout", ":index.tools"]


def test_an_object_that_copilot_takes_for_an_entry_has_one_finding() -> None:
    found = read(COPILOT, dumps({"a": RUN, "note": {"k": 1}, "text": "x"}))
    assert isinstance(found, Read)
    assert sorted(loss.subject for loss in found.losses) == [".text", ":a", ":note"]


def test_one_wrong_entry_takes_each_server_of_a_copilot_file() -> None:
    found = read(COPILOT, dumps({"mcpServers": {"a": RUN, "b": {"command": 5}}}))
    assert isinstance(found, Read)
    assert found.servers == ()
    assert [loss.subject for loss in found.losses] == [":a", ":b"]


def test_pi_enters_the_directory_that_a_shell_enters_for_claude() -> None:
    """A conversion from Codex or Copilot to Claude writes this command."""
    enter = 'cd "$CLAUDE_PLUGIN_ROOT"/bin && exec "$0" "$@"'
    found = read_one(CLAUDE, {"command": "sh", "args": ["-c", enter, "./x", "a"]})
    server = stdio(found)
    assert (server.command.text, [arg.text for arg in server.args]) == ("./x", ["a"])
    assert isinstance(server.cwd, Inside)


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


def test_a_lost_server_of_another_file_takes_its_name_too() -> None:
    """The origin can start that one, so Pi does not start the other one."""
    sse: JsonObject = {"type": "sse", "url": "https://example.com"}
    first = read(CLAUDE, dumps({"x": sse}))
    second = read(CLAUDE, dumps({"x": RUN, "y": RUN}))
    assert isinstance(first, Read)
    assert isinstance(second, Read)
    found = distinct({"a": first, "b": second})
    assert found["a"] == first
    assert [server.name.text for server in found["b"].servers] == ["y"]


SERVERS: JsonObject = {
    "plain": {"command": "index", "args": ["$1", "$HOME"], "env": {"A": "!x"}},
    "rooted": {"command": "${PLUGIN_ROOT}/bin/x", "args": [], "env": {"A": "${PLUGIN_ROOT}"}},
    "inside": {"command": "./x", "args": [], "env": {}, "cwd": "${PLUGIN_ROOT}/bin"},
    "at-root": {"command": "./x", "args": [], "env": {}, "cwd": "${PLUGIN_ROOT}"},
    "web": {"type": "http", "url": "https://example.com/mcp", "headers": {"A": "1"}},
}


def of_pi() -> Read:
    found = read(HostName.PI, dumps({"mcpServers": SERVERS}))
    assert isinstance(found, Read)
    assert found.losses == ()
    return found


def test_claude_gets_the_servers_of_pi_that_need_no_directory() -> None:
    written = write(HostName.CLAUDE, of_pi().servers)
    assert load(written.data, "x") == {
        "mcpServers": {
            "plain": SERVERS["plain"],
            "rooted": {
                "command": "${CLAUDE_PLUGIN_ROOT}/bin/x",
                "args": [],
                "env": {"A": "${CLAUDE_PLUGIN_ROOT}"},
            },
            "web": SERVERS["web"],
        }
    }
    assert [loss.subject for loss in written.losses] == [":inside", ":at-root"]


def test_codex_gets_the_servers_of_pi_that_need_no_root_in_a_text() -> None:
    written = write(HostName.CODEX, of_pi().servers)
    base: JsonObject = {"command": "./x", "args": [], "env": {}}
    assert load(written.data, "x") == {
        "mcpServers": {
            "plain": SERVERS["plain"],
            "inside": {**base, "cwd": "./bin"},
            "at-root": {**base, "cwd": "."},
            "web": {"url": "https://example.com/mcp", "http_headers": {"A": "1"}},
        }
    }
    assert [loss.subject for loss in written.losses] == [":rooted"]


@pytest.mark.parametrize("host", [HostName.CLAUDE, HostName.CODEX])
def test_a_host_reads_back_the_servers_that_are_written_for_it(
    host: Writable,
) -> None:
    servers = of_pi().servers
    written = write(host, servers)
    lost = {loss.subject.removeprefix(":") for loss in written.losses}
    kept = tuple(server for server in servers if server.name.text not in lost)
    assert read(host, written.data) == Read(kept, ())


@pytest.mark.parametrize(
    ("name", "claude", "codex"),
    [
        ("PLUGIN_ROOT", False, False),
        ("XCHG_PLUGIN_ROOT", False, False),
        ("CLAUDE_PLUGIN_ROOT", True, False),
        ("CLAUDE_PROJECT_DIR", True, False),
        ("PLUGIN_ROOTS", True, False),
        ("PATH", True, True),
    ],
)
def test_a_server_that_needs_a_variable_of_pi_is_lost(
    name: str, *, claude: bool, codex: bool
) -> None:
    server: JsonObject = {"command": "sh", "args": ["-c", f"exec ${name}/x"], "env": {}}
    found = read(HostName.PI, dumps({"index": server}))
    assert isinstance(found, Read)
    assert (write(HostName.CLAUDE, found.servers).losses == ()) is claude
    assert (write(HostName.CODEX, found.servers).losses == ()) is codex


def shell(name: str, env: JsonObject) -> bytes:
    return dumps({"index": {"command": "sh", "args": ["-c", f"exec x ${name}"], "env": env}})


@pytest.mark.parametrize(
    ("host", "name", "same"),
    [
        (HostName.CLAUDE, "CLAUDE_PLUGIN_ROOT", True),
        (HostName.CLAUDE, "CLAUDE_PROJECT_DIR", True),
        (HostName.CLAUDE, "CLAUDE_PLUGIN_DATA", False),
        (HostName.CLAUDE, "CLAUDE_PLUGIN_OPTION_TOKEN", False),
        (HostName.CLAUDE, "PLUGIN_ROOT", False),
        (HostName.CLAUDE, "API_TOKEN", True),
        (HostName.CODEX, "CLAUDE_PLUGIN_ROOT", False),
        (HostName.CODEX, "PLUGIN_ROOT", False),
        (HostName.CODEX, "API_TOKEN", False),
        (HostName.CODEX, "HOME", True),
    ],
)
def test_a_server_whose_text_names_a_variable_that_only_one_host_sets_is_lost(
    host: HostName, name: str, *, same: bool
) -> None:
    found = read(host, shell(name, {}))
    assert isinstance(found, Read)
    assert (len(found.servers) == 1) is same


@pytest.mark.parametrize(
    ("host", "text"),
    [
        (HostName.CLAUDE, "$(printenv CLAUDE_PLUGIN_DATA)"),
        (HostName.CODEX, "process.env.PLUGIN_ROOT"),
    ],
)
def test_a_variable_of_a_plugin_counts_without_a_dollar_sign(host: HostName, text: str) -> None:
    found = read(host, dumps({"index": {"command": "sh", "args": ["-c", text]}}))
    assert isinstance(found, Read)
    assert found.servers == ()
    plain = read(host, dumps({"index": {"command": "sh", "args": ["MY_PLUGIN_ROOT_X"]}}))
    assert isinstance(plain, Read)
    assert len(plain.servers) == 1


def test_names_beside_a_null_are_servers_of_codex_that_pi_does_not_get() -> None:
    data = dumps({"mcpServers": None, "x": {"command": "x"}})
    found = read(HostName.CODEX, data)
    assert isinstance(found, NoServers)
    assert "must be an object" in found.detail
    assert not states_none(data)


@pytest.mark.parametrize("host", [HostName.CLAUDE, HostName.CODEX])
def test_a_server_can_name_a_variable_of_its_own_environment(host: HostName) -> None:
    found = read(host, shell("API_TOKEN", {"API_TOKEN": "stated"}))
    assert isinstance(found, Read)
    assert len(found.servers) == 1


def test_codex_gets_no_server_that_needs_a_variable_of_the_session() -> None:
    found = read(HostName.PI, shell("API_TOKEN", {}))
    assert isinstance(found, Read)
    (lost,) = write(HostName.CODEX, found.servers).losses
    assert "API_TOKEN" in lost.detail
    assert write(HostName.CLAUDE, found.servers).losses == ()


@pytest.mark.parametrize("host", [HostName.CLAUDE, HostName.CODEX])
def test_a_variable_in_a_header_is_plain_text(host: Writable) -> None:
    server: JsonObject = {"type": "http", "url": "http://h/", "headers": {"A": "$PLUGIN_ROOT"}}
    found = read(HostName.PI, dumps({"index": server}))
    assert isinstance(found, Read)
    assert write(host, found.servers).losses == ()


def test_a_server_that_is_lost_has_no_finding_for_a_field_of_it() -> None:
    server: JsonObject = {"command": "x", "cwd": "bin"}
    found = read(HostName.CLAUDE, dumps({"a-b": server, "a_b": server}))
    assert isinstance(found, Read)
    subjects = [":a-b", ":a_b"]
    assert [loss.subject for loss in distinct({"f": found})["f"].losses] == subjects
    assert [
        loss.subject for loss in replaced(found, [("m", dumps({"a-b": RUN, "a_b": RUN}))]).losses
    ] == subjects
    assert [loss.subject for loss in replaced(found, [("g", None)]).losses] == subjects


def test_a_lost_server_keeps_its_finding_beside_one_whose_name_starts_it() -> None:
    found = read(HostName.CLAUDE, dumps({"index": {"command": "x"}, "index.old": {"command": "y"}}))
    assert isinstance(found, Read)
    left = replaced(found, [("m", dumps({"index": RUN}))])
    assert [loss.subject for loss in left.losses] == [":index.old", ":index"]


def test_a_field_that_is_lost_is_no_server_that_another_one_replaces() -> None:
    found = read(HostName.CLAUDE, dumps({"x": {"command": "x", "cwd": "bin"}}))
    assert isinstance(found, Read)
    assert replaced(found, [("m", dumps({"x.cwd": RUN}))]) == found


def test_a_source_of_the_claude_manifest_replaces_a_server() -> None:
    """A server that was lost already does not take the name from the one that Claude starts."""
    variable: JsonObject = {"command": "x", "env": {"A": "${TOKEN}"}}
    default = read(CLAUDE, dumps({"a": RUN, "b": RUN, "c": RUN, "d": variable}))
    named = dumps({"mcpServers": {"b": RUN, "d": RUN}})
    other = read(CLAUDE, named)
    assert isinstance(default, Read)
    assert isinstance(other, Read)
    left = replaced(default, [("n.json", named), ("m", dumps({"c": RUN}))])
    assert [server.name.text for server in left.servers] == ["a"]
    assert {loss.subject for loss in left.losses if isinstance(loss, Idle)} == {
        ":b",
        ":c",
        ":d",
    }
    both = distinct({".mcp.json": left, "n.json": other})
    assert both == {".mcp.json": left, "n.json": other}


IDLE: list[Json] = [
    {"url": "https://example.com/mcp"},
    {"type": "local", "command": "x"},
    {"command": ""},
    {},
    5,
]


@pytest.mark.parametrize("kind", ["ws", "sse-ide", "ws-ide", "sdk", "claudeai-proxy"])
def test_a_transport_of_claude_that_xchg_does_not_model_takes_its_name(kind: str) -> None:
    """Claude 2.1.358 then starts no server of `.mcp.json` with the name."""
    named = dumps({"mcpServers": {"index": {"type": kind, "url": "ws://127.0.0.1:9/x"}}})
    assert replaced(read_one(CLAUDE, RUN), [("n.json", named)]).servers == ()


@pytest.mark.parametrize("idle", IDLE)
def test_a_server_that_claude_cannot_start_takes_no_name(idle: Json) -> None:
    """Claude then starts the one of `.mcp.json`, whether a file or the manifest states the other."""
    default = read_one(CLAUDE, RUN)
    named = dumps({"mcpServers": {"index": idle}})
    assert replaced(default, [("n.json", named)]) == default
    other = read(CLAUDE, named)
    assert isinstance(other, Read)
    kept = distinct({".mcp.json": default, "n.json": other})
    assert kept[".mcp.json"] == default


@pytest.mark.parametrize("data", [None, b"{", b'{"x": {}, "x": {}}', b"[]"])
def test_a_source_that_xchg_cannot_read_puts_every_server_in_doubt(data: bytes | None) -> None:
    default = read_one(CLAUDE, RUN)
    left = replaced(default, [("n.json", data)])
    assert left.servers == ()
    assert [type(loss) for loss in left.losses] == [Lost]


@pytest.mark.parametrize(
    ("data", "none"),
    [(b"{}", True), (b'{"mcpServers": {}}', True), (dumps({"x": RUN}), False), (b"{", False)],
)
def test_a_file_without_a_server_starts_none(data: bytes, *, none: bool) -> None:
    assert states_none(data) is none
