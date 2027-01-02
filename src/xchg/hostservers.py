"""What a server of an MCP file runs on one host, and how another host states the same server.

Each rule comes from runs of Claude Code 2.1.358, Codex 0.180.0, and Copilot 1.0.129, which are in
`docs/evaluation.md`, in "MCP servers". The three hosts differ in the directory where a server
starts, in the variables that they expand, and in the environment that they pass.
"""

from __future__ import annotations

import posixpath
import re
import shlex
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Literal

from xchg.discovery import COPILOT_DEFAULT_MCP, HostName
from xchg.jsonvalue import (
    Json,
    JsonObject,
    Rejected,
    array,
    load,
    obj,
    string,
    text,
    texts,
)
from xchg.nativehooks import HookHost
from xchg.weburl import Verdict, check

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

    from xchg.paths import File

SERVERS = "mcpServers"

type Origin = HookHost | Literal[HostName.PI]
"""Where a server comes from. `mcpservers` reads the file of a Pi package."""


@dataclass(frozen=True, slots=True)
class Root:
    """The directory of the plugin, which the host puts in the text."""


class Unset(StrEnum):
    """What the origin does with a variable that is not set and has no default."""

    KEEPS_BRACES = "KEEPS_BRACES"
    """The text `${NAME}` stays."""
    KEEPS_BARE = "KEEPS_BARE"
    """The text `$NAME` stays."""
    SENDS_NOTHING = "SENDS_NOTHING"
    """Codex leaves the header out."""
    OPENS_NOTHING = "OPENS_NOTHING"
    """Codex does not open the server."""


@dataclass(frozen=True, slots=True)
class Variable:
    """An environment variable, whose value the host puts in the text."""

    name: str
    default: str | None = None
    unset: Unset = Unset.KEEPS_BRACES

    def spelled(self) -> str:
        return f"${{{self.name}}}" if self.default is None else f"${{{self.name}:-{self.default}}}"


type Text = tuple[str | Root | Variable, ...]
"""A string of a server. A `str` in it reaches the server as it is."""


@dataclass(frozen=True, slots=True)
class InSession:
    """The server starts in the working directory of the session."""


@dataclass(frozen=True, slots=True)
class InPlugin:
    """The server starts in a directory of the plugin. `.` is the plugin itself."""

    path: str = "."


@dataclass(frozen=True, slots=True)
class Elsewhere:
    """The server starts in a directory that no other host can name."""

    spelled: str


type Directory = InSession | InPlugin | Elsewhere


@dataclass(frozen=True, slots=True)
class Process:
    """A server that the host starts."""

    command: Text
    args: tuple[Text, ...]
    env: tuple[tuple[str, Text], ...]
    passed: tuple[str, ...]
    """The variables that the file passes by name. Only Codex needs that."""
    directory: Directory


class Transport(StrEnum):
    HTTP = "http"
    SSE = "sse"


@dataclass(frozen=True, slots=True)
class Remote:
    """A server at a URL."""

    transport: Transport
    url: Text
    headers: tuple[tuple[str, Text], ...]


class Switch(StrEnum):
    ON = "ON"
    OFF = "OFF"


@dataclass(frozen=True, slots=True)
class Server:
    name: str
    run: Process | Remote
    switch: Switch
    unmodeled: tuple[str, ...]
    """The fields that xchg does not read."""


@dataclass(frozen=True, slots=True)
class Unstarted:
    """An entry from which the origin starts no server."""

    name: str
    reason: str


@dataclass(frozen=True, slots=True)
class Undecided:
    """An entry that the origin takes, and no run shows with which value."""

    name: str
    reason: str


@dataclass(frozen=True, slots=True)
class PassedOver:
    """An entry without a command. Copilot starts no server from it, and the other ones of the file."""

    name: str
    reason: str


type Entry = Server | Unstarted | Undecided | PassedOver


@dataclass(frozen=True, slots=True)
class ServerFile:
    servers: tuple[Entry, ...]
    unwrapped: frozenset[str]
    """The fields of the file that state a server. Empty when the field `mcpServers` has them all."""


@dataclass(frozen=True, slots=True)
class NoServerFile:
    """A file from which no host reads a server."""

    reason: str


@dataclass(frozen=True, slots=True)
class Written:
    """A server in the form of the target, and what is different there."""

    entry: JsonObject
    lost: tuple[str, ...]
    """Each part that the target cannot state."""
    changed: tuple[str, ...]
    """Each part that does something else on the target."""


@dataclass(frozen=True, slots=True)
class LeftOut:
    """A server that the target cannot run as its author wrote it."""

    reason: str


_CLAUDE_ROOT = "CLAUDE_PLUGIN_ROOT"
_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_BRACED = re.compile(rf"\$\{{(?P<name>{_NAME})(?::-(?P<default>[^}}]*))?\}}")
_ANY = re.compile(rf"\$(?:\{{(?P<name>{_NAME})(?::-(?P<default>[^}}]*))?\}}|(?P<bare>{_NAME}))")
_NOTHING = re.compile(r"(?!)")
_NAMED = re.compile(rf"\$\{{?({_NAME})")
"""A variable that a shell or a host can expand, in text that one host does not expand."""
_CODEX_NAME = re.compile(r"[A-Za-z0-9_./:@-]+")
"""A name of a server that Codex takes. It took none with a space or a letter outside of ASCII."""
_PART_OF_NAME = re.compile(r"[\w.-]")


def _expanded(host: HookHost) -> re.Pattern[str]:
    """What a host replaces in a string of a server."""
    match host:
        case HookHost.CLAUDE:
            return _BRACED
        case HookHost.CODEX:
            return _NOTHING
        case HookHost.COPILOT:
            return _ANY


def _roots(host: HookHost) -> tuple[str, ...]:
    """The variables in which a host gives a server the directory of its plugin."""
    match host:
        case HookHost.CLAUDE:
            return (_CLAUDE_ROOT,)
        case HookHost.CODEX:
            return ()
        case HookHost.COPILOT:
            return ("PLUGIN_ROOT", "COPILOT_PLUGIN_ROOT", _CLAUDE_ROOT)


OF_PI = frozenset({"XCHG_PLUGIN_ROOT", "PLUGIN_ROOT", _CLAUDE_ROOT, "CLAUDE_PROJECT_DIR"})
"""The variables that the extension of a Pi package sets for a server."""
_OF_A_PLUGIN = re.compile(
    rf"(?<!\w)(?:{'|'.join(sorted(OF_PI))}|COPILOT_PLUGIN_ROOT|CLAUDE_PLUGIN_DATA"
    r"|CLAUDE_PLUGIN_OPTION_\w+)(?![\w=])",
    re.ASCII,
)
"""A variable of a plugin by its name alone, as in `printenv PLUGIN_ROOT`. `=` gives it a value."""


def sets(host: Origin, name: str) -> bool:
    """Whether the host itself sets a variable, so another host has no value for it."""
    match host:
        case HostName.PI:
            return name in OF_PI
        case HookHost():
            return name in _roots(host) or name.startswith(f"{host.name}_")


def _shown(host: Origin) -> str:
    return host.value.capitalize()


# Reading


def read(host: HookHost, data: bytes, where: str) -> ServerFile | NoServerFile:
    """The servers that a host starts from a file.

    Each host takes them from `mcpServers`, or from the file itself when it has no such field.
    """
    try:
        raw = obj(load(data, where), where)
        unwrapped = frozenset[str]() if SERVERS in raw else unwrapped_names(raw)
        named = (
            obj(raw[SERVERS], f"{where}.{SERVERS}")
            if SERVERS in raw
            else _entries(host, raw, unwrapped)
        )
    except Rejected as error:
        if error.code not in {"INVALID_JSON", "INVALID_SHAPE"}:
            raise
        return NoServerFile(error.message)
    servers = tuple(_entry(host, name, value) for name, value in named.items())
    return ServerFile(_together(host, servers), unwrapped)


def copilot_default_file(files: Mapping[str, File], plugin: str) -> str | None:
    """The one MCP file that Copilot finds by its place, before it asks a legacy manifest.

    It passes over a file that is no JSON object, or that has a wrong entry.
    """
    return next(
        (
            path
            for path in COPILOT_DEFAULT_MCP
            if path in files and _usable(files[path].data, f"{plugin}: {path}")
        ),
        None,
    )


def _usable(data: bytes, where: str) -> bool:
    match read(HookHost.COPILOT, data, where):
        case NoServerFile():
            return False
        case ServerFile(servers=servers):
            return not any(isinstance(each, Unstarted) for each in servers)


def unwrapped_names(raw: JsonObject) -> frozenset[str]:
    """The names of the servers in a file without the field `mcpServers`."""
    return frozenset(
        name
        for name, value in raw.items()
        if isinstance(value, dict) and ("command" in value or "url" in value)
    )


def _entries(host: HookHost, raw: JsonObject, unwrapped: frozenset[str]) -> JsonObject:
    """What the host takes for entries there. For Copilot another object is a wrong one."""
    match host:
        case HookHost.CLAUDE | HookHost.CODEX:
            return {name: raw[name] for name in raw if name in unwrapped}
        case HookHost.COPILOT if unwrapped:
            return {name: value for name, value in raw.items() if isinstance(value, dict)}
        case HookHost.COPILOT:
            return {}


def _together(host: HookHost, servers: tuple[Entry, ...]) -> tuple[Entry, ...]:
    """The servers of one file. Copilot reads none of them when one is wrong."""
    match host:
        case HookHost.CLAUDE | HookHost.CODEX:
            return servers
        case HookHost.COPILOT:
            wrong = next((each for each in servers if isinstance(each, Unstarted)), None)
            if wrong is None:
                return servers
            reason = f"Copilot reads no server of a file with a wrong entry: {wrong.reason}"
            return tuple(Unstarted(each.name, reason) for each in servers)


def _entry(host: HookHost, name: str, value: Json) -> Entry:
    try:
        _named(host, name)
        raw = obj(value, name)
        switch = _switch(host, raw, name)
        _limits(host, raw, name)
        transport = _transport(host, raw, name)
        run = (
            _process(host, raw, name) if transport is None else _remote(host, raw, name, transport)
        )
    except Rejected as error:
        if error.code == _UNSUPPORTED:
            raise
        if error.code == _UNDECIDED:
            return Undecided(name, error.message)
        return Unstarted(name, error.message)
    if isinstance(run, Process) and not run.command:
        return PassedOver(name, f"{name}.command is empty")
    return Server(name, run, switch, tuple(sorted(raw.keys() - _fields(host, run))))


def _named(host: HookHost, name: str) -> None:
    """Reject a name with which no run showed that the host starts a server."""
    match host:
        case HookHost.CLAUDE | HookHost.COPILOT:
            pass
        case HookHost.CODEX:
            if not _CODEX_NAME.fullmatch(name):
                raise Rejected("INVALID_NAME", _CODEX_NAMES)


_CODEX_NAMES = (
    "no run shows that Codex starts a server whose name has another character than an ASCII letter, "
    "a digit, or one of _ . / : @ -"
)


def _switch(host: HookHost, raw: JsonObject, name: str) -> Switch:
    match host:
        case HookHost.CLAUDE:
            return Switch.ON
        case HookHost.CODEX:
            return _on(raw.get("enabled", True), f"{name}.enabled", off=False)
        case HookHost.COPILOT:
            return _on(raw.get("disabled", False), f"{name}.disabled", off=True)


def _limits(host: HookHost, raw: JsonObject, name: str) -> None:
    """Reject a field that xchg does not carry and whose type Copilot checks."""
    match host:
        case HookHost.CLAUDE | HookHost.CODEX:
            return
        case HookHost.COPILOT:
            pass
    timeout = raw.get("timeout", 1)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, int | float)
        or timeout <= 0
        or timeout % 1
    ):
        raise Rejected("INVALID_SHAPE", f"{name}.timeout must be a whole number above 0")
    _ = [string(tool, f"{name}.tools") for tool in array(raw.get("tools", []), f"{name}.tools")]


def replaces(server: Entry) -> bool:
    """Whether Claude starts this server in place of one with its name in `.mcp.json`.

    It falls back to that one when it cannot start this one. An undecided one counts as started.
    """
    match server:
        case Server() | Undecided():
            return True
        case Unstarted() | PassedOver():
            return False


def _on(stated: Json, where: str, *, off: bool) -> Switch:
    """The state of a switch. A host starts no server whose switch has another type."""
    if not isinstance(stated, bool):
        raise Rejected("INVALID_SHAPE", f"{where} must be true or false")
    return Switch.OFF if stated is off else Switch.ON


def _transport(host: HookHost, raw: JsonObject, name: str) -> Transport | None:
    """How the host reaches a server at a URL, or None for a server that it starts."""
    match host:
        case HookHost.CODEX if "url" in raw and "command" in raw:
            raise Rejected("INVALID_SHAPE", f"{name} has a command and a URL")
        case HookHost.CODEX:
            return Transport.HTTP if "url" in raw else None
        case HookHost.CLAUDE if "url" in raw and not raw.keys() & {"type", "command"}:
            raise Rejected(
                "INVALID_SHAPE", f"{name} has a URL without a type, which Claude does not open"
            )
        case HookHost.COPILOT if "url" in raw and not raw.keys() & {"type", "command"}:
            return Transport.HTTP
        case HookHost.CLAUDE | HookHost.COPILOT:
            return _stated_transport(host, raw.get("type", "stdio"), name)


_OTHERS_OF_CLAUDE = ("ws", "sse-ide", "ws-ide", "sdk", "claudeai-proxy")
"""Each took its name from a server of `.mcp.json` in a run, so Claude accepts it."""


def _stated_transport(host: HookHost, stated: Json, name: str) -> Transport | None:
    if stated in _process_types(host):
        return None
    if stated in ("http", "streamable-http"):
        return Transport.HTTP
    if stated == "sse":
        return Transport.SSE
    if host is HookHost.CLAUDE and stated in _OTHERS_OF_CLAUDE:
        raise Rejected(
            _UNDECIDED, f"{name}.type is {stated!r}, a transport of Claude that xchg does not model"
        )
    raise Rejected("INVALID_SHAPE", f"{name}.type is {stated!r}, which {_shown(host)} does not run")


def _process_types(host: HookHost) -> tuple[str, ...]:
    """The values of `type` for a server that the host starts."""
    match host:
        case HookHost.CLAUDE:
            return ("stdio",)
        case HookHost.CODEX:
            return ()
        case HookHost.COPILOT:
            return ("stdio", "local")


def _fields(host: HookHost, run: Process | Remote) -> frozenset[str]:
    """The fields that xchg reads. Codex starts a server whatever its `type` is."""
    match run, host:
        case Process(), HookHost.CLAUDE:
            return frozenset({"type", "command", "args", "env"})
        case Process(), HookHost.CODEX:
            return frozenset({"type", "command", "args", "env", "env_vars", "cwd", "enabled"})
        case Process(), HookHost.COPILOT:
            return frozenset({"type", "command", "args", "env", "cwd", "disabled"})
        case Remote(), HookHost.CLAUDE:
            return frozenset({"type", "url", "headers"})
        case Remote(), HookHost.CODEX:
            return frozenset({"type", "url", "enabled", *_CODEX_HEADERS})
        case Remote(), HookHost.COPILOT:
            return frozenset({"type", "url", "headers", "disabled"})


_CODEX_HEADERS = ("http_headers", "env_http_headers", "bearer_token_env_var")


def _text(host: HookHost, value: str) -> Text:
    """The parts of a string, as the host expands it."""
    parts: list[str | Root | Variable] = []
    end = 0
    for found in _expanded(host).finditer(value):
        parts.append(value[end : found.start()])
        end = found.end()
        name = found["name"] or found["bare"]
        unset = Unset.KEEPS_BARE if found["name"] is None else Unset.KEEPS_BRACES
        parts.append(Root() if name in _roots(host) else Variable(name, found["default"], unset))
    parts.append(value[end:])
    return tuple(part for part in parts if part != "")


def _named_texts(host: HookHost, raw: JsonObject, key: str, name: str) -> dict[str, Text]:
    at = f"{name}.{key}"
    return {
        each: _text(host, string(value, f"{at}.{each}"))
        for each, value in obj(raw.get(key, {}), at).items()
    }


def _process(host: HookHost, raw: JsonObject, name: str) -> Process:
    args = f"{name}.args"
    return _entered(
        host,
        Process(
            _command(host, raw, name),
            tuple(_text(host, string(arg, args)) for arg in array(raw.get("args", []), args)),
            tuple(_named_texts(host, raw, "env", name).items()),
            _passed(host, raw, name),
            _directory(host, raw, name),
        ),
    )


def _command(host: HookHost, raw: JsonObject, name: str) -> Text:
    """The command. Copilot takes an empty one, and then starts only the other servers."""
    where = f"{name}.command"
    match host:
        case HookHost.CLAUDE | HookHost.CODEX:
            return _text(host, text(raw.get("command"), where))
        case HookHost.COPILOT:
            return _text(host, string(raw.get("command"), where))


def _passed(host: HookHost, raw: JsonObject, name: str) -> tuple[str, ...]:
    """The variables that the file passes by name. The other hosts pass all of theirs."""
    match host:
        case HookHost.CLAUDE | HookHost.COPILOT:
            return ()
        case HookHost.CODEX:
            return texts(raw.get("env_vars", []), f"{name}.env_vars")


def _directory(host: HookHost, raw: JsonObject, name: str) -> Directory:
    """Where the host starts the server. Claude reads no `cwd`."""
    match host:
        case HookHost.CLAUDE:
            return InSession()
        case HookHost.CODEX:
            return (
                _codex_directory(text(raw["cwd"], f"{name}.cwd")) if "cwd" in raw else InSession()
            )
        case HookHost.COPILOT:
            return (
                _copilot_directory(string(raw["cwd"], f"{name}.cwd"))
                if "cwd" in raw
                else InPlugin()
            )


def _codex_directory(stated: str) -> Directory:
    """No run shows that Codex takes a `~` at the start for a directory of the plugin."""
    return Elsewhere(stated) if stated.split("/")[0] == "~" else _below(stated)


def _copilot_directory(stated: str) -> Directory:
    match _text(HookHost.COPILOT, stated):
        case ():
            return InSession()
        case (str() as path,) if posixpath.normpath(path) == ".":
            return InSession()
        case (Root(),):
            return InPlugin()
        case (Root(), str() as path) if path.startswith("/"):
            return _below("." + path)
        case _:
            return Elsewhere(stated)


def _below(stated: str) -> InPlugin | Elsewhere:
    path = posixpath.normpath(stated)
    outside = path == ".." or path.startswith(("/", "../"))
    return Elsewhere(stated) if outside else InPlugin(path)


_NO_ANSWER = (
    "has an international domain name, and xchg cannot say whether Copilot takes it. If it does not, "
    "it reads no server of the file"
)
_NO_URL = "is no URL before Copilot replaces its variables, and it then reads no server"


def _remote(host: HookHost, raw: JsonObject, name: str, transport: Transport) -> Remote:
    if host is HookHost.CLAUDE and raw.get("url") == "":
        # Claude takes the entry, and its name from a server of `.mcp.json`.
        _ = _named_texts(host, raw, "headers", name)
        raise Rejected(_UNDECIDED, f"{name}.url is empty")
    url = _text(host, text(raw.get("url"), f"{name}.url"))
    match host:
        case HookHost.CLAUDE:
            return Remote(transport, url, _once(name, _named_texts(host, raw, "headers", name)))
        case HookHost.COPILOT:
            _check_copilot_url(text(raw.get("url"), f"{name}.url"), name)
            return Remote(transport, url, _once(name, _named_texts(host, raw, "headers", name)))
        case HookHost.CODEX:
            headers = _named_texts(host, raw, "http_headers", name)
            at = f"{name}.env_http_headers"
            for header, variable in obj(raw.get("env_http_headers", {}), at).items():
                if header in headers:
                    raise _twice(name, header)
                headers[header] = (
                    Variable(text(variable, f"{at}.{header}"), unset=Unset.SENDS_NOTHING),
                )
            if "bearer_token_env_var" in raw:
                token = text(raw["bearer_token_env_var"], f"{name}.bearer_token_env_var")
                if "Authorization" in headers:
                    raise _twice(name, "Authorization")
                headers["Authorization"] = ("Bearer ", Variable(token, unset=Unset.OPENS_NOTHING))
            return Remote(transport, url, _once(name, headers))


def _once(name: str, headers: dict[str, Text]) -> tuple[tuple[str, Text], ...]:
    """The headers, when no two of them are one header in another case."""
    seen: set[str] = set()
    for header in headers:
        if header.lower() in seen:
            raise _twice(name, header)
        seen.add(header.lower())
    return tuple(headers.items())


_UNDECIDED = "UNDECIDED_SERVER"
_UNSUPPORTED = "UNSUPPORTED_SERVERS"


def _twice(name: str, header: str) -> Rejected:
    detail = f"{name} states the header {header} twice, and no run shows which value the host sends"
    return Rejected(_UNDECIDED, detail)


# Claude starts each server in the directory of the session, so a shell enters the other one.


def _enter(directory: InPlugin) -> str:
    below = "" if directory.path == "." else "/" + shlex.quote(directory.path)
    return f'cd "${_CLAUDE_ROOT}"{below} && exec "$0" "$@"'


_ENTER = re.compile(rf'cd "\${_CLAUDE_ROOT}"(?:/(?P<path>.+))? && exec "\$0" "\$@"')


def _entered(host: HookHost, run: Process) -> Process:
    """The server that the shell of `_enter` starts, or the server itself without that shell."""
    match host:
        case HookHost.CLAUDE:
            return _without_shell(run)
        case HookHost.CODEX | HookHost.COPILOT:
            return run


def _without_shell(run: Process) -> Process:
    match run:
        case Process(command=("sh",), args=(("-c",), (str() as script,), command, *args)) if (
            found := _ENTER.fullmatch(script)
        ) is not None:
            directory = InPlugin(_unquoted(found["path"]) if found["path"] else ".")
            if _enter(directory) == script:
                return Process(command, tuple(args), run.env, run.passed, directory)
            return run
        case _:
            return run


def _unquoted(path: str) -> str:
    """A path that `shlex.quote` wrote."""
    return path.removeprefix("'").removesuffix("'").replace("'\"'\"'", "'")


# Writing


def passes(
    origin: Origin, target: HookHost, servers: Iterable[Entry], entries: JsonObject
) -> tuple[str, ...]:
    """What the target does with the variables of the servers that it starts from these entries."""
    match target:
        case HookHost.CLAUDE | HookHost.COPILOT:
            return ()
        case HookHost.CODEX:
            fields = {field for name, entry in entries.items() for field in obj(entry, name)}
            if not any(_states_by_name(server, entries) for server in servers):
                fields -= {"env_vars"}
            return (
                *((_CODEX_ENVIRONMENT,) if "command" in fields else ()),
                *(
                    f"When {variable} is not set, Codex {does}, and {_shown(origin)} uses the text "
                    "${NAME}"
                    for field, variable, does in _CODEX_UNSET
                    if field in fields
                ),
            )


def _states_by_name(server: Entry, entries: JsonObject) -> bool:
    """Whether `env` of the server has a variable that `env_vars` names now.

    A shell of the server reads the other names, and an unset one is empty on each host.
    """
    match server:
        case Server(run=Process(env=env)) if server.name in entries:
            named = obj(entries[server.name], server.name).get("env_vars", [])
            return isinstance(named, list) and any(name in named for name, _ in env)
        case Server() | Undecided() | Unstarted() | PassedOver():
            return False


_CODEX_ENVIRONMENT = (
    "Codex passes a server only a few variables, such as HOME and PATH, and those that it names"
)
_CODEX_UNSET = (
    ("env_vars", "a variable of env_vars", "does not pass it"),
    ("env_http_headers", "a variable of env_http_headers", "leaves the header out"),
    ("bearer_token_env_var", "the variable of bearer_token_env_var", "does not open the server"),
)


@dataclass(frozen=True, slots=True)
class _Said:
    text: str
    changed: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Route:
    """The two hosts, and the directory of the plugin where the target starts the server."""

    origin: Origin
    target: HookHost
    start: InPlugin | None = None

    def say(self, value: Text) -> _Said | LeftOut:
        """The string that gives the server the same text on the target."""
        words: list[str] = []
        changed: list[str] = []
        for i, part in enumerate(value):
            match part:
                case Root():
                    before = words[-1] if words else ""
                    after = value[i + 1] if i + 1 < len(value) else ""
                    spelled = self._root(before, after if isinstance(after, str) else "$")
                case Variable():
                    spelled = self._variable(part)
                    changed += self._unset(part)
                case str():
                    spelled = self._literal(part)
                    changed += [
                        f"{_shown(self.target)} puts the value of a variable in place of {it[0]}, "
                        f"which {_shown(self.origin)} leaves"
                        for it in _expanded(self.target).finditer(part)
                    ]
            if isinstance(spelled, LeftOut):
                return spelled
            words.append(spelled)
        return _Said("".join(words), tuple(changed))

    def _root(self, before: str, after: str) -> str | LeftOut:
        match self.target:
            case HookHost.CLAUDE:
                return f"${{{_CLAUDE_ROOT}}}"
            case HookHost.COPILOT:
                return "${PLUGIN_ROOT}"
            case HookHost.CODEX:
                joined = before.endswith("/") or _PART_OF_NAME.match(after) is not None
                if self.start is None or joined:
                    return LeftOut(
                        "Codex does not give a server the directory of the plugin, and a relative "
                        "path does not fit here"
                    )
                return posixpath.relpath(".", self.start.path)

    def _variable(self, variable: Variable) -> str | LeftOut:
        if (only := self.only_origin_sets(variable.name)) is not None:
            return only
        match self.target:
            case HookHost.CLAUDE | HookHost.COPILOT:
                if variable.default is not None and "$" in variable.default:
                    return LeftOut(f"xchg does not model the default in {variable.spelled()}")
                return variable.spelled()
            case HookHost.CODEX:
                return LeftOut(f"Codex does not expand {variable.spelled()}")

    def _unset(self, variable: Variable) -> tuple[str, ...]:
        """What the target does when a variable is not set, if that differs."""
        target = _shown(self.target)
        match variable.unset:
            case Unset.KEEPS_BRACES:
                return ()
            case Unset.KEEPS_BARE:
                return (
                    f"${variable.name} is now {variable.spelled()}, and {target} leaves that text "
                    "when the variable is not set",
                )
            case Unset.SENDS_NOTHING:
                return (self._header(variable, "sends no such header"),)
            case Unset.OPENS_NOTHING:
                return (self._header(variable, "does not open the server"),)

    def _header(self, variable: Variable, does: str) -> str:
        return (
            f"The variable {variable.name} is in a header: when it is not set, {_shown(self.target)} "
            f"sends the text {variable.spelled()}, and {_shown(self.origin)} {does}"
        )

    def only_origin_sets(self, name: str) -> LeftOut | None:
        """Why the target has no value for a variable, or None when it can have one."""
        if sets(self.origin, name) and not sets(self.target, name):
            return LeftOut(f"only {_shown(self.origin)} sets {name}")
        return None

    def _literal(self, literal: str) -> str | LeftOut:
        """The text itself, unless a shell would read a variable in it that the target lacks."""
        for found in _NAMED.finditer(literal):
            if (only := self.only_origin_sets(found[1])) is not None:
                return only
        return literal

    def read(self, word: Text, own: Collection[str]) -> LeftOut | None:
        """Why a word of a server from Pi can name a variable with another value on the target.

        `own` has the variables that the server itself states.
        """
        if self.origin is not HostName.PI:
            return None
        for literal in (part for part in word if isinstance(part, str)):
            for name in (*_NAMED.findall(literal), *_OF_A_PLUGIN.findall(literal)):
                if name not in own and sets(self.origin, name) != sets(self.target, name):
                    one = self.origin if sets(self.origin, name) else self.target
                    return LeftOut(f"only {_shown(one)} sets {name}")
        return None


def write(origin: Origin, target: HookHost, server: Entry) -> Written | LeftOut:
    """A server of `origin` in the form of another host."""
    if isinstance(server, Unstarted | Undecided | PassedOver):
        return LeftOut(server.reason)
    try:
        _named(target, server.name)
    except Rejected as error:
        return LeftOut(error.message)
    match server.run:
        case Process() as run:
            written = _write_process(origin, target, run)
        case Remote() as run:
            written = _write_remote(origin, target, run)
    if isinstance(written, LeftOut):
        return written
    off = _off(target) if server.switch is Switch.OFF else {}
    if isinstance(off, LeftOut):
        return off
    unmodeled = tuple(f"xchg does not model the field {each}" for each in server.unmodeled)
    return Written({**written.entry, **off}, (*written.lost, *unmodeled), written.changed)


def _off(target: HookHost) -> JsonObject | LeftOut:
    match target:
        case HookHost.CLAUDE:
            return LeftOut("it is off, and no field of Claude keeps a server off")
        case HookHost.CODEX:
            return {"enabled": False}
        case HookHost.COPILOT:
            return {"disabled": True}


def _shell(target: HookHost, directory: InSession | InPlugin) -> list[Json]:
    """The words before the command that enter the directory. Only Claude has no field for it."""
    match target, directory:
        case HookHost.CLAUDE, InPlugin():
            return ["sh", "-c", _enter(directory)]
        case (HookHost.CLAUDE, InSession()) | (HookHost.CODEX | HookHost.COPILOT, _):
            return []


def _start(
    target: HookHost, run: Process, directory: InSession | InPlugin
) -> tuple[InSession | InPlugin, tuple[str, ...]]:
    """Where the target starts the server, and what differs when a text holds the plugin's root."""
    given = any(Root() in each for each in (*run.args, *(value for _, value in run.env)))
    match target, directory:
        case HookHost.CLAUDE | HookHost.COPILOT, _:
            return directory, ()
        case HookHost.CODEX, InSession() if given or Root() in run.command:
            return InPlugin(), (_MOVED, *((_RELATIVE,) if given else ()))
        case HookHost.CODEX, InPlugin() if given:
            return directory, (_RELATIVE,)
        case HookHost.CODEX, _:
            return directory, ()


_MOVED = (
    "The server starts in the directory of the plugin and not in the one of the session, because Codex "
    "gives a server the files of its plugin in no other way"
)
_RELATIVE = (
    "The path of the plugin in its arguments or its environment is now relative to the directory where "
    "the server starts, so it is wrong in another directory"
)


def _write_process(origin: Origin, target: HookHost, run: Process) -> Written | LeftOut:
    if isinstance(run.directory, Elsewhere):
        return LeftOut(f"its cwd {run.directory.spelled} is not in the plugin")
    if isinstance(run.directory, InPlugin) and _expanded(target).search(run.directory.path):
        return LeftOut(f"{_shown(target)} replaces a variable in its cwd {run.directory.path}")
    directory, differs = _start(target, run, run.directory)
    changed = list(differs)
    start = directory if isinstance(directory, InPlugin) else None
    route = _Route(origin, target, start)
    words = _shell(target, directory)
    env = _write_env(route, run)
    own = obj(env.entry.get("env", {}), "env").keys()
    for value in (run.command, *run.args):
        said = route.read(value, own) or route.say(value)
        if isinstance(said, LeftOut):
            return said
        words.append(said.text)
        changed += said.changed
    command, *args = words
    entry: JsonObject = {"command": command}
    if args:
        entry["args"] = args
    entry.update(env.entry)
    entry.update(_cwd(target, directory))
    return Written(entry, env.lost, (*changed, *env.changed))


def _cwd(target: HookHost, directory: InSession | InPlugin) -> JsonObject:
    """The field for the directory. For Claude the shell of `_enter` is in the command."""
    match target, directory:
        case (HookHost.CLAUDE, _) | (HookHost.CODEX, InSession()):
            return {}
        case HookHost.COPILOT, InPlugin(path="."):
            return {}
        case HookHost.CODEX, InPlugin(path=path):
            return {"cwd": "." if path == "." else "./" + path}
        case HookHost.COPILOT, InSession():
            return {"cwd": "."}
        case HookHost.COPILOT, InPlugin(path=path):
            return {"cwd": "${PLUGIN_ROOT}/" + path}


def _write_env(route: _Route, run: Process) -> Written:
    """The fields for the environment. Claude and Copilot pass all of theirs without a name."""
    env: JsonObject = {}
    passed: list[str] = []
    lost = [
        f"env_vars {name}: {only.reason}"
        for name in run.passed
        if (only := route.only_origin_sets(name)) is not None
    ]
    changed: list[str] = []
    for name, value in run.env:
        if not re.fullmatch(_NAME, name):
            lost.append(f"env {name}: it is no name of a variable")
            continue
        if _is_variable(value, name) and _by_name(route.target):
            if (only := route.only_origin_sets(name)) is not None:
                lost.append(f"env {name}: {only.reason}")
            else:
                passed.append(name)
            continue
        said = route.say(value)
        if isinstance(said, LeftOut):
            lost.append(f"env {name}: {said.reason}")
            continue
        env[name] = said.text
        changed += said.changed
    passed += _read_by_shell(route, run, {name for name, _ in run.env}.union(passed))
    fields: JsonObject = {"env": env} if env else {}
    if passed:
        fields["env_vars"] = list[Json](passed)
    return Written(fields, tuple(lost), tuple(changed))


GIVEN_BY_CODEX = frozenset({"HOME", "PATH", "PWD", "TMPDIR"})
"""All that Codex 0.180.0 gives a server without a name. It has no variable of the plugin."""


def _read_by_shell(route: _Route, run: Process, stated: Collection[str]) -> list[str]:
    """Variables of the session in text that no host expands, so that a shell of the server can.

    The other hosts give a server the whole environment. Codex needs each name. A name can be one
    that only the shell knows. That does no harm, because the first host passes such a variable too.
    """
    if not _by_name(route.target):
        return []
    plain = [part for each in (run.command, *run.args) for part in each if isinstance(part, str)]
    read = dict.fromkeys(name for part in plain for name in _NAMED.findall(part))
    return [
        name
        for name in read
        if name not in GIVEN_BY_CODEX
        and name not in stated
        and not sets(route.origin, name)
        and not sets(route.target, name)
    ]


def _is_variable(value: Text, name: str) -> bool:
    """Whether a text is the variable itself."""
    match value:
        case (Variable(name=found, default=None),):
            return found == name
        case _:
            return False


def _by_name(target: HookHost) -> bool:
    """Whether the target passes a variable by its name alone."""
    match target:
        case HookHost.CLAUDE | HookHost.COPILOT:
            return False
        case HookHost.CODEX:
            return True


def _write_remote(origin: Origin, target: HookHost, run: Remote) -> Written | LeftOut:
    route = _Route(origin, target)
    url = route.say(run.url)
    if isinstance(url, LeftOut):
        return url
    if target is HookHost.COPILOT and (spoils := _spoils(url.text)) is not None:
        return spoils
    match target:
        case HookHost.CLAUDE | HookHost.COPILOT:
            headers, lost, changed = _plain_headers(route, run.headers)
            entry: JsonObject = {"type": run.transport.value, "url": url.text}
            if headers:
                entry["headers"] = headers
        case HookHost.CODEX if run.transport is Transport.SSE:
            return LeftOut("Codex does not open an sse server")
        case HookHost.CODEX:
            fields, plain, unset = _codex_headers(route, run.headers)
            headers, lost, changed = _plain_headers(route, plain)
            lost = (*unset, *lost)
            entry = {"url": url.text, **({"http_headers": headers} if headers else {}), **fields}
    return Written(entry, lost, (*url.changed, *changed))


def _check_copilot_url(url: str, name: str) -> None:
    match check(url):
        case Verdict.URL:
            pass
        case Verdict.NO_URL:
            raise Rejected("INVALID_SHAPE", f"{name}.url {_NO_URL}")
        case Verdict.UNCHECKED:
            raise Rejected(_UNSUPPORTED, f"{name}.url {_NO_ANSWER}")


def _spoils(url: str) -> LeftOut | None:
    """Why Copilot can refuse the whole file because of this URL."""
    match check(url):
        case Verdict.URL:
            return None
        case Verdict.NO_URL:
            return LeftOut(f"its url {_NO_URL} of the file")
        case Verdict.UNCHECKED:
            return LeftOut(f"its url {_NO_ANSWER}")


def _plain_headers(
    route: _Route, headers: Iterable[tuple[str, Text]]
) -> tuple[JsonObject, tuple[str, ...], tuple[str, ...]]:
    written: JsonObject = {}
    lost: list[str] = []
    changed: list[str] = []
    for name, value in headers:
        match route.say(value):
            case LeftOut(reason=reason):
                lost.append(f"header {name}: {reason}")
            case _Said() as said:
                written[name] = said.text
                changed += said.changed
    return written, tuple(lost), tuple(changed)


def _codex_headers(
    route: _Route, headers: Iterable[tuple[str, Text]]
) -> tuple[JsonObject, list[tuple[str, Text]], tuple[str, ...]]:
    """The fields of Codex for a header from one variable, the other headers, and what is lost."""
    fields: JsonObject = {}
    variables: JsonObject = {}
    plain: list[tuple[str, Text]] = []
    lost: list[str] = []
    for name, value in headers:
        match value:
            case (Variable(name=variable),) | (str(), Variable(name=variable)) if (
                only := route.only_origin_sets(variable)
            ) is not None:
                lost.append(f"header {name}: {only.reason}")
            case (Variable(name=variable, default=None),):
                variables[name] = variable
            case ("Bearer ", Variable(name=variable, default=None)) if (
                name.lower() == "authorization"
            ):
                fields["bearer_token_env_var"] = variable
            case _:
                plain.append((name, value))
    if variables:
        fields["env_http_headers"] = variables
    return fields, plain, tuple(lost)
