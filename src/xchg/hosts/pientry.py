"""The two files by which Pi serves the hooks, the instructions and the MCP servers of a plugin.

`xchg/extension.mjs` has the same bytes in every package, and `xchg/plugin.json` beside it says what
the plugin gives to a session. `piextension.py` owns the form of the second one. This module makes
both from components and reads components from both.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from xchg import mcpservers, piextension
from xchg.discovery import PI_DATA, PI_EXTENSION, HostName
from xchg.hookbinding import PreTool
from xchg.hosts.base import PI, component_file
from xchg.invocation import StatesNoSkill, stated_skill
from xchg.ir import HookBindings, Instruction, Mcp, some_bindings
from xchg.jsonvalue import IDENTITY, Rejected, load
from xchg.paths import File, utf8
from xchg.paths import PluginPath as Place
from xchg.piextension import (
    DOCUMENT,
    EntryName,
    InstructionRef,
    McpFile,
    McpServer,
    NamedBindings,
    PiExtension,
    PluginName,
    PluginPath,
    Refusal,
    Runtime,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

    from xchg.hookbinding import Binding

_SOURCE = Path(__file__).resolve().parents[1] / "piruntime/extension.mjs"


@cache
def runtime() -> bytes:
    """The bytes of the file that xchg owns."""
    return _SOURCE.read_bytes()


@dataclass(frozen=True, slots=True)
class HooksOf:
    """The bindings of one hook component that Pi serves, and there is at least one."""

    name: str
    path: str
    """Where the source has the hooks."""
    bindings: tuple[Binding, ...]


@dataclass(frozen=True, slots=True)
class ServersOf:
    """The servers of one MCP component that Pi starts, and there is at least one."""

    name: str
    path: str
    """The file of the package that has the same servers, as `mcpservers.encode` writes it."""
    servers: tuple[McpServer, ...]


@dataclass(frozen=True, slots=True)
class Renamed:
    """A component whose name the data file cannot have, because it is taken or has another form."""

    path: str
    name: str
    written: str


@dataclass(frozen=True, slots=True)
class Written:
    """The files of a plugin for its extension."""

    files: Mapping[str, File]
    renamed: tuple[Renamed, ...]
    guards: bool
    """Whether a hook runs before a tool, which is the only kind that runs in a child session."""


_OWN = (Place.of_key(PI_EXTENSION), Place.of_key(PI_DATA))


def taken(plugin: str, path: str) -> Rejected:
    return Rejected("OUTPUT_CONFLICT", f"{plugin}: {path} is a place of xchg in a Pi package")


class NothingToServe:
    """The plugin has no hook, instruction or MCP server for Pi, so its package has no extension."""


def write(
    plugin: str,
    instructions: Iterable[Instruction],
    hooks: Iterable[HooksOf],
    servers: Iterable[ServersOf],
    files: Mapping[str, File],
) -> Written | NothingToServe:
    """Both files. A value that the data file cannot state rejects with the code of its rule.

    The IR has components in the order of their paths, and a hook of the data file has none. So the
    instructions and the MCP files come by path, and the hooks by `hooks/<name>.json`, without a number of `read`. A package that Pi
    gets back then has equal bytes.
    """
    texts, stated = sorted(instructions, key=lambda text: text.path), tuple(hooks)
    started = sorted(servers, key=lambda one: one.path)
    if not texts and not stated and not started:
        return NothingToServe()
    for path in files:
        place = Place.of_key(path)
        if any(own.within(place) or place.within(own) for own in _OWN):
            raise taken(plugin, path)
    for text in texts:
        # The extension refuses a file that is no UTF-8, and Pi then does not start.
        _ = utf8(component_file(files, text, plugin).data, f"{plugin}: {text.path}")
    text_names = _names([(text.name, text.path) for text in texts])
    unsorted = zip(_names([(hook.name, hook.path) for hook in stated]), stated, strict=True)
    served = sorted(unsorted, key=lambda named: _hook_file(named[0]))
    server_names = _names([(one.name, one.path) for one in started])
    root = DOCUMENT
    try:
        document = PiExtension(
            runtime=Runtime.V1,
            plugin=PluginName(plugin, root / "plugin"),
            instructions=tuple(
                InstructionRef(EntryName(name, at / "name"), PluginPath(text.path, at / "path"), at)
                for i, (text, name) in enumerate(zip(texts, text_names, strict=True))
                for at in (root / "instructions" / i,)
            ),
            hooks=tuple(
                NamedBindings(EntryName(name, at / "name"), hook.bindings, at)
                for i, (name, hook) in enumerate(served)
                for at in (root / "hooks" / i,)
            ),
            mcp=tuple(
                McpFile(
                    EntryName(name, at / "name"),
                    PluginPath(one.path, at / "source"),
                    one.servers,
                    at,
                )
                for i, (one, name) in enumerate(zip(started, server_names, strict=True))
                for at in (root / "mcp" / i,)
            ),
        )
    except piextension.Refused as refused:
        raise Rejected(refused.code, f"{plugin}: {PI_DATA} {refused.message}") from refused
    renamed = [
        Renamed(component.path, component.name, name)
        for name, component in (
            *zip(text_names, texts, strict=True),
            *served,
            *zip(server_names, started, strict=True),
        )
        if component.name != name
    ]
    return Written(
        {
            PI_EXTENSION: File(runtime(), 0o644),
            PI_DATA: File(piextension.encode(document), 0o644),
        },
        tuple(renamed),
        any(isinstance(binding, PreTool) for hook in stated for binding in hook.bindings),
    )


HOOKS = "hooks"


def _hook_file(name: str) -> str:
    """Where another host gets the hooks with this name."""
    return f"{HOOKS}/{name}.json"


_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
_LONGEST = 100


def _names(components: Iterable[tuple[str, str]]) -> tuple[str, ...]:
    """A name of its own for each component, which can also be the name of a file."""
    wanted = [name if _is_plain(name) else _plain(name) for name, _ in components]
    taken: list[str] = []
    for name in wanted:
        written, number = name, 2
        while written in taken or (written != name and written in wanted):
            written, number = f"{name}-{number}", number + 1
        taken.append(written)
    return tuple(taken)


def _is_plain(name: str) -> bool:
    return IDENTITY.fullmatch(name) is not None and len(name) <= EntryName.longest


def _plain(name: str) -> str:
    """The nearest legal name, with room for a number."""
    return _UNSAFE.sub("-", name).lstrip("._-")[:_LONGEST] or "component"


def read(
    plugin: str, files: Mapping[str, File], where: str
) -> tuple[Instruction | HookBindings | Mcp, ...]:
    """The components of a package that lists the extension. Only what `write` makes is legal.

    `where` is the directory of the package. It names the data file when that is no JSON document.
    """
    for path in (PI_EXTENSION, PI_DATA):
        if path not in files:
            raise Rejected("MISSING_FILE", f"{plugin}: package.json needs {path}")
    if not _same(files[PI_EXTENSION], File(runtime(), 0o644)):
        raise Rejected(
            "PI_RUNTIME_CHANGED",
            f"{plugin}: {PI_EXTENSION} is not the file of this version of xchg, so xchg cannot say "
            "what Pi runs",
        )
    _ = load(files[PI_DATA].data, f"{where}/{PI_DATA}")
    found = piextension.decode(files[PI_DATA].data)
    if isinstance(found, Refusal):
        raise _unsupported(plugin, f"{found.reason.value} at {found.at}: {found.detail}")
    if found.plugin.text != plugin:
        raise _unsupported(plugin, f"it is for the plugin {found.plugin.text!r}")
    servers = tuple(_servers(plugin, one, files) for one in found.mcp)
    instructions = tuple(_instruction(plugin, text) for text in found.instructions)
    hooks: list[HookBindings] = []
    for hook in found.hooks:
        path = _free(hook.name.text, {*files, *(one.path for one in hooks)})
        bindings = some_bindings(hook.bindings, f"{plugin}: {PI_DATA} {hook.name.text!r}")
        hooks.append(HookBindings(hook.name.text, path, bindings))
    stored = {key: file for key, file in files.items() if key not in (PI_EXTENSION, PI_DATA)}
    served = [HooksOf(hook.name, hook.path, hook.bindings) for hook in hooks]
    again = write(plugin, instructions, served, servers, stored)
    if isinstance(again, NothingToServe) or not _same(again.files[PI_DATA], files[PI_DATA]):
        raise _unsupported(plugin, "xchg writes another file for the same content")
    return (*instructions, *hooks, *(Mcp(one.name, one.path) for one in servers))


def _instruction(plugin: str, stated: InstructionRef) -> Instruction:
    if PI.owns(Place.of_key(stated.path.text)):
        reason = f"{stated.path.text} is no instruction, because Pi reads it for something else"
        raise _unsupported(plugin, reason)
    return Instruction(stated.name.text, stated.path.text)


def _servers(plugin: str, stated: McpFile, files: Mapping[str, File]) -> ServersOf:
    """The servers of the data file, which the MCP file of the package must state too.

    Another host gets the file, so another content would give it other servers than Pi has.
    """
    path = stated.source.text
    if PI.owns(Place.of_key(path)):
        raise _unsupported(plugin, f"{path} is no MCP file, because Pi reads it for something else")
    file = files.get(path)
    if file is None:
        raise _unsupported(plugin, f"{path} is absent")
    read = mcpservers.read(HostName.PI, file.data)
    written = mcpservers.encode(stated.servers)
    if read != mcpservers.Read(stated.servers, ()) or file.data != written:
        raise _unsupported(plugin, f"{path} has other servers, or another layout")
    return ServersOf(stated.name.text, path, stated.servers)


def _same(one: File, other: File) -> bool:
    """Whether both have equal bytes and are executable or not, which is all that Git keeps."""
    return one.data == other.data and bool(one.mode & 0o111) == bool(other.mode & 0o111)


def _unsupported(plugin: str, reason: str) -> Rejected:
    return Rejected("UNSUPPORTED_PI_EXTENSION", f"{plugin}: xchg did not write {PI_DATA}: {reason}")


def _free(name: str, taken: Collection[str]) -> str:
    """The path of the hook file that another host gets.

    No file of the package is there, and nothing reads the facts of a skill there.
    """
    if not _is_plain(name):
        raise Rejected("UNSUPPORTED_PI_EXTENSION", f"{PI_DATA} has the hook name {name!r}")
    directory = Place.of_key(HOOKS)
    places = [Place.of_key(key) for key in taken]
    if directory in places:
        raise Rejected("OUTPUT_CONFLICT", f"{HOOKS} is a file, so no hook file can be below it")
    path, number = _hook_file(name), 2
    while stated_skill(path, taken) is not StatesNoSkill.STATES_NO_SKILL or any(
        Place.of_key(path).within(one) or one.within(Place.of_key(path)) for one in places
    ):
        path, number = _hook_file(f"{name}-{number}"), number + 1
    return path
