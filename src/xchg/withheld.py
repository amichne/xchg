"""What happens to the file of an agent that has no tool, on a host without a form for that.

The host must not register the agent, because a file without `tools` gives it every tool. The
file can also have another use, and a file that the host does not register is only a copy.
"""

from __future__ import annotations

from enum import Enum

from xchg.jsonvalue import Json, Rejected
from xchg.paths import plugin_path


class Fate(Enum):
    COPIED = "COPIED"
    """The host does not register the file as an agent. It stays as it is."""
    UNLISTED = "UNLISTED"
    """Only the manifest registers it, and something else uses it. It stays, and leaves the list."""
    REMOVED = "REMOVED"
    """The host would register it, and nothing else uses it."""
    CONFLICT = "CONFLICT"
    """The host registers it because of its place, and something else needs it there."""


def fate(*, scanned: bool, listed: bool, shared: bool) -> Fate:
    """`scanned`: it is where the host looks for agents. `listed`: the manifest names it as one.

    `shared`: another component, or another field of the manifest, uses the file.
    """
    match scanned, listed, shared:
        case False, False, _:
            return Fate.COPIED
        case False, True, True:
            return Fate.UNLISTED
        case _, _, False:
            return Fate.REMOVED
        case True, _, True:
            return Fate.CONFLICT


def agent_paths(value: Json, where: str) -> frozenset[str]:
    """The files that an `agents` field of Claude names, as paths in the plugin.

    It is one path or a list of paths. Each starts with `./` and ends with `.md`. The validator of
    Claude refuses any other form, such as a directory, so nobody can say what it registers.
    """
    items = value if isinstance(value, list) else [value]
    paths = [_agent_path(item) for item in items]
    known = frozenset(path for path in paths if path is not None)
    if None in paths:
        raise Rejected(
            "UNDECIDABLE_AGENT_LIST",
            f"{where} must be a path, or a list of paths, that start with './' and end with '.md', "
            "because an agent of this plugin has no tool and may not be in it",
        )
    return known


def _agent_path(item: Json) -> str | None:
    if not isinstance(item, str) or not item.startswith("./") or not item.endswith(".md"):
        return None
    try:
        return str(plugin_path(item))
    except Rejected:
        return None
