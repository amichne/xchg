"""The one reading of a host's MCP file: which servers the host starts, and what Pi can have of each.

docs/evaluation.md has the runs behind each rule, under "MCP servers in a Pi package". A server that
xchg cannot give to Pi as the origin starts it is lost, with the reason, and the others stay.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xchg import piextension
from xchg.discovery import HostName
from xchg.hookbinding import NEUTRAL_NAME
from xchg.jsonvalue import Json, JsonObject, Rejected, dumps, load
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
    from collections.abc import Callable, Mapping

OUTER = "mcpServers"
"""The name that holds the servers. Claude and Codex also read a file that is only the servers."""
_NEUTRAL = "${" + NEUTRAL_NAME + "}"
_PI_ROOT = "${PLUGIN_ROOT}"
"""The directory of the plugin in the file of a Pi package."""
_TEMPLATE = "${"


@dataclass(frozen=True, slots=True)
class Left:
    """A value that Pi does not get. The server starts without it, as on the origin."""

    subject: str
    """Where in the file it is, such as `:index.cwd`."""
    detail: str


@dataclass(frozen=True, slots=True)
class Lost:
    """A server that Pi does not get."""

    subject: str
    detail: str


@dataclass(frozen=True, slots=True)
class Read:
    """The servers for Pi in the order of the file, and what is not among them."""

    servers: tuple[McpServer, ...]
    losses: tuple[Left | Lost, ...]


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
    stdio: _Fields
    http: _Fields
    http_types: tuple[str | _Absent, ...]
    """The values of `type` with which the host speaks HTTP to a server at a URL."""
    root: str | None
    """The text that the host replaces with the directory of the plugin, if it replaces one."""


_STDIO_TYPES = (_Absent.ABSENT, "stdio")
_PROCESS = {"command": "command", "args": "args", "env": "env"}
_ADDRESS = {"url": "url", "headers": "headers"}
_CLAUDE_LEFT = frozenset({"cwd", "disabled", "enabled", "timeout", "description"})
_CODEX_LEFT = frozenset({"disabled", "startup_timeout_sec", "tool_timeout_sec"})
_CLAUDE = _Dialect(
    _Fields(_PROCESS, _CLAUDE_LEFT),
    _Fields(_ADDRESS, _CLAUDE_LEFT),
    ("http", "streamable-http"),
    "${CLAUDE_PLUGIN_ROOT}",
)
_CODEX = _Dialect(
    _Fields({**_PROCESS, "cwd": "cwd"}, _CODEX_LEFT),
    _Fields({"url": "url", "http_headers": "headers"}, _CODEX_LEFT | {"headers"}),
    (_Absent.ABSENT, "http", "streamable-http", "sse"),
    None,
)
_PI = _Dialect(
    _Fields({**_PROCESS, "cwd": "cwd"}, frozenset()),
    _Fields(_ADDRESS, frozenset()),
    ("http",),
    _PI_ROOT,
)


def read(host: HostName, data: bytes) -> Read | NoServers:
    """The servers that a host starts from its file, as far as Pi can have them."""
    match host:
        case HostName.CLAUDE:
            return _file(_CLAUDE, data, _claude)
        case HostName.CODEX:
            return _file(_CODEX, data, _codex)
        case HostName.PI:
            return _file(_PI, data, _pi)
        case HostName.COPILOT | HostName.AMP:
            return NoServers(f"xchg reads no MCP file of {host}")


def distinct(files: Mapping[str, Read]) -> dict[str, Read]:
    """The files of one plugin without the servers that Pi would give one name.

    Which of two the origin starts is unknown, so Pi gets none of them.
    """
    times = Counter(server.name.namespace for read in files.values() for server in read.servers)
    return {path: _unrepeated(read, times) for path, read in files.items()}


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
    return Read(kept, (*read.losses, *lost))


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
            stated = sorted((n.text, v.text) for n, v in headers.entries)
            return {"type": "http", "url": url.text, "headers": dict[str, Json](stated)}


def _rooted(text: str) -> str:
    return text.replace(_NEUTRAL, _PI_ROOT)


@dataclass(frozen=True, slots=True)
class _Why:
    """Why Pi cannot have a server."""

    detail: str


type _Change = Callable[[str, JsonObject], JsonObject | _Why]
"""What one host alone does with a server, by its name: the fields that remain to read, or why it is
lost."""


def _file(dialect: _Dialect, data: bytes, change: _Change) -> Read | NoServers:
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
            return NoServers("it is no object of servers")
    servers: list[McpServer] = []
    losses: list[Left | Lost] = [*others]
    for name, raw in stated.items():
        match _server(dialect, name, raw, change):
            case _Why(detail=detail):
                losses.append(Lost(f":{name}", detail))
            case (server, left):
                servers.append(server)
                losses += left
    return Read(tuple(servers), tuple(losses))


def _server(
    dialect: _Dialect, name: str, raw: Json, change: _Change
) -> tuple[McpServer, list[Left]] | _Why:
    changed = change(name, raw) if isinstance(raw, dict) else _Why("it is no object")
    if isinstance(changed, _Why):
        return changed
    match _transport(dialect, changed):
        case _Why() as why:
            return why
        case Transport.STDIO as transport:
            stated = _stated(name, changed, dialect.stdio, dialect.root)
            base: JsonObject = {"args": [], "env": {}}
        case Transport.HTTP as transport:
            # Pi does not put the directory of the plugin into a URL or a header.
            stated = _stated(name, changed, dialect.http, None)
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
    if "command" in raw and kind in _STDIO_TYPES:
        return Transport.STDIO
    if "url" in raw and kind in dialect.http_types:
        return Transport.HTTP
    return _Why("its `type`, `command` and `url` state no server that xchg knows")


def _stated(
    name: str, raw: JsonObject, fields: _Fields, root: str | None
) -> tuple[JsonObject, list[Left]] | _Why:
    """The fields in the names of the data file, and those that Pi does not get."""
    result: JsonObject = {}
    left: list[Left] = []
    for key, value in raw.items():
        if key in fields.taken:
            if _has_template(value, root):
                return _Why(
                    f"{key!r} has a {_TEMPLATE}…}} that Pi would not replace as the origin does"
                )
            result[fields.taken[key]] = _neutral(value, root)
        elif key in fields.left:
            left.append(Left(f":{name}.{key}", "Pi gets the server without this field"))
        elif key != "type":
            return _Why(f"xchg does not know what the field {key!r} does to it")
    return result, left


def _has_template(value: Json, root: str | None) -> bool:
    """Whether a text in the value has a template besides the one for the directory of the plugin."""
    match value:
        case str():
            return any(_TEMPLATE in part for part in _around(value, root))
        case list():
            return any(_has_template(item, root) for item in value)
        case dict():
            return any(_has_template(item, root) for item in value.values())
        case None | bool() | int() | float():
            return False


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


def _claude(_name: str, raw: JsonObject) -> JsonObject | _Why:
    return raw


def _codex(_name: str, raw: JsonObject) -> JsonObject | _Why:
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
            return {**rest, "cwd": _directory(cwd.removeprefix("./").removesuffix("/"))}
        case _:
            return _Why("its `cwd` is no text")


def _pi(_name: str, raw: JsonObject) -> JsonObject | _Why:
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
