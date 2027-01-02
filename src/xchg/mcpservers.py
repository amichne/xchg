"""The one reading and writing of a host's MCP file: which servers the host starts, and what another
host can have of each.

docs/evaluation.md has the runs behind each rule, under "MCP servers between Claude, Codex,
and Pi". A server that
xchg cannot give to the target as the origin starts it is lost, with the reason, and the others stay.
Between the two hosts it has the form in which Pi gets it, so a limit of that form holds for each
target.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Literal

from xchg import piextension
from xchg.discovery import COPILOT_MCP, CopilotManifest, HostName, copilot_manifest
from xchg.hookbinding import NEUTRAL_NAME, VARIABLE
from xchg.jsonvalue import Json, JsonObject, Rejected, dumps, load, obj
from xchg.piextension import (
    DirectoryType,
    Http,
    Inside,
    McpServer,
    PluginRoot,
    Refusal,
    Stdio,
    Transport,
    Unstated,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

OUTER = "mcpServers"
"""The name that holds the servers. Claude and Codex also read a file that is only the servers."""
_NEUTRAL = "${" + NEUTRAL_NAME + "}"
_PI_ROOT = "${PLUGIN_ROOT}"
"""The directory of the plugin in the file of a Pi package."""
_TEMPLATE = "${"

type Writable = Literal[HostName.CLAUDE, HostName.CODEX, HostName.COPILOT]
"""The hosts that start the servers of an MCP file in a plugin."""

type Started = Literal[HostName.CLAUDE, HostName.CODEX, HostName.COPILOT, HostName.PI]
"""The hosts on which a server of a plugin runs, from a file or from the extension."""

_SHOWN: Mapping[Started, str] = {
    HostName.CLAUDE: "Claude",
    HostName.CODEX: "Codex",
    HostName.COPILOT: "Copilot",
    HostName.PI: "Pi",
}

_VARIABLE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")
_NAMED = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-[^{}]*)?\}")
"""`${NAME}` or `${NAME:-text}`, in place of which Claude and the extension on Pi put a value."""
_WHOLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^{}]*))?\}")
"""A value that is only a variable, which Codex takes by its name."""
_BEARER = "Bearer "
_PROJECT = "${CLAUDE_PROJECT_DIR}"
"""The directory of the session. With a text after `:-` Claude takes that text, and Pi would not."""


@dataclass(frozen=True, slots=True)
class Left:
    """A value that the target does not get. The server starts without it, as on the origin."""

    subject: str
    """Where in the file it is, such as `:index.cwd`."""
    detail: str


@dataclass(frozen=True, slots=True)
class Lost:
    """A server that the target does not get."""

    subject: str
    detail: str


@dataclass(frozen=True, slots=True)
class Replaced:
    """A server that the origin does not start, because another one has its name."""

    subject: str
    detail: str


@dataclass(frozen=True, slots=True)
class Read:
    """The servers for the target in the order of the file, and what is not among them."""

    servers: tuple[McpServer, ...]
    losses: tuple[Left | Lost | Replaced, ...]


@dataclass(frozen=True, slots=True)
class NoServers:
    """A file of which xchg knows no server."""

    detail: str


class _Absent(Enum):
    """A field that a server does not have, which is not one with the value null."""

    ABSENT = "ABSENT"


@dataclass(frozen=True, slots=True)
class _Fields:
    """What xchg does with the fields of a server of one transport."""

    taken: Mapping[str, str]
    """Each field that a server on Pi has too, with the name of it in the data file."""
    left: frozenset[str]
    """Fields without which the server is the same one: the origin ignores them, or they only limit
    a time or describe."""


@dataclass(frozen=True, slots=True)
class _Dialect:
    stdio_types: tuple[str | _Absent, ...]
    stdio: _Fields
    http: _Fields
    http_types: tuple[str | _Absent, ...]
    """The values of `type` with which the host speaks HTTP to a server at a URL."""
    root: str | None
    """The text that the host replaces with the directory of the plugin, if it replaces one.

    Each dialect also has variables of the user. `_codex` states those of Codex in the same form.
    """


_STDIO_TYPES = (_Absent.ABSENT, "stdio")
_PROCESS = {"command": "command", "args": "args", "env": "env"}
_ADDRESS = {"url": "url", "headers": "headers"}
_CLAUDE_LEFT = frozenset({"cwd", "disabled", "enabled", "timeout", "description"})
_COPILOT_LEFT = frozenset({"enabled", "timeout", "description"})
_CODEX_LEFT = frozenset({"disabled", "startup_timeout_sec", "tool_timeout_sec"})
_CLAUDE = _Dialect(
    _STDIO_TYPES,
    _Fields(_PROCESS, _CLAUDE_LEFT),
    _Fields(_ADDRESS, _CLAUDE_LEFT),
    ("http", "streamable-http"),
    "${CLAUDE_PLUGIN_ROOT}",
)
_CODEX = _Dialect(
    _STDIO_TYPES,
    _Fields({**_PROCESS, "cwd": "cwd"}, _CODEX_LEFT),
    _Fields({"url": "url", "http_headers": "headers"}, _CODEX_LEFT | {"headers"}),
    (_Absent.ABSENT, "http", "streamable-http", "sse"),
    None,
)
_COPILOT = _Dialect(
    (*_STDIO_TYPES, "local"),
    _Fields({**_PROCESS, "cwd": "cwd"}, _COPILOT_LEFT),
    _Fields(_ADDRESS, _COPILOT_LEFT | {"cwd"}),
    (_Absent.ABSENT, "http", "streamable-http"),
    _NEUTRAL,  # `_copilot` has put it in place of the three names of Copilot
)
_PI = _Dialect(
    _STDIO_TYPES,
    _Fields({**_PROCESS, "cwd": "cwd"}, frozenset()),
    _Fields(_ADDRESS, frozenset()),
    ("http",),
    _PI_ROOT,
)


def read(host: HostName, data: bytes, target: Started = HostName.PI) -> Read | NoServers:
    """The servers that a host starts from its file, as far as the target can have them."""
    match host:
        case HostName.CLAUDE:
            return _file(_CLAUDE, data, _claude, target)
        case HostName.CODEX:
            return _file(_CODEX, data, _codex, target)
        case HostName.COPILOT:
            return _file(_COPILOT, data, _copilot, target)
        case HostName.PI:
            return _file(_PI, data, _pi, target)
        case HostName.AMP:
            return NoServers(f"xchg reads no MCP file of {host}")


def distinct(files: Mapping[str, Read]) -> dict[str, Read]:
    """The files of one plugin without the servers that Pi would give one name.

    Which of two the origin starts is unknown, so Pi gets none of them. A lost server of another
    file counts too, because the origin can start that one.
    """
    times = Counter(server.name.namespace for read in files.values() for server in read.servers)
    lost = {path: _lost_names(read) for path, read in files.items()}
    return {
        path: _without(
            _unrepeated(read, times),
            {name for other, names in lost.items() if other != path for name in names},
            "another file of the plugin has a server with this name",
        )
        for path, read in files.items()
    }


def _lost_names(read: Read) -> set[str]:
    return {loss.subject.removeprefix(":") for loss in read.losses if isinstance(loss, Lost)}


def _without(read: Read, names: Collection[str], why: str) -> Read:
    """The servers that have another name. Each other one is lost with this reason."""
    kept = tuple(server for server in read.servers if server.name.text not in names)
    gone = [server for server in read.servers if server.name.text in names]
    return Read(kept, (*_beside(read, gone), *(Lost(f":{s.name.text}", why) for s in gone)))


def _beside(read: Read, gone: Collection[McpServer]) -> tuple[Left | Lost | Replaced, ...]:
    """The losses without those of the fields of the servers that are gone."""
    fields = tuple(f":{server.name.text}." for server in gone)  # no such name has a dot
    return tuple(
        loss
        for loss in read.losses
        if not (isinstance(loss, Left) and loss.subject.startswith(fields))
    )


def replaced(read: Read, by: Mapping[str, bytes | None], inline: Collection[str]) -> Read:
    """What remains of `.mcp.json` of a Claude plugin beside the sources of `mcpServers`.

    Claude 2.1.358 joins them, and for one name it starts the server of `mcpServers`. `by` has each
    named file, or none for one that xchg does not have. A file that xchg cannot read can state any
    name, so each server is then in doubt.
    """
    names = set(inline)
    for path, data in by.items():
        found = None if data is None else _stated_servers(data)
        if found is None:
            why = f"xchg cannot read {path}, which can state a server with this name too"
            return _without(read, {s.name.text for s in read.servers}, why)
        names |= found.keys()
    why = "Claude starts the server with this name that its `mcpServers` field states"
    gone = [server for server in read.servers if server.name.text in names]
    losses = (
        Replaced(loss.subject, why)
        if isinstance(loss, Lost) and loss.subject.removeprefix(":") in names
        else loss
        for loss in _beside(read, gone)
    )
    again = (Replaced(f":{server.name.text}", why) for server in gone)
    return Read(tuple(s for s in read.servers if s.name.text not in names), (*losses, *again))


def states_none(data: bytes) -> bool:
    """Whether no host starts a server from this file."""
    found = _stated_servers(data)
    return found is not None and not found


def is_no_file_of_servers(data: bytes) -> bool:
    """Whether the file is certainly none of which a host starts a server, such as broken JSON."""
    try:
        document = load(data, "the file")
    except Rejected as refused:
        return refused.code == "INVALID_JSON" and not data.startswith(b"\xef\xbb\xbf")
    match document:
        case {"mcpServers": dict()}:
            return False
        case dict():
            return document.keys() == {OUTER}
        case list() | str() | None | bool() | int() | float():
            return True


def _stated_servers(data: bytes) -> JsonObject | None:
    """The servers of a file in either layout, or none when xchg cannot read them."""
    try:
        document = load(data, "the file")
    except Rejected:
        return None
    match document:
        case {"mcpServers": dict() as stated}:
            return stated
        case dict():
            return document
        case list() | str() | None | bool() | int() | float():
            return None


def _unrepeated(read: Read, times: Mapping[str, int]) -> Read:
    again = [server for server in read.servers if times[server.name.namespace] > 1]
    lost = tuple(
        Lost(
            f":{server.name.text}",
            "the plugin has another server whose name Pi takes for the same, because `-` and `_` "
            "are equal there",
        )
        for server in again
    )
    kept = tuple(server for server in read.servers if server not in again)
    return Read(kept, (*_beside(read, again), *lost))


def encode(servers: tuple[McpServer, ...]) -> bytes:
    """The MCP file of a Pi package, which has the servers that the data file states."""
    return dumps({OUTER: {server.name.text: _native(server) for server in servers}})


def _native(server: McpServer) -> JsonObject:
    match server:
        case Stdio(command=command, args=args, env=env, cwd=cwd):
            result: JsonObject = {
                "command": _rooted(command.text),
                "args": [_rooted(arg.text) for arg in args],
                "env": {
                    name: _rooted(value)
                    for name, value in sorted((n.text, v.text) for n, v in env.entries)
                },
            }
            match cwd:
                case Unstated():
                    return result
                case PluginRoot():
                    return {**result, "cwd": _PI_ROOT}
                case Inside(path=path):
                    return {**result, "cwd": f"{_PI_ROOT}/{path.text}"}
        case Http(url=url, headers=headers):
            stated = sorted((n.text, _rooted(v.text)) for n, v in headers.entries)
            return {"type": "http", "url": _rooted(url.text), "headers": dict[str, Json](stated)}


@dataclass(frozen=True, slots=True)
class Written:
    """The MCP file of a host for servers of another one, and the servers that it cannot state."""

    data: bytes
    losses: tuple[Left | Lost | Replaced, ...]


@dataclass(frozen=True, slots=True)
class Route:
    """From which host to which one a server goes."""

    origin: Started
    host: Writable


def rewrite(route: Route, found: Read, data: bytes) -> Written:
    """The file of the origin in the form of another host, with the servers that were read for it.

    A file that equals the written one as JSON keeps its bytes.
    """
    written = write(route.host, found.servers, route.origin)
    gone = {loss.subject for loss in written.losses}
    losses = _beside(found, [s for s in found.servers if f":{s.name.text}" in gone])
    same = not losses and not gone and load(written.data, "it") == load(data, "the file")
    return Written(data if same else written.data, (*losses, *written.losses))


def write(host: Writable, servers: tuple[McpServer, ...], origin: Started = HostName.PI) -> Written:
    """The file with which the host starts each server as the origin does."""
    native: JsonObject = {}
    losses: list[Lost] = []
    for server in servers:
        match _server_of(host, server, origin):
            case _Why(detail=detail):
                losses.append(Lost(f":{server.name.text}", detail))
            case stated:
                native[server.name.text] = stated
    return Written(dumps({OUTER: native}), tuple(losses))


def _server_of(host: Writable, server: McpServer, origin: Started) -> JsonObject | _Why:
    match host:
        case HostName.CLAUDE:
            stated = _claude_server(server)
        case HostName.CODEX:
            stated = _codex_server(server)
        case HostName.COPILOT:
            stated = _copilot_server(server)
    if isinstance(stated, _Why):
        return stated
    short: JsonObject = {key: value for key, value in stated.items() if value not in ([], {})}
    return _unlike(origin, host, stated) or short


def _claude_server(server: McpServer) -> JsonObject | _Why:
    match server:
        case Stdio(cwd=Unstated()):
            return obj(_with_root(_native(server), "${CLAUDE_PLUGIN_ROOT}"), "server")
        case Stdio():
            return _Why(
                "Claude starts each server in the directory of the session, not in its `cwd`"
            )
        case Http():
            return obj(_with_root(_native(server), "${CLAUDE_PLUGIN_ROOT}"), "server")


def _codex_server(server: McpServer) -> JsonObject | _Why:
    match server:
        case Stdio(cwd=cwd):
            stated = _native(server)
            env = _taken(obj(stated["env"], "env"), _own_variable)
            native: JsonObject = {
                "command": stated["command"],
                "args": stated["args"],
                "env": env.texts,
                "env_vars": list[Json](env.variables),
            }
            if _has_dollar_brace(native):
                return _Why(_CODEX_TEXT)
            match cwd:
                case Unstated():
                    return native
                case PluginRoot():
                    return {**native, "cwd": "."}
                case Inside(path=path):
                    return {**native, "cwd": f"./{path.text}"}
        case Http():
            url = _native(server)["url"]
            stated = obj(_native(server)["headers"], "headers")
            tokens = _taken(stated, _token)
            headers = _taken(tokens.texts, _header_variable)
            other = {
                key: text for key, value in stated.items() if (text := _other(key, value, headers))
            }
            rest: JsonObject = {**headers.texts, **other}
            if _has_dollar_brace([url, rest]):
                return _Why(_CODEX_TEXT)
            names = list(tokens.variables.values())
            token: JsonObject = {"bearer_token_env_var": names[0]} if names else {}
            return {
                "url": url,
                "http_headers": rest,
                "env_http_headers": dict[str, Json](headers.variables),
                **token,
            }


def _copilot_server(server: McpServer) -> JsonObject | _Why:
    native = _native(server)
    if _has_bare_name(native):
        return _Why("Copilot puts a variable in place of each $NAME in a text of a server")
    if _any(native, lambda text: _PROJECT in text):
        return _Why("Copilot has no variable for the directory of the session")
    match server:
        case Http():
            if _address(native) is _Fate.TAKEN:
                return native
            return _Why("Copilot reads no URL of this form, and then starts no server of the file")
        case Stdio(cwd=cwd):
            return _in_directory(native, cwd)


def _in_directory(native: JsonObject, cwd: Unstated | PluginRoot | Inside) -> JsonObject:
    match cwd:
        case Unstated():
            return {**native, "cwd": "."}
        case PluginRoot():
            return {key: value for key, value in native.items() if key != "cwd"}
        case Inside():
            return native


def _has_bare_name(value: Json) -> bool:
    """Whether a text has a `$NAME` outside the forms with braces, which each host reads alike."""
    return _any(value, lambda text: _VARIABLE.search(_NAMED.sub(" ", text)) is not None)


def _any(value: Json, test: Callable[[str], bool]) -> bool:
    """Whether a text in the value passes the test."""
    match value:
        case str():
            return test(value)
        case list():
            return any(_any(item, test) for item in value)
        case dict():
            return any(_any(item, test) for item in value.values())
        case None | bool() | int() | float():
            return False


_CODEX_TEXT = (
    "Codex replaces no variable in a text of a server. It takes only a whole header, a bearer token, "
    "or a variable of the same name from its environment"
)


@dataclass(frozen=True, slots=True)
class _Taken:
    """The entries of an object that are texts, and those that Codex takes from its environment."""

    texts: JsonObject
    variables: Mapping[str, str]
    """The name of each such entry, with the name of the variable."""


def _taken(stated: JsonObject, name_of: Callable[[str, Json], str | None]) -> _Taken:
    found = {key: name for key, value in stated.items() if (name := name_of(key, value))}
    return _Taken({key: value for key, value in stated.items() if key not in found}, found)


def _header_variable(_header: str, value: Json) -> str | None:
    """The variable of the user that is the whole value."""
    found = _WHOLE.fullmatch(value) if isinstance(value, str) else None
    return found[1] if found is not None and _is_of_user(found[1]) else None


def _own_variable(name: str, value: Json) -> str | None:
    """The name of an entry of `env` that only passes its own variable on."""
    return name if value in (f"${{{name}}}", f"${{{name}:-}}") and _is_of_user(name) else None


def _token(header: str, value: Json) -> str | None:
    """The variable with the bearer token. Codex starts no server when it has no value."""
    if header.lower() != "authorization" or not isinstance(value, str):
        return None
    found = _WHOLE.fullmatch(value.removeprefix(_BEARER)) if value.startswith(_BEARER) else None
    return found[1] if found is not None and not found[2] and _is_of_user(found[1]) else None


def _other(header: str, value: Json, headers: _Taken) -> str | None:
    """The text that a header has when its variable has no value."""
    found = _WHOLE.fullmatch(value) if isinstance(value, str) else None
    return found[2] if found is not None and header in headers.variables else None


class _Given(Enum):
    """Where the value of a variable in the environment of a server comes from."""

    PLUGIN = "PLUGIN"
    SESSION = "SESSION"
    NOWHERE = "NOWHERE"


_OF_CLAUDE = frozenset({"CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA", "CLAUDE_PROJECT_DIR"})
_OF_PI = frozenset({"XCHG_PLUGIN_ROOT", "PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR"})
_OF_COPILOT = frozenset({"PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT", "COPILOT_PLUGIN_ROOT"})
"""Three names for the directory of the plugin."""
_OF_CODEX = frozenset({"HOME", "PATH", "PWD", "TMPDIR"})
"""All that Codex 0.180.0 gives a server. It has no variable of the plugin."""
_OPTION = "CLAUDE_PLUGIN_OPTION_"
"""The start of the variables that Claude sets for a hook from `userConfig`. A server had no run."""
_PLUGIN_NAME = re.compile(
    rf"(?<!\w)(?<!\$\{{)(?:{'|'.join(sorted(_OF_CLAUDE | _OF_COPILOT | _OF_PI))}|{_OPTION}[A-Za-z0-9_]+)(?!\w)",
    re.ASCII,
)
"""The name of a variable of a plugin. One after `${` is a template, which has its own rule."""


def _given(host: Started, name: str) -> _Given:
    match host:
        case HostName.CODEX:
            return _Given.SESSION if name in _OF_CODEX else _Given.NOWHERE
        case HostName.CLAUDE:
            own = _OF_CLAUDE
        case HostName.COPILOT:
            own = _OF_COPILOT
        case HostName.PI:
            own = _OF_PI
    if name in own or (host is HostName.CLAUDE and name.startswith(_OPTION)):
        return _Given.PLUGIN
    return _Given.NOWHERE if _PLUGIN_NAME.fullmatch(name) else _Given.SESSION


def _is_of_user(name: str) -> bool:
    """Whether the variable is none of a plugin, so that each host has it from the user."""
    return _PLUGIN_NAME.fullmatch(name) is None


def _unlike(origin: Started, target: Started, server: JsonObject) -> _Why | None:
    """Why a shell in the command can get another value on the target than on the origin."""
    env, taken = server.get("env"), server.get("env_vars")
    own = [
        *(env if isinstance(env, dict) else {}),
        *(taken if isinstance(taken, list) else []),
    ]
    for name in _variables([server.get("command"), server.get("args")]):
        if name not in own and _given(origin, name) is not _given(target, name):
            return _Why(
                f"a text of it has {name}, which can be a variable of the environment, and {origin} "
                f"and {target} do not set that alike"
            )
    return None


def _variables(value: Json) -> list[str]:
    match value:
        case str():
            return [*_VARIABLE.findall(value), *_PLUGIN_NAME.findall(value)]
        case list():
            return [name for item in value for name in _variables(item)]
        case dict():
            return _variables(list(value.values()))
        case None | bool() | int() | float():
            return []


def _with_root(value: Json, root: str) -> Json:
    match value:
        case str():
            return value.replace(_PI_ROOT, root)
        case list():
            return [_with_root(item, root) for item in value]
        case dict():
            return {key: _with_root(item, root) for key, item in value.items()}
        case None | bool() | int() | float():
            return value


def _rooted(text: str) -> str:
    return text.replace(_NEUTRAL, _PI_ROOT)


@dataclass(frozen=True, slots=True)
class _Why:
    """Why the target cannot have a server."""

    detail: str


type _Change = Callable[[JsonObject, Started], JsonObject | _Why]
"""What one host alone does with a server: the fields that remain to read, or why the target cannot
have it."""


def _file(dialect: _Dialect, data: bytes, change: _Change, target: Started) -> Read | NoServers:
    try:
        document = load(data, "the file")
    except Rejected as refused:
        return NoServers(f"xchg cannot read it: {refused.message}")
    match document:
        case {"mcpServers": dict() as stated}:
            others = [
                Left(f".{name}", f"no host reads a name beside {OUTER!r} as a server")
                for name in document
                if name != OUTER
            ]
        case dict() if OUTER not in document:
            stated, others = document, list[Left]()
        case _:
            return NoServers(
                f"its {OUTER!r} is no object, and xchg does not read the names beside it"
                if isinstance(document, dict)
                else "it is no object of servers"
            )
    servers: list[McpServer] = []
    losses: list[Left | Lost] = [*others]
    for name, raw in stated.items():
        match _server(dialect, name, raw, change, target):
            case _Why(detail=detail):
                losses.append(Lost(f":{name}", detail))
            case (server, left):
                servers.append(server)
                losses += left
    return Read(tuple(servers), tuple(losses))


def _server(
    dialect: _Dialect, name: str, raw: Json, change: _Change, target: Started
) -> tuple[McpServer, list[Left]] | _Why:
    changed = change(raw, target) if isinstance(raw, dict) else _Why("it is no object")
    if isinstance(changed, _Why):
        return changed
    match _transport(dialect, changed):
        case _Why() as why:
            return why
        case Transport.STDIO as transport:
            stated = _stated(name, changed, dialect.stdio, dialect.root, target)
            base: JsonObject = {"args": [], "env": {}}
        case Transport.HTTP as transport:
            stated = _stated(name, changed, dialect.http, dialect.root, target)
            base = {"headers": {}}
    if isinstance(stated, _Why):
        return stated
    fields, left = stated
    found = piextension.server({**base, **fields, "type": transport.value, "name": name})
    if isinstance(found, Refusal):
        return _Why(f"{found.reason} at {found.at}: {found.detail}")
    return found, left


def _transport(dialect: _Dialect, raw: JsonObject) -> Transport | _Why:
    kind = raw.get("type", _Absent.ABSENT)
    if "command" in raw and kind in dialect.stdio_types:
        return Transport.STDIO
    if "url" in raw and kind in dialect.http_types:
        return Transport.HTTP
    return _Why("its `type`, `command` and `url` state no server that xchg knows")


def _stated(
    name: str, raw: JsonObject, fields: _Fields, root: str | None, target: Started
) -> tuple[JsonObject, list[Left]] | _Why:
    """The fields in the names of the data file, and those that the target does not get."""
    result: JsonObject = {}
    left: list[Left] = []
    for key, value in raw.items():
        if key in fields.taken:
            if _has_template(value, root):
                return _Why(
                    f"{key!r} has a {_TEMPLATE}…}} that {_SHOWN[target]} would not replace as the origin does"
                )
            result[fields.taken[key]] = _neutral(value, root)
        elif key in fields.left:
            left.append(
                Left(f":{name}.{key}", f"{_SHOWN[target]} gets the server without this field")
            )
        elif key != "type":
            return _Why(f"xchg does not know what the field {key!r} does to it")
    return result, left


def _has_template(value: Json, root: str | None) -> bool:
    """Whether a text in the value has a `${` that is neither the directory of the plugin nor a
    variable that the origin and the extension on Pi replace alike."""

    def test(text: str) -> bool:
        return any(_TEMPLATE in _NAMED.sub(_unlike_named, part) for part in _around(text, root))

    return _any(value, test)


def _unlike_named(found: re.Match[str]) -> str:
    """Nothing for a variable that is alike, and the text itself for another one."""
    alike = _is_of_user(found[1]) or found[0] == _PROJECT
    return "" if alike else found[0]


def _neutral(value: Json, root: str | None) -> Json:
    """The value with the neutral variable in place of the one of the host."""
    match value:
        case str():
            return _NEUTRAL.join(_around(value, root))
        case list():
            return [_neutral(item, root) for item in value]
        case dict():
            return {key: _neutral(item, root) for key, item in value.items()}
        case None | bool() | int() | float():
            return value


def _around(text: str, root: str | None) -> list[str]:
    return [text] if root is None else text.split(root)


def _claude(raw: JsonObject, target: Started) -> JsonObject | _Why:
    return _unlike(HostName.CLAUDE, target, raw) or raw


def _codex(raw: JsonObject, target: Started) -> JsonObject | _Why:
    read_by_codex = _CODEX.stdio.taken.keys() | _CODEX.http.taken.keys()
    if any(_has_dollar_brace(value) for key, value in raw.items() if key in read_by_codex):
        return _Why(f"a text of it has a {_TEMPLATE}, which Codex leaves as it is")
    named = _with_named(raw)
    if isinstance(named, _Why):
        return named
    return _unlike(HostName.CODEX, target, named) or _enabled(named)


def _has_dollar_brace(value: Json) -> bool:
    return _any(value, lambda text: _TEMPLATE in text)


def _with_named(raw: JsonObject) -> JsonObject | _Why:
    """The server of Codex with `${NAME:-text}` for each variable that it takes by its name.

    For a header without a value, Codex sends the one in `http_headers`, or none.
    """
    fields = ("env_vars", "env_http_headers", "bearer_token_env_var")
    result: JsonObject = {key: value for key, value in raw.items() if key not in fields}
    if "env_vars" in raw:
        names = _env_vars(raw["env_vars"])
        env = raw.get("env", {})
        if names is None or not isinstance(env, dict) or "command" not in raw:
            return _Why("its 'env_vars' or 'env' has a form that xchg does not know")
        result["env"] = {**{name: f"${{{name}:-}}" for name in names}, **env}
    if "env_http_headers" in raw or "bearer_token_env_var" in raw:
        taken = _env_headers(raw)
        stated = raw.get("http_headers", {})
        if taken is None or not isinstance(stated, dict) or "url" not in raw:
            return _Why(
                "its 'env_http_headers' or 'bearer_token_env_var' has a form that xchg does not know"
            )
        again = {name.lower() for name in taken}
        kept = {name: value for name, value in stated.items() if name.lower() not in again}
        result["http_headers"] = {**kept, **taken}
    return result


def _user_name(value: Json) -> str | None:
    if isinstance(value, str) and VARIABLE.fullmatch(value) and _is_of_user(value):
        return value
    return None


def _env_vars(value: Json) -> list[str] | None:
    """The names in `env_vars`. An entry can also be an object, which ran only with this source."""
    if not isinstance(value, list):
        return None
    names: list[str] = []
    for item in value:
        match item:
            case {"name": stated, "source": "local"} if len(item) == len(("name", "source")):
                name = _user_name(stated)
            case _:
                name = _user_name(item)
        if name is None:
            return None
        names.append(name)
    return names


def _env_headers(raw: JsonObject) -> JsonObject | None:
    """The headers that Codex takes from its environment, if each has a form that xchg knows."""
    stated = raw.get("env_http_headers", {})
    if not isinstance(stated, dict):
        return None
    fixed = raw.get("http_headers", {})
    others = {k.lower(): v for k, v in fixed.items()} if isinstance(fixed, dict) else {}
    result: JsonObject = {}
    for header, value in stated.items():
        name, other = _user_name(value), others.get(header.lower(), "")
        if name is None or not isinstance(other, str) or not {"{", "}"}.isdisjoint(other):
            return None
        result[header] = f"${{{name}:-{other}}}"
    if "bearer_token_env_var" in raw:
        token = _user_name(raw["bearer_token_env_var"])
        if token is None or "authorization" in {header.lower() for header in result}:
            return None
        result["Authorization"] = f"{_BEARER}${{{token}:-}}"
    return result


def _enabled(raw: JsonObject) -> JsonObject | _Why:
    match raw.get("enabled", True):
        case True:
            rest = {key: value for key, value in raw.items() if key != "enabled"}
        case False:
            return _Why("Codex does not start it, because it is not enabled")
        case _:
            return _Why("its `enabled` is no boolean")
    match rest.get("cwd", Unstated()):
        case Unstated():
            return rest
        case str() as cwd:
            if cwd.startswith("/") or cwd.split("/")[0] == "~":
                return _Why(f"its `cwd` {cwd!r} is no directory of the plugin")
            return {**rest, "cwd": _directory(cwd.removeprefix("./").removesuffix("/"))}
        case _:
            return _Why("its `cwd` is no text")


_BARE_OR_NAMED = re.compile(rf"{_NAMED.pattern}|{_VARIABLE.pattern}")


def _copilot(raw: JsonObject, target: Started) -> JsonObject | _Why:
    """The server with one form of a variable, and with the directory that Copilot gives it."""
    usual: JsonObject = {"disabled": False, "tools": ["*"]}
    for key, value in usual.items():
        if raw.get(key, value) != value:
            return _Why(
                f"its {key!r} turns it off, or hides a tool of it, and {_SHOWN[target]} gets no such field"
            )
    rest = {key: value for key, value in raw.items() if key not in usual}
    named: JsonObject = {
        key: _with_braces(value, _in_argument if key in {"command", "args"} else _with_brace)
        if key in _COPILOT.stdio.taken or key in _COPILOT.http.taken
        else value
        for key, value in rest.items()
    }
    stated, known = list(rest.values()), list(named.values())
    unset = _any(known, lambda text: _PROJECT in text)
    if unset or _any(stated, lambda text: NEUTRAL_NAME in text):
        return _Why(f"a text of it has a {_TEMPLATE} or a $ with a name that Copilot does not set")
    unlike = _unlike(HostName.COPILOT, target, named)
    if unlike is not None or "command" not in named:
        return unlike or named
    match named.get("cwd", _NEUTRAL):
        case ".":
            return {key: value for key, value in named.items() if key != "cwd"}
        case str() as cwd if cwd == _NEUTRAL or cwd.startswith(_NEUTRAL + "/"):
            below = cwd.removeprefix(_NEUTRAL).strip("/")
            return {**named, "cwd": _directory(below)}
        case _:
            return _Why("its `cwd` is no directory of the plugin, and not that of the session")


def _with_braces(value: Json, spell: Callable[[re.Match[str]], str]) -> Json:
    match value:
        case str():
            return _BARE_OR_NAMED.sub(spell, value)
        case list():
            return [_with_braces(item, spell) for item in value]
        case dict():
            return {key: _with_braces(item, spell) for key, item in value.items()}
        case None | bool() | int() | float():
            return value


def _with_brace(found: re.Match[str]) -> str:
    """Copilot always sets the names for the directory of the plugin, so no other text counts."""
    if (found[1] or found[2]) in _OF_COPILOT:
        return _NEUTRAL
    return f"${{{found[2]}}}" if found[2] else found[0]


def _in_argument(found: re.Match[str]) -> str:
    """As above, but without a value the text stays, such as `$NF` for awk."""
    text = _with_brace(found)
    return f"${{{found[2]}:-{found[0]}}}" if found[2] and text != _NEUTRAL else text


def copilot_starts(
    plugin: str, manifest: JsonObject, files: Mapping[str, bytes]
) -> tuple[str, ...]:
    """The MCP file that Copilot CLI 1.0.129 starts from a plugin with this manifest, if any.

    It takes the first one that it can read, also when that has no server. An Agent Plugins manifest
    starts none. A file of which no run says whether Copilot reads it rejects.
    """
    if copilot_manifest(manifest) is not CopilotManifest.LEGACY:
        return ()
    stated = manifest.get("mcpServers")
    named = [stated.removeprefix("./")] if isinstance(stated, str) else []
    for path in (*COPILOT_MCP, *named):
        if path not in files:
            continue
        match _file_taken(files[path]):
            case _Fate.TAKEN:
                return (path,)
            case _Fate.PASSED_OVER:
                pass
            case _Why(detail=detail):
                raise Rejected("UNSUPPORTED_SERVERS", f"{plugin}: {path} {detail}")
    return ()


class _Fate(Enum):
    """What Copilot does with an MCP file, or with one server of it."""

    TAKEN = "TAKEN"
    PASSED_OVER = "PASSED_OVER"


def _file_taken(data: bytes) -> _Fate | _Why:
    """Whether Copilot takes this file. One server with a wrong field spoils all of it."""
    try:
        document = load(data, "the file")
    except Rejected as refused:
        return _unread(data, refused)
    match document:
        case {"mcpServers": dict() as servers}:
            pass
        case dict() as servers if OUTER not in document:
            pass
        case _:
            return _Fate.PASSED_OVER
    fates = [_server_taken(name, server) for name, server in servers.items()]
    if _Fate.PASSED_OVER in fates:
        return _Fate.PASSED_OVER
    return next((fate for fate in fates if isinstance(fate, _Why)), _Fate.TAKEN)


def _unread(data: bytes, refused: Rejected) -> _Fate | _Why:
    """What Copilot does with a file that xchg does not read."""
    try:
        text = data.decode()
    except UnicodeDecodeError:
        return _Why("is no UTF-8 text, and Copilot then starts the MCP servers of no plugin at all")
    if text.startswith("\ufeff"):
        return _Why("starts with a byte order mark. Copilot reads it, and xchg does not")
    if refused.code in {"INVALID_JSON", "NON_FINITE_NUMBER", "LONE_SURROGATE"}:
        return _Fate.PASSED_OVER
    return _Why(f"can have servers for Copilot, and xchg does not read it: {refused.message}")


_OF_STDIO = (_Absent.ABSENT, "stdio", "local")
_OF_URL = (_Absent.ABSENT, "http", "streamable-http", "sse")
_COPILOT_URL = re.compile(
    rf"(?i:https?)://(?:[A-Za-z0-9._-]|{_NAMED.pattern})+(?::[0-9]{{1,5}})?(?:[/?#].*)?", re.DOTALL
)
"""A URL that Copilot reads. A variable before the `://` spoils the file, also with a legal value."""


def _server_taken(name: str, server: Json) -> _Fate | _Why:
    """Whether Copilot takes a server. It checks each field that it knows, and passes over others."""
    if not isinstance(server, dict) or not name:
        return _Fate.PASSED_OVER
    kind = server.get("type", _Absent.ABSENT)
    process = kind in _OF_STDIO and _is_process(server)
    address = _address(server) if kind in _OF_URL else _Fate.PASSED_OVER
    if not _has_legal_switches(server) or (not process and address is _Fate.PASSED_OVER):
        return _Fate.PASSED_OVER
    for field in ("auth", "filterMapping"):
        match server.get(field, {}):
            case {}:
                if server.get(field):
                    return _Why(f"has a server with {field!r}, whose values had no run on Copilot")
            case _:
                return _Fate.PASSED_OVER
    return _Fate.TAKEN if process else address


def _is_process(server: JsonObject) -> bool:
    return (
        isinstance(server.get("command"), str)
        and _are_texts(server.get("args", []))
        and _has_texts(server.get("env", {}))
        and isinstance(server.get("cwd", ""), str)
    )


def _address(server: JsonObject) -> _Fate | _Why:
    url = server.get("url")
    if not isinstance(url, str) or not _has_texts(server.get("headers", {})):
        return _Fate.PASSED_OVER
    if _COPILOT_URL.fullmatch(url):
        return _Fate.TAKEN
    if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", url) is None:
        return _Fate.PASSED_OVER
    return _Why("has a server with a URL of a form that had no run on Copilot")


def _has_legal_switches(server: JsonObject) -> bool:
    timeout = server.get("timeout", 1)
    return (
        isinstance(server.get("disabled", False), bool)
        and _are_texts(server.get("tools", []))
        and isinstance(timeout, int | float)
        and not isinstance(timeout, bool)
        and timeout > 0
        and timeout == int(timeout)
    )


def _are_texts(value: Json) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _has_texts(value: Json) -> bool:
    return isinstance(value, dict) and all(isinstance(item, str) for item in value.values())


def _pi(raw: JsonObject, _target: Started) -> JsonObject | _Why:
    match raw.get("cwd", Unstated()):
        case Unstated():
            return raw
        case str() as cwd if cwd == _PI_ROOT or cwd.startswith(_PI_ROOT + "/"):
            return {**raw, "cwd": _directory(cwd.removeprefix(_PI_ROOT).removeprefix("/"))}
        case _:
            return _Why("its `cwd` is no directory of the plugin")


def _directory(path: str) -> JsonObject:
    if path in {"", "."}:
        return {"type": DirectoryType.PLUGIN_ROOT.value}
    return {"type": DirectoryType.INSIDE.value, "path": path}
