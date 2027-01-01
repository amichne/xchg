"""What each host registers only because of where a file is in the plugin.

`location` is the one table of these places. Every ingest finds its components through it, and
every projection uses it to report a stored file that the target registers. A component that a
manifest or an entrypoint names by its own path is not found by location.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from xchg.ir import Kind

if TYPE_CHECKING:
    from collections.abc import Iterable

CLAUDE_SKILLS = "skills"
CLAUDE_HOOKS = "hooks/hooks.json"
CLAUDE_MCP = ".mcp.json"


class HostName(StrEnum):
    CLAUDE = "claude"
    CODEX = "codex"
    COPILOT = "copilot"
    AMP = "amp"
    PI = "pi"


@dataclass(frozen=True, slots=True)
class Named:
    """The paths in a plugin manifest that decide where its host looks."""

    skills: str | None = None
    """The skills directory. Claude also scans its own one, so it does not use this value."""
    agents: str | None = None
    """The agents directory. Claude also scans its own one, so it does not use this value."""
    mcp: str | None = None
    """The MCP file, which Claude reads in place of the one at its default location."""


@dataclass(frozen=True, slots=True)
class Nowhere:
    """The host registers this kind only by path, or not at all."""


@dataclass(frozen=True, slots=True)
class OneFile:
    path: str


@dataclass(frozen=True, slots=True)
class MarkdownIn:
    """The Markdown files directly in a directory."""

    directory: str


@dataclass(frozen=True, slots=True)
class MarkdownBelow:
    """The Markdown files in a directory, at every depth."""

    directory: str


@dataclass(frozen=True, slots=True)
class SkillsIn:
    """The directories directly in a directory that hold a `SKILL.md`."""

    directory: str


type Location = Nowhere | OneFile | MarkdownIn | MarkdownBelow | SkillsIn


def location(host: HostName, kind: Kind, named: Named) -> Location:
    """Where the host finds components of this kind."""
    match host:
        case HostName.CLAUDE:
            return _claude(kind, named)
        case HostName.CODEX:
            return _codex(kind, named)
        case HostName.COPILOT:
            return _copilot(kind, named)
        case HostName.AMP | HostName.PI:
            return Nowhere()


def _claude(kind: Kind, named: Named) -> Location:
    match kind:
        case Kind.SKILL:
            return SkillsIn(CLAUDE_SKILLS)
        case Kind.AGENT:
            return MarkdownIn("agents")
        case Kind.COMMAND:
            return MarkdownBelow("commands")
        case Kind.HOOKS:
            return OneFile(CLAUDE_HOOKS)
        case Kind.MCP:
            return OneFile(CLAUDE_MCP) if named.mcp is None else Nowhere()
        case Kind.INSTRUCTION:
            return Nowhere()


def _codex(kind: Kind, named: Named) -> Location:
    match kind:
        case Kind.SKILL:
            return Nowhere() if named.skills is None else SkillsIn(named.skills)
        case Kind.AGENT | Kind.COMMAND | Kind.HOOKS | Kind.MCP | Kind.INSTRUCTION:
            return Nowhere()


def _copilot(kind: Kind, named: Named) -> Location:
    match kind:
        case Kind.SKILL:
            return Nowhere() if named.skills is None else SkillsIn(named.skills)
        case Kind.AGENT:
            return Nowhere() if named.agents is None else MarkdownIn(named.agents)
        case Kind.COMMAND | Kind.HOOKS | Kind.MCP | Kind.INSTRUCTION:
            return Nowhere()


def scans_for_agents(host: HostName, key: str) -> bool:
    """Whether the host can find an agent in the file `key` by itself, at any depth.

    Claude reads the subfolders of `agents/` too. `location` has only the files directly in it, so
    an ingest does not list the others.
    """
    match location(host, Kind.AGENT, Named()):
        case Nowhere() | OneFile() | SkillsIn():
            return False
        case MarkdownIn(directory) | MarkdownBelow(directory):
            return key.endswith(".md") and key.startswith(directory + "/")


def component_at(host: HostName, kind: Kind, key: str, named: Named) -> str | None:
    """The path of the component that the host registers for the file `key`, or None.

    It is the file itself, or for a skill the directory that holds its `SKILL.md`.
    """
    match location(host, kind, named):
        case Nowhere():
            return None
        case OneFile(path):
            return key if key == path else None
        case MarkdownIn(directory):
            return key if key.endswith(".md") and key.rpartition("/")[0] == directory else None
        case MarkdownBelow(directory):
            return key if key.endswith(".md") and key.startswith(directory + "/") else None
        case SkillsIn(directory):
            skill, _, name = key.rpartition("/")
            return skill if name == "SKILL.md" and skill.rpartition("/")[0] == directory else None


def found(files: Iterable[str], host: HostName, kind: Kind, named: Named) -> list[str]:
    """The paths of the components of one kind that the host finds, in the order of `files`."""
    paths = (component_at(host, kind, key, named) for key in files)
    return [path for path in paths if path is not None]
