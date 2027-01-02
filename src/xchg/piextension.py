"""The data file of the Pi extension that xchg owns: what one plugin gives to a Pi session.

A projection writes it as `xchg/plugin.json` in a Pi package, next to one fixed JavaScript file
that reads it. `schema/PiExtension.pkl` is its contract.

Each type checks its own fields when it constructs and raises `Refused`. `encode` and `decode`
are the only codec. `decode` gives a `Refusal` for bad input and raises nothing. The bindings
inside go through the codec of `hookbinding`.

The JavaScript file runs the commands and opens the URLs of this document. So each text has a
type of its own that admits only what is safe to act on, and after
the read the file checks only a text in which it replaced a variable.
Each text and each list also has a bound, and a longer one is refused before a pattern reads it.
`conformance/pi-extension/bounds.json` lists the bounds for a third reader.
"""

from __future__ import annotations

import json
import re
from dataclasses import InitVar, dataclass
from enum import Enum, StrEnum
from typing import TYPE_CHECKING, ClassVar, override

from xchg import hookbinding
from xchg.hookbinding import Payload, PreTool, PromptSubmit, SessionStart, Stop
from xchg.jsonvalue import IDENTITY, Json, Rejected, dumps, encodable, load

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping

    from xchg.hookbinding import Binding
    from xchg.jsonvalue import JsonObject

TYPE = "PI_EXTENSION"
SCHEMA_VERSION = 1


class Runtime(Enum):
    """The contract between the data file and the JavaScript file, which states the same number."""

    V1 = 1


class Reason(StrEnum):
    """Why a document or a value is refused."""

    INVALID_JSON = "INVALID_JSON"
    """The bytes are no JSON document that `jsonvalue.load` reads."""
    WRONG_DOCUMENT = "WRONG_DOCUMENT"
    """The field `type` names another document."""
    UNSUPPORTED_SCHEMA_VERSION = "UNSUPPORTED_SCHEMA_VERSION"
    UNSUPPORTED_RUNTIME = "UNSUPPORTED_RUNTIME"
    UNKNOWN_FIELD = "UNKNOWN_FIELD"
    MISSING_FIELD = "MISSING_FIELD"
    WRONG_TYPE = "WRONG_TYPE"
    """A value has another JSON type, or in a constructor another Python type."""
    UNKNOWN_TRANSPORT = "UNKNOWN_TRANSPORT"
    UNKNOWN_DIRECTORY = "UNKNOWN_DIRECTORY"
    """The `type` of a working directory is not one of the contract."""
    INVALID_NAME = "INVALID_NAME"
    INVALID_TEXT = "INVALID_TEXT"
    """A command or an argument holds what no process can get."""
    UNSAFE_PATH = "UNSAFE_PATH"
    """A path is not a normalized one below the directory of the plugin."""
    INVALID_ENV = "INVALID_ENV"
    INVALID_URL = "INVALID_URL"
    INVALID_HEADER = "INVALID_HEADER"
    RESERVED_NAME = "RESERVED_NAME"
    """A server cannot state the variable or the header of this name."""
    TOO_LONG = "TOO_LONG"
    TOO_MANY = "TOO_MANY"
    """A list or an object has more entries than `MOST_ENTRIES`."""
    DUPLICATE_NAME = "DUPLICATE_NAME"
    EMPTY_EXTENSION = "EMPTY_EXTENSION"
    UNSERVED_PAYLOAD = "UNSERVED_PAYLOAD"
    """A hook reads `CAMEL_CASE` fields, which the runtime never sends."""
    INVALID_BINDINGS = "INVALID_BINDINGS"
    """`hookbinding.decode` refuses the bindings. A `BindingsRefusal` holds its code."""


class BindingsCode(StrEnum):
    """Each code of a rejection by `hookbinding.decode`."""

    INVALID_SHAPE = "INVALID_SHAPE"
    UNKNOWN_FIELD = "UNKNOWN_FIELD"
    UNSUPPORTED_HOOK_BINDINGS = "UNSUPPORTED_HOOK_BINDINGS"


_PLAIN_KEY = re.compile("[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True, slots=True)
class JsonPath:
    """A place in a document: a key for each object and an index for each array."""

    steps: tuple[str | int, ...]

    def __truediv__(self, step: str | int) -> JsonPath:
        return JsonPath((*self.steps, step))

    @override
    def __str__(self) -> str:
        return "$" + "".join(
            f".{step}"
            if isinstance(step, str) and _PLAIN_KEY.fullmatch(step)
            else f"[{json.dumps(step)}]"
            for step in self.steps
        )


DOCUMENT = JsonPath(())
"""The whole document."""


@dataclass(frozen=True, slots=True)
class Refusal:
    reason: Reason
    at: JsonPath
    detail: str


@dataclass(frozen=True, slots=True)
class BindingsRefusal(Refusal):
    """The refusal of `hookbinding.decode`: `at` is its place in the whole document."""

    code: BindingsCode


class Refused(Rejected):
    """A constructor's answer to an illegal value."""

    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.reason.value, f"{refusal.at}: {refusal.detail}")
        self.refusal = refusal


def _refused(reason: Reason, at: JsonPath, detail: str) -> Refused:
    return Refused(Refusal(reason, at, detail))


MOST_ENTRIES = 256
"""The most entries of each list and each object with free names."""
LONGEST_HOOK_COMMAND = 8192
LONGEST_STATUS = 1024


def _short(text: str, longest: int, at: JsonPath) -> None:
    """Refuse a text with more than this many Unicode code points."""
    if len(text) > longest:
        raise _refused(Reason.TOO_LONG, at, f"has {len(text)} characters, more than {longest}")


def _few(count: int, at: JsonPath) -> None:
    if count > MOST_ENTRIES:
        raise _refused(Reason.TOO_MANY, at, f"has {count} entries, more than {MOST_ENTRIES}")


def _exactly(value: object, kind: type, at: JsonPath) -> None:
    if type(value) is not kind:
        raise _refused(Reason.WRONG_TYPE, at, f"must be {kind.__name__}")


@dataclass(frozen=True, slots=True)
class _Text:
    """One text of the document. Its type says what it admits, so no caller holds raw text.

    `schema/PiExtension.pkl` states the same patterns.
    """

    longest: ClassVar[int]
    pattern: ClassVar[re.Pattern[str]]
    reason: ClassVar[Reason]
    reserved: ClassVar[frozenset[str]] = frozenset()
    """Names, in upper case, that no text of this kind can have in any case."""
    text: str
    where: InitVar[JsonPath]

    def __post_init__(self, where: JsonPath) -> None:
        _exactly(self.text, str, where)
        _short(self.text, self.longest, where)
        if not encodable(self.text) or not self.pattern.fullmatch(self.text):
            raise _refused(self.reason, where, f"{self.text!r} is no {type(self).__name__}")
        if self.text.upper() in self.reserved:
            raise _refused(Reason.RESERVED_NAME, where, f"{self.text!r} belongs to the runtime")


@dataclass(frozen=True, slots=True)
class EntryName(_Text):
    """The name of an instruction, a hook component, or an MCP file: one line."""

    longest: ClassVar[int] = 128
    pattern: ClassVar[re.Pattern[str]] = hookbinding.STATUS
    reason: ClassVar[Reason] = Reason.INVALID_NAME


@dataclass(frozen=True, slots=True)
class PluginName(_Text):
    longest: ClassVar[int] = 128
    pattern: ClassVar[re.Pattern[str]] = IDENTITY
    reason: ClassVar[Reason] = Reason.INVALID_NAME


@dataclass(frozen=True, slots=True)
class ServerName(_Text):
    """The name of a server, which Pi puts into the names of its tools."""

    longest: ClassVar[int] = 128
    pattern: ClassVar[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_-]+")
    reason: ClassVar[Reason] = Reason.INVALID_NAME

    @property
    def namespace(self) -> str:
        """Pi gives two servers whose names differ only in `-` and `_` the same tool names."""
        return self.text.replace("-", "_")


_WHOLE_DOTS = r"\.{0,2}(?![^/])"
"""The rest of a path whose next segment is empty, `.`, or `..`."""


@dataclass(frozen=True, slots=True)
class PluginPath(_Text):
    """A file or a directory below the directory of the plugin, in its normalized form.

    Each such path is one that `paths.canonical` admits. It names the same file when a reader takes
    it as a URL reference: so it has no `%`, `?`, `#`, or control character, no space at an end,
    and no `:` or `|` in the first segment, which make a scheme or a drive. The root variable has
    no meaning in a path that already starts at the root.
    """

    longest: ClassVar[int] = 1024
    pattern: ClassVar[re.Pattern[str]] = re.compile(
        rf"(?!{_WHOLE_DOTS})(?![^\x00]*/{_WHOLE_DOTS})(?![^/]*[:|])(?! )(?![^\x00]* (?![^\x00]))"
        rf"(?![^\x00]*{hookbinding.NEUTRAL_NAME})[^\\%?#\x00-\x1f\x7f]+"
    )
    reason: ClassVar[Reason] = Reason.UNSAFE_PATH


_NAMED = r"\$\{[A-Za-z_][A-Za-z0-9_]*(?::-[^{}\x00]*)?\}"
"""`${NAME}` or `${NAME:-text}`. The extension puts the value of the variable there, or the text when
the variable is not set. Without both it stays as it is, as on Claude."""
_ONLY_NAMED = rf"(?![^\x00]*(?!{_NAMED})\$\{{)"
"""No `${` of the text starts something else."""
_NO_HOME = r"(?!~(?:/|(?![^\x00])))"
"""Pi puts the home directory in place of a `~` at the start, and has no escape for it."""


@dataclass(frozen=True, slots=True)
class Program(_Text):
    """The program that a process runs, which is not blank. No shell reads it."""

    longest: ClassVar[int] = 4096
    pattern: ClassVar[re.Pattern[str]] = re.compile(
        rf"{_ONLY_NAMED}{_NO_HOME}(?![\t\n\r ]*(?![^\x00]))[^\x00]+"
    )
    reason: ClassVar[Reason] = Reason.INVALID_TEXT


@dataclass(frozen=True, slots=True)
class Argument(_Text):
    """One argument of a process. An empty one is legal."""

    longest: ClassVar[int] = 32768
    pattern: ClassVar[re.Pattern[str]] = re.compile(rf"{_ONLY_NAMED}{_NO_HOME}[^\x00]*")
    reason: ClassVar[Reason] = Reason.INVALID_TEXT


@dataclass(frozen=True, slots=True)
class EnvName(_Text):
    longest: ClassVar[int] = 256
    pattern: ClassVar[re.Pattern[str]] = hookbinding.VARIABLE
    reason: ClassVar[Reason] = Reason.INVALID_ENV
    reserved: ClassVar[frozenset[str]] = frozenset(
        ("XCHG_PLUGIN_ROOT", "PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR")
    )


@dataclass(frozen=True, slots=True)
class EnvValue(_Text):
    longest: ClassVar[int] = 32768
    pattern: ClassVar[re.Pattern[str]] = re.compile(rf"{_ONLY_NAMED}[^\x00]*")
    reason: ClassVar[Reason] = Reason.INVALID_ENV


@dataclass(frozen=True, slots=True)
class HeaderName(_Text):
    """A token of RFC 9110."""

    longest: ClassVar[int] = 256
    pattern: ClassVar[re.Pattern[str]] = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
    reason: ClassVar[Reason] = Reason.INVALID_HEADER
    reserved: ClassVar[frozenset[str]] = frozenset(
        ("HOST", "CONTENT-LENGTH", "TRANSFER-ENCODING", "CONNECTION")
    )


@dataclass(frozen=True, slots=True)
class HeaderValue(_Text):
    """A field value of RFC 9110: tab, printable ASCII, and U+0080 to U+00FF as one byte."""

    longest: ClassVar[int] = 8192
    pattern: ClassVar[re.Pattern[str]] = re.compile(rf"{_ONLY_NAMED}[\t\x20-\x7e\x80-\xff]*")
    reason: ClassVar[Reason] = Reason.INVALID_HEADER


_OCTET = "(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])"
_LABEL = "[A-Za-z0-9_](?:[A-Za-z0-9_-]*[A-Za-z0-9_])?"
_NUMBER = "(?:[0-9]+|0[xX][0-9A-Fa-f]*)(?![A-Za-z0-9_-])"
"""A last label that a URL parser reads as part of an IPv4 address."""
_HOST = rf"(?:{_OCTET}(?:\.{_OCTET}){{3}}|(?:{_LABEL}\.)*(?!{_NUMBER}){_LABEL})"
_PORT = "(?:6553[0-5]|655[0-2][0-9]|65[0-4][0-9]{2}|6[0-4][0-9]{3}|[1-5][0-9]{4}|[1-9][0-9]{0,3})"
_PCHARS = "A-Za-z0-9._~!$&'()*+,;=:@/-"
_LONGEST_HOST = 253
"""The most characters of a name in DNS."""
_BAD_ESCAPE = "[!-~]*%(?![0-9A-Fa-f]{2})"


@dataclass(frozen=True, slots=True)
class Url(_Text):
    """An `http` or `https` URL in ASCII, with a host, and without a user and a fragment.

    One with a variable has this form only after the extension has put the value there.
    """

    longest: ClassVar[int] = 8000
    pattern: ClassVar[re.Pattern[str]] = re.compile(
        rf"(?:(?![^/]*//[^/:?#]{{{_LONGEST_HOST + 1}}})(?!{_BAD_ESCAPE})https?://{_HOST}(?::{_PORT})?"
        rf"(?:/[%{_PCHARS}]*)?(?:\?[?%{_PCHARS}]*)?"
        rf"|{_ONLY_NAMED}(?=[!-~]*\$\{{)(?:https?://|\$\{{)[!-~]*)"
    )
    reason: ClassVar[Reason] = Reason.INVALID_URL


def _members(value: object, kinds: tuple[type, ...], at: JsonPath) -> None:
    """Refuse everything except a tuple of these types."""
    if type(value) is not tuple:
        raise _refused(Reason.WRONG_TYPE, at, "must be a tuple")
    _few(len(value), at)  # pyright: ignore[reportUnknownArgumentType]
    for i, item in enumerate(value):  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
        if type(item) not in kinds:  # pyright: ignore[reportUnknownArgumentType]
            expected = " or ".join(kind.__name__ for kind in kinds)
            raise _refused(Reason.WRONG_TYPE, at / i, f"must be {expected}")


def _once(names: Iterable[tuple[str, JsonPath]]) -> None:
    """Refuse the second place of a name."""
    seen: set[str] = set()
    for name, at in names:
        if name in seen:
            raise _refused(Reason.DUPLICATE_NAME, at, f"{name!r} is there twice")
        seen.add(name)


def _distinct(items: tuple[InstructionRef | NamedBindings | McpFile, ...], at: JsonPath) -> None:
    _once((item.name.text, at / i / "name") for i, item in enumerate(items))


def _namespaces(servers: tuple[McpServer, ...], at: JsonPath) -> Iterator[tuple[str, JsonPath]]:
    return ((server.name.namespace, at / i / "name") for i, server in enumerate(servers))


def _names(
    entries: frozenset[tuple[_Text, _Text]], kinds: tuple[type[_Text], type[_Text]], at: JsonPath
) -> list[str]:
    """The names in order. Refuses everything except a set of pairs of these types."""
    _exactly(entries, frozenset, at)
    _few(len(entries), at)
    for pair in entries:
        if type(pair) is not tuple or tuple(type(text) for text in pair) != kinds:
            expected = ", ".join(kind.__name__ for kind in kinds)
            raise _refused(Reason.WRONG_TYPE, at, f"must hold pairs of {expected}")
    return sorted(name.text for name, _ in entries)


@dataclass(frozen=True, slots=True)
class Environment:
    """Variables that a process gets, each name once."""

    entries: frozenset[tuple[EnvName, EnvValue]]
    where: InitVar[JsonPath]

    @classmethod
    def of(cls, texts: Mapping[str, str], where: JsonPath) -> Environment:
        return cls(
            frozenset((EnvName(k, where / k), EnvValue(v, where / k)) for k, v in texts.items()),
            where,
        )

    def __post_init__(self, where: JsonPath) -> None:
        _once((name, where / name) for name in _names(self.entries, (EnvName, EnvValue), where))


@dataclass(frozen=True, slots=True)
class Headers:
    """HTTP headers, each name once. HTTP reads `A` and `a` as one name."""

    entries: frozenset[tuple[HeaderName, HeaderValue]]
    where: InitVar[JsonPath]

    @classmethod
    def of(cls, texts: Mapping[str, str], where: JsonPath) -> Headers:
        return cls(
            frozenset(
                (HeaderName(k, where / k), HeaderValue(v, where / k)) for k, v in texts.items()
            ),
            where,
        )

    def __post_init__(self, where: JsonPath) -> None:
        names = _names(self.entries, (HeaderName, HeaderValue), where)
        _once((name.lower(), where / name) for name in names)


@dataclass(frozen=True, slots=True)
class InstructionRef:
    """Guidance text that the extension puts into the context of a session."""

    name: EntryName
    path: PluginPath
    """The text file, below the directory of the plugin."""
    where: InitVar[JsonPath]

    def __post_init__(self, where: JsonPath) -> None:
        _exactly(self.name, EntryName, where / "name")
        _exactly(self.path, PluginPath, where / "path")


@dataclass(frozen=True, slots=True)
class NamedBindings:
    """The hooks of one hook component. It can have none, as the component can."""

    name: EntryName
    bindings: tuple[Binding, ...]
    where: InitVar[JsonPath]

    def __post_init__(self, where: JsonPath) -> None:
        _exactly(self.name, EntryName, where / "name")
        at = where / "bindings"
        _members(self.bindings, (SessionStart, PromptSubmit, PreTool, Stop), at)
        for i, binding in enumerate(self.bindings):
            _served(binding, at / "bindings" / i)


def _served(binding: Binding, at: JsonPath) -> None:
    """Refuse a binding that `hookbinding` admits and the runtime cannot serve."""
    _short(binding.command.text, LONGEST_HOOK_COMMAND, at / "command")
    if "\0" in binding.command.text:
        raise _refused(Reason.INVALID_TEXT, at / "command", "holds a NUL")
    if binding.status is not None:
        _short(binding.status.text, LONGEST_STATUS, at / "status")
    match binding.payload:
        case Payload.SNAKE_CASE:
            pass
        case Payload.CAMEL_CASE:
            raise _refused(Reason.UNSERVED_PAYLOAD, at / "payload", "the runtime sends SNAKE_CASE")


class DirectoryType(StrEnum):
    PLUGIN_ROOT = "PLUGIN_ROOT"
    INSIDE = "INSIDE"


@dataclass(frozen=True, slots=True)
class Unstated:
    """The document names no working directory, and the reader passes none to the host."""


@dataclass(frozen=True, slots=True)
class PluginRoot:
    """The directory of the plugin itself. No `PluginPath` names it."""


@dataclass(frozen=True, slots=True)
class Inside:
    """A directory below the directory of the plugin."""

    path: PluginPath
    where: InitVar[JsonPath]

    def __post_init__(self, where: JsonPath) -> None:
        _exactly(self.path, PluginPath, where / "path")


type WorkingDirectory = Unstated | PluginRoot | Inside


class Transport(StrEnum):
    STDIO = "STDIO"
    HTTP = "HTTP"


@dataclass(frozen=True, slots=True)
class Stdio:
    """A server that is a process, which talks over its standard input and output.

    In each text of a server, `${XCHG_PLUGIN_ROOT}` stands for the directory of the plugin.
    """

    name: ServerName
    command: Program
    args: tuple[Argument, ...]
    env: Environment
    cwd: WorkingDirectory
    where: InitVar[JsonPath]

    def __post_init__(self, where: JsonPath) -> None:
        _exactly(self.name, ServerName, where / "name")
        _exactly(self.command, Program, where / "command")
        _members(self.args, (Argument,), where / "args")
        _exactly(self.env, Environment, where / "env")
        if type(self.cwd) not in (Unstated, PluginRoot, Inside):
            raise _refused(Reason.WRONG_TYPE, where / "cwd", "must be a WorkingDirectory")


@dataclass(frozen=True, slots=True)
class Http:
    """A server that answers at a URL."""

    name: ServerName
    url: Url
    headers: Headers
    where: InitVar[JsonPath]

    def __post_init__(self, where: JsonPath) -> None:
        _exactly(self.name, ServerName, where / "name")
        _exactly(self.url, Url, where / "url")
        _exactly(self.headers, Headers, where / "headers")


type McpServer = Stdio | Http


@dataclass(frozen=True, slots=True)
class McpFile:
    """The servers of one MCP component. It can have none, as the component can."""

    name: EntryName
    source: PluginPath
    """The host file that stated the servers, below the directory of the plugin."""
    servers: tuple[McpServer, ...]
    where: InitVar[JsonPath]

    def __post_init__(self, where: JsonPath) -> None:
        _exactly(self.name, EntryName, where / "name")
        _exactly(self.source, PluginPath, where / "source")
        _members(self.servers, (Stdio, Http), where / "servers")
        _once(_namespaces(self.servers, where / "servers"))


@dataclass(frozen=True, slots=True, kw_only=True)
class PiExtension:
    """The whole document. A package with nothing to serve needs no extension."""

    runtime: Runtime
    plugin: PluginName
    instructions: tuple[InstructionRef, ...]
    hooks: tuple[NamedBindings, ...]
    mcp: tuple[McpFile, ...]

    def __post_init__(self) -> None:
        _exactly(self.runtime, Runtime, DOCUMENT / "runtime")
        _exactly(self.plugin, PluginName, DOCUMENT / "plugin")
        _members(self.instructions, (InstructionRef,), DOCUMENT / "instructions")
        _members(self.hooks, (NamedBindings,), DOCUMENT / "hooks")
        _members(self.mcp, (McpFile,), DOCUMENT / "mcp")
        _distinct(self.instructions, DOCUMENT / "instructions")
        _distinct(self.hooks, DOCUMENT / "hooks")
        _distinct(self.mcp, DOCUMENT / "mcp")
        # Pi names a tool after its server, and the document is one extension.
        _once(
            [
                named
                for i, file in enumerate(self.mcp)
                for named in _namespaces(file.servers, DOCUMENT / "mcp" / i / "servers")
            ]
        )
        if not (
            self.instructions
            or any(hook.bindings for hook in self.hooks)
            or any(file.servers for file in self.mcp)
        ):
            raise _refused(
                Reason.EMPTY_EXTENSION, DOCUMENT, "has no instruction, no hook, and no MCP server"
            )


def decode(data: bytes) -> PiExtension | Refusal:
    """Read a data file. Bad input gives the first reason to refuse it, and its place."""
    try:
        return _document(_loaded(data))
    except Refused as refused:
        return refused.refusal


def is_path(path: str) -> bool:
    """Whether the data file can name this file."""
    return len(path) <= PluginPath.longest and PluginPath.pattern.fullmatch(path) is not None


def server(value: Json) -> McpServer | Refusal:
    """Read one server in the form of the data file. The place in a refusal is inside the server."""
    try:
        return _server(value, DOCUMENT)
    except Refused as refused:
        return refused.refusal


def _loaded(data: bytes) -> Json:
    try:
        return load(data, str(DOCUMENT))
    except Rejected as rejection:
        raise _refused(
            Reason.INVALID_JSON, DOCUMENT, f"{rejection.code}: {rejection.message}"
        ) from rejection


def _document(value: Json) -> PiExtension:
    raw = _object(value, DOCUMENT)
    if _field(raw, "type", DOCUMENT) != TYPE:
        raise _refused(Reason.WRONG_DOCUMENT, DOCUMENT / "type", f"must be {TYPE}")
    # The version comes before the fields, because another version can have other fields.
    if _integer(raw, "schemaVersion", DOCUMENT) != SCHEMA_VERSION:
        raise _refused(
            Reason.UNSUPPORTED_SCHEMA_VERSION,
            DOCUMENT / "schemaVersion",
            f"must be {SCHEMA_VERSION}",
        )
    runtime = _runtime(_integer(raw, "runtime", DOCUMENT), DOCUMENT / "runtime")
    _only(
        raw,
        {"type", "schemaVersion", "runtime", "plugin", "instructions", "hooks", "mcp"},
        DOCUMENT,
    )
    return PiExtension(
        runtime=runtime,
        plugin=PluginName(*_string(raw, "plugin", DOCUMENT)),
        instructions=tuple(_instruction(*item) for item in _items(raw, "instructions", DOCUMENT)),
        hooks=tuple(_hook(*item) for item in _items(raw, "hooks", DOCUMENT)),
        mcp=tuple(_file(*item) for item in _items(raw, "mcp", DOCUMENT)),
    )


def _runtime(number: int, at: JsonPath) -> Runtime:
    for runtime in Runtime:
        if runtime.value == number:
            return runtime
    supported = ", ".join(str(runtime.value) for runtime in Runtime)
    raise _refused(Reason.UNSUPPORTED_RUNTIME, at, f"must be one of {supported}")


def _field(raw: JsonObject, key: str, at: JsonPath) -> Json:
    if key not in raw:
        raise _refused(Reason.MISSING_FIELD, at / key, "is absent")
    return raw[key]


def _integer(raw: JsonObject, key: str, at: JsonPath) -> int:
    """A number without a fraction and an exponent. So 1.0 and true are not the integer 1."""
    value = _field(raw, key, at)
    if type(value) is not int:
        raise _refused(Reason.WRONG_TYPE, at / key, "must be an integer")
    return value


def _string(raw: JsonObject, key: str, at: JsonPath) -> tuple[str, JsonPath]:
    """The string in a field, with its place."""
    return _text(_field(raw, key, at), at / key), at / key


def _text(value: Json, at: JsonPath) -> str:
    if not isinstance(value, str):
        raise _refused(Reason.WRONG_TYPE, at, "must be a string")
    return value


def _object(value: Json, at: JsonPath) -> JsonObject:
    if not isinstance(value, dict):
        raise _refused(Reason.WRONG_TYPE, at, "must be an object")
    return value


def _items(raw: JsonObject, key: str, at: JsonPath) -> list[tuple[Json, JsonPath]]:
    """Each item of the array in a field, with its place."""
    value = _field(raw, key, at)
    if not isinstance(value, list):
        raise _refused(Reason.WRONG_TYPE, at / key, "must be an array")
    _few(len(value), at / key)
    return [(item, at / key / i) for i, item in enumerate(value)]


def _texts(raw: JsonObject, key: str, at: JsonPath) -> tuple[dict[str, str], JsonPath]:
    """The object of strings in a field, with its place."""
    place = at / key
    found = _object(_field(raw, key, at), place)
    _few(len(found), place)
    return {name: _text(value, place / name) for name, value in found.items()}, place


def _only(raw: JsonObject, allowed: set[str], at: JsonPath) -> None:
    unknown = sorted(raw.keys() - allowed)
    if unknown:
        raise _refused(Reason.UNKNOWN_FIELD, at / unknown[0], "is no field of this object")


def _instruction(value: Json, at: JsonPath) -> InstructionRef:
    raw = _object(value, at)
    _only(raw, {"name", "path"}, at)
    return InstructionRef(
        EntryName(*_string(raw, "name", at)), PluginPath(*_string(raw, "path", at)), at
    )


def _hook(value: Json, at: JsonPath) -> NamedBindings:
    raw = _object(value, at)
    _only(raw, {"name", "bindings"}, at)
    name, place = EntryName(*_string(raw, "name", at)), at / "bindings"
    stated = _field(raw, "bindings", at)
    _bounded(stated, place)
    try:
        bindings = hookbinding.decode(stated, str(place))
    except Rejected as rejection:
        raise Refused(_of_bindings(rejection, place)) from rejection
    return NamedBindings(name, bindings, at)


def _bounded(stated: Json, at: JsonPath) -> None:
    """Bound what the patterns of `hookbinding` read. It refuses every other shape itself."""
    match stated:
        case {"bindings": [*bindings]}:
            _few(len(bindings), at / "bindings")
            for i, binding in enumerate(bindings):
                if isinstance(binding, dict):
                    place = at / "bindings" / i
                    for key, longest in (
                        ("command", LONGEST_HOOK_COMMAND),
                        ("status", LONGEST_STATUS),
                    ):
                        text = binding.get(key)
                        if isinstance(text, str):
                            _short(text, longest, place / key)
        case _:
            pass


_STEP = re.compile(r"\.([A-Za-z]+)|\[(\d+)\]")


def _of_bindings(rejection: Rejected, at: JsonPath) -> BindingsRefusal:
    """Carry the code and the place of `hookbinding`, which starts its message with the place.

    It gives an unknown field the place of the object, and an item of a list of names the place of
    the list.
    """
    end = len(str(at))
    while step := _STEP.match(rejection.message, end):
        at, end = at / (step[1] or int(step[2])), step.end()
    return BindingsRefusal(
        Reason.INVALID_BINDINGS, at, rejection.message, BindingsCode(rejection.code)
    )


def _file(value: Json, at: JsonPath) -> McpFile:
    raw = _object(value, at)
    _only(raw, {"name", "source", "servers"}, at)
    return McpFile(
        EntryName(*_string(raw, "name", at)),
        PluginPath(*_string(raw, "source", at)),
        tuple(_server(*item) for item in _items(raw, "servers", at)),
        at,
    )


def _server(value: Json, at: JsonPath) -> McpServer:
    raw = _object(value, at)
    match _transport(*_string(raw, "type", at)):
        case Transport.STDIO:
            _only(raw, {"type", "name", "command", "args", "env", "cwd"}, at)
            return Stdio(
                ServerName(*_string(raw, "name", at)),
                Program(*_string(raw, "command", at)),
                tuple(Argument(_text(*item), item[1]) for item in _items(raw, "args", at)),
                Environment.of(*_texts(raw, "env", at)),
                # Null is not an absent field, so it refuses.
                _directory(raw["cwd"], at / "cwd") if "cwd" in raw else Unstated(),
                at,
            )
        case Transport.HTTP:
            _only(raw, {"type", "name", "url", "headers"}, at)
            return Http(
                ServerName(*_string(raw, "name", at)),
                Url(*_string(raw, "url", at)),
                Headers.of(*_texts(raw, "headers", at)),
                at,
            )


def _directory(value: Json, at: JsonPath) -> PluginRoot | Inside:
    raw = _object(value, at)
    match _directory_type(*_string(raw, "type", at)):
        case DirectoryType.PLUGIN_ROOT:
            _only(raw, {"type"}, at)
            return PluginRoot()
        case DirectoryType.INSIDE:
            _only(raw, {"type", "path"}, at)
            return Inside(PluginPath(*_string(raw, "path", at)), at)


def _directory_type(name: str, at: JsonPath) -> DirectoryType:
    for kind in DirectoryType:
        if name == kind.value:
            return kind
    raise _refused(Reason.UNKNOWN_DIRECTORY, at, "must be one of " + ", ".join(DirectoryType))


def _transport(name: str, at: JsonPath) -> Transport:
    for transport in Transport:
        if name == transport.value:
            return transport
    raise _refused(Reason.UNKNOWN_TRANSPORT, at, "must be one of " + ", ".join(Transport))


def encode(extension: PiExtension) -> bytes:
    """The one canonical form of a document."""
    return dumps(
        {
            "type": TYPE,
            "schemaVersion": SCHEMA_VERSION,
            "runtime": extension.runtime.value,
            "plugin": extension.plugin.text,
            "instructions": [
                {"name": i.name.text, "path": i.path.text} for i in extension.instructions
            ],
            "hooks": [
                {"name": hook.name.text, "bindings": hookbinding.encode(hook.bindings)}
                for hook in extension.hooks
            ],
            "mcp": [
                {
                    "name": file.name.text,
                    "source": file.source.text,
                    "servers": [_server_json(server) for server in file.servers],
                }
                for file in extension.mcp
            ],
        }
    )


def _server_json(server: McpServer) -> JsonObject:
    match server:
        case Stdio():
            result: JsonObject = {
                "type": Transport.STDIO.value,
                "name": server.name.text,
                "command": server.command.text,
                "args": [arg.text for arg in server.args],
                "env": _by_name(server.env.entries),
            }
            match server.cwd:
                case Unstated():
                    pass
                case PluginRoot():
                    result["cwd"] = {"type": DirectoryType.PLUGIN_ROOT.value}
                case Inside(path=path):
                    result["cwd"] = {"type": DirectoryType.INSIDE.value, "path": path.text}
            return result
        case Http():
            return {
                "type": Transport.HTTP.value,
                "name": server.name.text,
                "url": server.url.text,
                "headers": _by_name(server.headers.entries),
            }


def _by_name(entries: Collection[tuple[_Text, _Text]]) -> JsonObject:
    """The pairs in the order of their names, so one set has one spelling."""
    return dict[str, Json](sorted((name.text, text.text) for name, text in entries))
