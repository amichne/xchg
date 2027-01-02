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


class Refused(Enum):
    """Where a `hooks` value stands with which Claude does not install the plugin."""

    MANIFEST = "manifest"
    ENTRY = "entry"


def refused(manifest: Manifest, entry: JsonObject) -> Refused | None:
    """Claude refuses the whole plugin for some values of `hooks`, and then runs none of its hooks.

    It takes hooks, a path as `./extra.json`, or a list of those, and it reads the shape of the hooks in
    the entry only. xchg does not know each event and each type of hook that Claude then accepts.
    Measured with Claude Code 2.1.358.
    """
    match manifest:
        case dict() if not all(map(_taken, _items(manifest))):
            return Refused.MANIFEST
        case dict() | NoManifest():
            pass
    stated = all(_taken(item) and _shaped(item) for item in _items(entry))
    return None if stated else Refused.ENTRY


def _items(fields: JsonObject) -> list[Json]:
    """Each thing that a `hooks` value states. A list in a list is one that Claude refuses."""
    if HOOKS not in fields:
        return []
    value = fields[HOOKS]
    return value if isinstance(value, list) else [value]


def _taken(item: Json) -> bool:
    match item:
        case dict():
            return True
        case str():
            return item.startswith("./") and names_file(item)
        case None | bool() | int() | float() | list():
            return False


def _shaped(item: Json) -> bool:
    """Whether hooks have a list of groups for each event, and a list of hooks in each group."""
    return not isinstance(item, dict) or all(
        isinstance(groups, list) and all(map(_grouped, groups)) for groups in item.values()
    )


def _grouped(group: Json) -> bool:
    hooks = group.get(HOOKS) if isinstance(group, dict) else None
    return isinstance(hooks, list) and all(
        isinstance(hook, dict) and isinstance(hook.get("type"), str) for hook in hooks
    )


def names_file(path: str) -> bool:
    """Whether `hooks` can name a hook file at this path. Claude refuses another ending."""
    return path.endswith(".json")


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
