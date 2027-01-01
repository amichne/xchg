"""Claude Code plugin marketplaces: `.claude-plugin/marketplace.json` plus plugin bundles.

Discovery follows Claude Code's default layout: `skills/<name>/SKILL.md`,
`agents/*.md`, `commands/**/*.md`, `hooks/hooks.json`, and `.mcp.json`. Custom
component paths other than `hooks` and `mcpServers` stay in the manifest
extension: a Claude-to-Claude projection keeps them, others report them dropped.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from xchg import agentlist, agenttools
from xchg.agentlist import AGENTS, AgentList, Fate
from xchg.discovery import (
    CLAUDE_AGENTS,
    CLAUDE_HOOKS,
    CLAUDE_MCP,
    CLAUDE_SKILLS,
    Named,
    component_at,
    found,
)
from xchg.findings import Code
from xchg.hosts.base import (
    CLAUDE,
    Builder,
    Convention,
    InPlace,
    OneDocument,
    Payload,
    Projection,
    RegisteredHooks,
    SkillsScan,
    agent_at,
    common,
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
from xchg.paths import read_optional, read_required, read_tree, relative

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from xchg.paths import File, Root

CATALOG = CLAUDE.layout.catalog
MANIFEST = ".claude-plugin/plugin.json"
JOINED = frozenset({"agents", "commands", "hooks", "outputStyles", "skills", "themes"})
"""The fields of an entry that Claude joins to a `plugin.json`. Its `strict` is about these only."""


class DefaultServers(Enum):
    """The default file of a field that names servers. `Servers` says what was measured with it.

    The vendor says that such a field of an entry does not apply beside a `plugin.json`.
    """

    MCP = CLAUDE_MCP
    LSP = ".lsp.json"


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


class DefaultHooks(Enum):
    """What Claude does with `hooks/hooks.json` of a plugin whose catalog entry is its manifest."""

    ABSENT = "ABSENT"
    LOADED = "LOADED"
    HIDDEN = "HIDDEN"
    """The hooks of the entry replace the file. Beside a `plugin.json` they do not."""


def default_hooks(files: Mapping[str, File], entry: JsonObject) -> DefaultHooks:
    """Measured with Claude Code 2.1.358: only an object that names an event hides the file."""
    if CLAUDE_HOOKS not in files:
        return DefaultHooks.ABSENT
    hooks = entry.get("hooks")
    return DefaultHooks.HIDDEN if isinstance(hooks, dict) and hooks else DefaultHooks.LOADED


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
        market = Marketplace(
            origin=CLAUDE.name,
            name=identity(raw.get("name"), CATALOG + ".name"),
            owner=None if raw.get("owner") is None else person(raw.get("owner"), "owner"),
            description=description if isinstance(description, str) and description else None,
            extensions={"claude": {"marketplace": extras}} if extras else {},
            plugins=unique(
                tuple(
                    self._plugin(
                        root,
                        obj(entry, f"{CATALOG}.plugins[{i}]"),
                        plugin_root if isinstance(plugin_root, str) else None,
                    )
                    for i, entry in enumerate(entries)
                )
            ),
        )
        return locked(root, CLAUDE, market)

    def _plugin(self, root: Root, entry: JsonObject, plugin_root: str | None) -> Plugin:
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
            extension["manifestless"] = True
            shared = common(entry)
            manifest: JsonObject = {}
        else:
            manifest = obj(load(data, f"{path}/{MANIFEST}"), MANIFEST)
            if manifest.get("name") != name:
                raise Rejected("NAME_MISMATCH", f"{name}: plugin.json names another plugin")
            shared = common(manifest)
        consumed = {"name", *shared.consumed}
        named = _named(manifest, entry)
        hooks = found(files, CLAUDE.name, Kind.HOOKS, named)
        if isinstance(manifest.get("hooks"), str):
            consumed.add("hooks")
            custom = relative(str(manifest["hooks"]))
            hooks += [] if custom in hooks else [custom]
        mcp = found(files, CLAUDE.name, Kind.MCP, named)
        if named.mcp is not None:
            consumed.add("mcpServers")
            mcp.append(named.mcp)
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
        return plugin_from(
            name,
            LocalSource(path),
            shared,
            tuple(components),
            {"claude": extension} if extension else {},
        )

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
        build.dropped("", market.extensions, {})
        entries: list[Json] = []
        for plugin in market.plugins:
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

        place = build.places[plugin.name]
        skills = build.skills_scan(market, plugin, fixed=CLAUDE_SKILLS)
        manifestless = CLAUDE.name in plugin.extensions and _manifestless(plugin)
        stated = {} if manifestless else section(plugin.extensions, CLAUDE.name, "manifest") or {}
        read = agentlist.read(stated, entry)
        payload = build.unpack(
            market, plugin, root, Named(skills=skills.directory, claude_agents=read)
        )
        files = payload.files
        stored = tuple(files)
        hooks = self._hooks(build, plugin, payload, entry)
        _unregistered(build, plugin, skills, payload)
        for key, file in files.items():
            build.put(place, key, file)

        manifest = _manifest(build, plugin, payload, hooks, entry)
        if manifest:
            build.put_json(place, MANIFEST, manifest)
        build.report_found(plugin, stored, _named(manifest, entry))
        return entry

    def _hooks(
        self, build: Builder, plugin: Plugin, payload: Payload, entry: JsonObject
    ) -> RegisteredHooks:
        """The hook file that Claude registers, if any. Several files become one document."""
        hooks = {component.path for component in plugin.of(Hooks)}
        if len(hooks) <= 1:
            return build.register_hooks(plugin, payload, InPlace.IN_PLACE, entry)
        if CLAUDE_HOOKS in payload.files and CLAUDE_HOOKS not in hooks:
            raise Rejected("OUTPUT_CONFLICT", f"{plugin.name}: {CLAUDE_HOOKS} is not a hook")
        detail = f"Merged {len(hooks)} hook files into Claude's single hooks document"
        return build.register_hooks(plugin, payload, OneDocument(CLAUDE_HOOKS, detail), entry)


def _named(manifest: JsonObject, entry: JsonObject) -> Named:
    """What a manifest and an entry change about where Claude looks."""
    mcp = manifest.get("mcpServers")
    return Named(
        mcp=relative(mcp) if isinstance(mcp, str) else None,
        claude_agents=agentlist.read(manifest, entry),
    )


def _manifest(
    build: Builder, plugin: Plugin, payload: Payload, hooks: RegisteredHooks, entry: JsonObject
) -> JsonObject:
    """The fields of `plugin.json`, or none for a plugin whose entry, changed here, is its manifest."""
    manifestless = CLAUDE.name in plugin.extensions and _manifestless(plugin)
    withheld = sorted(path for path, fate in payload.agents.items() if fate is Fate.WITHHELD)
    registration = _registration(plugin, hooks.paths)
    manifest: JsonObject = {}
    if not manifestless:
        manifest.update(manifest_fields(plugin))
        manifest.update(registration)
        manifest.update(without(hooks.manifest, set(manifest)))
    elif withheld:
        match default_hooks(payload.files, entry):
            case DefaultHooks.ABSENT | DefaultHooks.LOADED:
                manifest.update(_new_manifest(build, plugin, registration, entry))
            case DefaultHooks.HIDDEN:
                raise Rejected(
                    "HIDDEN_HOOKS",
                    f"{plugin.name}: agent {withheld[0]!r} has no tool, so Claude needs a "
                    "plugin.json, and with one 'claude plugin details' of Claude Code 2.1.358 also "
                    f"lists the hooks of {CLAUDE_HOOKS}, which the hooks of the entry hide",
                )
    else:
        entry.update(registration)
    if withheld:
        _list_agents(build, plugin, payload, manifest, entry)
    return manifest


def _registration(plugin: Plugin, hooks: tuple[str, ...]) -> JsonObject:
    """Manifest fields for non-default component paths. `hooks` has at most one path."""
    registration: JsonObject = {}
    for path in hooks:
        if path != CLAUDE_HOOKS:
            registration["hooks"] = "./" + path
    mcp = plugin.of(Mcp)
    if len(mcp) > 1:
        raise Rejected("INVALID_SHAPE", f"{plugin.name}: Claude accepts one MCP file")
    if mcp and mcp[0].path != CLAUDE_MCP:
        registration["mcpServers"] = "./" + mcp[0].path
    return registration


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
    return {**manifest_fields(plugin), **moved, **registration}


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


def _unregistered(build: Builder, plugin: Plugin, skills: SkillsScan, payload: Payload) -> None:
    """Report components that Claude does not register."""
    for component in plugin.components:
        if skills.unread and isinstance(component, Skill):
            continue
        reason = _unregistered_reason(component, payload)
        if reason is not None:
            build.note(plugin.name, Code.REFERENCE_ONLY, component.path, reason)


def _unregistered_reason(component: Component, payload: Payload) -> str | None:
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
        case Hooks() | Mcp():
            registered = True
        case Instruction():
            return "Claude plugins do not register INSTRUCTION components"
    return None if registered else f"Claude does not discover a {component.kind.value} at this path"


def _manifestless(plugin: Plugin) -> bool:
    sections = plugin.extensions.get(CLAUDE.name)
    return isinstance(sections, dict) and sections.get("manifestless") is True
