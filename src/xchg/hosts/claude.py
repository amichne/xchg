"""Claude Code plugin marketplaces: `.claude-plugin/marketplace.json` plus plugin bundles.

Discovery follows Claude Code's default layout: `skills/<name>/SKILL.md`,
`agents/*.md`, `commands/**/*.md`, `hooks/hooks.json`, and `.mcp.json`. Custom
component paths other than `hooks` and `mcpServers` stay in the manifest
extension: a Claude-to-Claude projection keeps them, others report them dropped.
"""

from __future__ import annotations

from dataclasses import replace
from enum import Enum
from typing import TYPE_CHECKING

from xchg import agentlist, agenttools, claudehooks, inlineservers
from xchg.agentlist import AGENTS, AgentList, Fate
from xchg.claudehooks import Manifest, NoManifest
from xchg.discovery import (
    CLAUDE_AGENTS,
    CLAUDE_HOOKS,
    CLAUDE_LSP,
    CLAUDE_MANIFEST,
    CLAUDE_MCP,
    CLAUDE_SKILLS,
    ClaudeHooks,
    HookFile,
    KeptFiles,
    KeptOther,
    Named,
    NoKeptHooks,
    component_at,
    found,
    kept_hooks,
    steps_back,
)
from xchg.findings import Code
from xchg.hosts.base import (
    CLAUDE,
    LABELS,
    Builder,
    Common,
    Convention,
    InPlace,
    OneDocument,
    Payload,
    Projection,
    Redundant,
    RegisteredHooks,
    SkillsScan,
    agent_at,
    bind_hooks,
    claude_manifest,
    common,
    hook_paths,
    kept_keys,
    locked,
    manifest_fields,
    plugin_from,
    redundant_fields,
    section,
    skills_in,
)
from xchg.ir import (
    Agent,
    Command,
    Component,
    HookBindings,
    Hooks,
    Instruction,
    Kind,
    LocalSource,
    Marketplace,
    Mcp,
    Person,
    Plugin,
    RemoteSource,
    Skill,
    person,
    person_json,
    unique,
)
from xchg.jsonvalue import (
    Json,
    JsonObject,
    Rejected,
    array,
    identity,
    load,
    obj,
    text,
    without,
)
from xchg.paths import File, read_optional, read_required, read_tree, relative
from xchg.presentation import labelled

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from xchg.discovery import KeptHooks
    from xchg.paths import Root

CATALOG = CLAUDE.layout.catalog
MANIFEST = CLAUDE_MANIFEST
DISPLAY_NAME = "displayName"
JOINED = frozenset({"agents", "commands", "hooks", "outputStyles", "skills", "themes"})
"""The fields of an entry that Claude joins to a `plugin.json`. Its `strict` is about these only."""


class DefaultServers(Enum):
    """The default file of a field that names servers. `Servers` says what was measured with it.

    The vendor says that such a field of an entry does not apply beside a `plugin.json`.
    """

    MCP = CLAUDE_MCP
    LSP = CLAUDE_LSP


class Servers(Enum):
    """A form in which a value names servers. Claude lists those of an entry by the form."""

    INLINE = "INLINE"
    FILE = "FILE"
    REFUSED = "REFUSED"
    """Claude Code 2.1.358 refuses the whole entry."""


def servers(value: Json) -> tuple[Servers, ...]:
    """The forms in a `mcpServers` or `lspServers` value, or none if it names no server."""
    forms = {_server(item) for item in value} if isinstance(value, list) else {_server(value)}
    if value in ({}, []):
        return ()
    return (
        (Servers.REFUSED,) if Servers.REFUSED in forms else tuple(f for f in Servers if f in forms)
    )


def _server(item: Json) -> Servers:
    match item:
        case dict():
            return Servers.INLINE
        case str():
            return Servers.FILE
        case list() | None | bool() | int() | float():
            return Servers.REFUSED


class Unapplied(Enum):
    """What the vendor says about a field of an entry beside a `plugin.json`. It was not measured."""

    DOCUMENTED = "says that it does not apply in an entry beside a plugin.json"
    UNNAMED = "does not name it among the fields of an entry that join a plugin.json"


NOT_JOINED: Mapping[str, DefaultServers | Unapplied] = {
    "channels": Unapplied.DOCUMENTED,
    "experimental": Unapplied.UNNAMED,
    "lspServers": DefaultServers.LSP,
    "mcpServers": DefaultServers.MCP,
    "monitors": Unapplied.UNNAMED,
    "network": Unapplied.UNNAMED,
    "types": Unapplied.UNNAMED,
    "userConfig": Unapplied.DOCUMENTED,
    "workflows": Unapplied.UNNAMED,
}
"""The fields of an entry that a new `plugin.json` gets, each with the evidence that it must."""


class Claude:
    @property
    def convention(self) -> Convention:
        return CLAUDE

    def ingest(self, root: Root) -> Marketplace:
        raw = obj(load(read_required(root, CATALOG), CATALOG), CATALOG)
        metadata = raw.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        description = raw.get("description", metadata.get("description"))
        plugin_root = metadata.get("pluginRoot")
        entries = array(raw.get("plugins"), CATALOG + ".plugins")
        extras = without(raw, {"name", "owner", "plugins"})
        name = identity(raw.get("name"), CATALOG + ".name")
        market = Marketplace(
            origin=CLAUDE.name,
            name=name,
            owner=None if raw.get("owner") is None else person(raw.get("owner"), "owner"),
            description=description if isinstance(description, str) and description else None,
            extensions={"claude": {"marketplace": extras}} if extras else {},
            plugins=unique(
                tuple(
                    self._plugin(
                        root,
                        name,
                        obj(entry, f"{CATALOG}.plugins[{i}]"),
                        plugin_root if isinstance(plugin_root, str) else None,
                    )
                    for i, entry in enumerate(entries)
                )
            ),
        )
        return locked(root, CLAUDE, market)

    def _plugin(
        self, root: Root, market: str, entry: JsonObject, plugin_root: str | None
    ) -> Plugin:
        name = identity(entry.get("name"), "plugin entry name")
        extension = kept_keys(CLAUDE, entry)
        source = entry.get("source")
        if isinstance(source, dict):
            return plugin_from(
                name, RemoteSource(CLAUDE.name, source), common(entry), (), {"claude": extension}
            )
        spec = text(source, f"{name}.source")
        if not spec.startswith("./"):
            if plugin_root is None:
                raise Rejected("UNSUPPORTED_SOURCE", f"{name}: bare source needs pluginRoot")
            spec = plugin_root.rstrip("/") + "/" + spec
        path = relative(spec)
        files = read_tree(root, path)
        data = read_optional(root, path + "/" + MANIFEST)
        if data is None:
            _admit_installed(name, NoManifest.NO_MANIFEST, entry)
            extension["manifestless"] = True
            shared = _shared(entry, entry)
            manifest: JsonObject = {}
            named = _named(NoManifest.NO_MANIFEST, entry)
        else:
            manifest = obj(load(data, f"{path}/{MANIFEST}"), MANIFEST)
            if manifest.get("name") != name:
                raise Rejected("NAME_MISMATCH", f"{name}: plugin.json names another plugin")
            _admit_installed(name, manifest, entry)
            shared = _shared(manifest, entry)
            named = _named(manifest, entry)
        consumed = {"name", *shared.consumed}
        hooks = found(files, CLAUDE.name, Kind.HOOKS, named)
        if isinstance(manifest.get("hooks"), str):
            consumed.add("hooks")
            custom = relative(str(manifest["hooks"]))
            hooks += [] if custom in hooks else [custom]
        mcp = found(files, CLAUDE.name, Kind.MCP, named)
        stated = _named_servers(manifest.get("mcpServers"), files)
        if stated is not None:
            consumed.add("mcpServers")
            mcp += [] if stated in mcp else [stated]
        components: list[Component] = [
            *skills_in(files, named, CLAUDE, name),
            *(
                agent_at(
                    files,
                    key.removeprefix("agents/").removesuffix(".md"),
                    key,
                    agenttools.CLAUDE,
                    name,
                )
                for key in found(files, CLAUDE.name, Kind.AGENT, named)
            ),
            *(
                Command(key.removeprefix("commands/").removesuffix(".md"), key)
                for key in found(files, CLAUDE.name, Kind.COMMAND, named)
            ),
            *(Hooks(h.rsplit("/", 1)[-1].removesuffix(".json"), h) for h in hooks),
            *(Mcp("mcp", path) for path in mcp),
        ]
        manifest_extras = without(manifest, consumed)
        if manifest_extras:
            extension["manifest"] = manifest_extras
        plugin = plugin_from(
            name,
            LocalSource(path),
            shared,
            tuple(components),
            {"claude": extension} if extension else {},
        )
        return bind_hooks(market, CLAUDE, plugin, manifest, files)

    def project(self, market: Marketplace, root: Path) -> Projection:
        build = Builder(CLAUDE, market)
        owner = market.owner
        if owner is None:
            owner = Person(market.name)
            build.note("", Code.DERIVED, "owner", "Claude requires an owner; used the name")
        catalog: JsonObject = {"name": market.name, "owner": person_json(owner)}
        extras = section(market.extensions, "claude", "marketplace")
        if extras is not None:
            catalog.update(without(extras, {"name", "owner", "plugins"}))
        elif market.description is not None:
            catalog["metadata"] = {"description": market.description}
        build.dropped("", market.extensions, Redundant())
        entries: list[Json] = []
        for plugin in build.plugins(root):
            entry = self._project_plugin(build, market, plugin, root)
            if entry is not None:
                entries.append(entry)
        catalog["plugins"] = entries
        build.json(CATALOG, catalog)
        return build.done()

    def _project_plugin(
        self, build: Builder, market: Marketplace, plugin: Plugin, root: Path
    ) -> JsonObject | None:
        build.dropped(plugin.name, plugin.extensions, redundant_fields(plugin))
        build.note_unshown(plugin, LABELS)
        if isinstance(plugin.source, RemoteSource):
            if plugin.source.host != CLAUDE.name:
                build.note(
                    plugin.name,
                    Code.OMITTED,
                    "source",
                    f"A {plugin.source.host} remote source has no Claude equivalent",
                )
                return None
            source: Json = plugin.source.spec
        else:
            source = "./" + build.places[plugin.name].path
        entry: JsonObject = {"name": plugin.name, "source": source}
        entry_extras = build.held_entry(plugin)
        if entry_extras is not None:
            entry.update(entry_extras)
        elif plugin.description is not None:
            entry["description"] = plugin.description
        if isinstance(plugin.source, RemoteSource):
            return entry

        build.put_category(plugin, entry)
        place = build.places[plugin.name]
        skills = build.skills_scan(market, plugin, fixed=CLAUDE_SKILLS)
        stated = _named(claude_manifest(plugin), entry)
        payload = build.unpack(market, plugin, root, replace(stated, skills=skills.directory))
        files = payload.files
        stored = tuple(files)
        hooks = self._hooks(build, plugin, payload, entry)
        build.write_servers(plugin, payload)
        for key, file in files.items():
            build.put(place, key, file)

        manifest = _manifest(build, plugin, payload, hooks, entry)
        _admit_installed(plugin.name, manifest, entry)
        match manifest:
            case dict():
                build.put_json(place, MANIFEST, manifest)
            case NoManifest():
                if MANIFEST in files:
                    raise Rejected(
                        "OUTPUT_CONFLICT",
                        f"{plugin.name}: the IR says that the catalog entry is the manifest on "
                        f"Claude, but the plugin stores {MANIFEST}, which would change what Claude "
                        "loads",
                    )
        named = _named(manifest, entry)
        _unregistered(build, plugin, skills, payload, _unloaded(named.claude_hooks, hooks.paths))
        build.note_replaced_events(plugin, files, hooks.paths, manifest, entry)
        build.report_found(plugin, stored, named, hooks)
        return entry

    def _hooks(
        self, build: Builder, plugin: Plugin, payload: Payload, entry: JsonObject
    ) -> RegisteredHooks:
        """The hook files that Claude registers. Several components become one document, unless
        each is a file that Claude loaded from there.
        """
        hooks = hook_paths(plugin)
        if len(hooks) <= 1:
            return build.register_hooks(plugin, payload, InPlace.IN_PLACE, entry)
        if CLAUDE_HOOKS in payload.files and CLAUDE_HOOKS not in hooks:
            raise Rejected("OUTPUT_CONFLICT", f"{plugin.name}: {CLAUDE_HOOKS} is not a hook")
        if _has_own_files(build, plugin):
            return build.register_hooks(plugin, payload, InPlace.IN_PLACE, entry)
        merged = len({component.path for component in plugin.of(Hooks)})
        named = "1 hook file" if merged == 1 else f"{merged} hook files"
        detail = f"Merged {named} into Claude's single hooks document"
        return build.register_hooks(plugin, payload, OneDocument(CLAUDE_HOOKS, detail), entry)


def _admit_installed(name: str, manifest: Manifest, entry: JsonObject) -> None:
    """Refuse a plugin that Claude does not install, whether an ingest reads or xchg writes it."""
    refused = claudehooks.refused(manifest, entry)
    if refused is not None:
        raise Rejected(
            "UNSUPPORTED_HOOKS",
            f"{name}: Claude installs no plugin with this 'hooks' in its {refused.value}. It takes "
            "hooks, a path as './extra.json', or a list of those",
        )
    servers = None if isinstance(manifest, NoManifest) else manifest.get("mcpServers")
    if isinstance(servers, str) and "://" not in servers and not servers.startswith("./"):
        raise Rejected(
            "UNSUPPORTED_SERVERS",
            f"{name}: Claude installs no plugin whose 'mcpServers' is the path {servers!r}. It "
            "takes a path as './servers.json'",
        )
    stated = entry if isinstance(manifest, NoManifest) else manifest
    wrong = inlineservers.refused(stated.get("mcpServers"))
    if wrong is not None:
        raise Rejected(
            "UNSUPPORTED_SERVERS",
            f"{name}: Claude installs no plugin whose 'mcpServers' has the server {wrong!r}, "
            "because it cannot start that one",
        )


def _named_servers(value: Json, files: Mapping[str, File]) -> str | None:
    """The MCP file that `plugin.json` names, if Claude starts its servers.

    Claude passes over a file that is absent or no JSON, so the value then stays as it is. It takes
    a repeated field, which xchg refuses to read. No plugin has the files of a `.git`, so a path
    there stays a component, and the IR rejects it.
    """
    if not isinstance(value, str) or steps_back(value):
        return None
    path = relative(value)
    if path not in files:
        return path if ".git" in path.split("/") else None
    try:
        _ = load(files[path].data, path)
    except Rejected as refusal:
        return None if refusal.code == "INVALID_JSON" else path
    return path


def _shared(fields: JsonObject, entry: JsonObject) -> Common:
    """What `fields`, the manifest or the entry in its place, says about the plugin.

    Claude shows the display name of an entry and not the one of its manifest, which then stays
    in the extension.
    """
    shared = common(fields)
    own = _entry_name(entry)
    look = labelled(own or fields.get(DISPLAY_NAME), entry.get("category"))
    taken = own is None and look is not None and look.display_name is not None
    consumed = {DISPLAY_NAME} if taken else set[str]()
    return replace(shared, presentation=look, consumed=shared.consumed | consumed)


def _entry_name(entry: JsonObject) -> str | None:
    value = entry.get(DISPLAY_NAME)
    return value if isinstance(value, str) and value else None


def _shared_fields(build: Builder, plugin: Plugin, entry: JsonObject) -> JsonObject:
    """The fields of `plugin.json` that describe the plugin. The entry can state the name."""
    name = _display_name(build, plugin, entry)
    kept = (section(plugin.extensions, CLAUDE.name, "manifest") or {}).get(DISPLAY_NAME)
    if kept is not None and name.get(DISPLAY_NAME, kept) != kept:
        detail = "The presentation of the IR states another name"
        build.note(plugin.name, Code.DROPPED, f"claude.manifest.{DISPLAY_NAME}", detail)
    return manifest_fields(plugin) | name


def _display_name(build: Builder, plugin: Plugin, entry: JsonObject) -> JsonObject:
    """The stated display name as a field, unless the entry has one, which Claude shows."""
    look = plugin.presentation
    if look is None or look.display_name is None:
        return {}
    own = _entry_name(entry)
    if own is None:
        return {DISPLAY_NAME: look.display_name}
    if own != look.display_name:
        detail = "The kept claude entry states another name, and Claude shows that one"
        build.note(plugin.name, Code.DROPPED, f"presentation.{DISPLAY_NAME}", detail)
    return {}


def _keeps_files(build: Builder, plugin: Plugin) -> KeptHooks:
    """What the value that the IR keeps says about the files that Claude loaded as the origin."""
    manifest = claude_manifest(plugin)
    if build.market.origin != CLAUDE.name or isinstance(manifest, NoManifest):
        return KeptOther()
    return kept_hooks(CLAUDE.name, manifest)


def _has_own_files(build: Builder, plugin: Plugin) -> bool:
    """Whether a manifest from before, or one path in a new one, registers each file by itself."""
    paths = hook_paths(plugin)
    match _keeps_files(build, plugin):
        case KeptFiles() as kept:
            return not kept.differing(paths)
        case NoKeptHooks():
            return len(paths - {CLAUDE_HOOKS}) == 1
        case KeptOther():
            return False


def _registered_files(build: Builder, plugin: Plugin, hooks: RegisteredHooks) -> JsonObject:
    """The `hooks` field that xchg writes. A kept value that names the same files stays as it is."""
    match _keeps_files(build, plugin):
        case KeptFiles() as kept if not kept.differing(hook_paths(plugin)):
            return {}
        case KeptFiles() | NoKeptHooks() | KeptOther():
            return _hook_file(hooks.paths)


def _named(manifest: Manifest, entry: JsonObject) -> Named:
    """What a manifest and an entry change about where Claude looks."""
    fields: JsonObject = {} if isinstance(manifest, NoManifest) else manifest
    return Named(
        claude_agents=agentlist.read(fields, entry),
        claude_hooks=claudehooks.read(manifest, entry),
    )


def _manifest(
    build: Builder, plugin: Plugin, payload: Payload, hooks: RegisteredHooks, entry: JsonObject
) -> Manifest:
    """The fields of `plugin.json`, or that the entry, changed here, stays the manifest."""
    before = claude_manifest(plugin)
    withheld = sorted(path for path, fate in payload.agents.items() if fate is Fate.WITHHELD)
    servers = _server_file(plugin)
    registration = {**_registered_files(build, plugin, hooks), **servers}
    match before:
        case dict():
            manifest = {**_shared_fields(build, plugin, entry), **registration}
            build.note_replaced_hooks(plugin, hooks, registration)
            manifest.update(without(hooks.manifest, set(manifest)))
        case NoManifest() if not withheld:
            entry.update(servers)
            name = _display_name(build, plugin, entry)
            if name.keys() & entry.keys():
                detail = "The presentation of the IR states a name, and this is none"
                build.note(plugin.name, Code.DROPPED, f"claude.entry.{DISPLAY_NAME}", detail)
            entry.update(name)
            return before
        case NoManifest():
            default = claudehooks.read(before, entry).default
            if CLAUDE_HOOKS in payload.files and default is HookFile.REPLACED:
                raise Rejected(
                    "HIDDEN_HOOKS",
                    f"{plugin.name}: agent {withheld[0]!r} has no tool, so Claude needs a "
                    "plugin.json, and with one 'claude plugin details' of Claude Code 2.1.358 also "
                    f"lists the hooks of {CLAUDE_HOOKS}, which the hooks of the entry hide",
                )
            manifest = _new_manifest(build, plugin, registration, entry)
    if withheld:
        _list_agents(build, plugin, payload, manifest, entry)
    return manifest


def _hook_file(hooks: tuple[str, ...]) -> JsonObject:
    """The field of `plugin.json` for a hook file, of which at most one is not at the default.

    An entry gets no such field, because Claude refuses a path there.
    """
    named: list[Json] = ["./" + path for path in hooks if path != CLAUDE_HOOKS]
    return {claudehooks.HOOKS: named[0]} if named else {}


def _unloaded(loaded: ClaudeHooks, hooks: tuple[str, ...]) -> str | None:
    """Why Claude does not load the hook file of the projection, or None if it does."""
    for path in hooks:
        where = f"Claude does not load {path}: the entry of this plugin is its manifest, and "
        match loaded.file(path):
            case HookFile.LOADED:
                pass
            case HookFile.REPLACED:
                return where + "its inline hooks replace every hook file"
            case HookFile.REFUSED:
                return where + "Claude Code 2.1.358 refuses the path of a hook file there"
    return None


def _server_file(plugin: Plugin) -> JsonObject:
    """The field of a manifest or an entry for an MCP file that is not at the default path.

    Claude starts the servers of the default file too. For one name the named file wins.
    """
    named = [mcp.path for mcp in plugin.of(Mcp) if mcp.path != CLAUDE_MCP]
    if len(named) > 1:
        raise Rejected(
            "INVALID_SHAPE",
            f"{plugin.name}: xchg names one MCP file beside {CLAUDE_MCP} for Claude",
        )
    return {"mcpServers": "./" + named[0]} if named else {}


def _list_agents(
    build: Builder, plugin: Plugin, payload: Payload, manifest: JsonObject, entry: JsonObject
) -> None:
    """Name each agent that Claude must register, so that it scans for no other one.

    The list is in `plugin.json`, because only that key replaces the scan. An entry can only add
    agents, so its list goes there too.
    """
    where = f"{plugin.name}: {CLAUDE.name}"
    stated = agentlist.spelled(manifest, f"{where}.manifest")
    authored = {*stated, *agentlist.spelled(entry, f"{where}.entry")}
    before = agentlist.read(manifest, entry)
    own = build.market.origin == CLAUDE.name and isinstance(plugin.source, LocalSource)
    if own and before.listed is None:  # the source registers these files too
        authored |= {"./" + path for path in payload.files if before.registers(path)}
    agents = agentlist.agent_list(payload.agents, authored)
    value = agents.spelled()
    if before.listed is None:
        _note_names(build, plugin, agents)
        detail = "Lists the agents for Claude, which would also register an agent without a tool"
        build.note(plugin.name, Code.DERIVED, "claude.manifest.agents", detail)
        manifest[AGENTS] = value
    elif changes := agents.changes(stated):
        detail = f"Lists the agents for Claude again, {', and '.join(change.value for change in changes)}"
        build.note(plugin.name, Code.REWRITTEN, "claude.manifest.agents", detail)
        manifest[AGENTS] = value
    if entry.pop(AGENTS, None) is not None:
        detail = "The list of the manifest has these agents, because an entry only adds to it"
        build.note(plugin.name, Code.REWRITTEN, "claude.entry.agents", detail)
    joined = sorted(entry.keys() & JOINED)
    if entry.get("strict") is False and joined:
        del entry["strict"]
        detail = (
            f"Claude refuses 'strict: false' in an entry that has {', '.join(joined)} beside a "
            "plugin.json, and without the key it joins the two"
        )
        build.note(plugin.name, Code.DROPPED, "claude.entry.strict", detail)


def _new_manifest(
    build: Builder, plugin: Plugin, registration: JsonObject, entry: JsonObject
) -> JsonObject:
    """A `plugin.json` for a plugin whose entry was its manifest, with what an entry cannot add."""
    moved = {key: entry.pop(key) for key in sorted(entry.keys() & NOT_JOINED.keys())}
    detail = "Written because only this file can keep Claude from an agent without a tool"
    if moved:
        reasons = "; ".join(_why_moved(key, value, NOT_JOINED[key]) for key, value in moved.items())
        detail += f". It gets these fields of the entry: {reasons}"
    build.note(plugin.name, Code.DERIVED, MANIFEST, detail)
    return {**_shared_fields(build, plugin, entry), **moved, **registration}


def _why_moved(key: str, value: Json, evidence: DefaultServers | Unapplied) -> str:
    match evidence:
        case DefaultServers():
            forms = servers(value)
            if not forms:
                return f"{key!r}, which names no server"
            return f"{key!r}, because {', and '.join(_listed(form, evidence) for form in forms)}"
        case Unapplied(value=says):
            return f"{key!r}, because the documentation of Claude {says}"


def _listed(form: Servers, default: DefaultServers) -> str:
    """What was measured for servers of this form in an entry."""
    details = "beside a plugin.json 'claude plugin details' of Claude Code 2.1.358 lists"
    match form:
        case Servers.INLINE:
            return (
                f"{details} an inline server of the entry only if the plugin has no {default.value}"
            )
        case Servers.FILE:
            return f"{details} no server of a file that the entry names"
        case Servers.REFUSED:
            return "Claude Code 2.1.358 installs no plugin whose entry has this value"


def _note_names(build: Builder, plugin: Plugin, agents: AgentList) -> None:
    """Report each agent in a subfolder, whose name on Claude has the folders only after a scan."""
    for path in agents.paths:
        folders = path.split("/")[1:-1]
        if path.startswith(CLAUDE_AGENTS + "/") and folders:
            detail = (
                f"Claude names a listed agent without its folders, so the name of this one loses "
                f"{':'.join(folders) + ':'!r}"
            )
            build.note(plugin.name, Code.REWRITTEN, path, detail)


def _unregistered(
    build: Builder,
    plugin: Plugin,
    skills: SkillsScan,
    payload: Payload,
    hooks: str | None,
) -> None:
    """Report components that Claude does not register. `hooks` says why it loads no hook file."""
    for component in plugin.components:
        if skills.unread and isinstance(component, Skill):
            continue
        reason = _unregistered_reason(component, payload, hooks)
        if reason is not None:
            build.note(plugin.name, Code.REFERENCE_ONLY, component.path, reason)


def _unregistered_reason(component: Component, payload: Payload, hooks: str | None) -> str | None:
    """Why Claude does not register this component, or None if it does."""
    path = component.path
    match component:
        case Skill():
            at = component_at(CLAUDE.name, component.kind, path + "/SKILL.md", Named())
            registered = at == path and path.endswith("/" + component.name)
        case Agent():
            registered = payload.agents[path] is Fate.REGISTERED
        case Command():
            registered = component_at(CLAUDE.name, component.kind, path, Named()) == path
        case Hooks() | HookBindings():
            return hooks
        case Mcp():
            registered = True
        case Instruction():
            return "Claude plugins do not register INSTRUCTION components"
    return None if registered else f"Claude does not discover a {component.kind.value} at this path"
