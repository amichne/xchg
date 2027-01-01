"""Claude Code plugin marketplaces: `.claude-plugin/marketplace.json` plus plugin bundles.

Discovery follows Claude Code's default layout: `skills/<name>/SKILL.md`,
`agents/*.md`, `commands/**/*.md`, `hooks/hooks.json`, and `.mcp.json`. Custom
component paths other than `hooks` and `mcpServers` stay in the manifest
extension: a Claude-to-Claude projection keeps them, others report them dropped.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from xchg import agenttools
from xchg.discovery import (
    CLAUDE_HOOKS,
    CLAUDE_MCP,
    CLAUDE_SKILLS,
    Named,
    component_at,
    found,
    scans_for_agents,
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
from xchg.withheld import Fate

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.paths import Root

CATALOG = CLAUDE.layout.catalog
MANIFEST = ".claude-plugin/plugin.json"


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
        named = _named(manifest)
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
        payload = build.unpack(market, plugin, root, Named(skills=skills.directory))
        files = payload.files
        stored = tuple(files)
        hooks = self._hooks(build, plugin, payload, entry)
        registration = self._registration(plugin, hooks.paths)
        _unregistered(build, plugin, skills, payload)
        build.unlist_agents(plugin, payload, "manifest", hooks.manifest)
        build.unlist_agents(plugin, payload, "entry", entry)
        for key, file in files.items():
            build.put(place, key, file)

        manifest: JsonObject = {}
        if CLAUDE.name in plugin.extensions and _manifestless(plugin):
            entry.update(registration)
        else:
            manifest.update(manifest_fields(plugin))
            manifest.update(registration)
            manifest.update(without(hooks.manifest, set(manifest)))
            build.put_json(place, MANIFEST, manifest)
        for written in (manifest, without(entry, {"source"})):
            build.require_unnamed(plugin, payload, written)
        build.report_found(plugin, stored, _named(manifest))
        return entry

    def _registration(self, plugin: Plugin, hooks: tuple[str, ...]) -> JsonObject:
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


def _named(manifest: JsonObject) -> Named:
    """What a manifest changes about where Claude looks."""
    mcp = manifest.get("mcpServers")
    return Named(mcp=relative(mcp) if isinstance(mcp, str) else None)


def _unregistered(build: Builder, plugin: Plugin, skills: SkillsScan, payload: Payload) -> None:
    """Report components outside Claude's default discovery locations."""
    for component in plugin.components:
        if skills.unread and isinstance(component, Skill):
            continue
        if payload.withheld.get(component.path) is Fate.REMOVED and isinstance(component, Agent):
            continue
        reason = _unregistered_reason(component)
        if reason is not None:
            build.note(plugin.name, Code.REFERENCE_ONLY, component.path, reason)


def _unregistered_reason(component: Component) -> str | None:
    """Why Claude's default layout does not register this component, or None if it does."""
    path = component.path
    match component:
        case Skill():
            at = component_at(CLAUDE.name, component.kind, path + "/SKILL.md", Named())
            registered = at == path and path.endswith("/" + component.name)
        case Agent():
            registered = scans_for_agents(CLAUDE.name, path)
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
