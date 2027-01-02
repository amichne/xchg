"""What each host registers only because of where a file is in the plugin.

`location` is the one table of these places. Every ingest finds its components through it, and
every projection uses it to report a stored file that the target registers. A component that a
manifest or an entrypoint names by its own path is not found by location.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass, replace
from enum import Enum, StrEnum
from itertools import accumulate
from typing import TYPE_CHECKING

from xchg import copilotheader
from xchg.copilotheader import Doubtful, PassedOver, Registers
from xchg.ir import Kind
from xchg.jsonvalue import Rejected
from xchg.layout import LAYOUTS
from xchg.paths import relative

if TYPE_CHECKING:
    from collections.abc import Container, Iterable, Mapping

    from xchg.jsonvalue import Json, JsonObject
    from xchg.paths import File


class HookPlace(StrEnum):
    """Each path in a plugin at which some host looks for a hook file by itself."""

    ROOT = "hooks.json"
    HOOKS = "hooks/hooks.json"
    AGENT_PLUGINS = "com.github.copilot/hooks/hooks.json"


CLAUDE_MANIFEST = ".claude-plugin/plugin.json"
CODEX_MANIFEST = ".codex-plugin/plugin.json"
COPILOT_MANIFEST = "plugin.json"
"""The one of Copilot's manifests that xchg reads and writes."""
PACKAGE = "package.json"
"""The manifest of a plugin for Amp and for Pi."""
AMP_ENTRYPOINT = "index.js"
PI_ENTRYPOINT = "native.ts"
"""The entrypoint that calls a runtime of the producer."""
PI_EXTENSION = "xchg/extension.mjs"
"""The entrypoint that xchg owns. `PI_DATA` beside it says what it serves."""
PI_DATA = "xchg/plugin.json"
CLAUDE_AGENTS = "agents"
CLAUDE_SKILLS = "skills"
CLAUDE_HOOKS = HookPlace.HOOKS.value
CLAUDE_MCP = ".mcp.json"
CODEX_MCP = ".mcp.json"
CLAUDE_LSP = ".lsp.json"
CODEX_HOOKS = HookPlace.HOOKS.value
COPILOT_AGENTS = "agents"
"""The directory that Copilot scans by default, and the field of a legacy manifest that replaces it."""
COPILOT_ROOT = "./"
"""The value that names the root of the plugin as the directory of its agents."""
COPILOT_AGENT_PLUGINS_AGENTS = "com.github.copilot/agents"
"""The one directory that Copilot scans with an Agent Plugins manifest."""
COPILOT_HOOKS = HookPlace.ROOT.value
"""The one that xchg writes."""
COPILOT_LEGACY_HOOKS = (COPILOT_HOOKS, HookPlace.HOOKS.value)
"""The page joins both with "or", and does not say what Copilot does with two files."""
COPILOT_MCP = ".mcp.json"
"""The file that Copilot reads first, also when the manifest names another one."""
COPILOT_AGENT_PLUGINS_MCP = "mcp.json"
"""The fixed file of an Agent Plugins manifest. xchg only copies it."""
COPILOT_AGENT_PLUGINS_HOOKS = HookPlace.AGENT_PLUGINS.value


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
    """A value of this form stands in place of the default. The vendor says so, or a run showed it."""
    UNDOCUMENTED = "UNDOCUMENTED"
    """xchg does not model what the value does, so nothing may rely on it."""


@dataclass(frozen=True, slots=True)
class FixedHooks:
    """The format of the manifest has no `hooks` field, so the host loads these files and no other."""

    paths: tuple[str, ...]


type HooksRule = HooksKey | FixedHooks


class CopilotManifest(Enum):
    """Which format a root `plugin.json` of Copilot has. Its `$schema` alone decides."""

    LEGACY = "LEGACY"
    AGENT_PLUGINS_1_0 = "AGENT_PLUGINS_1_0"
    """Agent Plugins 1.0.0. Only `name` and metadata are its fields."""
    AGENT_PLUGINS_1_1 = "AGENT_PLUGINS_1_1"
    """Agent Plugins 1.1.0. Copilot also loads a root `hooks.json` of it in the portable form."""
    UNSUPPORTED = "UNSUPPORTED"
    """Another version of Agent Plugins. Copilot rejects the whole plugin."""


AGENT_PLUGINS = "https://agent-plugins.org/schemas/"
AGENT_PLUGINS_SCHEMAS = {
    f"{AGENT_PLUGINS}1.0.0/plugin.schema.json": CopilotManifest.AGENT_PLUGINS_1_0,
    f"{AGENT_PLUGINS}1.1.0/plugin.schema.json": CopilotManifest.AGENT_PLUGINS_1_1,
}


class CopilotDefault(StrEnum):
    """What Copilot does with its default MCP file. `hostservers.copilot_default` says it."""

    ABSENT = "ABSENT"
    READ = "READ"
    SKIPPED = "SKIPPED"
    """The file is no JSON object, or has a wrong entry, so Copilot starts no server of it."""


def copilot_server_file(named: str | None, default: CopilotDefault) -> str | None:
    """The MCP file of a plugin whose legacy manifest names `named`, or names none."""
    match default:
        case CopilotDefault.READ:
            return COPILOT_MCP
        case CopilotDefault.SKIPPED:
            return COPILOT_MCP if named is None else named
        case CopilotDefault.ABSENT:
            return named


def copilot_manifest(manifest: JsonObject) -> CopilotManifest:
    schema = manifest.get("$schema")
    if not isinstance(schema, str) or not schema.startswith(AGENT_PLUGINS):
        return CopilotManifest.LEGACY
    return AGENT_PLUGINS_SCHEMAS.get(schema, CopilotManifest.UNSUPPORTED)


COPILOT_BEFORE_LEGACY_ROOT = ".plugin/plugin.json"
"""The one manifest that Copilot reads before a legacy `plugin.json` at the root.

It reads `.github/plugin/plugin.json` and `.claude-plugin/plugin.json` after that one, and each of them
after an Agent Plugins manifest at the root.
"""


def manifests(host: HostName) -> tuple[str, ...]:
    """The files in a plugin that tell the host what the plugin has, with a generated entrypoint."""
    match host:
        case HostName.CLAUDE:
            return (CLAUDE_MANIFEST,)
        case HostName.CODEX:
            return (CODEX_MANIFEST,)
        case HostName.COPILOT:
            return (
                COPILOT_BEFORE_LEGACY_ROOT,
                COPILOT_MANIFEST,
                ".github/plugin/plugin.json",
                CLAUDE_MANIFEST,
            )
        case HostName.AMP:
            return (AMP_ENTRYPOINT, PACKAGE)
        case HostName.PI:
            return (PACKAGE, PI_ENTRYPOINT, PI_EXTENSION, PI_DATA)


def server_files(host: HostName) -> tuple[str, ...]:
    """The files of servers that the host reads by itself, when no manifest names them."""
    match host:
        case HostName.CLAUDE:
            return (CLAUDE_MCP, CLAUDE_LSP)
        case HostName.COPILOT:
            return (COPILOT_MCP, COPILOT_AGENT_PLUGINS_MCP)
        case HostName.CODEX:
            return (CODEX_MCP,)
        case HostName.AMP | HostName.PI:
            return ()


def readers(path: str, marketplace: str) -> tuple[HostName, ...]:
    """The hosts that read a manifest, a marketplace file or servers at this path in a plugin.

    A plugin can be the root of its repository, so the marketplace files count too.
    """
    return tuple(
        host
        for host in HostName
        if path in (*manifests(host), *server_files(host), *LAYOUTS[host].files(marketplace))
    )


def copilot_preferred(files: Container[str], manifest: JsonObject) -> str | None:
    """The file of the plugin that Copilot reads in place of this manifest at the root, or None."""
    match copilot_manifest(manifest):
        case CopilotManifest.LEGACY:
            return COPILOT_BEFORE_LEGACY_ROOT if COPILOT_BEFORE_LEGACY_ROOT in files else None
        case (
            CopilotManifest.AGENT_PLUGINS_1_0
            | CopilotManifest.AGENT_PLUGINS_1_1
            | CopilotManifest.UNSUPPORTED
        ):
            return None


def copilot_portable(files: Container[str], manifest: JsonObject) -> str | None:
    """The hook file that Copilot can load in the portable form, which xchg does not model, or None."""
    places = _portable_places(copilot_manifest(manifest))
    return next((path for path in places if path in files), None)


def _portable_places(form: CopilotManifest) -> tuple[str, ...]:
    match form:
        case CopilotManifest.AGENT_PLUGINS_1_1:
            return (COPILOT_HOOKS,)
        case (
            CopilotManifest.LEGACY | CopilotManifest.AGENT_PLUGINS_1_0 | CopilotManifest.UNSUPPORTED
        ):
            return ()


@dataclass(frozen=True, slots=True)
class CopilotAgents:
    """Where a manifest of Copilot lets it look for agents, in the order of the manifest.

    The empty place is the root of the plugin.

    `copilot_registers` says what Copilot finds there. Only the files of the plugin decide whether a
    place is a file or a directory, and its name does not.
    """

    places: tuple[str, ...] = ()

    def reaches(self, path: str) -> bool:
        """Whether a place is the file `path`, or the directory that holds it."""
        return path in self.places or path.rpartition("/")[0] in self.places


COPILOT_DEFAULT_AGENTS = CopilotAgents((COPILOT_AGENTS,))


class CopilotAgentsRefused(Enum):
    """An `agents` value of a legacy manifest that xchg rejects in a source."""

    INVALID = "a number or an object without 'paths', for which copilot registers no agent"
    OUTSIDE = "an absolute path or one out of the plugin: 'agents path escapes plugin directory'"
    UNTESTED = "in a form that no run of Copilot CLI covers"


def copilot_agents(manifest: JsonObject) -> CopilotAgents | CopilotAgentsRefused:
    """Where Copilot looks for agents with this manifest."""
    match copilot_manifest(manifest):
        case CopilotManifest.LEGACY:
            return _legacy_agents(manifest.get(COPILOT_AGENTS))
        case CopilotManifest.AGENT_PLUGINS_1_0 | CopilotManifest.AGENT_PLUGINS_1_1:
            return CopilotAgents((COPILOT_AGENT_PLUGINS_AGENTS,))
        case CopilotManifest.UNSUPPORTED:
            return CopilotAgents()  # Copilot rejects the whole plugin


def _legacy_agents(value: Json) -> CopilotAgents | CopilotAgentsRefused:
    """`null` is the same as no value. An empty list names no place."""
    match value:
        case None:
            return COPILOT_DEFAULT_AGENTS
        case str():
            return _named_agents([value])
        case list():
            return _named_agents(value)
        case dict():
            return _added_agents(value)
        case bool():
            return CopilotAgentsRefused.UNTESTED
        case int() | float():
            return CopilotAgentsRefused.INVALID


def _added_agents(value: JsonObject) -> CopilotAgents | CopilotAgentsRefused:
    """The object form adds its paths to the default."""
    if "paths" not in value:
        return CopilotAgentsRefused.INVALID
    paths = value["paths"]
    if len(value) > 1 or not isinstance(paths, list) or not paths:
        return CopilotAgentsRefused.UNTESTED
    match _named_agents(paths):
        case CopilotAgents(places):
            return CopilotAgents((*COPILOT_DEFAULT_AGENTS.places, *places))
        case CopilotAgentsRefused() as refused:
            return refused


def _named_agents(items: list[Json]) -> CopilotAgents | CopilotAgentsRefused:
    spelled = [item for item in items if isinstance(item, str)]
    if len(spelled) != len(items):
        return CopilotAgentsRefused.UNTESTED
    if any(_leaves(item) for item in spelled):
        return CopilotAgentsRefused.OUTSIDE
    try:
        return CopilotAgents(
            tuple("" if item == COPILOT_ROOT else relative(item) for item in spelled)
        )
    except Rejected:
        return CopilotAgentsRefused.UNTESTED


def _leaves(path: str) -> bool:
    """Whether a path is absolute, or goes above the plugin at any of its parts."""
    depths = accumulate(
        -1 if part == ".." else 0 if part in {"", "."} else 1 for part in path.split("/")
    )
    return path.startswith("/") or min(depths) < 0


def copilot_agent_id(path: str) -> str:
    """The name that Copilot gives the agent of a file. The `name` line is only for display."""
    return path.rpartition("/")[2].removesuffix(".md").removesuffix(".agent")


@dataclass(frozen=True, slots=True)
class SameId:
    """Another file gives an agent of the same name, and no run compared files in such places."""


@dataclass(frozen=True, slots=True)
class AgentsUndecided:
    """The file for which xchg cannot say whether Copilot registers it."""

    path: str
    doubt: Doubtful | SameId


@dataclass(frozen=True, slots=True)
class _Claim:
    """The file that has an id. The runs compared files of one directory: both listed or scanned."""

    path: str
    listed: bool

    def compared(self, other: _Claim) -> bool:
        beside = self.path.rpartition("/")[0] == other.path.rpartition("/")[0]
        return self.path == other.path or (beside and self.listed == other.listed)


def copilot_registers(
    agents: CopilotAgents, files: Mapping[str, File]
) -> tuple[str, ...] | AgentsUndecided:
    """The agent files that Copilot registers from a plugin with these files.

    An absent place gives none. In a list, the first file of an id that Copilot can read registers.
    In a directory, `x.agent.md` has the id before `x.md`, also when Copilot cannot read it.
    """
    claims: dict[str, _Claim] = {}
    registered: dict[str, None] = {}
    for place in agents.places:
        listed = place in files
        for path in (place,) if listed else _scanned_first(place, files):
            verdict = copilotheader.judge(path, files[path].data)
            if listed and isinstance(verdict, PassedOver):
                continue
            claim = _Claim(path, listed)
            winner = claims.setdefault(copilot_agent_id(path), claim)
            if not winner.compared(claim):
                return AgentsUndecided(path, SameId())
            if winner.path != path:
                continue
            match verdict:
                case Registers():
                    registered[path] = None
                case PassedOver():
                    continue
                case Doubtful() as doubt:
                    return AgentsUndecided(path, doubt)
    return tuple(registered)


def _scanned_first(directory: str, files: Iterable[str]) -> tuple[str, ...]:
    """The one file for each id that a scan reads."""
    first: dict[str, str] = {}
    for path in _directly_in(directory, files):
        if path.endswith(".md"):
            _ = first.setdefault(copilot_agent_id(path), path)
    return tuple(first.values())


def _directly_in(directory: str, files: Iterable[str]) -> list[str]:
    """The files that a scan reads. `x.agent.md` stands before `x.md`."""
    return sorted(key for key in files if key.rpartition("/")[0] == directory)


class CodexUnmodeled(Enum):
    """What Codex 0.180.0 did with a `hooks` value that xchg does not model. See docs/evaluation.md."""

    IGNORES_VALUE = f"ignores it and runs {CODEX_HOOKS} by default"
    IGNORES_ITEMS = "ignores each item that does not start with './'"
    RUNS_NOTHING = "runs no hook of the plugin"
    RUNS_INLINE = "runs the hooks that stand in the value"
    UNTESTED = "was not tested with such a value"


@dataclass(frozen=True, slots=True)
class CodexDefault:
    """The manifest has no `hooks`, so Codex runs the file at its default place."""


@dataclass(frozen=True, slots=True)
class CodexPaths:
    """Codex runs the hook files at these paths in the plugin, and not the one at its default place."""

    paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CodexEmpty:
    """`null` or an empty list, for which Codex 0.180.0 ran the file at its default place.

    Without such a file it is the same as no value. xchg does not model it beside one.
    """


type CodexHooks = CodexDefault | CodexPaths | CodexEmpty | CodexUnmodeled


def codex_hooks(manifest: JsonObject) -> CodexHooks:
    """What the `hooks` value of a Codex manifest means. A path that leaves the plugin rejects."""
    if "hooks" not in manifest:
        return CodexDefault()
    match manifest["hooks"]:
        case None | []:
            return CodexEmpty()
        case list() as items:
            return _codex_list(items)
        case dict() as inline:
            return _codex_object(inline)
        case str() as path:
            named = path.startswith("./")
            return CodexPaths((relative(path),)) if named else CodexUnmodeled.IGNORES_VALUE
        case bool() | int() | float():
            return CodexUnmodeled.UNTESTED


def _codex_object(value: JsonObject) -> CodexUnmodeled:
    if not value:
        return CodexUnmodeled.RUNS_NOTHING
    if "hooks" not in value:
        return CodexUnmodeled.IGNORES_VALUE
    return CodexUnmodeled.RUNS_INLINE if _inline(value) else CodexUnmodeled.UNTESTED


def _codex_list(items: list[Json]) -> CodexPaths | CodexUnmodeled:
    """What a list that is not empty means."""
    spelled = [item for item in items if isinstance(item, str)]
    from_root = [item for item in spelled if item.startswith("./")]
    if len(from_root) == len(items):
        return CodexPaths(tuple(relative(item) for item in from_root))
    if len(spelled) == len(items):
        return CodexUnmodeled.IGNORES_ITEMS
    if all(_inline(item) for item in items):
        return CodexUnmodeled.RUNS_INLINE
    mixed = bool(from_root) and all(item in from_root or _inline(item) for item in items)
    if mixed or items in ([{}], [None]):
        return CodexUnmodeled.RUNS_NOTHING
    return CodexUnmodeled.UNTESTED


def _inline(value: Json) -> bool:
    """Whether a value has hooks in the form of a hook file, with the outer `hooks` key."""
    return isinstance(value, dict) and isinstance(value.get("hooks"), dict)


def _codex_rule(manifest: JsonObject) -> HooksRule:
    match codex_hooks(manifest):
        case CodexDefault():
            return HooksKey.ABSENT
        case CodexPaths():
            return HooksKey.REPLACES
        case CodexEmpty() | CodexUnmodeled():
            return HooksKey.UNDOCUMENTED


def hooks_rule(host: HostName, manifest: JsonObject) -> HooksRule:
    """What `hooks` means in a manifest of this host. docs/evaluation.md cites each vendor's page."""
    match host:
        case HostName.CODEX:
            return _codex_rule(manifest)
        case HostName.COPILOT:
            return _copilot_rule(manifest)
        case HostName.CLAUDE | HostName.AMP | HostName.PI:
            return HooksKey.ABSENT


@dataclass(frozen=True, slots=True)
class NoKeptHooks:
    """No `hooks` value of the manifest says what the host loads. xchg can write one."""


@dataclass(frozen=True, slots=True)
class KeptFiles:
    """The value makes the host load the files at these paths."""

    named: frozenset[str]
    default: frozenset[str] = frozenset()
    """Files that the host loads too, beside each value with which it installs the plugin."""

    def differing(self, paths: frozenset[str]) -> frozenset[str]:
        """The paths at which the host loads a file and `paths` has none, or the other way."""
        return (self.named - paths) | (paths - self.named - self.default)


@dataclass(frozen=True, slots=True)
class KeptOther:
    """The value does not only name files, or xchg does not model what it does."""


type KeptHooks = NoKeptHooks | KeptFiles | KeptOther


def kept_hooks(host: HostName, manifest: JsonObject) -> KeptHooks:
    """The hook files that the `hooks` value of this manifest makes its host load."""
    try:
        match host:
            case HostName.CLAUDE:
                return _claude_kept(manifest)
            case HostName.CODEX:
                return _codex_kept(manifest)
            case HostName.COPILOT:
                return _copilot_kept(manifest)
            case HostName.AMP | HostName.PI:
                return NoKeptHooks()
    except Rejected:  # `relative` rejects a path that is not in the plugin.
        return KeptOther()


def _claude_kept(manifest: JsonObject) -> KeptHooks:
    """Claude loads what the value names beside the default file.

    It refuses a plugin with a path that does not start with `./`, as `claudehooks.refused` says.
    """
    if "hooks" not in manifest:
        return NoKeptHooks()
    value = manifest["hooks"]
    items = value if isinstance(value, list) else [value]
    spelled = [item for item in items if isinstance(item, str) and item.startswith("./")]
    if len(spelled) != len(items):
        return KeptOther()
    return KeptFiles(frozenset(map(relative, spelled)), frozenset({CLAUDE_HOOKS}))


def _codex_kept(manifest: JsonObject) -> KeptHooks:
    match codex_hooks(manifest):
        case CodexDefault():
            return NoKeptHooks()
        case CodexPaths(paths):
            return KeptFiles(frozenset(paths))
        case CodexEmpty() | CodexUnmodeled():
            return KeptOther()


def _copilot_kept(manifest: JsonObject) -> KeptHooks:
    """An Agent Plugins manifest has no `hooks` field, and Copilot ignores a value there."""
    match hooks_rule(HostName.COPILOT, manifest):
        case HooksKey.ABSENT | FixedHooks():
            return NoKeptHooks()
        case HooksKey.REPLACES:
            value = manifest["hooks"]
            return (
                KeptFiles(frozenset({relative(value)})) if isinstance(value, str) else KeptOther()
            )
        case HooksKey.UNDOCUMENTED:
            return KeptOther()


def _copilot_rule(manifest: JsonObject) -> HooksRule:
    """Copilot alone reads the format of a manifest from its `$schema`."""
    rule = _without_hooks_value(copilot_manifest(manifest))
    match rule:
        case FixedHooks():
            return rule
        case HooksKey():
            if "hooks" not in manifest:
                return rule
            documented = _copilot_documents(manifest["hooks"])
            return HooksKey.REPLACES if documented else HooksKey.UNDOCUMENTED


def _without_hooks_value(form: CopilotManifest) -> HooksRule:
    """The rule for a manifest of Copilot in this format that has no `hooks`."""
    match form:
        case CopilotManifest.LEGACY:
            return HooksKey.ABSENT
        case CopilotManifest.AGENT_PLUGINS_1_0 | CopilotManifest.AGENT_PLUGINS_1_1:
            return FixedHooks((COPILOT_AGENT_PLUGINS_HOOKS,))
        case CopilotManifest.UNSUPPORTED:
            return FixedHooks(())  # Copilot rejects the whole plugin


def _copilot_documents(value: Json) -> bool:
    """A path or inline hooks."""
    return isinstance(value, (str, dict)) and bool(value)


class McpPlace(Enum):
    """Whether Codex or Copilot starts the servers of its default MCP file."""

    DEFAULT = "DEFAULT"
    REPLACED = "REPLACED"
    """The manifest names another file, or has the servers itself. This holds also when that fails.

    Copilot finds no MCP file by its place with an Agent Plugins manifest, as far as a run shows.
    """


@dataclass(frozen=True, slots=True)
class Named:
    """The paths in a plugin manifest that decide where its host looks."""

    skills: str | None = None
    """The skills directory. Claude also scans its own one, so it does not use this value."""
    copilot_agents: tuple[str, ...] = ()
    """The files that Copilot registers. `copilot_registers` finds them."""
    claude_agents: ClaudeAgents = ClaudeAgents()
    claude_hooks: ClaudeHooks = ClaudeHooks.MANIFEST
    hooks: HooksRule = HooksKey.ABSENT
    """For Codex and Copilot. Claude has its own rule, so it does not use this value."""
    mcp: McpPlace = McpPlace.DEFAULT
    """For Codex and Copilot. Claude always starts its default file, so it does not use this value."""


def with_manifest(named: Named, host: HostName, manifest: JsonObject) -> Named:
    """`named`, with what the manifest of Codex or Copilot says about the default files."""
    return replace(named, hooks=hooks_rule(host, manifest), mcp=mcp_place(host, manifest))


def mcp_place(host: HostName, manifest: JsonObject) -> McpPlace:
    """What a manifest of this host does to the default MCP file."""
    match host:
        case HostName.CODEX:
            return _codex_mcp(manifest)
        case HostName.COPILOT:
            return _copilot_mcp(manifest)
        case HostName.CLAUDE | HostName.AMP | HostName.PI:
            return McpPlace.DEFAULT


def _codex_mcp(manifest: JsonObject) -> McpPlace:
    """Codex 0.180.0 passes over each value of another form, and the default file can be the named one."""
    value = manifest.get("mcpServers")
    if isinstance(value, dict) or codex_server_file(value) not in {None, CODEX_MCP}:
        return McpPlace.REPLACED
    return McpPlace.DEFAULT


def codex_server_file(value: Json) -> str | None:
    """The file that an `mcpServers` value names for Codex: a path from the plugin that goes only down."""
    if not isinstance(value, str) or not value.startswith("./") or ".." in value.split("/"):
        return None
    return relative(value)


def steps_back(value: str) -> bool:
    """Whether a path goes up and stays in the plugin, such as `./a/../b`.

    Claude starts no server of such a file, and Copilot only without a usable default file.
    """
    return ".." in value.split("/") and not posixpath.normpath(value).startswith(("..", "/"))


def _copilot_mcp(manifest: JsonObject) -> McpPlace:
    """Copilot prefers the default file to the one that a legacy manifest names."""
    match copilot_manifest(manifest):
        case CopilotManifest.LEGACY:
            return McpPlace.DEFAULT
        case (
            CopilotManifest.AGENT_PLUGINS_1_0
            | CopilotManifest.AGENT_PLUGINS_1_1
            | CopilotManifest.UNSUPPORTED
        ):
            return McpPlace.REPLACED


@dataclass(frozen=True, slots=True)
class Nowhere:
    """The host registers this kind only by path, or not at all."""


@dataclass(frozen=True, slots=True)
class Files:
    """Files at fixed paths."""

    paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MarkdownBelow:
    """The Markdown files in a directory, at every depth."""

    directory: str


@dataclass(frozen=True, slots=True)
class SkillsIn:
    """The directories directly in a directory that hold a `SKILL.md`."""

    directory: str


type Location = Nowhere | Files | MarkdownBelow | SkillsIn | ClaudeAgents


def location(host: HostName, kind: Kind, named: Named) -> Location:
    """Where the host finds components of this kind. It finds files, and so never `HOOK_BINDINGS`."""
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
            return Files((CLAUDE_MCP,))
        case Kind.HOOK_BINDINGS | Kind.INSTRUCTION:
            return Nowhere()


def _codex(kind: Kind, named: Named) -> Location:
    match kind:
        case Kind.SKILL:
            return Nowhere() if named.skills is None else SkillsIn(named.skills)
        case Kind.HOOKS:
            return _default_hooks(named.hooks, (CODEX_HOOKS,))
        case Kind.MCP:
            return Files((CODEX_MCP,)) if named.mcp is McpPlace.DEFAULT else Nowhere()
        case Kind.AGENT | Kind.COMMAND | Kind.HOOK_BINDINGS | Kind.INSTRUCTION:
            return Nowhere()


def _copilot(kind: Kind, named: Named) -> Location:
    match kind:
        case Kind.SKILL:
            return Nowhere() if named.skills is None else SkillsIn(named.skills)
        case Kind.AGENT:
            return Files(named.copilot_agents)
        case Kind.HOOKS:
            return _default_hooks(named.hooks, COPILOT_LEGACY_HOOKS)
        case Kind.MCP:
            return Files((COPILOT_MCP,)) if named.mcp is McpPlace.DEFAULT else Nowhere()
        case Kind.COMMAND | Kind.HOOK_BINDINGS | Kind.INSTRUCTION:
            return Nowhere()


def _default_hooks(rule: HooksRule, paths: tuple[str, ...]) -> Location:
    match rule:
        case FixedHooks(fixed):
            return Files(fixed)
        case HooksKey.REPLACES:
            return Nowhere()
        case HooksKey.ABSENT | HooksKey.UNDOCUMENTED:
            return Files(paths)


def hook_places(host: HostName) -> frozenset[HookPlace]:
    """Every place where the host looks for a hook file by itself, under any form of its manifest.

    It asks `location` for each rule without a `hooks` value, because such a value adds no place of this kind.
    """
    match host:
        case HostName.COPILOT:
            rules = [_without_hooks_value(form) for form in CopilotManifest]
            portable = [path for form in CopilotManifest for path in _portable_places(form)]
        case HostName.CLAUDE | HostName.CODEX | HostName.AMP | HostName.PI:
            rules, portable = [HooksKey.ABSENT], list[str]()
    paths = (
        path for rule in rules for path in _fixed(location(host, Kind.HOOKS, Named(hooks=rule)))
    )
    return frozenset(HookPlace(path) for path in (*paths, *portable))


def _fixed(where: Location) -> tuple[str, ...]:
    match where:
        case Files(paths):
            return paths
        case Nowhere():
            return ()
        case MarkdownBelow() | SkillsIn() | ClaudeAgents():
            raise AssertionError(f"{where} is no place of a hook file")


def registers_agent(host: HostName, key: str, named: Named) -> bool:
    """Whether the host registers an agent from the file `key`.

    Claude also registers files in the subfolders of `agents/` and files that a list names elsewhere.
    `component_at` has only those directly in `agents/`, so an ingest does not list the others.
    """
    match location(host, Kind.AGENT, named):
        case ClaudeAgents() as agents:
            return agents.registers(key)
        case Nowhere() | Files() | MarkdownBelow() | SkillsIn():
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
