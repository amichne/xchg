"""The one reading of the `hooks` of a Claude catalog entry, and what it does to the hook files."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xchg.discovery import ClaudeHooks

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xchg.jsonvalue import JsonObject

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
