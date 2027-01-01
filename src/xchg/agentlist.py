"""Which agents Claude registers, and the list that keeps it from one without a tool.

Claude has no form for an agent without a tool, and a file without `tools` gives it every tool. So
the list of the manifest, which replaces the scan of `agents/`, has the other agents only.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING
from unicodedata import normalize

from xchg.discovery import ClaudeAgents
from xchg.jsonvalue import Json, JsonObject, Rejected
from xchg.paths import PluginPath, plugin_path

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


class Change(Enum):
    """What a new list does to the one that the author wrote. The value says it in a finding."""

    WITHOUT = "without an agent that has no tool"
    ADDED = "with the agents of the entry"
    RESPELLED = "with each path as xchg spells it"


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


type FileKey = tuple[str, ...]
"""The names in a path. Two paths with one key are one file on a disk that ignores case."""


def file_key(path: PluginPath) -> FileKey:
    return tuple(normalize("NFC", normalize("NFC", part).casefold()) for part in path.parts)


@dataclass(frozen=True, slots=True)
class AgentList:
    """A list for the manifest. None can be built that names an agent without a tool."""

    registered: frozenset[PluginPath]
    """The agents of the IR that Claude must register."""
    foreign: frozenset[PluginPath]
    """The files that the author registers, and that are no agent of the IR."""
    withheld: frozenset[PluginPath]

    def __post_init__(self) -> None:
        refused = {file_key(path) for path in self.withheld}
        for path in sorted(self.registered | self.foreign, key=str):
            if file_key(path) in refused:
                raise _undecidable(f"./{path}", "an agent without a tool has the same path, but")

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(sorted(str(path) for path in self.registered | self.foreign))

    def spelled(self) -> list[Json]:
        """The value of the field."""
        return [f"./{path}" for path in self.paths]

    def changes(self, stated: Iterable[str]) -> tuple[Change, ...]:
        """How this list differs from the one of the manifest. Each cause has its own test.

        Only an entry can register an agent that the list of the manifest lacks.
        """
        before = {text: plugin_path(text) for text in stated}
        own = self.registered | self.foreign
        found = {
            Change.WITHOUT: any(path in self.withheld for path in before.values()),
            Change.ADDED: not own <= set(before.values()),
            Change.RESPELLED: any(
                path in own and text != f"./{path}" for text, path in before.items()
            ),
        }
        return tuple(change for change in Change if found[change])


def agent_list(agents: Mapping[str, Fate], authored: Iterable[str]) -> AgentList:
    """The list for these agents and for the paths, from `./`, that the author registers on Claude.

    A path that can be an agent of the IR must be spelled like it. In another letter case, one disk
    reads the file of the agent there, and another one reads nothing.
    """
    of_ir = {file_key(PluginPath.of_key(path)) for path in agents}
    by_fate = {
        decided: frozenset(PluginPath.of_key(path) for path in agents if agents[path] is decided)
        for decided in Fate
    }
    foreign: set[PluginPath] = set()
    for text in authored:
        path = plugin_path(text)
        if file_key(path) not in of_ir:
            foreign.add(path)
        elif str(path) not in agents:
            raise _undecidable(text, "an agent of the plugin has the same path, but")
        elif path in by_fate[Fate.WITHHELD] and text != f"./{path}":
            raise _undecidable(text, "an agent without a tool has the same path, but")
    return AgentList(by_fate[Fate.REGISTERED], frozenset(foreign), by_fate[Fate.WITHHELD])


def _undecidable(text: str, why: str) -> Rejected:
    return Rejected(
        "UNDECIDABLE_AGENT_LIST",
        f"xchg cannot say whether {text!r} in {AGENTS!r} registers an agent without a tool: {why} "
        "another spelling",
    )


def spelled(fields: JsonObject, where: str) -> tuple[str, ...]:
    """The items of an `agents` field as the author wrote them. One that Claude refuses rejects."""
    if AGENTS not in fields:
        return ()
    value = fields[AGENTS]
    if _paths(value) is None:
        raise Rejected(
            "UNDECIDABLE_AGENT_LIST",
            f"{where}.{AGENTS} must be a path, or a list of paths, that start with './' and end "
            "with '.md', because an agent of this plugin has no tool and may not be in it",
        )
    return tuple(item for item in _items(value) if isinstance(item, str))


def _paths(value: Json) -> frozenset[str] | None:
    """The files that an `agents` value names, as paths in the plugin, or None if Claude refuses it.

    It is one path or a list of paths. Each starts with `./` and ends with `.md`.
    """
    paths = [_path(item) for item in _items(value)]
    known = frozenset(path for path in paths if path is not None)
    return None if None in paths else known


def _items(value: Json) -> list[Json]:
    return value if isinstance(value, list) else [value]


def _path(item: Json) -> str | None:
    if not isinstance(item, str) or not item.startswith("./") or not item.endswith(".md"):
        return None
    try:
        return str(plugin_path(item))
    except Rejected:
        return None
