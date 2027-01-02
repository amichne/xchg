"""The one reading of the `hooks` of a Claude catalog entry, and what it does to the hook files."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xchg.discovery import ClaudeHooks

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xchg.jsonvalue import Json, JsonObject

HOOKS = "hooks"
"""The field of a manifest or a catalog entry that has hooks or names hook files."""


class NoManifest(Enum):
    """The plugin has no `plugin.json`, so its catalog entry is its manifest."""

    NO_MANIFEST = "NO_MANIFEST"


type Manifest = JsonObject | NoManifest


@dataclass(frozen=True, slots=True)
class InlineHooks:
    """Hooks that Claude runs from the entry, with and without a `plugin.json`."""

    events: tuple[str, ...]


class NoInlineHooks(Enum):
    """The entry has no hook. Claude refuses a path or a list there, and keeps the hook file."""

    NO_INLINE_HOOKS = "NO_INLINE_HOOKS"


def installs(manifest: Manifest) -> bool:
    """Whether Claude installs a plugin with the `hooks` of this `plugin.json`.

    It takes hooks, a path as `./extra.json`, or a list of those, and runs the default hook file
    beside each of them. It refuses the whole plugin for any other value. Measured with Claude Code
    2.1.358.
    """
    match manifest:
        case NoManifest():
            return True
        case dict():
            if HOOKS not in manifest:
                return True
            value = manifest[HOOKS]
            return all(map(_taken, value)) if isinstance(value, list) else _taken(value)


def _taken(item: Json) -> bool:
    match item:
        case dict():
            return True
        case str():
            return item.startswith("./") and item.endswith(".json")
        case None | bool() | int() | float() | list():
            return False


def inline(entry: JsonObject) -> InlineHooks | NoInlineHooks:
    value = entry.get(HOOKS)
    if isinstance(value, dict) and value:
        return InlineHooks(tuple(sorted(value)))
    return NoInlineHooks.NO_INLINE_HOOKS


def replaced(manifest: Manifest, entry: JsonObject, events: Iterable[str]) -> tuple[str, ...]:
    """The events of a hook file that Claude loads for which it runs only the hooks of the entry.

    Measured with Claude Code 2.1.358, also for an event of the entry with an empty list.
    """
    match read(manifest, entry), inline(entry):
        case ClaudeHooks.MANIFEST, InlineHooks(events=own):
            return tuple(sorted({*events} & {*own}))
        case _, NoInlineHooks():
            return ()
        case ((ClaudeHooks.ENTRY | ClaudeHooks.ENTRY_HOOKS), InlineHooks()):
            return ()


def read(manifest: Manifest, entry: JsonObject) -> ClaudeHooks:
    """Which hook files Claude can load. Measured with Claude Code 2.1.358."""
    match manifest, inline(entry):
        case dict(), _:
            return ClaudeHooks.MANIFEST
        case NoManifest(), InlineHooks():
            return ClaudeHooks.ENTRY_HOOKS
        case NoManifest(), NoInlineHooks():
            return ClaudeHooks.ENTRY
