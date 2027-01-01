"""What each host registers only because of where a file is in the plugin.

`location` is the one table of these places. Every ingest finds its components through it, and
every projection uses it to report a stored file that the target registers. A component that a
manifest or an entrypoint names by its own path is not found by location.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum, StrEnum
from typing import TYPE_CHECKING

from xchg.ir import Kind

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xchg.jsonvalue import Json, JsonObject

CLAUDE_AGENTS = "agents"
CLAUDE_SKILLS = "skills"
CLAUDE_HOOKS = "hooks/hooks.json"
CLAUDE_MCP = ".mcp.json"
CODEX_HOOKS = "hooks/hooks.json"
COPILOT_HOOKS = "hooks.json"
"""The one that xchg writes."""
COPILOT_LEGACY_HOOKS = (COPILOT_HOOKS, "hooks/hooks.json")
"""The page joins both with "or", and does not say what Copilot does with two files."""
COPILOT_AGENT_PLUGINS_HOOKS = "com.github.copilot/hooks/hooks.json"


class HostName(StrEnum):
    CLAUDE = "claude"
    CODEX = "codex"
    COPILOT = "copilot"
    AMP = "amp"
    PI = "pi"


@dataclass(frozen=True, slots=True)
class ClaudeAgents:
    """The one rule for which agent files Claude registers."""

    listed: frozenset[str] | None = None
    """The files in `agents` of the manifest. They replace the scan of `agents/`."""
    added: frozenset[str] = frozenset()
    """The files in `agents` of the catalog entry."""

    def registers(self, key: str) -> bool:
        """Whether Claude registers the file `key`."""
        return key in self.added or (_scanned(key) if self.listed is None else key in self.listed)

    def leaves_out(self, key: str) -> bool:
        """Whether Claude would register the file `key` without the list of the manifest."""
        return _scanned(key) and not self.registers(key)


def _scanned(key: str) -> bool:
    """Whether the file is where Claude scans for agents, which is `agents/` at every depth."""
    return key.endswith(".md") and key.startswith(CLAUDE_AGENTS + "/")


class HookFile(Enum):
    """What Claude does with a hook file at the default path, or at one that a manifest names."""

    LOADED = "LOADED"
    REPLACED = "REPLACED"
    """The inline hooks of the catalog entry stand in its place."""
    REFUSED = "REFUSED"
    """Only the catalog entry can name the path, and Claude refuses a path there."""


class ClaudeHooks(Enum):
    """The one rule for which hook files Claude loads. `claudehooks.read` says which state holds."""

    MANIFEST = "MANIFEST"
    """The plugin has a `plugin.json`. What that names is loaded beside the default file."""
    ENTRY = "ENTRY"
    """The catalog entry is the manifest and has no inline hook."""
    ENTRY_HOOKS = "ENTRY_HOOKS"
    """The catalog entry is the manifest and has inline hooks."""

    def file(self, path: str) -> HookFile:
        match self:
            case ClaudeHooks.MANIFEST:
                return HookFile.LOADED
            case ClaudeHooks.ENTRY:
                return HookFile.LOADED if path == CLAUDE_HOOKS else HookFile.REFUSED
            case ClaudeHooks.ENTRY_HOOKS:
                return HookFile.REPLACED

    @property
    def default(self) -> HookFile:
        """What Claude does with `hooks/hooks.json`."""
        return self.file(CLAUDE_HOOKS)


class HooksKey(Enum):
    """What the `hooks` value of a manifest does to the places where its host loads hooks by default."""

    ABSENT = "ABSENT"
    """Nothing, because the manifest has no value, or because no value of the host does more."""
    REPLACES = "REPLACES"
    """The vendor documents that a value of this form stands in place of the default."""
    UNDOCUMENTED = "UNDOCUMENTED"
    """No page says what the value does, so nothing may rely on it."""


class CopilotManifest(Enum):
    """Which format a root `plugin.json` of Copilot has. Its `$schema` alone decides."""

    LEGACY = "LEGACY"
    AGENT_PLUGINS = "AGENT_PLUGINS"
    """A version of Agent Plugins that Copilot supports. Only `name` and metadata are its fields."""
    UNSUPPORTED = "UNSUPPORTED"
    """Another version of Agent Plugins. Copilot rejects the whole plugin."""


AGENT_PLUGINS = "https://agent-plugins.org/schemas/"
AGENT_PLUGINS_VERSIONS = frozenset(
    f"{AGENT_PLUGINS}{version}/plugin.schema.json" for version in ("1.0.0", "1.1.0")
)


def copilot_manifest(manifest: JsonObject) -> CopilotManifest:
    schema = manifest.get("$schema")
    if not isinstance(schema, str) or not schema.startswith(AGENT_PLUGINS):
        return CopilotManifest.LEGACY
    supported = schema in AGENT_PLUGINS_VERSIONS
    return CopilotManifest.AGENT_PLUGINS if supported else CopilotManifest.UNSUPPORTED


def hooks_key(host: HostName, manifest: JsonObject) -> HooksKey:
    """docs/evaluation.md cites the page of each vendor."""
    match host:
        case HostName.CODEX:
            documents = _codex_documents
        case HostName.COPILOT:
            if copilot_manifest(manifest) is not CopilotManifest.LEGACY:
                return HooksKey.ABSENT  # the page says that Copilot ignores the field
            documents = _copilot_documents
        case HostName.CLAUDE | HostName.AMP | HostName.PI:
            return HooksKey.ABSENT
    if "hooks" not in manifest:
        return HooksKey.ABSENT
    return HooksKey.REPLACES if documents(manifest["hooks"]) else HooksKey.UNDOCUMENTED


def _codex_documents(value: Json) -> bool:
    """A path from `./`, inline hooks, or a list that has only paths or only inline hooks."""
    items = value if isinstance(value, list) else [value]
    paths = all(isinstance(item, str) and item.startswith("./") for item in items)
    inline = all(isinstance(item, dict) and item for item in items)
    return bool(items) and (paths or inline)


def _copilot_documents(value: Json) -> bool:
    """A path or inline hooks."""
    return isinstance(value, (str, dict)) and bool(value)


@dataclass(frozen=True, slots=True)
class Named:
    """The paths in a plugin manifest that decide where its host looks."""

    skills: str | None = None
    """The skills directory. Claude also scans its own one, so it does not use this value."""
    agents: str | None = None
    """The agents directory. Claude has its own rule, so it does not use this value."""
    claude_agents: ClaudeAgents = ClaudeAgents()
    claude_hooks: ClaudeHooks = ClaudeHooks.MANIFEST
    hooks: HooksKey = HooksKey.ABSENT
    """For Codex and Copilot. Claude has its own rule, so it does not use this value."""
    copilot: CopilotManifest = CopilotManifest.LEGACY
    mcp: str | None = None
    """The MCP file, which Claude reads in place of the one at its default location."""


def with_manifest(named: Named, host: HostName, manifest: JsonObject) -> Named:
    """`named`, with what the manifest of Codex or Copilot says about the default hook files."""
    return replace(named, hooks=hooks_key(host, manifest), copilot=copilot_manifest(manifest))


@dataclass(frozen=True, slots=True)
class Nowhere:
    """The host registers this kind only by path, or not at all."""


@dataclass(frozen=True, slots=True)
class Files:
    """Files at fixed paths."""

    paths: tuple[str, ...]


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


type Location = Nowhere | Files | MarkdownIn | MarkdownBelow | SkillsIn | ClaudeAgents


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
            return named.claude_agents
        case Kind.COMMAND:
            return MarkdownBelow("commands")
        case Kind.HOOKS:
            loaded = named.claude_hooks.default is HookFile.LOADED
            return Files((CLAUDE_HOOKS,)) if loaded else Nowhere()
        case Kind.MCP:
            return Files((CLAUDE_MCP,)) if named.mcp is None else Nowhere()
        case Kind.INSTRUCTION:
            return Nowhere()


def _codex(kind: Kind, named: Named) -> Location:
    match kind:
        case Kind.SKILL:
            return Nowhere() if named.skills is None else SkillsIn(named.skills)
        case Kind.HOOKS:
            return _default_hooks(named, (CODEX_HOOKS,))
        case Kind.AGENT | Kind.COMMAND | Kind.MCP | Kind.INSTRUCTION:
            return Nowhere()


def _copilot(kind: Kind, named: Named) -> Location:
    match kind:
        case Kind.SKILL:
            return Nowhere() if named.skills is None else SkillsIn(named.skills)
        case Kind.AGENT:
            return Nowhere() if named.agents is None else MarkdownIn(named.agents)
        case Kind.HOOKS:
            match named.copilot:
                case CopilotManifest.LEGACY:
                    return _default_hooks(named, COPILOT_LEGACY_HOOKS)
                case CopilotManifest.AGENT_PLUGINS:
                    return Files((COPILOT_AGENT_PLUGINS_HOOKS,))
                case CopilotManifest.UNSUPPORTED:
                    return Nowhere()
        case Kind.COMMAND | Kind.MCP | Kind.INSTRUCTION:
            return Nowhere()


def _default_hooks(named: Named, paths: tuple[str, ...]) -> Location:
    match named.hooks:
        case HooksKey.REPLACES:
            return Nowhere()
        case HooksKey.ABSENT | HooksKey.UNDOCUMENTED:
            return Files(paths)


def registers_agent(host: HostName, key: str, named: Named) -> bool:
    """Whether the host registers an agent from the file `key`.

    Claude also registers files in the subfolders of `agents/` and files that a list names elsewhere.
    `component_at` has only those directly in `agents/`, so an ingest does not list the others.
    """
    match location(host, Kind.AGENT, named):
        case ClaudeAgents() as agents:
            return agents.registers(key)
        case Nowhere() | Files() | MarkdownIn() | MarkdownBelow() | SkillsIn():
            return component_at(host, Kind.AGENT, key, named) == key


def component_at(host: HostName, kind: Kind, key: str, named: Named) -> str | None:
    """The path of the component that the host registers for the file `key`, or None.

    It is the file itself, or for a skill the directory that holds its `SKILL.md`.
    """
    match location(host, kind, named):
        case Nowhere():
            return None
        case Files(paths):
            return key if key in paths else None
        case MarkdownIn(directory):
            return key if key.endswith(".md") and key.rpartition("/")[0] == directory else None
        case MarkdownBelow(directory):
            return key if key.endswith(".md") and key.startswith(directory + "/") else None
        case ClaudeAgents() as agents:
            direct = key.rpartition("/")[0] == CLAUDE_AGENTS
            return key if direct and agents.registers(key) else None
        case SkillsIn(directory):
            skill, _, name = key.rpartition("/")
            return skill if name == "SKILL.md" and skill.rpartition("/")[0] == directory else None


def found(files: Iterable[str], host: HostName, kind: Kind, named: Named) -> list[str]:
    """The paths of the components of one kind that the host finds, in the order of `files`."""
    paths = (component_at(host, kind, key, named) for key in files)
    return [path for path in paths if path is not None]
