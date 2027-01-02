"""The one reading and writing of a host's MCP file: which servers the host starts, what Pi can have
of each, and what another host can have of a server of Pi.

docs/evaluation.md has the runs behind each rule, under "MCP servers in a Pi package". A server that
xchg cannot give to Pi as the origin starts it is lost, with the reason, and the others stay.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Literal

from xchg import hostservers, piextension
from xchg.discovery import HostName
from xchg.hookbinding import NEUTRAL_NAME
from xchg.jsonvalue import Json, JsonObject, Rejected, dumps, load, obj
from xchg.nativehooks import HookHost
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
    from collections.abc import Collection, Iterable, Mapping

OUTER = "mcpServers"
"""The name that holds the servers. Claude and Codex also read a file that is only the servers."""
_NEUTRAL = "${" + NEUTRAL_NAME + "}"
_PI_ROOT = "${PLUGIN_ROOT}"
"""The directory of the plugin in the file of a Pi package."""
_TEMPLATE = "${"

type Writable = Literal[HostName.CLAUDE, HostName.CODEX]
"""The hosts that start the servers of an MCP file in a plugin."""

type Started = Literal[HostName.CLAUDE, HostName.CODEX, HostName.COPILOT, HostName.PI]
"""The hosts on which a server of a plugin runs, from a file or from the extension."""

_STARTED: Mapping[HookHost, Started] = {
    HookHost.CLAUDE: HostName.CLAUDE,
    HookHost.CODEX: HostName.CODEX,
    HookHost.COPILOT: HostName.COPILOT,
}

_VARIABLE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")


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
class Idle:
    """A server that the origin does not start either, so it takes its name from no other one."""

    subject: str
    detail: str


@dataclass(frozen=True, slots=True)
class Read:
    """The servers for Pi in the order of the file, and what is not among them."""

    servers: tuple[McpServer, ...]
    losses: tuple[Left | Lost | Idle, ...]


@dataclass(frozen=True, slots=True)
class NoServers:
    """A file of which xchg knows no server."""

    detail: str


_PROCESS = frozenset({"command", "args", "env", "cwd"})
_ADDRESS = frozenset({"url", "headers"})


def read(host: HostName, data: bytes) -> Read | NoServers:
    """The servers that a host starts from its file, as far as Pi can have them."""
    match host:
        case HostName.CLAUDE:
            return _of_host(HookHost.CLAUDE, data)
        case HostName.CODEX:
            return _of_host(HookHost.CODEX, data)
        case HostName.COPILOT:
            return _of_host(HookHost.COPILOT, data)
        case HostName.PI:
            return _of_package(data)
        case HostName.AMP:
            return NoServers("xchg reads no MCP file of amp")


def _of_host(host: HookHost, data: bytes) -> Read | NoServers:
    try:
        found = hostservers.read(host, data, "the file")
    except Rejected as refused:
        return NoServers(f"xchg cannot read it: {refused.message}")
    match found:
        case hostservers.NoServerFile(reason=reason):
            return NoServers(f"xchg cannot read it: {reason}")
        case hostservers.ServerFile(servers=entries, unwrapped=unwrapped):
            document = obj(load(data, "the file"), "the file")
            stated = obj(document.get(OUTER, document), OUTER)
            inner = OUTER in document
            known = {OUTER} if inner else {*unwrapped, *(entry.name for entry in entries)}
            others = (name for name in document if name not in known)
            why = "no host reads this name as a server"
            losses: list[Left | Lost | Idle] = [Left(f".{name}", why) for name in others]
    servers: list[McpServer] = []
    for entry in entries:
        match _for_pi(host, entry, stated[entry.name]):
            case _Off(detail=detail):
                losses.append(Idle(f":{entry.name}", detail))
            case _Why(detail=detail):
                losses.append(Lost(f":{entry.name}", detail))
            case (server, left):
                servers.append(server)
                losses += left
    return Read(tuple(servers), tuple(losses))


def _for_pi(
    host: HookHost, entry: hostservers.Entry, raw: Json
) -> tuple[McpServer, list[Left]] | _Why | _Off:
    match entry:
        case hostservers.Server() as server if server.switch is hostservers.Switch.OFF:
            return _Off(f"{host} does not start it, because it is off")
        case hostservers.Server() as server:
            return _started(host, server, raw)
        case hostservers.Undecided(reason=reason):
            return _Why(reason)
        case hostservers.Unstarted(reason=reason) | hostservers.PassedOver(reason=reason):
            return _Off(f"{host} does not start it, as far as xchg knows: {reason}")


def _started(
    host: HookHost, entry: hostservers.Server, raw: Json
) -> tuple[McpServer, list[Left]] | _Why:
    unknown = [field for field in entry.unmodeled if not _says_nothing(host, field, raw)]
    if unknown:
        return _Why(f"xchg does not know what the field {unknown[0]!r} does to it")
    left = [
        Left(f":{entry.name}.{field}", "Pi gets the server without this field")
        for field in entry.unmodeled
    ]
    match entry.run:
        case hostservers.Process() as run:
            own = [name for name, value in run.env if _is_passed(host, name, value)]
            fields = _process(host, run, own)
            left += [Left(f":{entry.name}.env.{name}", _PASSES) for name in own]
            left += [Left(f":{entry.name}.env_vars", _PASSES_ALL)] if run.passed else []
        case hostservers.Remote() as run:
            fields = _address(run)
    server = fields if isinstance(fields, _Why) else _pi_server(entry.name, fields)
    return server if isinstance(server, _Why) else (server, left)


_PASSES = (
    "Pi passes this variable of its own environment by itself. When it is not set, the server has no "
    "such variable"
)


_PASSES_ALL = "Pi passes its whole environment, so the package does not name these variables"


def _is_passed(host: HookHost, name: str, value: hostservers.Text) -> bool:
    """Whether the server gets a variable of the session under its own name, as it does on Pi."""
    match value:
        case (hostservers.Variable(name=stated, default=None),):
            return stated == name and _of_session(host, name)
        case _:
            return False


def _of_session(host: HookHost, name: str) -> bool:
    """Whether neither the host nor Pi sets a variable itself."""
    return not hostservers.sets(host, name) and _given(HostName.PI, name) is _Given.SESSION


def _says_nothing(host: HookHost, field: str, raw: Json) -> bool:
    """Whether the server is the same one without a field: the host ignores it, or it only limits a
    time or describes."""
    match host:
        case HookHost.CLAUDE:
            return field in {"cwd", "disabled", "enabled", "timeout", "description"}
        case HookHost.CODEX:
            return field in {"disabled", "headers", "startup_timeout_sec", "tool_timeout_sec"}
        case HookHost.COPILOT:
            every_tool = isinstance(raw, dict) and raw.get(field) == ["*"]
            return field in {"timeout", "description"} or (field == "tools" and every_tool)


def _process(
    host: HookHost, run: hostservers.Process, passed: Collection[str]
) -> JsonObject | _Why:
    words = [_said(value) for value in (run.command, *run.args)]
    env = {name: _said(value) for name, value in run.env if name not in passed}
    for said in (*words, *env.values()):
        if isinstance(said, _Why):
            return said
    for name in run.passed:
        if not _of_session(host, name):
            return _Why(f"its `env_vars` names {name}, which {host} and Pi do not set alike")
    command, *args = (said for said in words if isinstance(said, str))
    stated = {name: said for name, said in env.items() if isinstance(said, str)}
    literals = [part for value in (run.command, *run.args) for part in value if type(part) is str]
    unlike = _unlike(_STARTED[host], HostName.PI, literals, {*stated, *passed, *run.passed})
    if unlike is not None:
        return unlike
    result: JsonObject = {
        "type": Transport.STDIO.value,
        "command": command,
        "args": [*args],
        "env": {**stated},
    }
    match run.directory:
        case hostservers.InSession():
            return result
        case hostservers.InPlugin(path=path):
            return {**result, "cwd": _directory(path)}
        case hostservers.Elsewhere(spelled=spelled):
            return _Why(f"its `cwd` {spelled!r} is no directory of the plugin")


def _address(run: hostservers.Remote) -> JsonObject | _Why:
    match run.transport:
        case hostservers.Transport.SSE:
            return _Why("Pi has no transport for an sse server")
        case hostservers.Transport.HTTP:
            pass
    # Pi does not put the directory of the plugin into a URL or a header.
    texts = [run.url, *(value for _, value in run.headers)]
    if any(isinstance(part, hostservers.Root) for value in texts for part in value):
        return _Why(
            "its URL or a header has the directory of the plugin, which Pi does not put there"
        )
    url, headers = _said(run.url), {name: _said(value) for name, value in run.headers}
    if isinstance(url, _Why):
        return url
    for said in headers.values():
        if isinstance(said, _Why):
            return said
    stated: JsonObject = {name: said for name, said in headers.items() if isinstance(said, str)}
    return {"type": Transport.HTTP.value, "url": url, "headers": stated}


def _said(value: hostservers.Text) -> str | _Why:
    """The text in the form of the data file."""
    words: list[str] = []
    for part in value:
        match part:
            case hostservers.Root():
                words.append(_NEUTRAL)
            case hostservers.Variable(name=name):
                return _Why(f"a text of it has the variable {name}, which Pi would not replace")
            case str() if _TEMPLATE in part:
                return _Why(
                    f"{part!r} has a {_TEMPLATE}…}} that Pi would not read as the origin does"
                )
            case str():
                words.append(part)
    return "".join(words)


def _pi_server(name: str, fields: JsonObject) -> McpServer | _Why:
    found = piextension.server({**fields, "name": name})
    if isinstance(found, Refusal):
        return _Why(f"{found.reason} at {found.at}: {found.detail}")
    return found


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


def _beside(read: Read, gone: Collection[McpServer]) -> tuple[Left | Lost | Idle, ...]:
    """The losses without those of the fields of the servers that are gone."""
    fields = tuple(f":{server.name.text}." for server in gone)  # no such name has a dot
    return tuple(
        loss
        for loss in read.losses
        if not (isinstance(loss, Left) and loss.subject.startswith(fields))
    )


def replaced(read: Read, by: Iterable[tuple[str, bytes | None]]) -> Read:
    """What remains of `.mcp.json` of a Claude plugin beside the sources of `mcpServers`.

    Claude 2.1.358 joins them, and for one name it starts the server of `mcpServers`, unless it
    cannot start that one. `by` has each source by its path or its place, or none for a file that
    xchg does not have. A file that xchg cannot read can state any name, so each server is then in
    doubt.
    """
    names: set[str] = set()
    for source, data in by:
        names_there = _started_names(source, data)
        if names_there is None:
            why = f"xchg cannot read {source}, which can state a server with this name too"
            return _without(read, {s.name.text for s in read.servers}, why)
        names |= names_there
    why = "Claude starts the server with this name that its `mcpServers` field states"
    gone = [server for server in read.servers if server.name.text in names]
    losses = (
        Idle(loss.subject, why)
        if isinstance(loss, Lost) and loss.subject.removeprefix(":") in names
        else loss
        for loss in _beside(read, gone)
    )
    again = (Idle(f":{server.name.text}", why) for server in gone)
    return Read(tuple(s for s in read.servers if s.name.text not in names), (*losses, *again))


def _started_names(source: str, data: bytes | None) -> set[str] | None:
    """The servers that Claude starts from a source, or none when xchg cannot read it."""
    if data is None or _stated_servers(data) is None:
        return None
    match hostservers.read(HookHost.CLAUDE, data, source):
        case hostservers.NoServerFile():
            return None
        case hostservers.ServerFile(servers=servers):
            return {server.name for server in servers if hostservers.replaces(server)}


def states_none(data: bytes) -> bool:
    """Whether no host starts a server from this file."""
    found = _stated_servers(data)
    return found is not None and not found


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
            stated = sorted((n.text, v.text) for n, v in headers.entries)
            return {"type": "http", "url": url.text, "headers": dict[str, Json](stated)}


@dataclass(frozen=True, slots=True)
class Written:
    """The MCP file of a host for servers of a Pi package, and the servers that it cannot state."""

    data: bytes
    losses: tuple[Lost, ...]


def write(host: Writable, servers: tuple[McpServer, ...]) -> Written:
    """The file with which the host starts each server as Pi does."""
    native: JsonObject = {}
    losses: list[Lost] = []
    for server in servers:
        match _server_of(host, server):
            case _Why(detail=detail):
                losses.append(Lost(f":{server.name.text}", detail))
            case stated:
                native[server.name.text] = stated
    return Written(dumps({OUTER: native}), tuple(losses))


def _server_of(host: Writable, server: McpServer) -> JsonObject | _Why:
    match host:
        case HostName.CLAUDE:
            stated = _claude_server(server)
        case HostName.CODEX:
            stated = _codex_server(server)
    if isinstance(stated, _Why):
        return stated
    match server:
        case Stdio(command=command, args=args, env=env):
            # The root that the target writes itself is no variable that it has to find.
            texts = [_rooted(each.text).replace(_PI_ROOT, "") for each in (command, *args)]
            return _unlike(HostName.PI, host, texts, {n.text for n, _ in env.entries}) or stated
        case Http():
            return stated


def _claude_server(server: McpServer) -> JsonObject | _Why:
    match server:
        case Stdio(cwd=Unstated()):
            return obj(_with_root(_native(server), "${CLAUDE_PLUGIN_ROOT}"), "server")
        case Stdio():
            return _Why(
                "Claude starts each server in the directory of the session, not in its `cwd`"
            )
        case Http():
            return _native(server)


def _codex_server(server: McpServer) -> JsonObject | _Why:
    match server:
        case Stdio(cwd=cwd):
            native = {key: value for key, value in _native(server).items() if key != "cwd"}
            if _has_template(native, None):
                return _Why(
                    "Codex does not put the directory of the plugin into a text of a server"
                )
            match cwd:
                case Unstated():
                    return native
                case PluginRoot():
                    return {**native, "cwd": "."}
                case Inside(path=path):
                    return {**native, "cwd": f"./{path.text}"}
        case Http(url=url):
            return {"url": url.text, "http_headers": _native(server)["headers"]}


class _Given(Enum):
    """Where the value of a variable in the environment of a server comes from."""

    PLUGIN = "PLUGIN"
    SESSION = "SESSION"
    NOWHERE = "NOWHERE"


_OF_CLAUDE = frozenset({"CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA", "CLAUDE_PROJECT_DIR"})
_OF_PI = frozenset({"XCHG_PLUGIN_ROOT", "PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR"})
_OF_COPILOT = frozenset({"PLUGIN_ROOT", "COPILOT_PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT"})
_OF_CODEX = frozenset({"HOME", "PATH", "PWD", "TMPDIR"})
"""All that Codex 0.180.0 gives a server. It has no variable of the plugin."""
_OPTION = "CLAUDE_PLUGIN_OPTION_"
"""The start of the variables that Claude sets for a hook from `userConfig`. A server had no run."""
_PLUGIN_NAME = re.compile(
    rf"(?<!\w)(?<!\$\{{)(?:{'|'.join(sorted(_OF_CLAUDE | _OF_PI | _OF_COPILOT))}|{_OPTION}[A-Za-z0-9_]+)(?!\w)",
    re.ASCII,
)
"""The name of a variable of a plugin. One after `${` is a template, which has its own rule."""


def _given(host: Started, name: str) -> _Given:
    match host:
        case HostName.CODEX:
            return _Given.SESSION if name in _OF_CODEX else _Given.NOWHERE
        case HostName.CLAUDE:
            own = hostservers.sets(HookHost.CLAUDE, name)
        case HostName.COPILOT:
            own = hostservers.sets(HookHost.COPILOT, name)
        case HostName.PI:
            own = name in _OF_PI
    if own:
        return _Given.PLUGIN
    return _Given.NOWHERE if _PLUGIN_NAME.fullmatch(name) else _Given.SESSION


def _unlike(
    origin: Started, target: Started, texts: Iterable[str], own: Collection[str]
) -> _Why | None:
    """Why a shell in the command can get another value on the target than on the origin.

    `own` has the variables that the server itself gets by name.
    """
    for name in (name for text in texts for name in _variables(text)):
        if name not in own and _given(origin, name) is not _given(target, name):
            return _Why(
                f"a text of it has {name}, which can be a variable of the environment, and {origin} "
                f"and {target} do not set that alike"
            )
    return None


def _variables(text: str) -> list[str]:
    return [*_VARIABLE.findall(text), *_PLUGIN_NAME.findall(text)]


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
    """Why Pi cannot have a server."""

    detail: str


@dataclass(frozen=True, slots=True)
class _Off:
    """Why the origin does not start a server."""

    detail: str


def _of_package(data: bytes) -> Read | NoServers:
    """The servers in the MCP file of a Pi package, which `encode` writes."""
    try:
        document = obj(load(data, "the file"), "the file")
        stated = obj(document.get(OUTER, document), OUTER)
    except Rejected as refused:
        return NoServers(f"xchg cannot read it: {refused.message}")
    servers: list[McpServer] = []
    losses: list[Left | Lost] = [
        Left(f".{name}", "no host reads this name as a server")
        for name in document
        if name != OUTER and OUTER in document
    ]
    for name, raw in stated.items():
        match _packaged(name, raw):
            case _Why(detail=detail):
                losses.append(Lost(f":{name}", detail))
            case server:
                servers.append(server)
    return Read(tuple(servers), tuple(losses))


def _packaged(name: str, raw: Json) -> McpServer | _Why:
    if not isinstance(raw, dict):
        return _Why("it is no object")
    if "command" in raw and raw.get("type", "stdio") == "stdio":
        known, root = _PROCESS, _PI_ROOT
        base: JsonObject = {"args": [], "env": {}, "type": Transport.STDIO.value}
    elif "url" in raw and raw.get("type") == "http":
        known, root = _ADDRESS, None
        base = {"headers": {}, "type": Transport.HTTP.value}
    else:
        return _Why("its `type`, `command` and `url` state no server that xchg knows")
    fields: JsonObject = {}
    for key, value in raw.items():
        if key == "type":
            continue
        if key not in known:
            return _Why(f"xchg does not know what the field {key!r} does to it")
        if _has_template(value, root):
            return _Why(f"{key!r} has a {_TEMPLATE}…}} that Pi would not replace")
        fields[key] = _neutral(value, root)
    match raw.get("cwd", Unstated()):
        case Unstated():
            pass
        case str() as cwd if cwd == _PI_ROOT or cwd.startswith(_PI_ROOT + "/"):
            fields["cwd"] = _directory(cwd.removeprefix(_PI_ROOT).removeprefix("/"))
        case _:
            return _Why("its `cwd` is no directory of the plugin")
    return _pi_server(name, {**base, **fields})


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


def _directory(path: str) -> JsonObject:
    if path in {"", "."}:
        return {"type": DirectoryType.PLUGIN_ROOT.value}
    return {"type": DirectoryType.INSIDE.value, "path": path}
