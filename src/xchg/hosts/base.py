"""Shared projection mechanics: host conventions, payload copying, and loss accounting."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING, Protocol

from xchg import (
    agentfile,
    agentheader,
    agentlist,
    agenttools,
    claudehooks,
    codexshape,
    copilotheader,
    headerkey,
    hookformat,
    inlineservers,
    invocation,
    lock,
    mcpservers,
    openaiinterface,
    preload,
    presentation,
    skillfacts,
)
from xchg.agentfile import NoInstructions
from xchg.agentlist import Fate, fate
from xchg.agenttools import EmptyList, NoAgentFile, ToolTable
from xchg.claudehooks import InlineHooks, Manifest, NoInlineHooks, NoManifest
from xchg.discovery import (
    CLAUDE_HOOKS,
    CLAUDE_MCP,
    CODEX_MCP,
    COPILOT_AGENT_PLUGINS_HOOKS,
    COPILOT_AGENTS,
    COPILOT_DEFAULT_MCP,
    COPILOT_HOOKS,
    COPILOT_MANIFEST,
    ClaudeAgents,
    CodexDefault,
    CodexEmpty,
    CodexPaths,
    CodexUnmodeled,
    CopilotAgents,
    CopilotAgentsRefused,
    CopilotManifest,
    FixedHooks,
    HookFile,
    HooksKey,
    HooksRule,
    HostName,
    KeptFiles,
    KeptHooks,
    KeptOther,
    McpPlace,
    Named,
    NoKeptHooks,
    codex_hooks,
    component_at,
    copilot_agents,
    copilot_manifest,
    copilot_portable,
    copilot_preferred,
    found,
    hooks_rule,
    kept_hooks,
    manifests,
    mcp_place,
    readers,
    registers_agent,
    with_manifest,
)
from xchg.findings import Code, Finding
from xchg.frontmatter import Unframed
from xchg.headerkey import Absent, Found, Opaque, Undecidable
from xchg.hookformat import Format
from xchg.hooktranslate import (
    Extension,
    FilesTranslated,
    NoFileKept,
    Served,
    SourceBindings,
    SourceFile,
    findings,
    serve,
    translate_files,
)
from xchg.hostservers import (
    SERVERS,
    LeftOut,
    NoServerFile,
    Origin,
    ServerFile,
    Written,
    copilot_default_file,
    passes,
    replaces,
)
from xchg.hostservers import read as read_servers
from xchg.hostservers import write as write_server
from xchg.inlineservers import Inline, NotInline
from xchg.invocation import Encoding
from xchg.ir import (
    Agent,
    Apps,
    Command,
    Component,
    ComposedSource,
    EveryTool,
    HookBindings,
    Hooks,
    InheritedModel,
    Instruction,
    Kind,
    LocalSource,
    Marketplace,
    Mcp,
    Model,
    NativeModel,
    NativeTools,
    NoTool,
    OnlyTools,
    Person,
    Plugin,
    RemoteSource,
    Skill,
    Source,
    Tools,
    admit_preloads,
    distinct_paths,
    person,
    person_json,
)
from xchg.jsonvalue import (
    Json,
    JsonObject,
    Rejected,
    array,
    dumps,
    exact,
    load,
    obj,
    string,
    text,
    without,
)
from xchg.layout import LAYOUTS
from xchg.lock import EXECUTABLE
from xchg.mcpservers import package
from xchg.nativehooks import HookHost, NotNormal, normal_form
from xchg.paths import (
    SKIPPED,
    File,
    PluginPath,
    first_nested,
    plugin_path,
    read_entry,
    read_tree,
    relative,
    utf8,
)
from xchg.skillfacts import SkillFacts
from xchg.yamltext import Missing, Text, Unread

if TYPE_CHECKING:
    from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence
    from collections.abc import Set as AbstractSet
    from pathlib import Path

    from xchg.hooktranslate import HookSide, SourceHooks
    from xchg.layout import Layout
    from xchg.paths import Root
    from xchg.presentation import Presentation


@dataclass(frozen=True, slots=True)
class EntryKeys:
    """The keys of a catalog entry that the IR models. Every other key stays in an extension."""

    entry: frozenset[str]
    source: frozenset[str] = frozenset()
    """The same for the object that names a local plugin; empty for a host that uses a string."""


class NoHookFile(Enum):
    """The host registers no hook file, so `nativehooks` has no names for it."""

    NO_HOOK_FILE = "NO_HOOK_FILE"


@dataclass(frozen=True, slots=True)
class Convention:
    """What a host owns inside a plugin directory and how hook commands find it."""

    name: HostName
    owned: tuple[str, ...]
    """Files or directories inside a plugin that the host generates, such as its manifest."""
    root_name: str
    """The environment variable that hook and MCP commands use to find the plugin."""
    hooks: Format
    """The shape of the hook files in the host's plugins."""
    hook_host: HookHost | NoHookFile
    invocation: Encoding
    """Where the host reads a skill's invocation policy."""
    agent_file: ToolTable | NoAgentFile
    """The names of tools in the agent files of the host. Such a file states each fact of an agent."""
    entry_keys: EntryKeys
    path_fields: frozenset[str]
    """The manifest fields that the host reads as a path in the plugin, or as a list of paths.

    docs/evaluation.md cites the page of the vendor for each one.
    """

    @property
    def layout(self) -> Layout:
        return LAYOUTS[self.name]

    @property
    def root_token(self) -> str:
        return "${" + self.root_name + "}"

    @property
    def root_variable(self) -> re.Pattern[str]:
        name = re.escape(self.root_name)
        return re.compile(r"\$\{" + name + r"\}|\$" + name + r"\b")

    def owns(self, path: PluginPath) -> bool:
        return any(path.within(PluginPath.of_key(own)) for own in self.owned)


UNCITED_PATH_FIELDS = frozenset({"agents", "mcpServers", "skills"})
"""For Amp and Pi. No page that was read states their fields, and no projection asks for them."""

CLAUDE = Convention(
    HostName.CLAUDE,
    (".claude-plugin",),
    "CLAUDE_PLUGIN_ROOT",
    Format.CLAUDE,
    HookHost.CLAUDE,
    Encoding.FRONTMATTER,
    agenttools.CLAUDE,
    EntryKeys(frozenset({"name", "source"})),
    frozenset(
        {
            "agents",
            "commands",
            "hooks",
            "lspServers",
            "mcpServers",
            "monitors",
            "outputStyles",
            "skills",
            "themes",
            "types",
            "workflows",
        }
    ),
)
CODEX = Convention(
    HostName.CODEX,
    (".codex-plugin",),
    "PLUGIN_ROOT",
    Format.CLAUDE,
    HookHost.CODEX,
    Encoding.OPENAI,
    NoAgentFile.OUTSIDE_PLUGINS,
    EntryKeys(frozenset({"name", "source"}), frozenset({"source", "path"})),
    frozenset({"apps", "hooks", "mcpServers", "onboardingSkill", "skills"}),
)
COPILOT = Convention(
    HostName.COPILOT,
    (COPILOT_MANIFEST,),
    "PLUGIN_ROOT",
    Format.COPILOT,
    HookHost.COPILOT,
    Encoding.FRONTMATTER,
    agenttools.COPILOT,
    EntryKeys(frozenset({"name", "source"})),
    frozenset({"agents", "commands", "extensions", "hooks", "lspServers", "mcpServers", "skills"}),
)
AMP = Convention(
    HostName.AMP,
    manifests(HostName.AMP),
    "PLUGIN_ROOT",
    Format.CLAUDE,
    NoHookFile.NO_HOOK_FILE,
    Encoding.FRONTMATTER,
    NoAgentFile.NO_AGENT_FILE,
    EntryKeys(frozenset({"name", "path"})),
    UNCITED_PATH_FIELDS,
)
PI = Convention(
    HostName.PI,
    manifests(HostName.PI),
    "PLUGIN_ROOT",
    Format.CLAUDE,
    NoHookFile.NO_HOOK_FILE,
    Encoding.FRONTMATTER,
    NoAgentFile.NO_AGENT_FILE,
    EntryKeys(frozenset({"name", "path"})),
    UNCITED_PATH_FIELDS,
)
CONVENTIONS: dict[str, Convention] = {c.name: c for c in (CLAUDE, CODEX, COPILOT, AMP, PI)}


PROMPT_MODEL = (
    "a Pi prompt has no field for the model, so the prompt runs on the model of the session"
)
"""Why the model of an agent is lost in the Pi prompt that xchg makes from it."""


@dataclass(frozen=True, slots=True)
class HookRoute:
    """Two different hosts that both register hook files. `hook_route` makes it."""

    source: HookHost
    target: HookHost


class NoRoute(Enum):
    """The two hosts are the same, or one of them registers no hook file."""

    NO_ROUTE = "NO_ROUTE"


def hook_route(origin: Convention, target: Convention) -> HookRoute | NoRoute:
    """Whether `hooktranslate` writes the hook files of a projection."""
    source, written = origin.hook_host, target.hook_host
    if isinstance(source, NoHookFile) or isinstance(written, NoHookFile) or source is written:
        return NoRoute.NO_ROUTE
    return HookRoute(source, written)


type HookComponent = Hooks | HookBindings


def hook_components(plugin: Plugin) -> tuple[HookComponent, ...]:
    """The components that state hooks, whether in a file or themselves, in the order of the IR."""
    return tuple(c for c in plugin.components if isinstance(c, Hooks | HookBindings))


def hook_paths(plugin: Plugin) -> frozenset[str]:
    """Each path at which a host with one hook file for each component has the hooks."""
    return frozenset(component.path for component in hook_components(plugin))


def hook_side(origin: HostName) -> HookSide:
    """The side that the bindings of an IR with this origin are written for."""
    match origin:
        case HostName.CLAUDE:
            return HookHost.CLAUDE
        case HostName.CODEX:
            return HookHost.CODEX
        case HostName.COPILOT:
            return HookHost.COPILOT
        case HostName.PI:
            return Extension.PI
        case HostName.AMP:
            raise Rejected(
                "UNSUPPORTED_HOOK_ORIGIN",
                f"{origin.value} registers no hook from a bundle, so no hook can come from there",
            )


def source_bindings(plugin: Plugin, origin: Convention) -> tuple[SourceBindings, ...]:
    """The hooks that components state themselves. One that the origin cannot load rejects."""
    try:
        return tuple(
            SourceBindings(hook_side(origin.name), hooks.path, hooks.bindings)
            for hooks in plugin.of(HookBindings)
        )
    except Rejected as error:
        raise Rejected(error.code, f"{plugin.name}: {error.message}") from error


@dataclass(frozen=True, slots=True)
class HookDocument:
    """A whole hook file that xchg writes for the bindings of one component."""

    path: str
    data: bytes


@dataclass(frozen=True, slots=True)
class AuthoredHooks:
    """The hooks to translate, each distinct path once: a file with the bytes of its author, or
    the bindings of a component.

    `Builder.unpack` makes it before any step changes a file, and nothing else does. So the
    translator never reads what a projection wrote, however many components name a file.
    """

    route: HookRoute
    sources: tuple[SourceHooks, ...]


@dataclass(frozen=True, slots=True)
class DirectHooks:
    """The hooks for a pair of hosts that has no `HookRoute`.

    The payload already has each hook file of the source in the form of the target.
    """

    documents: tuple[HookDocument, ...]
    """Those of the bindings, in the form of the target. They are not in the payload."""


@dataclass(frozen=True, slots=True)
class ServedHooks:
    """The hooks for an extension of xchg, which gets bindings in place of a hook file.

    As `AuthoredHooks`, each distinct path is here once and with the bytes of its author.
    """

    sources: tuple[SourceHooks, ...]
    servers: Mapping[str, bytes]
    """Each MCP file by its path, with the bytes of its author, because the extension starts the
    servers too. An MCP component that is a directory is not here."""


@dataclass(frozen=True, slots=True)
class SourceServers:
    """The servers that the origin starts from the file of one MCP component."""

    path: str
    origin: Origin
    target: HookHost
    found: ServerFile | NoServerFile


@dataclass(frozen=True, slots=True)
class ServedPayload:
    """The files of one plugin for a target whose extension of xchg runs the hooks."""

    files: dict[str, File]
    """The host module and `Builder.serve_hooks` still change these."""
    hooks: ServedHooks


@dataclass(frozen=True, slots=True)
class Payload:
    """The files of one plugin for the target, before the host module registers them."""

    files: dict[str, File]
    """The host module and `Builder.register_hooks` still change these."""
    hooks: AuthoredHooks | DirectHooks
    servers: tuple[SourceServers, ...]
    """What `Builder.write_servers` states anew. Empty when the payload has them already."""
    agents: Mapping[str, Fate]
    """What the target does with each agent, by its path. Empty for a target without agent files."""


@dataclass(frozen=True, slots=True)
class StatedFiles:
    """The files of a plugin while its skills and agents state their facts in them.

    `state` is the only way to change one here, and it knows the facts of one component. So it
    refuses a file that another component names too, whatever the two kinds are.
    """

    plugin: str
    components: tuple[Component, ...]
    """Those of the IR, and each skill that only the target registers."""
    _files: dict[str, File]

    @property
    def files(self) -> Mapping[str, File]:
        return self._files

    def state(self, writer: Skill | Agent, path: str, file: File) -> None:
        """Put the file with the facts of its writer. Nothing else can read one that is new."""
        if path in self._files:
            for other in self.components:
                same = (other.kind, other.path) == (writer.kind, writer.path)
                if not same and _reads(other, path):
                    raise Rejected(
                        "OUTPUT_CONFLICT",
                        f"{self.plugin}: xchg must change {path!r} for {writer.kind.value} "
                        f"{writer.path!r}, but {other.kind.value} {other.path!r} also has its "
                        "facts in it",
                    )
        self._files[path] = file


class InPlace(Enum):
    """The target registers each hook file at the path that it has in the source."""

    IN_PLACE = "IN_PLACE"


@dataclass(frozen=True, slots=True)
class OneDocument:
    """The target registers one hook file for all of the source."""

    path: str
    detail: str
    """What the finding says when the document has the hooks of a file of the source."""


class NoFile(Enum):
    """No hook file of the source is at the path."""

    NO_FILE = "NO_FILE"


@dataclass(frozen=True, slots=True)
class OwnFile:
    """A hook file that only hook components name."""

    mode: int


@dataclass(frozen=True, slots=True)
class SharedFile:
    """A hook file that something else names too. `Builder.held_file` makes it."""

    fields: JsonObject
    """What belongs to no hook, with the root variable of the target in its names and values."""
    mode: int

    def holding(self, hooks: bytes, path: str) -> File:
        """The file with these translated hooks. They are a whole hook file of the target."""
        return File(dumps({**self.fields, **obj(load(hooks, path), path)}), self.mode)


@dataclass(frozen=True, slots=True)
class Respelled[T: Json]:
    """A value of which every name and every string got its new spelling, and none was lost."""

    value: T


@dataclass(frozen=True, slots=True)
class NameCollision:
    """Two names of one object that have the same new spelling."""

    first: str
    second: str
    written: str


@dataclass(frozen=True, slots=True)
class Parsed:
    """The JSON document that a file holds."""

    value: Json


class NotJson(Enum):
    """The file is text, but no JSON document."""

    NOT_JSON = "NOT_JSON"


class Removed(Enum):
    """The projection does not write a stored file, because the target keeps no hook of it.

    `Builder.register_hooks` decides this, and its findings name each lost hook.
    """

    REMOVED = "REMOVED"


@dataclass(frozen=True, slots=True)
class RegisteredHooks:
    """What a target may name as hooks. `Builder.register_hooks` makes it."""

    paths: tuple[str, ...]
    """Each hook file that the projection writes for the target."""
    own: frozenset[str]
    """These, and each file that a hook component names and that is left without a hook."""
    manifest: JsonObject
    """The manifest fields that the IR keeps for the target. `hooks` names no other hook file."""


@dataclass(frozen=True, slots=True)
class Projection:
    files: dict[str, File]
    findings: tuple[Finding, ...]


class Host(Protocol):
    @property
    def convention(self) -> Convention: ...

    def ingest(self, root: Root) -> Marketplace: ...

    def project(self, market: Marketplace, root: Path) -> Projection: ...


@dataclass(frozen=True, slots=True)
class CarriedSkills:
    """A `skills` value whose every path survives the payload copy. `carried_skills` makes it."""

    host: Convention
    paths: tuple[PluginPath, ...]

    def detail(self) -> str:
        """What the finding may claim: the plugin directory also holds paths that are not copied."""
        at_root = any(path.is_root for path in self.paths)
        outside = f", except below {', '.join(self.host.owned)}," if at_root else ""
        return (
            f"Written back unchanged; the skills under these paths{outside} are carried unread, "
            f"and xchg does not know which ones {self.host.name} registers"
        )


@dataclass(frozen=True, slots=True)
class SkillsScan:
    """Where a target finds a plugin's skills, as far as xchg can tell."""

    directory: str | None
    """The one directory that xchg scans, or None."""
    carried: CarriedSkills | None = None
    """The `skills` value that the manifest keeps and xchg does not model, or None."""
    kept: bool = False
    """The manifest gets back its own `skills` value as spelled, so nothing may replace it."""

    @property
    def unread(self) -> bool:
        """The manifest may register more, so no finding may say that a skill is unregistered."""
        return self.carried is not None


@dataclass(frozen=True, slots=True)
class Place:
    """The directory where a target keeps one plugin. Only `decide_place` makes one."""

    path: str


def decide_place(target: Convention, market: Marketplace, plugin: Plugin) -> Place:
    """Keep the directory that the author chose for this host, or use the conventional one."""
    layout = target.layout
    tree = layout.tree(market.name)
    if market.origin == target.name and isinstance(plugin.source, LocalSource):
        authored = PluginPath.of_key(plugin.source.path)
        if not layout.confined or authored.within(PluginPath.of_key(tree)):
            return Place(plugin.source.path)
    return Place(tree + "/" + plugin.name)


@dataclass
class Builder:
    target: Convention
    market: Marketplace
    files: dict[str, File] = field(default_factory=dict[str, File])
    findings: list[Finding] = field(default_factory=list[Finding])
    lifted: dict[str, File] = field(default_factory=dict[str, File])
    """The `.mcp.json` of each plugin that `plugins` changed, by its name."""
    unnamed: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    """The MCP files that the origin starts for each plugin and that no component names."""
    places: dict[str, Place] = field(init=False)
    """The place of each plugin that has files, by its name."""

    def __post_init__(self) -> None:
        """Refuse a marketplace that no projection can write, and decide the place of each plugin.

        Every host module starts with a `Builder`, so this comes before any file of the output.
        """
        self.places = {
            plugin.name: self._place(plugin)
            for plugin in self.market.plugins
            if not isinstance(plugin.source, RemoteSource)
        }
        nested = first_nested(
            (PluginPath.of_key(place.path), name) for name, place in self.places.items()
        )
        if nested is not None:
            (outer, holder), (inner, name) = nested
            raise Rejected(
                "OUTPUT_CONFLICT", f"{name} goes to {inner}, which is in {outer}, for {holder}"
            )

    def plugins(self, root: Path) -> Iterator[Plugin]:
        """Each plugin, with the servers that its manifest states in an MCP file."""
        for plugin in self.market.plugins:
            yield self._with_server_file(plugin, root)

    def _with_server_file(self, plugin: Plugin, root: Path) -> Plugin:
        """A plugin of another host whose `.mcp.json` has each server that the host starts."""
        origin = CONVENTIONS.get(self.market.origin)
        if origin is None or origin == self.target or not isinstance(plugin.source, LocalSource):
            return plugin
        part = _servers_part(plugin, origin)
        fields = section(plugin.extensions, origin.name, part) or {}
        value = fields.get(SERVERS)
        if not isinstance(origin.hook_host, HookHost) or not isinstance(value, dict | list):
            return plugin
        files = read_tree(root, plugin.source.path)
        if not _can_hold_inline(plugin, origin, fields, files):
            return plugin
        subject = f"{origin.name}.{part}.{SERVERS}"
        match inlineservers.inline(origin.hook_host, subject, value, files):
            case NotInline():
                return plugin
            case Inline(document=document, passed=passed):
                self.lifted[plugin.name] = File(dumps(document), 0o644)
        detail = f"{self.target.name} does not read this field, so {CLAUDE_MCP} has its servers"
        self.note(plugin.name, Code.REWRITTEN, subject, detail)
        for each in passed:
            self.note(plugin.name, each.code, each.subject, each.reason)
        sections = obj(plugin.extensions[origin.name], origin.name)
        kept: JsonObject = {**sections, part: without(fields, {SERVERS})}
        added = () if plugin.of(Mcp) else (Mcp("mcp", CLAUDE_MCP),)
        return replace(
            plugin,
            components=(*plugin.components, *added),
            extensions={**plugin.extensions, origin.name: kept},
        )

    def _place(self, plugin: Plugin) -> Place:
        """Decide the place, and report an authored one that the target cannot name."""
        place = decide_place(self.target, self.market, plugin)
        source = plugin.source
        own = self.market.origin == self.target.name
        if own and isinstance(source, LocalSource) and source.path != place.path:
            self.note(
                plugin.name,
                Code.DERIVED,
                "source.path",
                f"The catalog names only directories below "
                f"{self.target.layout.tree(self.market.name)}, so the plugin moved from "
                f"{source.path} to {place.path}",
            )
        return place

    def put(self, place: Place, key: str, file: File) -> None:
        """Add a file of a plugin. A plain path is no place, so nothing else can choose one."""
        self._add(place.path + "/" + key, file)

    def put_json(self, place: Place, key: str, value: Json) -> None:
        self.put(place, key, File(dumps(value), 0o644))

    def _add(self, path: str, file: File) -> None:
        if self.files.setdefault(path, file) != file:
            raise Rejected("OUTPUT_CONFLICT", f"Two outputs claim {path!r}")

    def json(self, path: str, value: Json) -> None:
        """Add a file that the host keeps for the marketplace, outside every plugin."""
        self._add(path, File(dumps(value), 0o644))

    def note(self, plugin: str, code: Code, subject: str, detail: str) -> None:
        self.findings.append(Finding(plugin, code, subject, detail))

    def skills_scan(
        self, market: Marketplace, plugin: Plugin, *, fixed: str | None = None
    ) -> SkillsScan:
        """Decide the skills directory; the same host may get back a value that xchg cannot model."""
        manifest = section(plugin.extensions, self.target.name, "manifest") or {}
        if market.origin != self.target.name or "skills" not in manifest:
            return SkillsScan(skills_directory(plugin, self.target, fixed=fixed))
        carried = carried_skills(plugin, self.target)
        try:
            return SkillsScan(skills_directory(plugin, self.target, fixed=fixed), kept=True)
        except Rejected:
            pass
        subject = f"{self.target.name}.manifest.skills"
        self.note(plugin.name, Code.REFERENCE_ONLY, subject, carried.detail())
        return SkillsScan(fixed, carried, kept=True)

    def note_unshown(self, plugin: Plugin, held: AbstractSet[str]) -> None:
        """Report each value of the presentation that the target has no place for."""
        for key in without(shown(plugin), held):
            detail = f"No {self.target.name} field holds this value"
            self.note(plugin.name, Code.DROPPED, f"presentation.{key}", detail)

    def put_category(self, plugin: Plugin, entry: JsonObject) -> None:
        """State the category in a catalog entry. One that the entry already has stays."""
        look = plugin.presentation
        if look is None or look.category is None:
            return
        if entry.setdefault("category", look.category) != look.category:
            detail = f"The kept {self.target.name} entry states another category"
            self.note(plugin.name, Code.DROPPED, "presentation.category", detail)

    def held_entry(self, plugin: Plugin) -> JsonObject | None:
        """The extra keys of the plugin's own catalog entry, or None if the target had no entry.

        A `LOCAL` plugin of the target host was read from its catalog, so without a kept section
        the entry held no extra key, and projection adds none. None lets the host fill a new one.
        """
        kept = section(plugin.extensions, self.target.name, "entry")
        if kept is not None:
            return without(kept, self.target.entry_keys.entry)
        own = self.market.origin == self.target.name and isinstance(plugin.source, LocalSource)
        return {} if own else None

    def held_source(self, plugin: Plugin) -> JsonObject:
        """The extra keys of the object that named this local plugin in the target's catalog."""
        kept = section(plugin.extensions, self.target.name, "source") or {}
        return without(kept, self.target.entry_keys.source)

    def done(self) -> Projection:
        self.json(
            self.target.layout.lock_path(self.market.name),
            lock.build(self.target.name, self.market, self.places, self.files),
        )
        return Projection(dict(sorted(self.files.items())), tuple(sorted(self.findings)))

    def payload(
        self, market: Marketplace, plugin: Plugin, root: Path, named: Named
    ) -> dict[str, File]:
        """The files of `unpack`, for a target that registers no hook file."""
        return self.unpack(market, plugin, root, named).files

    def unpack(self, market: Marketplace, plugin: Plugin, root: Path, named: Named) -> Payload:
        """The payload of a target. `register_hooks` takes it and translates its hook files."""
        files, hooks, servers, agents = self._unpacked(
            market, plugin, root, named, self._authored_hooks
        )
        return Payload(files, hooks, servers, agents)

    def unpack_served(
        self, market: Marketplace, plugin: Plugin, root: Path, named: Named
    ) -> ServedPayload:
        """The payload of a target whose extension of xchg runs the hooks. See `serve_hooks`."""
        files, hooks, _, _ = self._unpacked(market, plugin, root, named, self._served_hooks)
        return ServedPayload(files, hooks)

    def _unpacked[H: AuthoredHooks | DirectHooks | ServedHooks](
        self,
        market: Marketplace,
        plugin: Plugin,
        root: Path,
        named: Named,
        stated_hooks: Callable[
            [Plugin, Convention, Sequence[SourceBindings], Mapping[str, File]], H
        ],
    ) -> tuple[dict[str, File], H, tuple[SourceServers, ...], Mapping[str, Fate]]:
        """Return the plugin's files with origin-owned manifests removed and roots translated.

        `stated_hooks` takes the hooks before any step changes a file.

        `named` has the directories where the target finds skills and agents by their location.
        Both are None for a target that registers each skill by its path.
        """
        if isinstance(plugin.source, LocalSource):
            tree = read_tree(root, plugin.source.path)
            lifted = self.lifted.get(plugin.name)
            tree = tree if lifted is None else {**tree, CLAUDE_MCP: lifted}
        elif isinstance(plugin.source, ComposedSource):
            tree = _compose(plugin, root, self.target.name)
            self._note_other_files(plugin)
        else:
            raise Rejected("INVALID_SHAPE", "A remote plugin has no payload")
        origin = CONVENTIONS.get(market.origin)
        if origin is None:
            raise Rejected("UNSUPPORTED_HOST", f"No conventions for origin {market.origin!r}")
        bound = source_bindings(plugin, origin)
        tree = self._without_stored(plugin, tree, bound)
        admit_bindings(market.name, plugin, origin, self.target, tree, named)
        for component in plugin.placed:
            prefix = component.path + "/"
            if component.path not in tree and not any(key.startswith(prefix) for key in tree):
                raise Rejected(
                    "MISSING_COMPONENT",
                    f"{plugin.name}: {component.kind.value} {component.name!r} has no files",
                )
        result = {
            key: file for key, file in tree.items() if not origin.owns(PluginPath.of_key(key))
        }
        # The tree of a local plugin has the files of its origin. A composed one has what it states.
        composed = tree if isinstance(plugin.source, ComposedSource) else ()
        for path in (*(component.path for component in plugin.components), *composed):
            if origin.owns(PluginPath.of_key(path)):
                raise Rejected(
                    "INVALID_SHAPE",
                    f"{plugin.name}: {path} is in a path that {origin.name} owns, "
                    "which projection does not copy",
                )
        self.unnamed[plugin.name] = self._unnamed_servers(plugin, HostName(origin.name), result)
        marked = self._read_agents(plugin, origin, result)
        hooks = stated_hooks(plugin, origin, bound, tree)
        servers = self._source_servers(plugin, origin, tree)
        if origin != self.target:
            self._follow_target(plugin, origin, hooks, result)
        stored = self._found_by_target(plugin, origin, named, result)
        own = origin == self.target and isinstance(plugin.source, LocalSource)
        stating = StatedFiles(plugin.name, (*plugin.components, *stored), result)
        for skill in (*plugin.of(Skill), *stored):
            self._state_invocation(plugin, skill, stating, own=own)
            self._state_facts(plugin, skill, stating)
            self._state_looks(plugin, skill, origin, stating)
        agents = self._state_agents(plugin, origin, named, stating)
        self._settle_marks(plugin, origin, marked, result)
        self._note_unlisted(plugin, result)
        self._note_hidden_hooks(plugin, result)
        self._note_events_of_origin(plugin, tree, bound)
        return result, hooks, servers, agents

    def _note_other_files(self, plugin: Plugin) -> None:
        """Report each support file that the IR gives to another host."""
        for file in plugin.files:
            if file.host not in (None, self.target.name):
                detail = f"The IR gives {file.source} at this path only to {file.host}"
                self.note(plugin.name, Code.DROPPED, file.path, detail)

    def _without_stored(
        self, plugin: Plugin, tree: dict[str, File], bound: Sequence[SourceBindings]
    ) -> dict[str, File]:
        """The files of the source without those at the path of a `HookBindings`. The IR wins.

        A composed plugin cannot have such a file, because two writers would claim the path. No
        plugin can have a directory there, or a file in place of a directory that holds the path.
        """
        local = isinstance(plugin.source, LocalSource)
        bound_paths = {hooks.path for hooks in bound}
        taken = [key for key in tree if not (local and key in bound_paths)]
        for hooks in bound:
            path = PluginPath.of_key(hooks.path)
            others = (*taken, *(bound_paths - {hooks.path}))
            for other in map(PluginPath.of_key, others):
                if other.within(path) or path.within(other):
                    raise Rejected(
                        "OUTPUT_CONFLICT",
                        f"{plugin.name}: {path} is for the hooks of a HOOK_BINDINGS component, but "
                        f"the plugin also has {other}",
                    )
            stored = tree.get(hooks.path)
            if stored is not None and not _holds(stored.data, hooks):
                detail = (
                    "The plugin stores a file here that does not hold the hooks of the IR as "
                    f"{hooks.side.value} gets them. The IR decides, so the file is not copied"
                )
                self.note(plugin.name, Code.REWRITTEN, hooks.path, detail)
        return {key: file for key, file in tree.items() if key not in bound_paths}

    def _read_agents(
        self, plugin: Plugin, origin: Convention, files: dict[str, File]
    ) -> dict[str, File]:
        """Put each agent file there as the origin reads it, and return those that this changes."""
        marked: dict[str, File] = {}
        for agent in plugin.of(Agent):
            file = files.get(agent.path)
            if file is not None and _agent_file(origin.name, file) != file:
                marked[agent.path] = file
                files[agent.path] = _agent_file(origin.name, file)
        return marked

    def _settle_marks(
        self,
        plugin: Plugin,
        origin: Convention,
        marked: Mapping[str, File],
        files: dict[str, File],
    ) -> None:
        """Give the origin its own bytes back, where the header stayed. Report any other change.

        No run shows that another host reads past a byte order mark, so it gets none.
        """
        for path, file in marked.items():
            if origin != self.target:
                detail = (
                    f"{origin.name} reads past the byte order mark that starts the file. "
                    f"{self.target.name} gets the agent without it"
                )
                self.note(plugin.name, Code.REWRITTEN, path, detail)
            elif files.get(path) == _agent_file(origin.name, file):
                files[path] = file

    def _note_unlisted(self, plugin: Plugin, files: Mapping[str, File]) -> None:
        """Report each file that a Claude author keeps below `agents/` and out of the list.

        An ingest gives no component for it and has no findings, so each projection tells.
        """
        if self.market.origin != CLAUDE.name or not isinstance(plugin.source, LocalSource):
            return
        stated = (section(plugin.extensions, CLAUDE.name, part) for part in ("manifest", "entry"))
        manifest, entry = (fields or {} for fields in stated)
        read = agentlist.read(manifest, entry)
        known = {component.path for component in plugin.of(Agent)}
        for path in files:
            if read.leaves_out(path) and path not in known:
                detail = (
                    "The 'agents' key of the Claude manifest does not list this file, so Claude "
                    "does not register it, and xchg carries it as a file"
                )
                self.note(plugin.name, Code.REFERENCE_ONLY, path, detail)

    def _note_hidden_hooks(self, plugin: Plugin, files: Mapping[str, File]) -> None:
        """Report a stored hook file that the inline hooks of the Claude entry replace.

        An ingest gives no component for it and has no findings, so each projection tells.
        """
        if CLAUDE.name not in {self.market.origin, self.target.name}:
            return
        entry = section(plugin.extensions, CLAUDE.name, "entry") or {}
        hooks = claudehooks.read(claude_manifest(plugin), entry)
        known = hook_paths(plugin)
        stored = CLAUDE_HOOKS in files and CLAUDE_HOOKS not in known
        if stored and hooks.default is HookFile.REPLACED:
            detail = (
                "The inline hooks of the catalog entry replace this file on Claude, which has no "
                "plugin.json for the plugin, so Claude does not load it, and xchg carries it as a "
                "file"
            )
            self.note(plugin.name, Code.REFERENCE_ONLY, CLAUDE_HOOKS, detail)

    def _note_events_of_origin(
        self, plugin: Plugin, tree: Mapping[str, File], bound: Sequence[SourceBindings]
    ) -> None:
        """The report of `note_replaced_events` about a Claude source, for another target."""
        if self.market.origin != CLAUDE.name or self.target == CLAUDE:
            return
        entry = section(plugin.extensions, CLAUDE.name, "entry") or {}
        files = dict(tree)
        for hooks in bound:
            files[hooks.path] = File(_of_target(HookHost.CLAUDE, hooks).data, WRITTEN_MODE)
        paths = [component.path for component in hook_components(plugin)]
        self.note_replaced_events(plugin, files, paths, claude_manifest(plugin), entry)

    def note_replaced_events(
        self,
        plugin: Plugin,
        files: Mapping[str, File],
        paths: Iterable[str],
        manifest: Manifest,
        entry: JsonObject,
    ) -> None:
        """Report the events of each hook file for which Claude runs only the hooks of the entry."""
        for path in paths:
            events = claudehooks.replaced(manifest, entry, _events(files, path))
            if not events:
                continue
            detail = (
                f"The catalog entry also has hooks for {', '.join(events)}, and beside a "
                "plugin.json Claude runs only those of the entry for such an event, so it does not "
                "run the ones of this file"
            )
            if self.target == CLAUDE:
                self.note(plugin.name, Code.REFERENCE_ONLY, path, detail)
            else:
                detail += ", but xchg takes the whole file as hooks of the plugin and carries them"
                self.note(plugin.name, Code.DERIVED, path, detail)

    def _authored_hooks(
        self,
        plugin: Plugin,
        origin: Convention,
        bound: Sequence[SourceBindings],
        files: Mapping[str, File],
    ) -> AuthoredHooks | DirectHooks:
        """The only list of the hooks to write, for every target."""
        match hook_route(origin, self.target):
            case NoRoute():
                return DirectHooks(self._documents(plugin, bound))
            case HookRoute() as route:
                sources = _sources(plugin, route.source, hook_components(plugin), bound, files)
                return AuthoredHooks(route, sources)

    def _served_hooks(
        self,
        plugin: Plugin,
        origin: Convention,
        bound: Sequence[SourceBindings],
        files: Mapping[str, File],
    ) -> ServedHooks:
        """The hooks to serve. A file of an origin that registers no hook file has none."""
        servers = {mcp.path: files[mcp.path].data for mcp in plugin.of(Mcp) if mcp.path in files}
        match origin.hook_host:
            case NoHookFile():
                return ServedHooks(tuple(bound), servers)
            case HookHost() as host:
                sources = _sources(plugin, host, hook_components(plugin), bound, files)
                return ServedHooks(sources, servers)

    def _documents(
        self, plugin: Plugin, bound: Sequence[SourceBindings]
    ) -> tuple[HookDocument, ...]:
        """The file of the target for each component with bindings, if the target keeps a hook.

        A target without hook files gets none, and its module reports the loss.
        """
        match self.target.hook_host:
            case NoHookFile():
                return ()
            case HookHost() as host:
                documents: list[HookDocument] = []
                for hooks in bound:
                    match self._translated(plugin, host, (hooks,)):
                        case FilesTranslated(data=data):
                            documents.append(HookDocument(hooks.path, data))
                        case NoFileKept():
                            pass
                return tuple(documents)

    def _found_by_target(
        self, plugin: Plugin, origin: Convention, named: Named, result: dict[str, File]
    ) -> list[Skill]:
        """The skills that only the target registers, with the policy that the origin states."""
        registered = {skill.path for skill in plugin.of(Skill)}
        stored = [
            skill_at(result, path, origin, plugin.name)
            for path in found(result, self.target.name, Kind.SKILL, named)
            if path not in registered
        ]
        scoped = [file for file in plugin.files if file.host is not None]
        for skill in stored:
            place = PluginPath.of_key(skill.path)
            for file in scoped:
                path = PluginPath.of_key(file.path)
                if path.within(place) or place.within(path):
                    raise Rejected(
                        "INVALID_SHAPE",
                        f"{plugin.name}: {file.path} is only for {file.host}, but it can be in "
                        f"the skill {skill.path}, which no component states, so its policy is not "
                        "known",
                    )
            self.note(
                plugin.name,
                Code.DERIVED,
                skill.path,
                f"The target registers this skill, but the source does not; the {origin.name} "
                f"files state its invocation policy as {skill.invocation.value}",
            )
        return stored

    def report_found(
        self,
        plugin: Plugin,
        stored: Iterable[str],
        named: Named,
        hooks: RegisteredHooks | NoHookFile,
    ) -> None:
        """Report each stored file that only the target registers, because of where it is.

        `stored` is what `payload` returned, without the files that the host module writes.
        `payload` itself reports the skills, because it also states their policy. The host
        module calls this after it put the files, so a file that the output lacks is one that the
        target cannot register.

        A hook file is different: it would start hooks on the target that nothing states, so it
        rejects. `hooks` is what `register_hooks` returned.
        """
        written = self._written(plugin, stored)
        self._refuse_stored_hooks(plugin, written, named, hooks)
        self._refuse_stored_servers(plugin, written, named)
        registered = {(component.kind, component.path) for component in plugin.components}
        for kind in Kind:
            for path in found(written, self.target.name, kind, named):
                if kind in {Kind.SKILL, Kind.HOOKS} or (kind, path) in registered:
                    continue
                if kind is not Kind.MCP or _starts(self.target.name, path, written):
                    detail = (
                        "The target registers this file because of its location, but the source "
                        f"has no {kind.value} component at this path"
                    )
                    if kind is Kind.AGENT:
                        detail += self._stored_preload(plugin, path, written, named)
                    self.note(plugin.name, Code.DERIVED, f"{kind.value} {path}", detail)

    def _refuse_stored_hooks(
        self,
        plugin: Plugin,
        written: Mapping[str, File],
        named: Named,
        hooks: RegisteredHooks | NoHookFile,
    ) -> None:
        own = () if isinstance(hooks, NoHookFile) else hooks.own
        for path in found(written, self.target.name, Kind.HOOKS, named):
            if path not in own:
                raise Rejected(
                    "STORED_HOOKS",
                    f"{plugin.name}: {self.target.name} loads hooks from {path} by default, but "
                    "xchg registers no hooks there for the plugin, and "
                    f"{_keeps_no_default(self.target.name, named.hooks)}",
                )

    def _refuse_stored_servers(
        self, plugin: Plugin, written: Mapping[str, File], named: Named
    ) -> None:
        """Refuse a default MCP file without a component, if the origin or only the target starts it.

        Amp and Pi start none. No host starts the files of a composed plugin before a projection.
        """
        origin = HostName(self.market.origin)
        own = {mcp.path for mcp in plugin.of(Mcp)}
        for path in self.unnamed[plugin.name]:
            raise Rejected(
                "STORED_SERVERS",
                f"{plugin.name}: {origin} starts the MCP servers of {path} by default, but the "
                "plugin has no MCP component there",
            )
        local = isinstance(plugin.source, LocalSource)
        reason = (
            f"{origin} does not start them for this plugin" if local else "no component names it"
        )
        for path in found(written, self.target.name, Kind.MCP, named):
            if path not in own and _changes_servers(
                self.target.name, path, written, beside=bool(own)
            ):
                raise Rejected(
                    "STORED_SERVERS",
                    f"{plugin.name}: {self.target.name} starts the MCP servers of {path} by "
                    f"default, but {reason}",
                )

    def _unnamed_servers(
        self, plugin: Plugin, origin: HostName, files: Mapping[str, File]
    ) -> tuple[str, ...]:
        """Each default MCP file that the origin starts and that no component names.

        `files` is what the origin has, before any file gets the form of the target. No host starts
        the files of a composed plugin before a projection.
        """
        if not isinstance(plugin.source, LocalSource):
            return ()
        own = {mcp.path for mcp in plugin.of(Mcp)}
        manifest = section(plugin.extensions, origin.value, "manifest") or {}
        kept = with_manifest(Named(), origin, manifest)
        if own and origin is HostName.CODEX:  # its manifest names the component
            kept = replace(kept, mcp=McpPlace.REPLACED)
        return tuple(
            path
            for path in found(files, origin, Kind.MCP, kept)
            if path not in own and _starts(origin, path, files)
        )

    def _written(self, plugin: Plugin, stored: Iterable[str]) -> dict[str, File]:
        """The stored files of a plugin that the output holds, by their paths in the plugin."""
        written: dict[str, File] = {}
        for path in stored:
            match self.files.get(f"{self.places[plugin.name].path}/{path}", Removed.REMOVED):
                case File() as file:
                    written[path] = file
                case Removed():
                    pass
        return written

    def _stored_preload(
        self, plugin: Plugin, path: str, written: Mapping[str, File], named: Named
    ) -> str:
        """What a stored agent that the target registers preloads there.

        No component states its list, so the file must. A list that an ingest of the output
        would reject rejects the projection with the same code.
        """
        match self.target.agent_file:
            case NoAgentFile():
                return ""
            case ToolTable() as table:
                agent = agent_at(written, path, path, table, plugin.name)
                skills = found(written, self.target.name, Kind.SKILL, named)
                admit_preloads(
                    plugin.name, (agent,), {skill.rsplit("/", 1)[-1] for skill in skills}
                )
                return f"; it preloads {', '.join(agent.skills)}" if agent.skills else ""

    def _state_invocation(
        self, plugin: Plugin, skill: Skill, stating: StatedFiles, *, own: bool
    ) -> None:
        """Write a skill's policy where the target reads it; a tree that agrees is unchanged.

        A policy that the target cannot apply is reported each time, also for a tree of the
        target host (`own`) whose sidecar states it.
        """
        encoding = self.target.invocation
        applied = invocation.nearest(encoding, skill.invocation)
        if applied is not skill.invocation:
            self.note(
                plugin.name,
                Code.UNSUPPORTED,
                skill.path,
                f"{skill.invocation.value} became {applied.value}: "
                "the target cannot turn off user invocation",
            )
        facts = skillfacts.read(stating.files, skill.path, plugin.name)
        # `_state_looks` writes this file after this step, and the frontmatter counts beside it.
        openai_file = f"{skill.path}/{invocation.OPENAI_FILE}"
        new_file = skill.presentation is not None and openai_file not in stating.files
        changed = invocation.write(
            stating.files,
            skill.path,
            encoding,
            skill.invocation,
            plugin.name,
            ignored_frontmatter=own and facts is None and not skill.governs and not new_file,
        )
        for path, file in changed.items():
            stating.state(skill, path, file)
            openai = path.endswith("/" + invocation.OPENAI_FILE)
            written = Encoding.OPENAI if openai else Encoding.FRONTMATTER
            states = invocation.nearest(written, skill.invocation)
            self.note(
                plugin.name,
                Code.REWRITTEN,
                path,
                f"States the skill's invocation policy as {states.value}",
            )

    def _state_facts(self, plugin: Plugin, skill: Skill, stating: StatedFiles) -> None:
        """Make the sidecar state the IR's facts; a skill that governs nothing needs none."""
        path = f"{skill.path}/{invocation.SIDECAR_FILE}"
        wanted = SkillFacts(skill.invocation, skill.governs)
        stated = skillfacts.read(stating.files, skill.path, plugin.name)
        if stated == wanted or (stated is None and not skill.governs):
            return
        data = dumps(skillfacts.encode(wanted))
        if stated is None:
            stating.state(skill, path, File(data, 0o644))
            self.note(plugin.name, Code.DERIVED, path, "States the skill's governed actions")
            return
        before = stating.files[path]
        stating.state(skill, path, File(data, before.mode))
        detail = "States the skill's facts as the IR does"
        if before.data != dumps(skillfacts.encode(stated)):
            detail += "; the file was also reformatted"
        self.note(plugin.name, Code.REWRITTEN, path, detail)

    def _state_looks(
        self, plugin: Plugin, skill: Skill, origin: Convention, stating: StatedFiles
    ) -> None:
        """Write how the skill looks where Codex reads it, or report what the target does not show.

        A file that goes along to another host agrees with the IR too.
        """
        path = f"{skill.path}/{invocation.OPENAI_FILE}"
        where = f"{plugin.name}: {path}"
        file = stating.files.get(path)
        wanted = openaiinterface.keys(skill.presentation)
        shows = reads_openai(self.target)
        before = (
            openaiinterface.Interface(None, ())
            if file is None
            else openaiinterface.read(file.data, where)
        )
        if skill.presentation is not None and (shows or file is not None):
            data = openaiinterface.write(
                None if file is None else file.data, skill.presentation, where
            )
            if file is None:
                stating.state(skill, path, File(data, 0o644))
                self.note(plugin.name, Code.DERIVED, path, "States how the skill looks")
            elif data != file.data:
                stating.state(skill, path, replace(file, data=data))
                detail = "States how the skill looks as the IR does"
                self.note(plugin.name, Code.REWRITTEN, path, detail)
        unstated = [key for key in openaiinterface.keys(before.presentation) if key not in wanted]
        others = [key for key in before.others if key not in wanted]
        only = [*unstated, *(() if reads_openai(origin) else others)]
        if shows and only:
            detail = f"For Codex, this file states {', '.join(only)}, which the IR does not"
            self.note(plugin.name, Code.DERIVED, path, detail)
        lost = [*wanted, *((*unstated, *others) if reads_openai(origin) else ())]
        if lost and not shows:
            detail = f"No {self.target.name} list shows {', '.join(lost)} of a skill"
            self.note(plugin.name, Code.DROPPED, skill.path, detail)

    def _state_agents(
        self, plugin: Plugin, origin: Convention, named: Named, stating: StatedFiles
    ) -> dict[str, Fate]:
        """Make each agent file state the facts in the IR, or report what the target loses.

        The target finds a preloaded skill by its name, so one that it does not register is lost.
        An agent that it does not register starts with no skill at all.

        The result has what the target does with each agent.
        """
        fates: dict[str, Fate] = {}
        result = stating.files
        own = origin == self.target
        match self.target.agent_file:
            case NoAgentFile() as place:
                self._lose_agents(plugin, origin, place, result)
            case ToolTable() as table:
                paths = found(result, self.target.name, Kind.SKILL, named)
                held = {
                    skill.name
                    for skill in plugin.of(Skill)
                    if skill.path in paths and skill.path.rsplit("/", 1)[-1] == skill.name
                }
                for agent in plugin.of(Agent):
                    tools = self._tools(plugin, agent, table)
                    unsayable = tools == NoTool() and table.empty is EmptyList.UNDOCUMENTED
                    decided = fate(
                        sayable=not unsayable or (own and _says_no_tool(result, agent, table)),
                        found=registers_agent(self.target.name, agent.path, named),
                    )
                    fates[agent.path] = decided
                    if decided is Fate.WITHHELD:
                        self._withhold(plugin, agent, result)
                        continue
                    if decided is Fate.REGISTERED:
                        lost = tuple(name for name in agent.skills if name not in held)
                        reason = f"{self.target.name} registers no such skill of this plugin"
                        apps = self._no_apps_field()
                    else:
                        lost = agent.skills
                        reason = apps = f"{self.target.name} registers no agent at this path"
                    self._lose_preload(plugin, agent, lost, reason)
                    self._lose_apps(plugin, agent, apps)
                    header = self._header(plugin, agent, held, tools)
                    plain = agentheader.states_nothing(header)
                    if agent.path in result or not plain:  # a directory states nothing
                        self._state_agent(plugin, origin, agent, header, table, stating)
        return fates

    def _header(
        self, plugin: Plugin, agent: Agent, held: set[str], tools: Tools
    ) -> agentheader.Header:
        """What the target can state of the agent. Ingest names a local agent after its file."""
        composed = isinstance(plugin.source, ComposedSource)
        return agentheader.Header(
            agentheader.Exactly(agent.name) if composed else agentheader.IfAbsent(agent.name),
            agent.description,
            tools,
            self._model(plugin, agent),
            tuple(name for name in agent.skills if name in held),
        )

    def _tools(self, plugin: Plugin, agent: Agent, table: ToolTable) -> Tools:
        match agent.tools:
            case EveryTool() | NoTool() | OnlyTools() as tools:
                return tools
            case NativeTools(host=host, names=names):
                if host == self.target.name:
                    return table.meaning(names)
                written = agenttools.translated(agent.tools, table)
                for name in written.left_out:
                    detail = (
                        f"Agent {agent.name!r} may use {name!r} of {host}: xchg knows no "
                        f"{self.target.name} name for it, so the agent does not get it on "
                        f"{self.target.name}"
                    )
                    self.note(plugin.name, Code.DROPPED, agent.path, detail)
                for larger in written.added:
                    detail = (
                        f"Agent {agent.name!r} may use {', '.join(larger.names)} of {host}: the "
                        f"nearest tool of {self.target.name} is {larger.written!r}, which also "
                        f"does the work of {', '.join(larger.more)}"
                    )
                    self.note(plugin.name, Code.UNSUPPORTED, agent.path, detail)
                return written.tools

    def _withhold(self, plugin: Plugin, agent: Agent, result: Mapping[str, File]) -> None:
        """Report an agent without a tool, for which the target has no form. Its file stays."""
        _ = component_file(result, agent, plugin.name)
        target = self.target.name
        detail = (
            f"Agent {agent.name!r} has no tool on {target}, and the documentation of {target} has "
            f"no form for that, so {target} does not register it"
        )
        self.note(plugin.name, Code.DROPPED, agent.path, detail)
        self._lose_preload(plugin, agent, agent.skills, f"{target} gets no such agent")
        self._lose_apps(plugin, agent, f"{target} gets no such agent")

    def _model(self, plugin: Plugin, agent: Agent) -> Model:
        match agent.model:
            case InheritedModel() as model:
                return model
            case NativeModel(host=host, name=name):
                if host == self.target.name:
                    return agentfile.model_named(host, name)
                detail = (
                    f"Agent {agent.name!r} runs on the {host} model {name!r}: the name is good on "
                    f"no other host, so {self.target.name} chooses the model"
                )
                self.note(plugin.name, Code.DROPPED, agent.path, detail)
                return InheritedModel()

    def _state_agent(  # noqa: PLR0913
        self,
        plugin: Plugin,
        origin: Convention,
        agent: Agent,
        header: agentheader.Header,
        table: ToolTable,
        stating: StatedFiles,
    ) -> None:
        file = component_file(stating.files, agent, plugin.name)
        own = origin == self.target
        keys = agentheader.Keys.OWN if own else agentheader.Keys.OF_ANOTHER_HOST
        match agentheader.write(file.data, header, table, keys, f"{plugin.name}: {agent.path}"):
            case agentheader.Unchanged():
                return
            case agentheader.Untold(reason):
                self._lose_untold(plugin, origin, agent, reason)
                return
            case agentheader.Written(data=data, differs=differs, dropped=dropped):
                stating.state(agent, agent.path, File(data, file.mode))
        reason = (
            f"because the file did not state the same {', '.join(differs)}"
            if differs
            else "without the other keys of the file"
        )
        detail = f"Wrote the header of the agent from the IR, {reason}"
        self.note(plugin.name, Code.REWRITTEN, agent.path, detail)
        self._lose_keys(plugin, origin, agent, dropped)
        self._note_description(plugin, agent, file)

    def leave_header(self, plugin: Plugin, agent: Agent, file: File) -> None:
        """Report what the target loses with the header of an agent that it gets in another form.

        `unpack` already reported the facts of the IR, and the denied tools of a host that has them.
        """
        origin = CONVENTIONS[self.market.origin]
        match agentheader.other_keys(file.data):
            case agentheader.Untold(reason):
                self._lose_untold(plugin, origin, agent, reason)
            case keys:
                reported = {agenttools.DENIED} if _reads_denials(origin) else set[str]()
                left = tuple(key for key in keys if key not in reported)
                self._lose_keys(plugin, origin, agent, left)
        self._note_description(plugin, agent, file)

    def _lose_untold(self, plugin: Plugin, origin: Convention, agent: Agent, reason: str) -> None:
        detail = (
            f"Agent {agent.name!r} can have keys of {origin.name} that "
            f"{self.target.name} does not read, and xchg cannot tell them: {reason}"
        )
        self.note(plugin.name, Code.DROPPED, agent.path, detail)

    def _note_description(self, plugin: Plugin, agent: Agent, file: File) -> None:
        """Report a written description that is only the name, because the source states none."""
        if agent.description == agent.name:
            match agentfile.described(file.data):
                case Text():
                    return
                case Missing():
                    detail = "The agent has no description, so the file states its name"
                case Unread(reason):
                    detail = (
                        "The file states the agent's name as its description, because xchg cannot "
                        f"read the one in {agent.path}: {reason}"
                    )
            self.note(plugin.name, Code.DERIVED, agent.path, detail)

    def _lose_keys(
        self, plugin: Plugin, origin: Convention, agent: Agent, dropped: tuple[str, ...]
    ) -> None:
        """Report each header key of the origin that states no fact of the IR."""
        for key in dropped:
            if key == agenttools.DENIED and not _reads_denials(origin):
                detail = (
                    f"The file of agent {agent.name!r} has the key {key!r}, which {origin.name} "
                    f"does not read and xchg does not write for {self.target.name}"
                )
            elif key != agenttools.DENIED:
                detail = (
                    f"Agent {agent.name!r} has the key {key!r} of {origin.name}, which xchg does "
                    f"not write for {self.target.name}"
                )
            elif agent.tools == EveryTool():
                detail = self._denials(agent)
            else:
                continue  # the list in the IR is already without these tools
            self.note(plugin.name, Code.DROPPED, agent.path, detail)

    def _denials(self, agent: Agent) -> str:
        return (
            f"Agent {agent.name!r} has every tool except those in {agenttools.DENIED!r} of claude, "
            f"which the IR cannot hold, so {self.target.name} denies none of them"
        )

    def _lose_agents(
        self, plugin: Plugin, origin: Convention, place: NoAgentFile, result: Mapping[str, File]
    ) -> None:
        """Report what a target loses that registers no agent from a file of a plugin."""
        target = self.target.name
        for agent in plugin.of(Agent):
            if self.target is PI:
                self._lose_in_prompt(plugin, agent)
                self._lose_denials(plugin, origin, agent, result)
                continue
            if _never_registers(place, agent, result, plugin.name):
                skills = tools = model = f"{target} registers no such agent"
                self._lose_apps(plugin, agent, model)
            else:
                skills = f"xchg knows no {target} field for this list"
                tools = (
                    f"xchg knows no {target} field for the tools, so the agent gets every "
                    f"tool on {target}"
                )
                model = f"xchg knows no {target} field for the model, so {target} chooses it"
                if not _states_apps(place):
                    self._lose_apps(plugin, agent, self._no_apps_field())
            self._lose_preload(plugin, agent, agent.skills, skills)
            self._lose_tools(plugin, agent, tools)
            self._lose_model(plugin, agent, model)
            self._lose_denials(plugin, origin, agent, result)

    def _lose_in_prompt(self, plugin: Plugin, agent: Agent) -> None:
        """Report what a Pi prompt does not state. `hosts/pi.py` reports on the profile.

        An agent with a tool limit has its model reported there, so that it is not said twice.
        """
        self._lose_apps(plugin, agent, self._no_apps_field())
        self._lose_preload(plugin, agent, agent.skills, "a Pi prompt has no field for this list")
        tools = (
            "a Pi prompt has no field for the tools, so the prompt runs with every tool of the "
            "session"
        )
        self._lose_tools(plugin, agent, tools)
        if agent.tools == EveryTool():
            self._lose_model(plugin, agent, PROMPT_MODEL)

    def _lose_tools(self, plugin: Plugin, agent: Agent, reason: str) -> None:
        match agent.tools:
            case EveryTool():
                return
            case NoTool():
                may = "no tool"
            case OnlyTools(names):
                may = f"only {', '.join(names)}"
            case NativeTools(host=host, names=names):
                may = f"only {', '.join(names)} of {host}"
        detail = f"Agent {agent.name!r} may use {may}: {reason}"
        self.note(plugin.name, Code.DROPPED, agent.path, detail)

    def _lose_model(self, plugin: Plugin, agent: Agent, reason: str) -> None:
        match agent.model:
            case InheritedModel():
                return
            case NativeModel(host=host, name=name):
                detail = f"Agent {agent.name!r} runs on the {host} model {name!r}: {reason}"
                self.note(plugin.name, Code.DROPPED, agent.path, detail)

    def _lose_apps(self, plugin: Plugin, agent: Agent, reason: str) -> None:
        match agent.apps:
            case Apps.HOST_DEFAULT:
                return
            case Apps.OFF:
                detail = f"Agent {agent.name!r} has app connectors off: {reason}"
                self.note(plugin.name, Code.DROPPED, agent.path, detail)

    def _no_apps_field(self) -> str:
        target = self.target.name
        return f"xchg knows no {target} field for that, so no file states it for {target}"

    def _lose_denials(
        self, plugin: Plugin, origin: Convention, agent: Agent, result: Mapping[str, File]
    ) -> None:
        """Report a key that denies tools to an agent with every other one. Only the file tells.

        The IR has a list without the denied tools, and `_lose_tools` reports that. An origin
        without such a key denies nothing with it, so there is nothing to lose.
        """
        file = result.get(agent.path)
        if file is None or agent.tools != EveryTool():  # a directory states nothing
            return
        if not _reads_denials(origin):
            return
        match headerkey.find(file.data, agenttools.DENIED):
            case Found():
                detail = self._denials(agent)
            case Undecidable(reason):
                detail = (
                    f"Agent {agent.name!r} can have the key {agenttools.DENIED!r} of claude, which "
                    f"xchg cannot read, so {self.target.name} denies none of its tools: {reason}"
                )
            case Absent() | Unframed() | Opaque():
                return
        self.note(plugin.name, Code.DROPPED, agent.path, detail)

    def _lose_preload(
        self, plugin: Plugin, agent: Agent, lost: tuple[str, ...], reason: str
    ) -> None:
        if lost:
            detail = f"Agent {agent.name!r} preloads {', '.join(lost)}: {reason}"
            self.note(plugin.name, Code.DROPPED, agent.path, detail)

    def register_hooks(
        self,
        plugin: Plugin,
        payload: Payload,
        form: InPlace | OneDocument,
        entry: JsonObject,
    ) -> RegisteredHooks:
        """Decide which hook files are written, and which ones a manifest or `entry` may name.

        The IR can keep a `hooks` value for the target. On another host than the origin it loses
        each path at which the projection writes no hook file for the target. Bindings have no file
        in the source, so with them the origin also loses a path at which there is none. No host
        keeps the path of a file whose hooks are in the one document too, because it would run them
        twice.
        """
        match form:
            case InPlace():
                paths = self._hooks_in_place(plugin, payload)
                own = hook_paths(plugin)
                merged = frozenset[str]()
            case OneDocument():
                paths = self._hooks_in_one(plugin, form, payload)
                own = frozenset(paths)
                merged = hook_paths(plugin)
        manifest = dict(section(plugin.extensions, self.target.name, "manifest") or {})
        foreign = self.market.origin != self.target.name
        if foreign or merged or plugin.of(HookBindings):
            translated = hook_paths(plugin) if foreign else merged
            nameable = (payload.files.keys() - translated) | set(paths)
            self._keep_named(plugin, "manifest", manifest, nameable)
            self._keep_named(plugin, "entry", entry, nameable)
        return RegisteredHooks(paths, own, manifest)

    def check_codex_starts(
        self, plugin: Plugin, hooks: RegisteredHooks, files: Mapping[str, File]
    ) -> None:
        """Reject a written file in which Codex would start no hook, because of what else it holds.

        It needs the last content of each file, so the servers must be in it already. A Codex plugin
        keeps the file of its author, in which Codex starts nothing either.
        """
        if self.market.origin == HostName.CODEX:
            return
        for path in hooks.paths:
            where = f"{plugin.name}: {path}"
            file = files.get(path)
            if file is None:
                raise Rejected("INVALID_SHAPE", f"{where} is not a file")
            document = obj(load(file.data, where), where)
            events = document.get("hooks")
            holds = any(events.values()) if isinstance(events, dict) else bool(events)
            if holds and codexshape.refuses(document):
                raise Rejected(
                    "OUTPUT_CONFLICT",
                    f"{where} holds hooks, and Codex starts no hook of it because of another value "
                    f"in the file. Give the hooks their own file, with no name beside 'hooks' and "
                    f"'description'",
                )

    def _keep_named(self, plugin: Plugin, part: str, fields: JsonObject, own: set[str]) -> None:
        """Remove each path from `hooks` that is not in `own`. An inline value names no path.

        The value keeps its place among the keys, so a kept value changes no byte of the document.
        """
        if "hooks" not in fields:
            return
        value = fields["hooks"]
        listed = value if isinstance(value, list) else [value]
        kept: list[Json] = []
        for item in listed:
            if _names_none(item, own):
                self.note(
                    plugin.name,
                    Code.DROPPED,
                    f"{self.target.name}.{part}.hooks",
                    f"Names {item!r}, where the projection writes no hook file for "
                    f"{self.target.name}",
                )
            else:
                kept.append(item)
        if kept == listed:
            return
        if kept:
            fields["hooks"] = kept
        else:
            del fields["hooks"]

    def note_replaced_hooks(
        self, plugin: Plugin, hooks: RegisteredHooks, registration: JsonObject
    ) -> None:
        """Report a `hooks` value that the IR keeps for another host, when the written one wins."""
        if self.market.origin == self.target.name:
            return
        if "hooks" not in hooks.manifest or "hooks" not in registration:
            return
        value = hooks.manifest["hooks"]
        listed = value if isinstance(value, list) else [value]
        written = set(hooks.paths)
        if listed and all(isinstance(item, str) and _names_one(item, written) for item in listed):
            return
        self.note(
            plugin.name,
            Code.DROPPED,
            f"{self.target.name}.manifest.hooks",
            f"The manifest names the hook files of the projection in place of {value!r}",
        )

    def _hooks_in_place(self, plugin: Plugin, payload: Payload) -> tuple[str, ...]:
        """Translate each hook file at its path, and give the paths that the target registers."""
        match payload.hooks:
            case DirectHooks(documents=documents):
                for document in documents:
                    _put_new(plugin, payload.files, document)
                written = {document.path for document in documents}
                return tuple(
                    component.path
                    for component in hook_components(plugin)
                    if isinstance(component, Hooks) or component.path in written
                )
            case AuthoredHooks(route=route, sources=sources):
                kept: list[str] = []
                for source in sources:
                    translated = self._translated(plugin, route.target, (source,))
                    if not self._write_hooks(
                        plugin, source.path, (source,), translated, payload.files
                    ):
                        continue
                    kept.append(source.path)
                    match source:
                        case SourceFile():
                            origin = CONVENTIONS[self.market.origin]
                            self._note_format(plugin, origin, source.path)
                        case SourceBindings():
                            pass
                return tuple(kept)

    def _hooks_in_one(
        self, plugin: Plugin, document: OneDocument, payload: Payload
    ) -> tuple[str, ...]:
        """Write one document for all hooks, and give its path if the target keeps a hook.

        The files of the origin stay beside it. The target does not register them. Bindings have
        no such file.
        """
        origin, files = CONVENTIONS[self.market.origin], payload.files
        match payload.hooks:
            case DirectHooks(documents=documents):
                if not documents and not plugin.of(Hooks):
                    return ()
                _check_nesting(plugin, files, document.path)
                files[document.path] = self._merged(plugin, origin, files, documents)
            case AuthoredHooks(route=route, sources=sources):
                translated = self._translated(plugin, route.target, sources)
                beside = [hook for hook in plugin.of(Hooks) if hook.path != document.path]
                self._rebase(plugin, origin, beside, files)
                if not self._write_hooks(plugin, document.path, sources, translated, files):
                    return ()
        if plugin.of(Hooks):
            self.note(plugin.name, Code.REWRITTEN, document.path, document.detail)
        return (document.path,)

    def _write_hooks(
        self,
        plugin: Plugin,
        path: str,
        sources: Sequence[SourceHooks],
        translated: FilesTranslated | NoFileKept,
        files: dict[str, File],
    ) -> bool:
        """Put the hooks at a path, and give whether the target keeps one.

        Nothing else removes a hook file. One that something else names too stays without its
        hooks, and it keeps each field that belongs to no hook.
        """
        match translated, self.held_file(plugin, path, sources, files):
            case FilesTranslated(data=data), NoFile():
                _put_new(plugin, files, HookDocument(path, data))
                return True
            case FilesTranslated(data=data), OwnFile(mode=mode):
                files[path] = File(data, mode)
                return True
            case FilesTranslated(data=data), SharedFile() as shared:
                files[path] = shared.holding(data, path)
                return True
            case NoFileKept(), NoFile():
                return False
            case NoFileKept(), OwnFile():
                del files[path]
                return False
            case NoFileKept(data=data), SharedFile() as shared:
                files[path] = shared.holding(data, path)
                return False

    def serve_hooks(self, plugin: Plugin, payload: ServedPayload) -> tuple[Served, ...]:
        """Report what becomes of every hook, and give the bindings that the extension gets.

        The target reads no hook file. So one that nothing else names goes, and another keeps only
        the fields that belong to no hook.
        """
        served = serve(Extension.PI, payload.hooks.sources)
        for source in served:
            shared = self._shared(plugin, source.path)
            for entry in () if shared else (extra.entry for extra in source.fields):
                self.findings += findings(plugin.name, entry)
            for entry in source.entries:
                self.findings += findings(plugin.name, entry)
            match self.held_file(plugin, source.path, payload.hooks.sources, payload.files):
                case NoFile():
                    pass
                case OwnFile():
                    del payload.files[source.path]
                case SharedFile(fields=fields, mode=mode):
                    payload.files[source.path] = File(dumps(fields), mode)
        return served

    def held_file(
        self, plugin: Plugin, path: str, sources: Sequence[SourceHooks], files: Mapping[str, File]
    ) -> NoFile | OwnFile | SharedFile:
        """What the source has at a path where the target gets a hook file.

        The fields of a shared file come from the bytes of its author, and only this rewrites
        their root variable, also when an MCP component names the file. The finding is about
        these fields only, because the translator reports the one for the hooks.
        """
        source = next((source for source in sources if source.path == path), None)
        if source is None or isinstance(source, SourceBindings):
            return NoFile.NO_FILE
        mode = files[path].mode
        if not self._shared(plugin, path):
            return OwnFile(mode)
        origin, where = CONVENTIONS[self.market.origin], f"{plugin.name}: {path}"
        before = without(obj(load(source.data, where), where), _own_fields(origin.hooks))
        # `write_servers` states the servers later, from what the author wrote.
        routed = isinstance(hook_route(origin, self.target), HookRoute)
        named = routed and any(mcp.path == path for mcp in plugin.of(Mcp))
        servers: JsonObject = {SERVERS: before[SERVERS]} if named and SERVERS in before else {}
        others = without(before, servers.keys())
        spelled = _respelled_object(others, lambda text: self._with_root(origin, text))
        after = _without_collision(spelled, where)
        if after != others:
            self._note_root(plugin, path, origin.root_name)
        return SharedFile({**after, **servers}, mode)

    def _shared(self, plugin: Plugin, path: str) -> bool:
        """Whether something else than a hook component names a file, or a directory that holds it."""
        others = (c.path for c in plugin.components if not isinstance(c, Hooks | HookBindings))
        return self.named_by(plugin, path, others)

    def named_by(self, plugin: Plugin, path: str, components: Iterable[str]) -> bool:
        """Whether a path of a component or a kept path names a file, or a directory that holds it.

        The IR keeps paths for the manifest or the entry of the target. A value is a path in a
        field that the target reads as one, in any spelling. In another field only a string that
        starts with `./` is one, so a category is none.
        """
        named = [PluginPath.of_key(component) for component in components]
        kept = (
            section(plugin.extensions, self.target.name, part) for part in ("manifest", "entry")
        )
        values = [
            _named_path(item)
            for fields in kept
            for key, value in without(fields or {}, {"hooks"}).items()
            for item in (value if isinstance(value, list) else [value])
            if isinstance(item, str) and (key in self.target.path_fields or item.startswith("./"))
        ]
        file = PluginPath.of_key(path)
        return any(place is not None and file.within(place) for place in (*named, *values))

    def _merged(
        self,
        plugin: Plugin,
        origin: Convention,
        files: dict[str, File],
        documents: Sequence[HookDocument],
    ) -> File:
        """One document for all hooks of a pair of hosts that has no `HookRoute`."""
        stated = {document.path: document for document in documents}
        parts: list[HookDocument] = []
        for component in hook_components(plugin):
            match component:
                case HookBindings():
                    if component.path in stated:
                        parts.append(stated[component.path])
                case Hooks():
                    match self.target.hooks:
                        case Format.CLAUDE:
                            data = component_file(files, component, plugin.name).data
                        case Format.COPILOT:
                            read = self.hook_commands(plugin, component, files, origin.hooks)
                            data = hookformat.write(read, Format.COPILOT)
                    parts.append(HookDocument(component.path, data))
        return merge_hooks(parts, self.target.hooks)

    def _translated(
        self, plugin: Plugin, target: HookHost, sources: Sequence[SourceHooks]
    ) -> FilesTranslated | NoFileKept:
        """Translate what the author stated, and report what becomes of every entry.

        A field that belongs to no hook is lost only when nothing else names its file.
        """
        translated = translate_files(target, sources)
        for file in translated.files:
            for entry in file.entries if self._shared(plugin, file.path) else file.accounted:
                self.findings += findings(plugin.name, entry)
            for variable in file.roots:
                self._note_root(plugin, file.path, variable)
        return translated

    def _note_root(self, plugin: Plugin, path: str, variable: str) -> None:
        """Report a rewritten root variable once, also when a file is translated and copied."""
        detail = f"${{{variable}}} -> {self.target.root_token}; target expansion is unverified"
        finding = Finding(plugin.name, Code.REWRITTEN, path, detail)
        if finding not in self.findings:
            self.findings.append(finding)

    def _note_format(self, plugin: Plugin, origin: Convention, path: str) -> None:
        if origin.hooks is not self.target.hooks:
            self.note(
                plugin.name,
                Code.REWRITTEN,
                path,
                f"Translated {origin.hooks.value} hooks to the {self.target.hooks.value} format",
            )

    def _rebase(
        self,
        plugin: Plugin,
        origin: Convention,
        components: Iterable[Hooks | Mcp],
        result: dict[str, File],
    ) -> None:
        """Rewrite the origin's plugin-root variable in hook or MCP files that xchg copies."""
        for component in components:
            if origin.root_name == self.target.root_name:
                continue
            file = component_file(result, component, plugin.name)
            data = self._rebased(origin, file.data, f"{plugin.name}: {component.path}")
            if data != file.data:
                result[component.path] = File(data, file.mode)
                self._note_root(plugin, component.path, origin.root_name)

    def _rebased(self, origin: Convention, data: bytes, where: str) -> bytes:
        """The file with the target's root variable, as its author laid it out.

        Only a string that names the variable changes, so the file then holds the respelled
        document. A file that is no JSON is rewritten as text, and one that xchg refuses to
        read is copied when nothing in it changes.
        """
        before = utf8(data, where)
        after = self._with_root(origin, before)

        def spell(text: str) -> str:
            return self._with_root(origin, text)

        match _parsed(data, where):
            case Rejected() as refusal:
                if after != before:
                    raise refusal
                return data
            case NotJson():
                return after.encode()
            case Parsed(value=document):
                _ = _without_collision(_respelled(document, spell), where)
                return _respelled_text(before, spell, where).encode()

    def _with_root(self, origin: Convention, text: str) -> str:
        """The text with the target's spelling of the root variable, if the hosts differ in it."""
        if origin.root_name == self.target.root_name:
            return text
        return origin.root_variable.sub(lambda _: self.target.root_token, text)

    def _follow_target(
        self,
        plugin: Plugin,
        origin: Convention,
        hooks: AuthoredHooks | DirectHooks | ServedHooks,
        result: dict[str, File],
    ) -> None:
        """Rewrite each MCP file that the target does not read, and hook files without a `HookRoute`.

        `register_hooks` rewrites a hook file that has one, whatever else names it, `write_servers`
        the servers of an MCP file, and `serve_hooks` a hook file that an extension serves.
        """
        match hooks:
            case AuthoredHooks():
                pass
            case ServedHooks(sources=sources):
                translated = {source.path for source in sources}
                servers = [mcp for mcp in plugin.of(Mcp) if mcp.path not in translated]
                # The host module reports a directory.
                servers = [mcp for mcp in servers if mcp.path in hooks.servers]
                self._rebase(plugin, origin, servers, result)
            case DirectHooks():
                written = origin.name == HostName.PI and isinstance(self.target.hook_host, HookHost)
                servers = () if written else plugin.of(Mcp)
                self._rebase(plugin, origin, (*servers, *plugin.of(Hooks)), result)
                self._translate_hooks(plugin, origin, result)

    def _source_servers(
        self, plugin: Plugin, origin: Convention, tree: Mapping[str, File]
    ) -> tuple[SourceServers, ...]:
        """The servers of each MCP file, before any step changes it."""
        target = self.target.hook_host
        if isinstance(target, NoHookFile) or origin == self.target:
            return ()
        source: Origin
        match HostName(origin.name), origin.hook_host:
            case HostName.PI, _:
                source = HostName.PI
            case _, HookHost() as host:
                source = host
            case _, NoHookFile():
                return ()
        found: list[SourceServers] = []
        for path, component in {mcp.path: mcp for mcp in plugin.of(Mcp)}.items():
            data = component_file(tree, component, plugin.name).data
            where = f"{plugin.name}: {path}"
            servers = package(data) if source is HostName.PI else read_servers(source, data, where)
            found.append(SourceServers(path, source, target, servers))
        return tuple(found)

    def server_field(self, plugin: Plugin, files: Mapping[str, File]) -> JsonObject:
        """The `mcpServers` field for the one MCP file that Codex or Copilot reads."""
        path = self._server_file(plugin)
        if names_no_servers(plugin, self.target, path, files) or path is None:
            return {}
        return {SERVERS: "./" + path}

    def _server_file(self, plugin: Plugin) -> str | None:
        """The MCP file of the target. `write_servers` puts the servers of two files in one."""
        paths = list(dict.fromkeys(mcp.path for mcp in plugin.of(Mcp)))
        match paths:
            case []:
                return None
            case [path]:
                return path
            case _ if self.market.origin in {CLAUDE.name, PI.name} and CODEX_MCP in paths:
                return CODEX_MCP
            case _:
                detail = f"{self.target.name} accepts one MCP file"
                raise Rejected("INVALID_SHAPE", f"{plugin.name}: {detail}")

    def _join_servers(self, plugin: Plugin, target: HookHost, payload: Payload) -> None:
        """Put the servers of each other MCP file into the one that the target reads.

        Claude reads both, and takes a name that both have from the file that the manifest names.
        """
        match target:
            case HookHost.CLAUDE:
                return
            case HookHost.CODEX | HookHost.COPILOT:
                one = self._server_file(plugin)
        others = sorted(
            (source for source in payload.servers if source.path != one), key=lambda each: each.path
        )
        if one is None or not others:
            return
        files = payload.files
        document = obj(load(files[one].data, one), one)
        servers = obj(document.get(SERVERS, {}), one)
        for source in others:
            path = source.path
            match source.found:
                case NoServerFile():
                    continue
                case ServerFile(servers=stated):
                    # Also one without a form here: Claude does not start the one it replaces.
                    names = servers.keys() & {each.name for each in stated if replaces(each)}
            written = obj(obj(load(files[path].data, path), path).get(SERVERS, {}), path)
            self._note_replaced(plugin, source, one, names, written)
            servers = without(servers, names)
            if not written:
                continue
            servers.update(written)
            detail = f"{target.value} reads one file of servers, so {one} has its servers"
            self.note(plugin.name, Code.REWRITTEN, path, detail)
        if servers or SERVERS in document:
            files[one] = File(dumps({**document, SERVERS: servers}), files[one].mode)

    def _note_replaced(
        self,
        plugin: Plugin,
        source: SourceServers,
        one: str,
        names: AbstractSet[str],
        written: JsonObject,
    ) -> None:
        """Report each server of `one` that the origin does not start, and the output has not."""
        if names and source.origin is HostName.PI:
            detail = f"{one} and {source.path} both have the server {min(names)!r}"
            raise Rejected("OUTPUT_CONFLICT", f"{plugin.name}: {detail}")
        detail = f"The server is not in the output: Claude takes the one of {source.path} instead"
        for name in sorted(names - written.keys()):
            self.note(plugin.name, Code.DROPPED, f"{one}:{name}", detail)

    def write_servers(self, plugin: Plugin, payload: Payload) -> None:
        """State the servers of each MCP file for the target, and report what differs there.

        A file stays as it is when each of its servers has one form on both hosts.

        `register_hooks` comes first, because it writes a file that holds hooks and servers.
        """
        for source in payload.servers:
            file = payload.files[source.path]
            match source.found:
                case NoServerFile(reason=reason):
                    self.note(plugin.name, Code.DROPPED, source.path, f"No host reads it: {reason}")
                    hooks = source.path in hook_paths(plugin)
                    held = obj(load(file.data, source.path), source.path) if hooks else {}
                    payload.files[source.path] = File(dumps({**held, SERVERS: {}}), file.mode)
                case ServerFile() as found:
                    self._write_servers(plugin, source, found, payload.files)
        if payload.servers:
            self._join_servers(plugin, payload.servers[0].target, payload)

    def _write_servers(
        self, plugin: Plugin, source: SourceServers, found: ServerFile, files: dict[str, File]
    ) -> None:
        path, target = source.path, source.target
        entries: JsonObject = {}
        for server in found.servers:
            subject = f"{path}:{server.name}"
            match write_server(source.origin, target, server):
                case LeftOut(reason=reason):
                    detail = f"The server is not in the output: {reason}"
                    self.note(plugin.name, Code.DROPPED, subject, detail)
                case Written(entry=entry, lost=lost, changed=changed):
                    entries[server.name] = entry
                    for part in lost:
                        self.note(plugin.name, Code.DROPPED, subject, part)
                    for part in changed:
                        self.note(plugin.name, Code.REWRITTEN, subject, part)
        before = obj(load(files[path].data, path), path)
        kept = without(before, {SERVERS, *found.unwrapped})
        after: JsonObject = {**kept, SERVERS: entries}
        said = passes(source.origin, target, found.servers, entries)
        if after != before and (found.servers or SERVERS in before):
            files[path] = File(dumps(after), files[path].mode)
            said = (f"States the servers in the form of {target.value}", *said)
        if said:
            self.note(plugin.name, Code.REWRITTEN, path, "; ".join(said))

    def _translate_hooks(self, plugin: Plugin, origin: Convention, result: dict[str, File]) -> None:
        """Convert each hook file in place for a pair of hosts that has no `HookRoute`."""
        if origin.hooks is not self.target.hooks and self.target.hooks is Format.CLAUDE:
            for component in plugin.of(Hooks):
                commands = self.hook_commands(plugin, component, result, origin.hooks)
                result[component.path] = File(
                    hookformat.write(commands, Format.CLAUDE), result[component.path].mode
                )
                self._note_format(plugin, origin, component.path)

    def hook_commands(
        self, plugin: Plugin, component: Hooks, files: dict[str, File], form: Format
    ) -> list[hookformat.Command]:
        """Read one hook file, reporting each value the other hook format cannot hold."""

        def drop(subject: str, detail: str) -> None:
            self.note(plugin.name, Code.DROPPED, subject, detail)

        file = component_file(files, component, plugin.name)
        return hookformat.read(file.data, form, component.path, drop)

    def lose_bindings(self, plugin: Plugin, hooks: HookBindings, reason: str) -> None:
        """Report a component with bindings for which the target gets no file."""
        number = len(hooks.bindings)
        these = "this hook" if number == 1 else f"these {number} hooks"
        self.note(plugin.name, Code.DROPPED, hooks.path, f"{reason}, so no file there has {these}")

    def dropped(self, owner: str, extensions: JsonObject, redundant: Redundant) -> None:
        """Report each foreign-host extension value that the target cannot hold."""
        for host, sections in sorted(extensions.items()):
            if host == self.target.name or not isinstance(sections, dict):
                continue
            for section, values in sorted(sections.items()):
                if not isinstance(values, dict):
                    continue
                for key, value in sorted(values.items()):
                    if not redundant.holds((host, section, key), value):
                        detail = f"No {self.target.name} field holds this {host} value"
                        if (host, section, key) == (CLAUDE.name, "entry", claudehooks.HOOKS):
                            detail = self._lost_inline_hooks(values, detail)
                        self.note(owner, Code.DROPPED, f"{host}.{section}.{key}", detail)

    def _lost_inline_hooks(self, entry: JsonObject, plain: str) -> str:
        """What the loss of the `hooks` of a Claude entry means. Only an inline one runs there."""
        match claudehooks.inline(entry):
            case InlineHooks(events=events):
                return (
                    f"Claude runs these inline hooks, for {', '.join(events)}, and they do not run "
                    f"on {self.target.name}: {plain[0].lower()}{plain[1:]}"
                )
            case NoInlineHooks():
                return plain


def _compose(plugin: Plugin, root: Path, host: str) -> dict[str, File]:
    """Assemble a composed plugin's tree for a host; identical bytes may arrive from two sources."""
    tree: dict[str, File] = {}
    placements = [(c.path, c.source) for c in plugin.placed]
    placements += [(f.path, f.source) for f in plugin.files_for(host)]
    for path, source in placements:
        if source is None:
            raise Rejected("INVALID_SHAPE", f"{plugin.name}: {path} names no source")
        for key, file in read_entry(root, source).items():
            target = path + "/" + key if key else path
            if tree.setdefault(target, file) != file:
                raise Rejected("OUTPUT_CONFLICT", f"{plugin.name}: two sources claim {target!r}")
    return tree


def locked(root: Root, convention: Convention, market: Marketplace) -> Marketplace:
    """Verify the tree's lock, if any, and carry its provenance into the IR."""
    path = convention.layout.lock_path(market.name)
    return replace(market, provenance=lock.verify(root, path, convention.name, market))


type _Field = tuple[str, str, str]
"""The host, the section, and the key of a value in the extensions of the IR."""


@dataclass(frozen=True, slots=True)
class Redundant:
    """The extension values that the IR also states in a field of its own."""

    shared: JsonObject = field(default_factory=dict[str, Json])
    """Values by key. They mean the same in each section of each host."""
    fields: frozenset[_Field] = frozenset()
    """Values that mean this only where they stand."""

    def holds(self, place: _Field, value: Json) -> bool:
        key = place[2]
        return place in self.fields or (key in self.shared and self.shared[key] == value)


def redundant_fields(plugin: Plugin) -> Redundant:
    """IR values that a foreign extension may duplicate without losing information."""
    result: JsonObject = {"name": plugin.name}
    for key, value in (
        ("version", plugin.version),
        ("description", plugin.description),
        ("homepage", plugin.homepage),
        ("repository", plugin.repository),
        ("license", plugin.license),
    ):
        if value is not None:
            result[key] = value
    if plugin.author is not None:
        result["author"] = person_json(plugin.author)
    if plugin.keywords:
        result["keywords"] = list(plugin.keywords)
    result.update({key: value for key, value in shown(plugin).items() if key in LABELS})
    copilot = section(plugin.extensions, HostName.COPILOT, "manifest") or {}
    stated = _states_agents(plugin, copilot)
    same: set[_Field] = {(HostName.COPILOT.value, "manifest", COPILOT_AGENTS)} if stated else set()
    in_interface = presentation.in_interface(plugin.presentation)
    codex = section(plugin.extensions, HostName.CODEX, "manifest") or {}
    interface = codex.get("interface")
    if isinstance(interface, dict) and interface.items() <= in_interface.items():
        same.add((HostName.CODEX.value, "manifest", "interface"))
    return Redundant(result, frozenset(same))


def _states_agents(plugin: Plugin, manifest: JsonObject) -> bool:
    """Whether `agents` of a legacy Copilot manifest says only what the agents of the IR say."""
    if COPILOT_AGENTS not in manifest or copilot_manifest(manifest) is not CopilotManifest.LEGACY:
        return False
    match copilot_agents(manifest):
        case CopilotAgentsRefused():
            return False
        case CopilotAgents() as named:
            agents = plugin.of(Agent)
            nothing = named == CopilotAgents()
            return all(named.reaches(agent.path) for agent in agents) and bool(agents or nothing)


def kept_keys(host: Convention, entry: JsonObject, source: JsonObject | None = None) -> JsonObject:
    """The extension sections for each key of an entry, and of its local `source`, not modeled.

    `Builder.held_entry` and `Builder.held_source` give them back to the same host.
    """
    sections: JsonObject = {
        "entry": without(entry, host.entry_keys.entry),
        "source": without(source or {}, host.entry_keys.source),
    }
    return {name: keys for name, keys in sections.items() if keys}


def section(extensions: JsonObject, host: str, name: str) -> JsonObject | None:
    sections = extensions.get(host)
    if not isinstance(sections, dict):
        return None
    value = sections.get(name)
    return value if isinstance(value, dict) else None


def _servers_part(plugin: Plugin, origin: Convention) -> str:
    """The section of an extension whose `mcpServers` the host reads."""
    alone = origin == CLAUDE and claude_manifest(plugin) is NoManifest.NO_MANIFEST
    return "entry" if alone else "manifest"


def _can_hold_inline(
    plugin: Plugin, origin: Convention, fields: JsonObject, files: Mapping[str, File]
) -> bool:
    """Whether `.mcp.json` can have the inline servers, and the IR does not contradict them.

    The file cannot hold hooks too, because Codex starts none beside servers.
    """
    if CLAUDE_MCP in hook_paths(plugin):
        return False
    paths = {mcp.path for mcp in plugin.of(Mcp)}
    match origin.name:
        case HostName.CLAUDE:
            return paths == ({CLAUDE_MCP} if CLAUDE_MCP in files else set())
        case HostName.CODEX:
            return not paths
        case HostName.COPILOT:
            legacy = mcp_place(HostName.COPILOT, fields) is McpPlace.DEFAULT
            return legacy and paths <= {CLAUDE_MCP}
        case HostName.AMP | HostName.PI:
            return False


def claude_manifest(plugin: Plugin) -> Manifest:
    """The fields that the IR keeps for `plugin.json`, or that the plugin has no such file."""
    sections = plugin.extensions.get(CLAUDE.name)
    if isinstance(sections, dict) and sections.get("manifestless") is True:
        return NoManifest.NO_MANIFEST
    return section(plugin.extensions, CLAUDE.name, "manifest") or {}


def _keeps_no_default(target: HostName, rule: HooksRule) -> str:
    """Why the manifest of the projection does not keep its host from a default hook file."""
    match target:
        case HostName.CLAUDE:
            return "no manifest keeps Claude from that"
        case HostName.COPILOT if isinstance(rule, FixedHooks):
            return "no field of an Agent Plugins manifest replaces the default"
        case HostName.CODEX | HostName.COPILOT | HostName.AMP | HostName.PI:
            return (
                "the projection has no 'hooks' value for the manifest, which would replace the "
                "default"
            )


@dataclass(frozen=True, slots=True)
class Common:
    """Plugin metadata that every supported host spells the same way."""

    version: str | None = None
    description: str | None = None
    author: Person | None = None
    homepage: str | None = None
    repository: str | None = None
    license: str | None = None
    keywords: tuple[str, ...] = ()
    consumed: frozenset[str] = frozenset()
    presentation: Presentation | None = None
    """Each host has other places for it, so `common` leaves it out and the host adds it."""


def common(raw: JsonObject) -> Common:
    """Take well-typed shared fields; anything else stays behind as a host extension."""
    consumed: set[str] = set()

    def string(key: str) -> str | None:
        value = raw.get(key)
        if isinstance(value, str) and value:
            consumed.add(key)
            return value
        return None

    author: Person | None = None
    candidate = raw.get("author")
    if (
        isinstance(candidate, dict)
        and set(candidate) <= {"name", "email", "url"}
        and all(isinstance(v, str) and v for v in candidate.values())
        and "name" in candidate
    ):
        author = person(candidate, "author")
        consumed.add("author")
    keywords: tuple[str, ...] = ()
    words = raw.get("keywords")
    if isinstance(words, list) and all(isinstance(w, str) and w for w in words):
        keywords = tuple(str(w) for w in words)
        consumed.add("keywords")
    return Common(
        version=string("version"),
        description=string("description"),
        author=author,
        homepage=string("homepage"),
        repository=string("repository"),
        license=string("license"),
        keywords=keywords,
        consumed=frozenset(consumed),
    )


def plugin_from(
    name: str,
    source: Source,
    shared: Common,
    components: tuple[Component, ...],
    extensions: JsonObject,
) -> Plugin:
    return Plugin(
        name=name,
        source=source,
        version=shared.version,
        description=shared.description,
        author=shared.author,
        homepage=shared.homepage,
        repository=shared.repository,
        license=shared.license,
        keywords=shared.keywords,
        presentation=shared.presentation,
        components=distinct_paths(
            tuple(sorted(components, key=lambda c: (list(Kind).index(c.kind), c.path))), name
        ),
        extensions=extensions,
    )


LABELS = frozenset({"displayName", "category"})
"""The values of a presentation that Claude spells as the IR does. Copilot has the category."""


def shown(plugin: Plugin) -> JsonObject:
    """The stated values of the presentation, by the name of their field in the IR."""
    return {} if plugin.presentation is None else presentation.encode(plugin.presentation)


def manifest_fields(plugin: Plugin) -> JsonObject:
    """Shared fields in a stable order, omitting absent values."""
    result: JsonObject = {"name": plugin.name}
    fields: tuple[tuple[str, Json], ...] = (
        ("version", plugin.version),
        ("description", plugin.description),
        ("author", None if plugin.author is None else person_json(plugin.author)),
        ("homepage", plugin.homepage),
        ("repository", plugin.repository),
        ("license", plugin.license),
        ("keywords", list[Json](plugin.keywords) or None),
    )
    for key, value in fields:
        if value is not None:
            result[key] = value
    return result


def reads_openai(convention: Convention) -> bool:
    """Whether the host reads `agents/openai.yaml` of a skill."""
    match convention.invocation:
        case Encoding.OPENAI:
            return True
        case Encoding.FRONTMATTER:
            return False


def skill_at(files: Mapping[str, File], path: str, convention: Convention, plugin: str) -> Skill:
    """Ingest one registered skill directory, with what its host applies and shows, and its facts."""
    name, encoding = path.rsplit("/", 1)[-1], convention.invocation
    match skillfacts.read(files, path, plugin):
        case None:
            policy = invocation.read(files, path, encoding, plugin)
            governs = ()
        case SkillFacts(stated, governs):
            policy = invocation.confirm(files, path, encoding, stated, plugin)
    openai = f"{path}/{invocation.OPENAI_FILE}"
    looks = (
        openaiinterface.read(files[openai].data, f"{plugin}: {openai}").presentation
        if reads_openai(convention) and openai in files
        else None
    )
    return Skill(name, path, invocation=policy, governs=governs, presentation=looks)


def agent_at(
    files: Mapping[str, File], name: str, path: str, table: ToolTable, plugin: str
) -> Agent:
    """Ingest one agent file of the host that has these tools.

    No host with such a table has a key for app connectors in the file, so the file states nothing
    about them.
    """
    data, where = _agent_file(table.host, files[path]).data, f"{plugin}: {path}"
    return Agent(
        name,
        path,
        description=agentfile.description(data, name),
        tools=agenttools.read(data, table, where),
        model=agentfile.model(data, table.host, where),
        skills=preload.names(data, where),
        apps=Apps.HOST_DEFAULT,
    )


def _agent_file(host: str, file: File) -> File:
    """An agent file as its host reads it. Only for Copilot does a run show a byte order mark."""
    return replace(file, data=copilotheader.unmarked(file.data)) if host == COPILOT.name else file


def default_hooks(
    files: Mapping[str, File], host: Convention, manifest: JsonObject, plugin: str
) -> list[str]:
    """The hook file that Codex or Copilot loads although the manifest does not name it, if any."""
    named = with_manifest(Named(), host.name, manifest)
    paths = found(files, host.name, Kind.HOOKS, named)
    if paths and named.hooks is HooksKey.UNDOCUMENTED:
        raise Rejected(
            "UNDECIDABLE_HOOKS",
            f"{plugin}: no page of {host.name} says whether this 'hooks' value of the manifest "
            f"replaces {paths[0]}",
        )
    if len(paths) > 1:
        raise Rejected(
            "UNDECIDABLE_HOOKS",
            f"{plugin}: {host.name} loads {' or '.join(sorted(paths))} by default, and xchg does not "
            f"model a plugin that has both; Copilot CLI 1.0.129 ran only {COPILOT_HOOKS}",
        )
    return paths


WRITTEN_MODE = 0o644
"""The mode of every hook file that a projection writes for bindings."""


def bind_hooks(
    marketplace: str,
    origin: Convention,
    plugin: Plugin,
    manifest: JsonObject,
    files: Mapping[str, File],
) -> Plugin:
    """The ingested plugin, with each hook file as its bindings where nothing is lost by it.

    `_bound` has the rule for one file. The whole plugin keeps its files when a projection of the
    bindings to some host would reject because of the path or the manifest, or when xchg cannot say
    what the `hooks` value of the manifest does. So a tree that projects as files still does.

    A projection to the origin gives the whole tree back. So each file beside a kept `hooks` path
    without a file stays, because such a projection removes that path from a plugin with bindings.

    `manifest` is the one that the host reads, because the IR does not keep each spelling of a path.
    """
    match kept_hooks(origin.name, manifest):
        case KeptOther():
            return plugin
        case NoKeptHooks() | KeptFiles():
            pass
    if _keeps_absent(plugin, origin, files):
        return plugin
    components = tuple(_bound(origin, c, plugin.components, files) for c in plugin.components)
    bound = replace(plugin, components=components)
    paths = {hooks.path for hooks in bound.of(HookBindings)}
    rest = {path: file for path, file in files.items() if path not in paths}
    try:
        _ = source_bindings(bound, origin)
        admit_bindings(marketplace, bound, origin, origin, rest, _places(bound, origin))
        for host in CONVENTIONS.values():
            _admit_places(bound, host, _places(bound, host))
    except Rejected:
        return plugin
    return bound


def _bound(
    origin: Convention,
    component: Component,
    components: Iterable[Component],
    files: Mapping[str, File],
) -> Component:
    """The bindings of a hook file that a projection to its origin gives back whole, or the component.

    Whole means the bytes and the executable bit, as in a lock. Git keeps no other bit of the mode, so
    the IR of a commit does not depend on the umask of its checkout.

    A file that another component names, or that is in the directory of one, is also something else
    than hooks.
    """
    host, file = origin.hook_host, files.get(component.path)
    if not isinstance(component, Hooks) or isinstance(host, NoHookFile) or file is None:
        return component
    path = PluginPath.of_key(component.path)
    others = (other for other in components if other is not component)
    if file.mode & EXECUTABLE or any(path.within(PluginPath.of_key(o.path)) for o in others):
        return component
    match normal_form(host, file.data):
        case NotNormal():
            return component
        case tuple() as bindings:
            return HookBindings(component.name, component.path, bindings)


class HooksNamed(Enum):
    """How the manifest of a plugin comes to its hook files."""

    STATED = "STATED"
    """The manifest names them."""
    DEFAULT = "DEFAULT"
    """It names none, and the host loads the one file at its default place."""


def _starts(host: HostName, path: str, files: Mapping[str, File]) -> bool:
    """Whether the host reads an MCP file that it finds by its place."""
    match host:
        case HostName.COPILOT:
            return copilot_default_file(files, host) == path
        case HostName.CLAUDE | HostName.CODEX | HostName.AMP | HostName.PI:
            return True


def _changes_servers(host: HostName, path: str, files: Mapping[str, File], *, beside: bool) -> bool:
    """Whether a default MCP file without a component changes which servers start on the host.

    One without servers does so only on Copilot, where it takes the place of the file `beside` it.
    """
    if not _starts(host, path, files):
        return False
    return not mcpservers.states_none(files[path].data) or (beside and host is HostName.COPILOT)


def _reads_another(host: HostName, value: Json, path: str, files: Mapping[str, File]) -> bool:
    """Whether the host passes over this default MCP file and reads another one."""
    match host:
        case HostName.COPILOT:
            if not isinstance(value, str) and not any(
                other in files for other in COPILOT_DEFAULT_MCP if other != path
            ):
                return False  # no other source, so the content does not matter
            usable = copilot_default_file(files, host)
            return usable != path and (usable is not None or isinstance(value, str))
        case HostName.CLAUDE | HostName.CODEX | HostName.AMP | HostName.PI:
            return False


def mark_default_servers(extension: JsonObject) -> None:
    """Keep in the IR that the manifest names no MCP file. `names_no_servers` reads it."""
    extension[SERVERS] = McpPlace.DEFAULT.value


def names_no_servers(
    plugin: Plugin, host: Convention, path: str | None, files: Mapping[str, File]
) -> bool:
    """Whether the IR says that the manifest of the host leaves the default MCP file in force.

    `path` is the MCP file of the output. A mark that the rest of the IR contradicts rejects, so no
    component stays unregistered.
    """
    kept = plugin.extensions.get(host.name)
    if not isinstance(kept, dict) or SERVERS not in kept:
        return False
    where = f"{plugin.name}: extensions.{host.name}.{SERVERS}"
    if kept[SERVERS] != McpPlace.DEFAULT.value:
        raise Rejected("INVALID_EXTENSION", f"{where} must be {McpPlace.DEFAULT.value!r}")
    manifest = section(plugin.extensions, host.name, "manifest") or {}
    named = with_manifest(Named(), host.name, manifest)
    if (
        path is None
        or path not in files
        or not found((path,), host.name, Kind.MCP, named)
        or _reads_another(host.name, manifest.get(SERVERS), path, files)
    ):
        raise Rejected(
            "INVALID_EXTENSION",
            f"{where} says that {host.name} starts an MCP file by default, but the manifest or the "
            "components of the plugin say something else",
        )
    return True


def mark_default(extension: JsonObject, host: Convention, manifest: JsonObject) -> None:
    """Keep in the IR that the author named no hook file. `hooks_named` reads it.

    An Agent Plugins manifest can name none, so its format already says it.
    """
    match hooks_rule(host.name, manifest):
        case HooksKey():
            extension["hooks"] = HooksNamed.DEFAULT.value
        case FixedHooks():
            pass


def hooks_named(plugin: Plugin, host: Convention) -> HooksNamed:
    """How the IR says that the manifest of this host comes to the hook components.

    A mark that the rest of the IR contradicts rejects, so a manifest without `hooks` never leaves a
    component unregistered.
    """
    manifest = section(plugin.extensions, host.name, "manifest") or {}
    named = with_manifest(Named(), host.name, manifest)
    sections = plugin.extensions.get(host.name)
    if not isinstance(sections, dict) or "hooks" not in sections:
        match named.hooks:
            case HooksKey():
                return HooksNamed.STATED
            case FixedHooks():
                return HooksNamed.DEFAULT
    where = f"{plugin.name}: extensions.{host.name}.hooks"
    if sections["hooks"] != HooksNamed.DEFAULT.value:
        raise Rejected("INVALID_EXTENSION", f"{where} must be {HooksNamed.DEFAULT.value!r}")
    if named.hooks is not HooksKey.ABSENT:
        raise Rejected(
            "INVALID_EXTENSION",
            f"{where} says that the manifest has no 'hooks', but the IR keeps one for it",
        )
    paths = hook_paths(plugin)
    if len(paths) != 1 or not found(paths, host.name, Kind.HOOKS, named):
        raise Rejected(
            "INVALID_EXTENSION",
            f"{where} says that {host.name} loads the hook component by default, but the plugin "
            "has not exactly one, at such a place",
        )
    return HooksNamed.DEFAULT


def admit_bindings(  # noqa: PLR0913
    marketplace: str,
    plugin: Plugin,
    origin: Convention,
    target: Convention,
    files: Mapping[str, File],
    named: Named,
) -> None:
    """Refuse hooks that the origin would not load, with the manifest that the IR has for it.

    A plugin without bindings has fewer rules when the target is the origin, which decides again.

    Otherwise a target would run hooks that the origin never loads. So every projection asks the
    rules that the one to the origin has, and rejects with the same code. `named` says where the
    target finds its components.
    """
    if not plugin.of(HookBindings):
        if origin is CODEX:
            codex_check_kept_hooks(plugin)
        if origin is CLAUDE:
            _claude_installs(plugin)
        _admit_kept(plugin, origin)
        if origin == target:
            _admit_stored(plugin, origin, files)
        else:
            _admit_left(plugin, origin, files)
        if origin is CLAUDE:
            _claude_takes(plugin)
        return
    _admit_exact(plugin, origin, files)
    _admit_unread(marketplace, plugin, files)
    if target is CLAUDE and origin is not CLAUDE:
        paths = hook_paths(plugin)
        _claude_loads(plugin, paths if len(paths) == 1 else {CLAUDE_HOOKS})
    _admit_places(plugin, origin, _places(plugin, origin))
    _admit_places(plugin, target, named)
    if origin is CLAUDE:
        _claude_takes(plugin)


def _admit_left(plugin: Plugin, origin: Convention, files: Mapping[str, File]) -> None:
    """Refuse a hook that another host would run or lose, because the IR does not state it right.

    A projection to the origin reports these itself, and then the same host decides again.
    """
    manifest = section(plugin.extensions, origin.name, "manifest") or {}
    kept = kept_hooks(origin.name, manifest)
    if hook_paths(plugin):
        _admit_files(plugin, origin, files)
    else:
        _admit_stored(plugin, origin, files)
    _admit_unnamed(plugin, origin, kept, files)
    if origin is COPILOT:
        copilot_read_first(plugin.name, files, manifest)
        copilot_no_portable(plugin.name, files, manifest)
        if found(files, COPILOT.name, Kind.HOOKS, Named()):
            copilot_names_a_file(plugin.name, files, manifest)


def _admit_unnamed(
    plugin: Plugin, origin: Convention, kept: KeptHooks, files: Container[str]
) -> None:
    """Refuse a file that the kept value names and that no component of the plugin has.

    Claude's ingest keeps a list and makes no component of its paths, so a finding reports it.
    """
    manifest = section(plugin.extensions, origin.name, "manifest") or {}
    listed = origin is CLAUDE and isinstance(manifest.get("hooks"), list)
    if listed or not isinstance(kept, KeptFiles):
        return
    for path in sorted(kept.named - hook_paths(plugin)):
        if path in files:
            raise Rejected(
                "INVALID_EXTENSION",
                f"{plugin.name}: extensions.{origin.name}.manifest.hooks names {path}, so "
                f"{origin.name} loads its hooks, but the plugin has no hook component there",
            )


def _admit_files(plugin: Plugin, origin: Convention, files: Mapping[str, File]) -> None:
    """Refuse a hook component that the origin does not load.

    A Claude plugin can have more hooks than its components state, in a `hooks` value that its
    ingest keeps. That value is no reason to refuse the components, and a finding reports it.
    """
    match origin.name:
        case HostName.CLAUDE:
            _claude_loads(plugin, sorted(hook_paths(plugin)))
            _claude_names(plugin)
            _admit_stored(plugin, origin, files)
        case HostName.CODEX | HostName.COPILOT:
            _admit_exact(plugin, origin, files)
        case HostName.AMP | HostName.PI:
            pass  # These hosts have no hook file.


def _claude_installs(plugin: Plugin) -> None:
    """Refuse a kept value with which Claude does not install the plugin, so runs no hook of it."""
    entry = section(plugin.extensions, CLAUDE.name, "entry") or {}
    refused = claudehooks.refused(claude_manifest(plugin), entry)
    if refused is not None:
        raise Rejected(
            "INVALID_EXTENSION",
            f"{plugin.name}: claude installs no plugin with the value of "
            f"extensions.claude.{refused.value}.hooks",
        )


def _claude_takes(plugin: Plugin) -> None:
    """Refuse the path of a hook file that no `hooks` value can name.

    An ingest turns a path in `hooks` into a component, so the component stands for the value.
    """
    unnamed = sorted(path for path in hook_paths(plugin) if not claudehooks.names_file(path))
    if unnamed:
        raise Rejected(
            "INVALID_EXTENSION",
            f"{plugin.name}: claude installs no plugin that names the hook file {unnamed[0]}, "
            "because its path does not end in .json",
        )


def _claude_names(plugin: Plugin) -> None:
    """Refuse a hook file that is not at the default place and that the kept value does not name."""
    if claude_manifest(plugin) is NoManifest.NO_MANIFEST:
        return  # `_claude_loads` has the rule of the catalog entry.
    match kept_hooks(CLAUDE.name, section(plugin.extensions, CLAUDE.name, "manifest") or {}):
        case NoKeptHooks():
            return
        case KeptFiles(named=named, default=default):
            loaded = named | default
        case KeptOther():
            loaded = frozenset({CLAUDE_HOOKS})
    unloaded = sorted(hook_paths(plugin) - loaded)
    if unloaded:
        raise Rejected(
            "INVALID_EXTENSION",
            f"{plugin.name}: extensions.claude.manifest.hooks says which hooks claude loads, and "
            f"it does not name {', '.join(unloaded)}",
        )


def _admit_exact(plugin: Plugin, origin: Convention, files: Mapping[str, File]) -> None:
    """Refuse hook components of either kind that are not exactly what the origin loads."""
    match origin.name:
        case HostName.CLAUDE:
            _claude_installs(plugin)
            _claude_loads(plugin, sorted(hook_paths(plugin)))
        case HostName.CODEX:
            codex_check_kept_hooks(plugin)
            _ = hooks_named(plugin, CODEX)
        case HostName.COPILOT:
            _copilot_loads(plugin, files)
        case HostName.PI:
            pass  # No manifest value of Pi is about hooks, and `SourceBindings` has its rule.
        case HostName.AMP:
            pass  # `hook_side` rejects.
    _admit_kept(plugin, origin)
    _admit_stored(plugin, origin, files)


def _admit_kept(plugin: Plugin, origin: Convention) -> None:
    """Refuse a kept `hooks` value with which the origin loads other files than the components say.

    Claude's ingest gives one IR with such a value: it models no list and no inline hooks, and keeps
    them beside the file at the default place. That value says nothing against the one component, and
    a projection leaves it as it is or reports it.
    """
    paths = hook_paths(plugin)
    if not paths or (origin is CLAUDE and claude_manifest(plugin) is NoManifest.NO_MANIFEST):
        return  # Here the catalog entry says what Claude loads, and a kept value says nothing.
    if origin is CLAUDE and not plugin.of(HookBindings) and not paths - {CLAUDE_HOOKS}:
        return
    manifest = section(plugin.extensions, origin.name, "manifest") or {}
    match kept_hooks(origin.name, manifest):
        case NoKeptHooks():
            return
        case KeptFiles() as kept:
            differing = sorted(kept.differing(paths))
            if not differing:
                return
            reason = f"differs from the hook components of the plugin at {', '.join(differing)}"
        case KeptOther():
            reason = "does not name hook files only"
    raise Rejected(
        "INVALID_EXTENSION",
        f"{plugin.name}: extensions.{origin.name}.manifest.hooks says which hooks {origin.name} "
        f"loads, and it {reason}",
    )


def _admit_stored(plugin: Plugin, origin: Convention, files: Mapping[str, File]) -> None:
    """Refuse a hook file that the origin loads by itself and that no component stands for.

    The origin runs its hooks, and another host would silently not.
    """
    manifest = section(plugin.extensions, origin.name, "manifest") or {}
    entry = section(plugin.extensions, CLAUDE.name, "entry") or {}
    rule = hooks_rule(origin.name, manifest)
    match origin.name:
        case HostName.CODEX | HostName.COPILOT:
            stated = hooks_named(plugin, origin) is HooksNamed.STATED
            if rule is HooksKey.ABSENT and stated and hook_paths(plugin):
                rule = HooksKey.REPLACES  # The manifest of the origin names the components.
        case HostName.CLAUDE | HostName.AMP | HostName.PI:
            pass  # No mark of these hosts says that a manifest has no `hooks`.
    named = Named(hooks=rule, claude_hooks=claudehooks.read(claude_manifest(plugin), entry))
    for path in found(files, origin.name, Kind.HOOKS, named):
        if path not in hook_paths(plugin):
            raise Rejected(
                "STORED_HOOKS",
                f"{plugin.name}: {origin.name} loads hooks from {path} by default, but the plugin "
                "has no hook component there",
            )


def _admit_unread(marketplace: str, plugin: Plugin, files: Container[str]) -> None:
    """Refuse a path at which any host reads another file, whether or not it is the target.

    So does xchg, in the files that state the facts of a skill. The skill can be one that is stored.
    """
    for hooks in plugin.of(HookBindings):
        match invocation.stated_skill(hooks.path, files):
            case invocation.StatesSkill(directory=directory):
                raise Rejected(
                    "MISPLACED_HOOKS",
                    f"{plugin.name}: {hooks.path} is for hooks, but xchg reads the facts of the "
                    f"skill {directory} there",
                )
            case invocation.StatesNoSkill.STATES_NO_SKILL:
                pass
        hosts = readers(hooks.path, marketplace)
        if hosts:
            raise Rejected(
                "MISPLACED_HOOKS",
                f"{plugin.name}: {hooks.path} is for hooks, but {', '.join(hosts)} reads a "
                "manifest, a marketplace file or servers there",
            )


def _claude_loads(plugin: Plugin, paths: Iterable[str]) -> None:
    """Refuse a file that Claude does not load, because the catalog entry is the manifest.

    The inline hooks of such an entry replace every hook file, and it cannot name one.
    """
    entry = section(plugin.extensions, CLAUDE.name, "entry") or {}
    loads = claudehooks.read(claude_manifest(plugin), entry)
    for path in paths:
        match loads.file(path):
            case HookFile.LOADED:
                continue
            case HookFile.REPLACED:
                reason = "its inline hooks replace every hook file"
            case HookFile.REFUSED:
                reason = f"Claude then loads a hook file only from {CLAUDE_HOOKS}"
        raise Rejected(
            "INVALID_EXTENSION",
            f"{plugin.name}: the IR says that the catalog entry is the manifest on Claude, and "
            f"{reason}, so Claude would not load the hooks of the plugin from {path}",
        )


def _copilot_loads(plugin: Plugin, files: Mapping[str, File]) -> None:
    """Refuse a path that Copilot does not load, or for which xchg cannot say it."""
    manifest = section(plugin.extensions, COPILOT.name, "manifest") or {}
    paths = hook_paths(plugin)
    copilot_one_file(plugin)
    copilot_nameable(plugin.name, manifest, paths)
    match hooks_named(plugin, COPILOT):
        case HooksNamed.STATED:
            pass
        case HooksNamed.DEFAULT:
            entry = section(plugin.extensions, COPILOT.name, "entry") or {}
            for path in paths:
                copilot_ranked(plugin.name, entry, path)
    written = {*files, *paths}
    copilot_read_first(plugin.name, written, manifest)
    copilot_no_portable(plugin.name, written, manifest)


def _places(plugin: Plugin, origin: Convention) -> Named:
    """Where the origin finds skills and agents. A `skills` value that xchg carries unread is none."""
    stated = (section(plugin.extensions, origin.name, part) for part in ("manifest", "entry"))
    manifest, entry = (fields or {} for fields in stated)
    try:
        skills = skills_directory(plugin, origin)
    except Rejected:
        skills = None
    agents = agentlist.read(manifest, entry) if origin is CLAUDE else ClaudeAgents()
    return Named(skills=skills, claude_agents=agents)


def _admit_places(plugin: Plugin, host: Convention, named: Named) -> None:
    """Refuse a path at which the host finds a component of another kind."""
    for hooks in plugin.of(HookBindings):
        for kind in Kind:
            at = component_at(host.name, kind, hooks.path, named) is not None
            agent = kind is Kind.AGENT and registers_agent(host.name, hooks.path, named)
            if kind is not Kind.HOOKS and (at or agent):
                raise Rejected(
                    "MISPLACED_HOOKS",
                    f"{plugin.name}: {hooks.path} is for hooks, but {host.name} finds "
                    f"{kind.value} components there",
                )


def copilot_one_file(plugin: Plugin) -> None:
    """Reject hooks for more than the one file that a manifest of Copilot can name."""
    if len(hook_components(plugin)) > 1:
        raise Rejected("INVALID_SHAPE", f"{plugin.name}: Copilot accepts one hooks file")


def copilot_supported(plugin: str, manifest: JsonObject) -> None:
    """Reject a manifest that Copilot rejects, because then it loads nothing of the plugin."""
    match copilot_manifest(manifest):
        case (
            CopilotManifest.LEGACY
            | CopilotManifest.AGENT_PLUGINS_1_0
            | CopilotManifest.AGENT_PLUGINS_1_1
        ):
            return
        case CopilotManifest.UNSUPPORTED:
            raise Rejected(
                "UNSUPPORTED_MANIFEST",
                f"{plugin}: copilot supports versions 1.0.0 and 1.1.0 of Agent Plugins and rejects "
                f"a plugin with another one, and its manifest has the '$schema' "
                f"{manifest['$schema']!r}",
            )


def copilot_read_first(plugin: str, files: Container[str], manifest: JsonObject) -> None:
    """Reject a plugin in which Copilot reads another manifest than the one at the root."""
    preferred = copilot_preferred(files, manifest)
    if preferred is not None:
        raise Rejected(
            "UNSUPPORTED_MANIFEST",
            f"{plugin}: copilot reads {preferred} before a legacy {COPILOT.owned[0]} at the root, so "
            f"{preferred} says what copilot loads, and xchg reads only the one at the root",
        )


def copilot_no_portable(plugin: str, files: Container[str], manifest: JsonObject) -> None:
    """Reject a hook file that Copilot can load in a form that xchg does not model."""
    path = copilot_portable(files, manifest)
    if path is not None:
        raise Rejected(
            "UNSUPPORTED_HOOKS",
            f"{plugin}: with an Agent Plugins 1.1.0 manifest, copilot also loads a {path} at the root "
            "in the portable form, which xchg does not model",
        )


def copilot_names_a_file(plugin: str, files: Mapping[str, File], manifest: JsonObject) -> None:
    """Reject a `hooks` path of a legacy manifest without a file, beside a default hook file.

    Copilot then loads the default file, so such a value does not replace it.
    """
    value = manifest.get("hooks")
    legacy = copilot_manifest(manifest) is CopilotManifest.LEGACY
    absent = legacy and isinstance(value, str) and relative(value) not in files
    if absent and found(files, COPILOT.name, Kind.HOOKS, Named()):
        raise Rejected(
            "INVALID_EXTENSION",
            f"{plugin}: extensions.copilot.manifest.hooks names {value!r}, where the plugin has no "
            "file, and Copilot CLI 1.0.129 then loads the default hook file",
        )


def copilot_ranked(plugin: str, entry: JsonObject, path: str) -> None:
    """Reject a hook file that Copilot loads by default when the catalog entry has hooks too."""
    if "hooks" in entry:
        raise Rejected(
            "UNDECIDABLE_HOOKS",
            f"{plugin}: the page of copilot documents a 'hooks' value in the catalog entry, and xchg "
            f"does not model one beside {path}; Copilot CLI 1.0.129 ignored the value",
        )


def copilot_nameable(plugin: str, manifest: JsonObject, paths: Iterable[str]) -> None:
    """Reject hooks that the manifest in the IR cannot make Copilot load."""
    copilot_supported(plugin, manifest)
    named = with_manifest(Named(), COPILOT.name, manifest)
    for path in paths:
        loads = component_at(COPILOT.name, Kind.HOOKS, path, named) == path
        if isinstance(named.hooks, FixedHooks) and not loads:
            raise Rejected(
                "UNSUPPORTED_MANIFEST",
                f"{plugin}: an Agent Plugins manifest of copilot cannot name {path}, and "
                "copilot loads the hooks that xchg can write only from "
                f"{COPILOT_AGENT_PLUGINS_HOOKS}",
            )


def codex_modeled_hooks(
    manifest: JsonObject, code: str, where: str
) -> CodexDefault | CodexPaths | CodexEmpty:
    """The hooks of a manifest, or a rejection when Codex gives the value another meaning."""
    match codex_hooks(manifest):
        case CodexDefault() | CodexPaths() | CodexEmpty() as modeled_hooks:
            return modeled_hooks
        case CodexUnmodeled() as unmodeled:
            raise codex_unmodeled(code, where, unmodeled)


def codex_unmodeled(code: str, where: str, does: CodexUnmodeled) -> Rejected:
    return Rejected(
        code,
        f"{where} must be a path that starts with './' or a list of such paths; "
        f"Codex 0.180.0 {does.value}",
    )


def codex_check_kept_hooks(plugin: Plugin) -> None:
    """Reject a `hooks` value that the IR keeps for the manifest, unless xchg models its meaning."""
    where = f"{plugin.name}: extensions.codex.manifest.hooks"
    kept = section(plugin.extensions, CODEX.name, "manifest") or {}
    try:
        _ = codex_modeled_hooks(kept, "INVALID_EXTENSION", where)
    except Rejected as error:
        if error.code == "INVALID_EXTENSION":
            raise
        raise Rejected(
            "INVALID_EXTENSION", f"{where} names no path in the plugin: {error.message}"
        ) from error


def _events(files: Mapping[str, File], path: str) -> tuple[str, ...]:
    """The events of a Claude hook file. One that xchg cannot read rejects elsewhere, or is copied."""
    file = files.get(path)
    match NotJson.NOT_JSON if file is None else _parsed(file.data, path):
        case Parsed(value=dict() as document):
            hooks = document.get("hooks")
            return tuple(hooks) if isinstance(hooks, dict) else ()
        case Parsed() | NotJson() | Rejected():
            return ()


def skills_in(
    files: Mapping[str, File], named: Named, convention: Convention, plugin: str
) -> list[Skill]:
    """Every skill that the host finds in the directory that it scans."""
    paths = found(files, convention.name, Kind.SKILL, named)
    return [skill_at(files, path, convention, plugin) for path in paths]


def modeled(found: list[Skill], directory: str, host: Convention) -> bool:
    """Whether skill components stand for the manifest's `skills` value, so the IR drops it.

    Without a component the IR would forget the value. A path that the host owns stays too,
    so that `carried_skills` can reject it by name.
    """
    return bool(found) and not host.owns(PluginPath.of_key(directory))


def shared_directory(members: tuple[Component, ...], default: str) -> str | None:
    """The one directory that a host which registers a single directory uses for `members`."""
    parents = sorted({c.path.rpartition("/")[0] for c in members})
    if not parents:
        return None
    return (default if default in parents else parents[0]) or None


def skills_directory(plugin: Plugin, target: Convention, *, fixed: str | None = None) -> str | None:
    """The one skills directory that the target scans and its manifest may name, or None.

    It is `fixed` for a host that always scans the same place. Otherwise the components
    name it, or else the manifest that the IR keeps for the target. A kept value that
    names anything else rejects, so no manifest registers skills that nothing scanned.
    """
    kept = _kept_skills(plugin, target)
    chosen = fixed or shared_directory(plugin.of(Skill), "skills") or kept
    if kept not in (None, chosen):
        raise Rejected(
            "INVALID_EXTENSION",
            f"{_skills_key(plugin, target)} names {kept!r}, "
            f"but the target's skills directory is {chosen!r}",
        )
    return chosen


def _skills_key(plugin: Plugin, target: Convention) -> str:
    return f"{plugin.name}: extensions.{target.name}.manifest.skills"


def _kept_skills(plugin: Plugin, target: Convention) -> str | None:
    """The directory that the target manifest in the IR names, or None without the key."""
    manifest = section(plugin.extensions, target.name, "manifest") or {}
    if "skills" not in manifest:
        return None
    kept = manifest["skills"]
    try:
        return relative(text(kept, "skills"))
    except Rejected as error:
        raise Rejected(
            "INVALID_EXTENSION",
            f"{_skills_key(plugin, target)} must be the path of one directory",
        ) from error


def carried_skills(plugin: Plugin, host: Convention) -> CarriedSkills:
    """Admit the kept `skills` value of the plugin's own host that projection may write back.

    It is one path or a list of paths, and the payload copy keeps the files below each one.
    The manifest gets back each path as it was spelled; only the decision normalizes it.
    Null and an object are neither, so xchg cannot tell which files they are about.
    """
    key = _skills_key(plugin, host)
    kept = (section(plugin.extensions, host.name, "manifest") or {}).get("skills")
    paths: list[PluginPath] = []
    for item in kept if isinstance(kept, list) else [kept]:
        if not isinstance(item, str):
            raise Rejected("INVALID_EXTENSION", f"{key} must be a path or a list of paths")
        try:
            path = plugin_path(item)
        except Rejected as error:
            raise Rejected(
                "INVALID_EXTENSION", f"{key} names no path in the plugin: {error.message}"
            ) from error
        if host.owns(path) or SKIPPED in path.parts:
            raise Rejected(
                "INVALID_EXTENSION", f"{key} names {str(path)!r}, which projection does not copy"
            )
        paths.append(path)
    return CarriedSkills(host, tuple(paths))


def _named_path(spelling: str) -> PluginPath | None:
    """The path in the plugin that a manifest value names in any spelling, or None."""
    try:
        return plugin_path(spelling)
    except Rejected:
        return None


def _names_none(item: Json, paths: set[str]) -> bool:
    """Whether an item of a `hooks` value is a path, and no path of these. Inline hooks are none."""
    return isinstance(item, str) and not _names_one(item, paths)


def _keeps_absent(plugin: Plugin, origin: Convention, files: Iterable[str]) -> bool:
    """Whether a kept `hooks` value of the origin names no file of the plugin.

    `register_hooks` removes such a path when the plugin has bindings, also for the origin.
    """
    held = {path for path in files if not origin.owns(PluginPath.of_key(path))}
    for part in ("manifest", "entry"):
        value = (section(plugin.extensions, origin.name, part) or {}).get("hooks")
        if any(_names_none(item, held) for item in (value if isinstance(value, list) else [value])):
            return True
    return False


def _names_one(spelling: str, paths: set[str]) -> bool:
    """Whether a manifest value is one of these paths in the plugin, in any spelling."""
    named = _named_path(spelling)
    return named is not None and str(named) in paths


def _reads_denials(host: Convention) -> bool:
    """Whether an agent file of the host has a key that denies tools."""
    match host.agent_file:
        case ToolTable(denied=key):
            return key is not None
        case NoAgentFile():
            return False


def _never_registers(
    place: NoAgentFile, agent: Agent, files: Mapping[str, File], plugin: str
) -> bool:
    """Whether the host registers the agent from no file, because it has no instructions."""
    match place:
        case NoAgentFile.NO_AGENT_FILE:
            return False
        case NoAgentFile.OUTSIDE_PLUGINS:
            file = component_file(files, agent, plugin)
            document = utf8(file.data, f"{plugin}: {agent.path}")
            return agentfile.instructions(document) is NoInstructions.NO_INSTRUCTIONS


def _states_apps(place: NoAgentFile) -> bool:
    """Whether the agent file that xchg writes for the host can turn the app connectors off."""
    match place:
        case NoAgentFile.NO_AGENT_FILE:
            return False
        case NoAgentFile.OUTSIDE_PLUGINS:
            return True


def _says_no_tool(files: Mapping[str, File], agent: Agent, table: ToolTable) -> bool:
    """Whether the host itself reads in the file that the agent has no tool."""
    file = files.get(agent.path)
    try:
        return file is not None and agenttools.read(file.data, table, agent.path) == NoTool()
    except Rejected:
        return False


def _of_target(target: HookHost, hooks: SourceBindings) -> FilesTranslated | NoFileKept:
    """The file of a host for the bindings of one component. It groups them by event."""
    return translate_files(target, (hooks,))


def _holds(stored: bytes, hooks: SourceBindings) -> bool:
    """Whether a file has the bytes that the origin of the bindings gets for them."""
    match hooks.side:
        case HookHost() as host:
            return stored == _of_target(host, hooks).data
        case Extension.PI:
            return False  # Pi has no hook file


def _sources(
    plugin: Plugin,
    host: HookHost,
    components: Iterable[HookComponent],
    bound: Sequence[SourceBindings],
    files: Mapping[str, File],
) -> tuple[SourceHooks, ...]:
    """The hooks of each distinct path, in the order of the IR, as their author stated them."""
    stated = {hooks.path: hooks for hooks in bound}
    sources: dict[str, SourceHooks] = {}
    for component in components:
        match component:
            case HookBindings():
                sources[component.path] = stated[component.path]
            case Hooks():
                data = component_file(files, component, plugin.name).data
                _ = utf8(data, f"{plugin.name}: {component.path}")
                sources[component.path] = SourceFile(host, component.path, data)
    return tuple(sources.values())


def _put_new(plugin: Plugin, files: dict[str, File], document: HookDocument) -> None:
    """Add a hook file at a path where the source has none. Another step may have put one there."""
    if document.path in files:
        raise _two_outputs(plugin, document.path)
    _check_nesting(plugin, files, document.path)
    files[document.path] = File(document.data, WRITTEN_MODE)


def _check_nesting(plugin: Plugin, files: Iterable[str], path: str) -> None:
    """Refuse a hook file above or below another file, because one path is no file and directory."""
    own = PluginPath.of_key(path)
    others = (PluginPath.of_key(other) for other in files if other != path)
    if any(own.within(other) or other.within(own) for other in others):
        raise _two_outputs(plugin, path)


def _two_outputs(plugin: Plugin, path: str) -> Rejected:
    return Rejected("OUTPUT_CONFLICT", f"{plugin.name}: two outputs claim {path!r}")


def component_file(files: Mapping[str, File], component: Component, plugin: str) -> File:
    """The one file of a component that a projection must read; a directory has no such file."""
    file = files.get(component.path)
    if file is None:
        raise Rejected("INVALID_SHAPE", f"{plugin}: {component.path} is not a file")
    return file


def _reads(component: Component, path: str) -> bool:
    """Whether a component has its facts in this file, which its path can name as a directory.

    A skill states facts in files of its own. An agent states them in one file, and a directory of
    agents states none.
    """
    match component:
        case Skill():
            return path in {f"{component.path}/{name}" for name in invocation.STATING_FILES}
        case Agent():
            return path == component.path
        case HookBindings():
            return path == component.path
        case Command() | Hooks() | Mcp() | Instruction():
            return PluginPath.of_key(path).within(PluginPath.of_key(component.path))


def _own_fields(form: Format) -> frozenset[str]:
    """The top-level fields that make a hook file of this form. Every other one is no hook's."""
    match form:
        case Format.CLAUDE:
            return frozenset({"hooks"})
        case Format.COPILOT:
            return frozenset({"version", "hooks"})


def _respelled(value: Json, spell: Callable[[str], str]) -> Respelled[Json] | NameCollision:
    """The value with each name and string spelled anew, or two names that become equal."""
    match value:
        case dict():
            return _respelled_object(value, spell)
        case list():
            items: list[Json] = []
            for item in value:
                match _respelled(item, spell):
                    case NameCollision() as collision:
                        return collision
                    case Respelled(value=inner):
                        items.append(inner)
            return Respelled(items)
        case str():
            return Respelled(spell(value))
        case None | bool() | int() | float():
            return Respelled(value)


def _respelled_object(
    value: JsonObject, spell: Callable[[str], str]
) -> Respelled[JsonObject] | NameCollision:
    written: JsonObject = {}
    names: dict[str, str] = {}
    for name, item in value.items():
        spelled = spell(name)
        if spelled in names:
            return NameCollision(names[spelled], name, spelled)
        match _respelled(item, spell):
            case NameCollision() as collision:
                return collision
            case Respelled(value=inner):
                names[spelled], written[spelled] = name, inner
    return Respelled(written)


_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
"""One string of a JSON document that `load` has read."""


def _respelled_text(document: str, spell: Callable[[str], str], where: str) -> str:
    """The JSON text of the respelled document. Every string that stays keeps its bytes."""

    def written(literal: re.Match[str]) -> str:
        value = string(load(literal[0].encode(), where), where)
        spelled = spell(value)
        return literal[0] if spelled == value else dumps(spelled).decode().rstrip("\n")

    return _STRING.sub(written, document)


def _without_collision[T: Json](spelled: Respelled[T] | NameCollision, where: str) -> T:
    """The respelled value. A file cannot hold the values of two names that become equal."""
    match spelled:
        case NameCollision(first=first, second=second, written=written):
            raise Rejected(
                "OUTPUT_CONFLICT",
                f"{where}: the names {first!r} and {second!r} both become {written!r}",
            )
        case Respelled(value=value):
            return value


def _parsed(data: bytes, where: str) -> Parsed | NotJson | Rejected:
    """What a UTF-8 file holds, or why xchg refuses to read a JSON document."""
    try:
        return Parsed(load(data, where))
    except Rejected as refusal:
        return NotJson.NOT_JSON if refusal.code == "INVALID_JSON" else refusal


def merge_hooks(documents: Iterable[HookDocument], form: Format) -> File:
    """Concatenate the hooks of each event, in the order of the documents, into one document."""
    events: dict[str, Json] = {}
    for document in documents:
        raw = exact(
            obj(load(document.data, document.path), document.path),
            set(_own_fields(form)),
            document.path,
        )
        for event, entries in obj(raw.get("hooks"), document.path + ".hooks").items():
            existing = events.setdefault(event, [])
            if isinstance(existing, list):
                existing.extend(array(entries, f"{document.path}.hooks.{event}"))
    match form:
        case Format.CLAUDE:
            return File(dumps({"hooks": events}), 0o644)
        case Format.COPILOT:
            return File(dumps({"version": 1, "hooks": events}), 0o644)


def title(name: str) -> str:
    return " ".join(part[:1].upper() + part[1:] for part in re.split(r"[-_.]+", name) if part)
