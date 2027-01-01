"""Which agents Claude registers, and the list that keeps it from one without a tool.

Claude has no form for an agent without a tool, and a file without `tools` gives it every tool. So
the list of the manifest, which replaces the scan of `agents/`, has the other agents only.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from xchg.discovery import ClaudeAgents
from xchg.jsonvalue import Json, JsonObject, Rejected
from xchg.paths import plugin_path

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

AGENTS = "agents"
"""The field of a manifest or a catalog entry that names agent files."""


class Fate(Enum):
    """What a target does with an agent of the IR. An agent has one, and its file always stays."""

    REGISTERED = "REGISTERED"
    UNREGISTERED = "UNREGISTERED"
    """The target does not look at the place of its file."""
    WITHHELD = "WITHHELD"
    """The target has no form for its tools, so it must not register the file, wherever it is."""


def fate(*, sayable: bool, found: bool) -> Fate:
    """`sayable`: the target has a form for its tools. `found`: the target finds the file."""
    match sayable, found:
        case False, _:
            return Fate.WITHHELD
        case True, False:
            return Fate.UNREGISTERED
        case True, True:
            return Fate.REGISTERED


def read(manifest: JsonObject, entry: JsonObject) -> ClaudeAgents:
    """What Claude registers with these fields of `plugin.json` and of the catalog entry.

    Claude Code 2.1.358 reads the key of the manifest in place of the scan, and adds the files that
    the entry names. Nobody can say what a refused value does, so here it is no key.
    """
    added = _paths(entry[AGENTS]) if AGENTS in entry else None
    return ClaudeAgents(
        _paths(manifest[AGENTS]) if AGENTS in manifest else None, added or frozenset()
    )


def require_readable(fields: JsonObject, where: str) -> None:
    """Reject an `agents` field that Claude refuses. It could name an agent without a tool."""
    if AGENTS in fields and _paths(fields[AGENTS]) is None:
        raise Rejected(
            "UNDECIDABLE_AGENT_LIST",
            f"{where}.{AGENTS} must be a path, or a list of paths, that start with './' and end "
            "with '.md', because an agent of this plugin has no tool and may not be in it",
        )


def listed(agents: Mapping[str, Fate], unmodeled: Iterable[str]) -> list[str]:
    """The files that Claude must register: each agent with a form, and what the IR has no agent for.

    `unmodeled` has files that the author registered on Claude.
    """
    own = {path for path, decided in agents.items() if decided is Fate.REGISTERED}
    return sorted(own | {path for path in unmodeled if path not in agents})


def _paths(value: Json) -> frozenset[str] | None:
    """The files that an `agents` value names, as paths in the plugin, or None if Claude refuses it.

    It is one path or a list of paths. Each starts with `./` and ends with `.md`.
    """
    items = value if isinstance(value, list) else [value]
    paths = [_path(item) for item in items]
    known = frozenset(path for path in paths if path is not None)
    return None if None in paths else known


def _path(item: Json) -> str | None:
    if not isinstance(item, str) or not item.startswith("./") or not item.endswith(".md"):
        return None
    try:
        return str(plugin_path(item))
    except Rejected:
        return None
