"""How one host states the MCP servers of another, in the forms that the hosts started.

The runs are in `docs/evaluation.md`, in "MCP servers".
"""

import pytest

from xchg.hostservers import (
    Entry,
    LeftOut,
    NoServerFile,
    ServerFile,
    Unstarted,
    Written,
    passes,
    read,
    write,
)
from xchg.jsonvalue import Json, JsonObject, dumps
from xchg.nativehooks import HookHost

CLAUDE, CODEX, COPILOT = HookHost
ENTER = 'cd "$CLAUDE_PLUGIN_ROOT" && exec "$0" "$@"'


def servers(origin: HookHost, entries: JsonObject) -> tuple[Entry, ...]:
    found = read(origin, dumps({"mcpServers": entries}), ".mcp.json")
    assert isinstance(found, ServerFile)
    return found.servers


def outcome(origin: HookHost, target: HookHost, entry: Json) -> Written | LeftOut:
    (server,) = servers(origin, {"s": entry})
    return write(origin, target, server)


def written(origin: HookHost, target: HookHost, entry: JsonObject) -> Written:
    found = outcome(origin, target, entry)
    assert isinstance(found, Written), found
    return found


EXACT: dict[str, tuple[HookHost, JsonObject, HookHost, JsonObject]] = {
    "a program of the plugin, to Copilot": (
        CLAUDE,
        {"command": "${CLAUDE_PLUGIN_ROOT}/bin/s", "args": ["--at=${CLAUDE_PLUGIN_ROOT}"]},
        COPILOT,
        {"command": "${PLUGIN_ROOT}/bin/s", "args": ["--at=${PLUGIN_ROOT}"], "cwd": "."},
    ),
    "the session's directory, to Codex": (
        CLAUDE,
        {"type": "stdio", "command": "npx", "args": ["-y", "s", "."]},
        CODEX,
        {"command": "npx", "args": ["-y", "s", "."]},
    ),
    "the session's directory of Codex, to Copilot": (
        CODEX,
        {"command": "npx", "args": ["s"]},
        COPILOT,
        {"command": "npx", "args": ["s"], "cwd": "."},
    ),
    "the session's directory of Copilot, to Claude": (
        COPILOT,
        {"type": "local", "command": "npx", "cwd": "."},
        CLAUDE,
        {"command": "npx"},
    ),
    "a directory of the plugin, to Copilot": (
        CODEX,
        {"command": "./s", "cwd": "./bin"},
        COPILOT,
        {"command": "./s", "cwd": "${PLUGIN_ROOT}/bin"},
    ),
    "the directory of the plugin, to Copilot": (
        CODEX,
        {"command": "./bin/s", "cwd": "."},
        COPILOT,
        {"command": "./bin/s"},
    ),
    "the directory of the plugin, to Codex": (
        COPILOT,
        {"command": "$PLUGIN_ROOT/bin/s", "args": ["x"]},
        CODEX,
        {"command": "./bin/s", "args": ["x"], "cwd": "."},
    ),
    "a variable without braces that the server names": (
        COPILOT,
        {"command": "s", "env": {"TOKEN": "$TOKEN"}, "cwd": "."},
        CODEX,
        {"command": "s", "env_vars": ["TOKEN"]},
    ),
    "the variables that a shell of the server reads, to Codex": (
        CLAUDE,
        {
            "command": "sh",
            "args": ["-c", 's "$TOKEN" "$MODE" "$HOME" "$1"', "$URL", "$TOKEN"],
            "env": {"MODE": "fast", "KEY": "${KEY}"},
        },
        CODEX,
        {
            "command": "sh",
            "args": ["-c", 's "$TOKEN" "$MODE" "$HOME" "$1"', "$URL", "$TOKEN"],
            "env": {"MODE": "fast"},
            "env_vars": ["KEY", "TOKEN", "URL"],
        },
    ),
    "the directory of the plugin, to Claude": (
        CODEX,
        {"command": "./bin/s", "args": ["-v"], "cwd": "."},
        CLAUDE,
        {"command": "sh", "args": ["-c", ENTER, "./bin/s", "-v"]},
    ),
    "a directory with a space, to Claude": (
        CODEX,
        {"command": "./s", "cwd": "my bin"},
        CLAUDE,
        {
            "command": "sh",
            "args": ["-c", 'cd "$CLAUDE_PLUGIN_ROOT"/\'my bin\' && exec "$0" "$@"', "./s"],
        },
    ),
    "the directory of the plugin, back from Claude": (
        CLAUDE,
        {"command": "sh", "args": ["-c", ENTER, "./bin/s", "-v"]},
        CODEX,
        {"command": "./bin/s", "args": ["-v"], "cwd": "."},
    ),
    "a variable that the server names": (
        CLAUDE,
        {"command": "s", "env": {"TOKEN": "${TOKEN}", "MODE": "fast"}},
        CODEX,
        {"command": "s", "env": {"MODE": "fast"}, "env_vars": ["TOKEN"]},
    ),
    "a variable that Claude passes without a name": (
        CODEX,
        {"command": "s", "env_vars": ["TOKEN"]},
        CLAUDE,
        {"command": "s"},
    ),
    "a default": (
        CLAUDE,
        {"command": "s", "args": ["${LEVEL:-low}"]},
        COPILOT,
        {"command": "s", "args": ["${LEVEL:-low}"], "cwd": "."},
    ),
    "headers, to Codex": (
        CLAUDE,
        {
            "type": "http",
            "url": "https://a.example/mcp",
            "headers": {"X-A": "a", "X-B": "${B}", "authorization": "Bearer ${TOKEN}"},
        },
        CODEX,
        {
            "url": "https://a.example/mcp",
            "http_headers": {"X-A": "a"},
            "env_http_headers": {"X-B": "B"},
            "bearer_token_env_var": "TOKEN",
        },
    ),
    "events, to Copilot": (
        CLAUDE,
        {"type": "sse", "url": "https://${HOST}/sse"},
        COPILOT,
        {"type": "sse", "url": "https://${HOST}/sse"},
    ),
    "a server that is off, to Codex": (
        COPILOT,
        {"command": "s", "cwd": ".", "disabled": True},
        CODEX,
        {"command": "s", "enabled": False},
    ),
    "a server that is off, to Copilot": (
        CODEX,
        {"command": "s", "enabled": False},
        COPILOT,
        {"command": "s", "cwd": ".", "disabled": True},
    ),
}


@pytest.mark.parametrize("name", EXACT)
def test_a_server_runs_the_same_on_the_other_host(name: str) -> None:
    origin, entry, target, expected = EXACT[name]
    assert written(origin, target, entry) == Written(expected, (), ())


@pytest.mark.parametrize(
    ("cwd", "entry"),
    [
        ("${PLUGIN_ROOT}", {"args": ["./x"], "cwd": "."}),
        ("${PLUGIN_ROOT}/a/b", {"args": ["../../x"], "cwd": "./a/b"}),
    ],
)
def test_codex_gets_a_path_from_where_the_server_starts(cwd: str, entry: JsonObject) -> None:
    source: JsonObject = {"command": "./s", "args": ["${PLUGIN_ROOT}/x"], "cwd": cwd}
    found = written(COPILOT, CODEX, source)
    assert found.entry == {"command": "./s", **entry}
    (change,) = found.changed
    assert "is now relative" in change


def test_an_unset_header_of_codex_becomes_a_text() -> None:
    entry: JsonObject = {
        "url": "https://a.example/mcp",
        "http_headers": {"X-A": "a"},
        "env_http_headers": {"X-B": "B"},
        "bearer_token_env_var": "TOKEN",
    }
    found = written(CODEX, CLAUDE, entry)
    assert found.entry == {
        "type": "http",
        "url": "https://a.example/mcp",
        "headers": {"X-A": "a", "X-B": "${B}", "Authorization": "Bearer ${TOKEN}"},
    }
    header, bearer = found.changed
    assert "sends the text ${B}, and Codex sends no such header" in header
    assert "sends the text ${TOKEN}, and Codex does not open the server" in bearer


def test_codex_starts_a_program_of_a_claude_plugin_in_the_plugin() -> None:
    entry: JsonObject = {
        "command": "${CLAUDE_PLUGIN_ROOT}/bin/s",
        "args": ["--stdio"],
        "env": {"DATA": "${CLAUDE_PLUGIN_ROOT}/data"},
    }
    found = written(CLAUDE, CODEX, entry)
    assert found.entry == {
        "command": "./bin/s",
        "args": ["--stdio"],
        "env": {"DATA": "./data"},
        "cwd": ".",
    }
    assert found.lost == ()
    moved, relative = found.changed
    assert "The server starts in the directory of the plugin" in moved
    assert "is now relative" in relative


LOST: dict[str, tuple[HookHost, HookHost, JsonObject, JsonObject, str]] = {
    "a variable of another name": (
        CLAUDE,
        CODEX,
        {"command": "s", "env": {"A": "${B}"}},
        {"command": "s"},
        "env A",
    ),
    "a default in a variable": (
        CLAUDE,
        CODEX,
        {"command": "s", "env": {"A": "${A:-1}"}},
        {"command": "s"},
        "env A",
    ),
    "a header with a variable inside": (
        CLAUDE,
        CODEX,
        {"type": "http", "url": "https://a.example", "headers": {"X": "a ${B}"}},
        {"url": "https://a.example"},
        "header X",
    ),
    "a variable that only Claude sets, in the environment": (
        CLAUDE,
        CODEX,
        {"command": "s", "env": {"CLAUDE_PROJECT_DIR": "${CLAUDE_PROJECT_DIR}"}},
        {"command": "s"},
        "only Claude sets CLAUDE_PROJECT_DIR",
    ),
    "a variable that only Claude sets, in a header": (
        CLAUDE,
        CODEX,
        {"type": "http", "url": "https://a.example", "headers": {"X": "${CLAUDE_PROJECT_DIR}"}},
        {"url": "https://a.example"},
        "only Claude sets CLAUDE_PROJECT_DIR",
    ),
    "a variable that only Codex sets": (
        CODEX,
        CLAUDE,
        {"command": "s", "env_vars": ["CODEX_HOME"]},
        {"command": "s"},
        "only Codex sets CODEX_HOME",
    ),
    "a variable that only Claude sets, as the text of a header": (
        CLAUDE,
        COPILOT,
        {"type": "http", "url": "https://a.example", "headers": {"X": "$CLAUDE_CODE_X"}},
        {"type": "http", "url": "https://a.example"},
        "only Claude sets CLAUDE_CODE_X",
    ),
    "the URL beside a command": (
        CLAUDE,
        COPILOT,
        {"command": "s", "url": "https://a.example"},
        {"command": "s", "cwd": "."},
        "the field url",
    ),
    "a field that xchg does not model": (
        CODEX,
        CLAUDE,
        {"command": "s", "enabled_tools": ["a"]},
        {"command": "s"},
        "enabled_tools",
    ),
}


@pytest.mark.parametrize("name", LOST)
def test_a_part_that_the_target_cannot_state_is_named(name: str) -> None:
    origin, target, entry, expected, part = LOST[name]
    found = written(origin, target, entry)
    assert found.entry == expected
    (lost,) = found.lost
    assert part in lost


OUT: dict[str, tuple[HookHost, HookHost, Json, str]] = {
    "a variable of Claude that its environment states too": (
        CLAUDE,
        CODEX,
        {
            "command": "sh",
            "args": ["-c", "cd $CLAUDE_PROJECT_DIR"],
            "env": {"CLAUDE_PROJECT_DIR": "${CLAUDE_PROJECT_DIR}"},
        },
        "only Claude sets CLAUDE_PROJECT_DIR",
    ),
    "a directory of the user": (CODEX, CLAUDE, {"command": "s", "cwd": "~/x"}, "cwd ~/x"),
    "a transport of Claude that xchg does not model": (
        CLAUDE,
        COPILOT,
        {"type": "ws", "url": "wss://a.example"},
        "'ws'",
    ),
    "a variable in an argument": (CLAUDE, CODEX, {"command": "s", "args": ["${HOME}"]}, "HOME"),
    "a variable in a URL": (CLAUDE, CODEX, {"type": "http", "url": "https://${H}"}, "${H}"),
    "the root in a name": (
        CLAUDE,
        CODEX,
        {"command": "s", "args": ["${CLAUDE_PLUGIN_ROOT}-data"]},
        "directory of the plugin",
    ),
    "the root in a file URL": (
        CLAUDE,
        CODEX,
        {"command": "s", "args": ["file://${CLAUDE_PLUGIN_ROOT}/a"]},
        "directory of the plugin",
    ),
    "the variable of Claude in a shell": (
        CLAUDE,
        CODEX,
        {"command": "sh", "args": ["-c", "$CLAUDE_PLUGIN_ROOT/bin/s"]},
        "CLAUDE_PLUGIN_ROOT",
    ),
    "the project of Claude": (
        CLAUDE,
        COPILOT,
        {"command": "s", "args": ["${CLAUDE_PROJECT_DIR}"]},
        "CLAUDE_PROJECT_DIR",
    ),
    "events": (CLAUDE, CODEX, {"type": "sse", "url": "https://a.example"}, "sse"),
    "a name that Codex refuses": (CLAUDE, CODEX, {"command": "s"}, "name"),
    "off, for Claude": (CODEX, CLAUDE, {"command": "s", "enabled": False}, "off"),
    "a URL that Claude does not open": (CLAUDE, COPILOT, {"url": "https://a.example"}, "type"),
    "a number in the environment": (CLAUDE, CODEX, {"command": "s", "env": {"A": 1}}, "env.A"),
    "a directory outside the plugin": (CODEX, CLAUDE, {"command": "s", "cwd": "../x"}, "cwd"),
    "a default with a variable": (
        COPILOT,
        CLAUDE,
        {"command": "s", "args": ["${DATA:-$PLUGIN_ROOT/data}"]},
        "default",
    ),
    "a name that Codex does not start": (CODEX, CLAUDE, {"command": "s"}, "name"),
    "a switch of Codex that is a text": (
        CODEX,
        CLAUDE,
        {"command": "s", "enabled": "false"},
        "enabled",
    ),
    "a switch of Copilot that is a text": (
        COPILOT,
        CODEX,
        {"command": "s", "disabled": "true"},
        "disabled",
    ),
    "a command and a URL of Codex": (
        CODEX,
        CLAUDE,
        {"command": "s", "url": "https://a.example"},
        "a command and a URL",
    ),
    "a header in two cases": (
        CLAUDE,
        CODEX,
        {"type": "http", "url": "https://a", "headers": {"a": "1", "A": "2"}},
        "twice",
    ),
    "a header in two fields": (
        CODEX,
        CLAUDE,
        {"url": "https://a", "http_headers": {"Authorization": "1"}, "bearer_token_env_var": "T"},
        "twice",
    ),
    "a variable as the name of a directory, for Copilot": (
        CODEX,
        COPILOT,
        {"command": "s", "cwd": "${HOME}"},
        "${HOME}",
    ),
    "a variable as the name of a directory, for Claude": (
        CODEX,
        CLAUDE,
        {"command": "s", "cwd": "a/${HOME}"},
        "${HOME}",
    ),
    "no server": (CLAUDE, CODEX, True, "object"),
    "no command": (CODEX, CLAUDE, {"args": []}, "command"),
}


@pytest.mark.parametrize("name", OUT)
def test_a_server_that_cannot_run_as_written_stays_out(name: str) -> None:
    origin, target, entry, reason = OUT[name]
    label = "a b" if name.startswith("a name") else "s"
    (server,) = servers(origin, {label: entry})
    found = write(origin, target, server)
    assert isinstance(found, LeftOut), found
    assert reason in found.reason


@pytest.mark.parametrize(
    ("origin", "target", "text", "name"),
    [(CLAUDE, COPILOT, "echo $X", "$X"), (CODEX, CLAUDE, "echo ${X}", "${X}")],
)
def test_text_that_only_the_target_expands_is_named(
    origin: HookHost, target: HookHost, text: str, name: str
) -> None:
    found = written(origin, target, {"command": "sh", "args": ["-c", text]})
    assert found.entry["args"] == ["-c", text]
    (change,) = found.changed
    assert name in change


def test_an_unset_variable_without_braces_is_another_text_on_claude() -> None:
    entry: JsonObject = {"command": "awk", "args": ["{print $NF}"], "cwd": "."}
    found = written(COPILOT, CLAUDE, entry)
    assert found.entry == {"command": "awk", "args": ["{print ${NF}}"]}
    (change,) = found.changed
    assert "$NF is now ${NF}" in change


@pytest.mark.parametrize("name", ["a.b", "a/b", "a:b", "a@b", "-x", "_y"])
def test_codex_takes_these_names(name: str) -> None:
    (server,) = servers(CLAUDE, {name: {"command": "s"}})
    assert isinstance(write(CLAUDE, CODEX, server), Written)


def test_another_object_stops_a_copilot_file_without_the_field() -> None:
    data = dumps({"a": {"command": "a"}, "b": {"type": "local"}})
    found = read(COPILOT, data, "x")
    assert isinstance(found, ServerFile)
    assert [type(server) for server in found.servers] == [Unstarted, Unstarted]
    assert read(COPILOT, dumps({"hooks": {}}), "x") == ServerFile((), frozenset())


def test_one_bad_server_stops_every_server_of_a_copilot_file() -> None:
    entries: JsonObject = {"a": {"command": "a"}, "b": {"command": "b", "env": {"N": 1}}}
    found = [write(COPILOT, CLAUDE, server) for server in servers(COPILOT, entries)]
    assert [type(each) for each in found] == [LeftOut, LeftOut]


def test_a_file_can_name_its_servers_without_a_field() -> None:
    data = dumps({"note": "mine", "s": {"command": "a"}})
    found = read(CLAUDE, data, "x")
    assert isinstance(found, ServerFile)
    assert (found.unwrapped, [server.name for server in found.servers]) == ({"s"}, ["s"])


@pytest.mark.parametrize("data", [b'// a\n{"mcpServers": {}}', b"[]", b'{"mcpServers": []}'])
def test_no_host_reads_another_file(data: bytes) -> None:
    assert isinstance(read(CLAUDE, data, "x"), NoServerFile)


def test_a_variable_that_the_server_loses_is_not_passed_from_the_session() -> None:
    """The session can have another value under that name."""
    entry: JsonObject = {"command": "sh", "args": ["-c", "s $A"], "env": {"A": "x${B}"}}
    found = written(CLAUDE, CODEX, entry)
    assert "env_vars" not in found.entry
    assert len(found.lost) == 1


@pytest.mark.parametrize(
    ("entry", "says"),
    [
        ({"command": "sh", "args": ["-c", "s $T"]}, False),
        ({"command": "sh", "args": ["-c", "s $T"], "env": {"T": "${T}"}}, True),
    ],
    ids=["the shell reads it", "env has it"],
)
def test_only_an_unset_variable_of_env_leaves_its_text(entry: Json, *, says: bool) -> None:
    given = servers(CLAUDE, {"s": entry})
    found = write(CLAUDE, CODEX, given[0])
    assert isinstance(found, Written)
    assert found.entry["env_vars"] == ["T"]
    text = "; ".join(passes(CLAUDE, CODEX, given, {"s": found.entry}))
    assert ("env_vars is not set" in text) is says


def test_a_variable_that_codex_sets_itself_is_not_passed() -> None:
    found = written(CLAUDE, CODEX, {"command": "sh", "args": ["-c", "s $CODEX_HOME"]})
    assert "env_vars" not in found.entry


def test_only_codex_needs_the_names_of_the_variables() -> None:
    found = written(
        CLAUDE, COPILOT, {"command": "sh", "args": ["-c", "s $T"], "env": {"A": "${A}"}}
    )
    assert "env_vars" not in found.entry
