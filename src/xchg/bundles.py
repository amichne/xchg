"""The catalog of a marketplace whose bundles are on a branch, apart from the catalog."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from xchg import lock
from xchg.hosts.base import CLAUDE, Projection
from xchg.hosts.claude import Claude
from xchg.jsonvalue import JsonObject, Rejected, array, dumps, encodable, load, obj, text
from xchg.paths import File, relative

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.ir import Marketplace


@dataclass(frozen=True, slots=True)
class Bundles:
    """The Git repository and the ref whose root is the whole projected tree."""

    url: str
    ref: str

    def __post_init__(self) -> None:
        for value, where in ((self.url, "URL"), (self.ref, "ref")):
            if not encodable(text(value, f"The {where} of the bundles")):
                raise Rejected("INVALID_SHAPE", f"The {where} of the bundles must be UTF-8")


def catalog(market: Marketplace, root: Path, at: Bundles) -> Projection:
    """The Claude catalog and its lock. Each entry names its bundle at `at`.

    The bundles are projected too, so the directories, the entries, and the findings are those
    of the tree that the producer publishes there.
    """
    layout = CLAUDE.layout
    whole = Claude().project(market, root)
    raw = obj(load(whole.files[layout.catalog].data, layout.catalog), layout.catalog)
    entries = array(raw.get("plugins"), layout.catalog + ".plugins")
    remote: JsonObject = {
        **raw,
        "plugins": [_entry(obj(entry, layout.catalog), at) for entry in entries],
    }
    locked = lock.build(CLAUDE.name, market, {}, {})
    files = {
        layout.catalog: File(dumps(remote), 0o644),
        layout.lock_path(market.name): File(dumps(locked), 0o644),
    }
    return Projection(files, whole.findings)


def _entry(entry: JsonObject, at: Bundles) -> JsonObject:
    """The entry with the place of its bundle. A plugin of another repository keeps its own."""
    source = entry.get("source")
    if not isinstance(source, str):
        return entry
    spec: JsonObject = {
        "source": "git-subdir",
        "url": at.url,
        "path": relative(source),
        "ref": at.ref,
    }
    return {**entry, "source": spec}
