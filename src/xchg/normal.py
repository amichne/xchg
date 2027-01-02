"""The normal-form check: a same-host projection must give back the same marketplace."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xchg import ir
from xchg.findings import Code, Finding
from xchg.hooktranslate import (
    Changed,
    Dropped,
    NotWritten,
    ReasonCode,
    Same,
    SourceFile,
    translate_files,
)
from xchg.hosts.base import NoHookFile, component_file, decide_place
from xchg.jsonvalue import Json, JsonObject, Rejected
from xchg.nativehooks import Feature, HookHost, Unmodeled
from xchg.paths import Memory, utf8

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from xchg.hooktranslate import Accounted
    from xchg.hosts.base import Convention, Host
    from xchg.paths import File


@dataclass(frozen=True, slots=True)
class Checked:
    """A marketplace in normal form. Only `check` creates one."""

    market: ir.Marketplace
    findings: tuple[Finding, ...]

    def to_json(self) -> JsonObject:
        return {
            "type": "CHECKED",
            "host": self.market.origin,
            "marketplace": self.market.name,
            "plugins": len(self.market.plugins),
            "findings": [f.to_json() for f in self.findings],
        }


def check(host: Host, source: Path) -> Checked:
    """Ingest a tree, project it to its own host in memory, and ingest the result.

    The two typed marketplaces are compared whole, so a new IR fact is covered as soon
    as a host ingests it. A registered hook file that the host's hook model cannot read as a
    hook file rejects, as it does in a projection to another host.
    """
    market = host.ingest(source)
    projection = host.project(market, source)
    again = host.ingest(Memory(projection.files))
    if again != market:
        change = _change(ir.encode(market), ir.encode(again))
        raise Rejected("NOT_NORMAL", f"A projection to {market.origin} changes the tree: {change}")
    match _unread(host.convention, market, Memory(projection.files)):
        case NoHookFile():
            unread = []
        case tuple() as found:
            unread = [each.finding() for each in found]
    findings = (*projection.findings, *_duplicates(market), *unread)
    return Checked(market, tuple(sorted(findings)))


class _Part(Enum):
    """What an unread value is in its file, which decides when another host loses it."""

    FIELD = "FIELD"
    """A field that belongs to no hook. It stays in a file that something else uses too."""
    ENTRY = "ENTRY"
    """A hook of an event, or a part of one."""


@dataclass(frozen=True, slots=True)
class _Unread:
    """A value of a registered hook file that the hook model of its host cannot read."""

    plugin: str
    subject: str
    """The place, as a projection to another host spells it."""
    part: _Part
    reason: Unmodeled

    def finding(self) -> Finding:
        if self.reason.feature is Feature.REPEATED_COMMAND:
            detail = (
                f"{ReasonCode.UNMODELED} {self.reason.feature}: the host runs equal "
                "commands for one event only once, and this one does not convert"
            )
            return Finding(self.plugin, Code.UNREAD, self.subject, detail)
        if self.reason.feature is Feature.REFUSED_EVENT:
            detail = (
                f"{ReasonCode.UNMODELED} {self.reason.feature}: the host starts no hook of this "
                "event, because it refuses a value of the file"
            )
            return Finding(self.plugin, Code.UNREAD, self.subject, detail)
        what = f"{ReasonCode.UNMODELED} {self.reason.feature}: xchg does not model this"
        elsewhere = "so a projection to another host with hook files drops"
        match self.part:
            case _Part.FIELD:
                detail = f"{what} field, {elsewhere} it, unless something else uses the file"
            case _Part.ENTRY:
                detail = f"{what} part, {elsewhere} each hook that has it"
        return Finding(self.plugin, Code.UNREAD, self.subject, detail)


def _unread(
    convention: Convention, market: ir.Marketplace, tree: Memory
) -> tuple[_Unread, ...] | NoHookFile:
    """What the hook model cannot read in the hook files that the host registers.

    The files are the `Hooks` components of the IR, which a projection to another host translates.
    `tree` is the projection to the same host, which holds the bytes of the author.
    """
    match convention.hook_host:
        case NoHookFile() as none:
            return none
        case HookHost() as host:
            return tuple(
                each
                for plugin in market.plugins
                if plugin.of(ir.Hooks)
                for each in _unread_in(
                    host, plugin, tree.below(decide_place(convention, market, plugin).path)
                )
            )


def _unread_in(host: HookHost, plugin: ir.Plugin, files: Mapping[str, File]) -> Iterator[_Unread]:
    """A translation of a host's files to itself accounts for each value that `parse` gives.

    So a value has the same subject, and a malformed file the same rejection, as in a projection
    to another host. The files that it would write are not used.
    """
    sources: dict[str, SourceFile] = {}
    for component in plugin.of(ir.Hooks):
        data = component_file(files, component, plugin.name).data
        _ = utf8(data, f"{plugin.name}: {component.path}")
        sources[component.path] = SourceFile(host, component.path, data)
    for file in translate_files(host, tuple(sources.values())).files:
        for extra in file.fields:
            yield from _unmodeled(plugin.name, extra.entry, _Part.FIELD)
        for entry in file.entries:
            yield from _unmodeled(plugin.name, entry, _Part.ENTRY)


def _unmodeled(plugin: str, entry: Accounted, part: _Part) -> tuple[_Unread, ...]:
    """The value when the model cannot read it. A value that it can read has a binding."""
    match entry.outcome:
        case Same() | Changed():
            return ()
        case Dropped(reason=reason):
            match reason:
                case NotWritten():
                    return ()
                case Unmodeled():
                    return (_Unread(plugin, entry.subject, part, reason),)


def _duplicates(market: ir.Marketplace) -> list[Finding]:
    """One finding for each skill name that more than one plugin registers."""
    owners: dict[str, list[str]] = {}
    for plugin in market.plugins:
        for name in sorted({skill.name for skill in plugin.of(ir.Skill)}):
            owners.setdefault(name, []).append(plugin.name)
    return [
        Finding(
            "",
            Code.DUPLICATE_NAME,
            name,
            f"Skill registered by {', '.join(plugins[:-1])} and {plugins[-1]}",
        )
        for name, plugins in owners.items()
        if len(plugins) > 1
    ]


def _change(before: Json, after: Json) -> str:
    """The first place where the IR documents of two different marketplaces differ."""
    old, new = dict(_leaves(before, "ir")), dict(_leaves(after, "ir"))
    changes = (
        f"{where}: {old.get(where, 'absent')} -> {new.get(where, 'absent')}"
        for where in (*old, *(where for where in new if where not in old))
        if old.get(where) != new.get(where)
    )
    return next(changes, "a value that the IR document does not show")


def _leaves(value: Json, where: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, dict) and value:
        for key, item in value.items():
            yield from _leaves(item, f"{where}.{key}")
    elif isinstance(value, list) and value:
        for i, item in enumerate(value):
            yield from _leaves(item, f"{where}[{i}]")
    else:
        yield where, json.dumps(value, ensure_ascii=False)
