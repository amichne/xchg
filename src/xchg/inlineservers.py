"""The servers that a manifest states itself, as one MCP file of their host.

Claude, Codex, and Copilot each take an object in `mcpServers`, and Claude a list too. No other
host reads that manifest. So a projection to another host gives the plugin a `.mcp.json` with
every server that the origin starts, and each rule for a file then holds.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xchg.discovery import CLAUDE_MCP, COPILOT_DEFAULT_MCP
from xchg.findings import Code
from xchg.hostservers import (
    SERVERS,
    NoServerFile,
    ServerFile,
    Unstarted,
    copilot_default_file,
    read,
    replaces,
)
from xchg.jsonvalue import Json, JsonObject, Rejected, dumps, load, obj, without
from xchg.nativehooks import HookHost

if TYPE_CHECKING:
    from collections.abc import Mapping

    from xchg.paths import File


class NotInline(Enum):
    """The servers stay where they are."""

    IN_FILES = "IN_FILES"
    """The value has no server, or the host starts a file in place of it."""
    UNREAD = "UNREAD"
    """xchg does not know each server of the value, such as one of a bundle."""


@dataclass(frozen=True, slots=True)
class Passed:
    """A server, or a whole file, that the host does not start because of the value."""

    code: Code
    """`REWRITTEN` for a server, because the user loses nothing that ran. A file is `DROPPED`."""
    subject: str
    """A file or an item of the value, with the name of the server behind `:`."""
    reason: str


@dataclass(frozen=True, slots=True)
class Inline:
    """The `.mcp.json` with which the host would start the same servers."""

    document: JsonObject
    passed: tuple[Passed, ...]


@dataclass(frozen=True, slots=True)
class _Stated:
    """The servers of one source, as the host reads them."""

    place: str
    servers: JsonObject
    wins: frozenset[str]
    """The names that an earlier source loses to this one."""
    other: JsonObject
    """What else the document has."""


@dataclass(frozen=True, slots=True)
class _Skipped:
    """A file that the host passes over."""

    place: str
    reason: str


@dataclass(frozen=True, slots=True)
class _Unread:
    """A stored default file of a host that reads only the value."""

    place: str
    names: tuple[str, ...]
    other: JsonObject


type _Source = _Stated | _Skipped | _Unread


def refused(value: Json) -> str | None:
    """The first inline server for which Claude installs no plugin with this value."""
    for item in value if isinstance(value, list) else [value]:
        if not isinstance(item, dict):
            continue
        match read(HookHost.CLAUDE, dumps({SERVERS: item}), SERVERS):
            case ServerFile(servers=servers):
                wrong = [each.name for each in servers if isinstance(each, Unstarted)]
            case NoServerFile():
                wrong = []
        if wrong:
            return wrong[0]
    return None


def inline(
    host: HookHost, field: str, value: Json, files: Mapping[str, File]
) -> Inline | NotInline:
    """The servers that a host starts for `.mcp.json` and for a value in this field."""
    try:
        sources = _sources(host, field, value, files)
    except Rejected:
        return NotInline.UNREAD
    return sources if isinstance(sources, NotInline) else _joined(sources)


def _sources(
    host: HookHost, field: str, value: Json, files: Mapping[str, File]
) -> tuple[_Source, ...] | NotInline:
    """What the host reads, in its order. Only Claude reads more than one source."""
    match host, value:
        case HookHost.CLAUDE, dict() | list():
            items: list[tuple[str, Json]] = (
                [(f"{field}[{at}]", item) for at, item in enumerate(value)]
                if isinstance(value, list)
                else [(field, value)]
            )
            stated = any(item for _, item in items)
            return _of_claude(items, files) if stated else NotInline.IN_FILES
        case HookHost.CODEX, dict() if value or CLAUDE_MCP in files:
            pass
        case HookHost.COPILOT, dict() if value:
            if copilot_default_file(files, field) is not None:
                return NotInline.IN_FILES
        case _, dict() | list() | str() | None | bool() | int() | float():
            return NotInline.IN_FILES
    places = COPILOT_DEFAULT_MCP if host is HookHost.COPILOT else (CLAUDE_MCP,)
    default = (_unread(host, files[path].data, path) for path in places if path in files)
    return (*default, _read(host, dumps({SERVERS: value}), field))


def _of_claude(
    items: list[tuple[str, Json]], files: Mapping[str, File]
) -> tuple[_Source, ...] | NotInline:
    """The default file and then each item, when xchg knows what each one is."""
    sources: list[_Source] = []
    if CLAUDE_MCP in files:
        sources.append(_read(HookHost.CLAUDE, files[CLAUDE_MCP].data, CLAUDE_MCP))
    for place, item in items:
        source = _of_item(place, item, files)
        if isinstance(source, NotInline):
            return source
        sources.append(source)
    return tuple(sources)


def _of_item(at: str, item: Json, files: Mapping[str, File]) -> _Source | NotInline:
    """An item of Claude's value. Claude passes over a file that is absent or broken."""
    match item:
        case dict():
            return _read(HookHost.CLAUDE, dumps({SERVERS: item}), at)
        case str() if item.startswith("./") and item.endswith(".json"):
            path = posixpath.normpath(item)
            if ".." in item.split("/"):
                return NotInline.UNREAD
            if path not in files:
                return _Skipped(path, "the plugin has no such file")
            return _read(HookHost.CLAUDE, files[path].data, path)
        case str() | list() | None | bool() | int() | float():
            return NotInline.UNREAD


def _unread(host: HookHost, data: bytes, place: str) -> _Source:
    match _read(host, data, place):
        case _Stated(servers=servers, other=other):
            return _Unread(place, tuple(servers), other)
        case _Skipped() as skipped:
            return skipped


def _read(host: HookHost, data: bytes, place: str) -> _Stated | _Skipped:
    match read(host, data, place):
        case NoServerFile(reason=reason):
            return _Skipped(place, reason)
        case ServerFile(servers=entries, unwrapped=unwrapped):
            document = obj(load(data, place), place)
            if SERVERS in document:
                servers = obj(document[SERVERS], place)
            else:
                servers = {name: document[name] for name in document if name in unwrapped}
            wins = frozenset(each.name for each in entries if replaces(each))
            return _Stated(place, servers, wins, without(document, {SERVERS, *unwrapped}))


def _joined(sources: tuple[_Source, ...]) -> Inline:
    """One file with the last server of each name that wins it."""
    servers: dict[str, tuple[str, Json]] = {}
    passed: list[Passed] = []
    other: JsonObject = {}
    for source in sources:
        match source:
            case _Skipped(place=place, reason=reason):
                passed.append(Passed(Code.DROPPED, place, f"No host reads it: {reason}"))
            case _Unread(place=place, names=names, other=held):
                other = held if place == CLAUDE_MCP else other
                reason = (
                    "The output has no such server, because its host starts only the inline ones"
                )
                passed += [Passed(Code.REWRITTEN, f"{place}:{name}", reason) for name in names]
            case _Stated(place=place, servers=stated, wins=wins):
                other = source.other if place == CLAUDE_MCP else other
                for name, entry in stated.items():
                    before = servers.get(name)
                    if before is not None and name not in wins:
                        passed.append(_replaced(place, name, before[0]))
                        continue
                    if before is not None and before[1] != entry:
                        passed.append(_replaced(before[0], name, place))
                    servers[name] = (place, entry)
    entries: JsonObject = {name: entry for name, (_, entry) in servers.items()}
    return Inline({**other, SERVERS: entries}, tuple(passed))


def _replaced(place: str, name: str, by: str) -> Passed:
    detail = f"The output has the server of {by} with this name, as its host takes that one"
    return Passed(Code.REWRITTEN, f"{place}:{name}", detail)
