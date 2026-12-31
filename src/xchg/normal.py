"""The normal-form check: a same-host projection must give back the same marketplace."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xchg import ir
from xchg.findings import Code, Finding
from xchg.jsonvalue import Json, JsonObject, Rejected
from xchg.paths import Memory

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from xchg.hosts.base import Host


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
    as a host ingests it.
    """
    market = host.ingest(source)
    projection = host.project(market, source)
    again = host.ingest(Memory(projection.files))
    if again != market:
        change = _change(ir.encode(market), ir.encode(again))
        raise Rejected("NOT_NORMAL", f"A projection to {market.origin} changes the tree: {change}")
    return Checked(market, tuple(sorted((*projection.findings, *_duplicates(market)))))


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
