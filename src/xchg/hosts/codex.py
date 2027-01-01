"""Codex plugin marketplaces: `.agents/plugins/marketplace.json` plus `.codex-plugin` bundles.

The shapes follow the Codex output that Slopsentral publishes today. Codex
registers skills, hook files, and an MCP file through the plugin manifest;
other component kinds are copied as reference material.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, assert_never

from xchg.discovery import Named, with_manifest
from xchg.findings import Code
from xchg.hosts.base import (
    CODEX,
    Builder,
    Convention,
    HooksNamed,
    InPlace,
    Projection,
    SkillsScan,
    common,
    default_hooks,
    hooks_named,
    kept_keys,
    locked,
    manifest_fields,
    mark_default,
    modeled,
    plugin_from,
    redundant_fields,
    section,
    skills_in,
    title,
)
from xchg.ir import (
    Agent,
    Command,
    Component,
    Hooks,
    Instruction,
    LocalSource,
    Marketplace,
    Mcp,
    Plugin,
    RemoteSource,
    Skill,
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
    texts,
    without,
)
from xchg.paths import read_required, read_tree, relative

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.paths import Root

CATALOG = CODEX.layout.catalog
MANIFEST = ".codex-plugin/plugin.json"
SHORT_DESCRIPTION = 72
DEFAULT_CATEGORY = "Productivity"


class Codex:
    @property
    def convention(self) -> Convention:
        return CODEX

    def ingest(self, root: Root) -> Marketplace:
        raw = obj(load(read_required(root, CATALOG), CATALOG), CATALOG)
        extras = without(raw, {"name", "plugins"})
        market = Marketplace(
            origin=CODEX.name,
            name=identity(raw.get("name"), CATALOG + ".name"),
            extensions={"codex": {"marketplace": extras}} if extras else {},
            plugins=unique(
                tuple(
                    self._plugin(root, obj(entry, f"{CATALOG}.plugins[{i}]"))
                    for i, entry in enumerate(array(raw.get("plugins"), CATALOG + ".plugins"))
                )
            ),
        )
        return locked(root, CODEX, market)

    def _plugin(self, root: Root, entry: JsonObject) -> Plugin:
        name = identity(entry.get("name"), "plugin entry name")
        source = obj(entry.get("source"), f"{name}.source")
        if source.get("source") != "local":
            kept = kept_keys(CODEX, entry)  # the spec holds the whole source object
            return plugin_from(
                name, RemoteSource(CODEX.name, source), common(entry), (), {"codex": kept}
            )
        extension = kept_keys(CODEX, entry, source)
        path = relative(text(source.get("path"), f"{name}.source.path"))
        files = read_tree(root, path)
        manifest = obj(
            load(read_required(root, path + "/" + MANIFEST), f"{path}/{MANIFEST}"), MANIFEST
        )
        if manifest.get("name") != name:
            raise Rejected("NAME_MISMATCH", f"{name}: plugin.json names another plugin")
        shared = common(manifest)
        consumed = {"name", *shared.consumed}
        components: list[Component] = []
        if isinstance(manifest.get("skills"), str):
            directory = relative(str(manifest["skills"]))
            skills = skills_in(files, Named(skills=directory), CODEX, name)
            if modeled(skills, directory, CODEX):
                consumed.add("skills")
            components += skills
        by_default = default_hooks(files, CODEX, manifest, name)
        if by_default:
            mark_default(extension, CODEX, manifest)
        components += [Hooks(_stem(path), path) for path in by_default]
        hooks = manifest.get("hooks")
        if hooks is not None:
            consumed.add("hooks")
            for hook in (hooks,) if isinstance(hooks, str) else texts(hooks, f"{name}.hooks"):
                hook_path = relative(hook)
                components.append(Hooks(_stem(hook_path), hook_path))
        if isinstance(manifest.get("mcpServers"), str):
            consumed.add("mcpServers")
            components.append(Mcp("mcp", relative(str(manifest["mcpServers"]))))
        manifest_extras = without(manifest, consumed)
        if manifest_extras:
            extension["manifest"] = manifest_extras
        return plugin_from(
            name,
            LocalSource(path),
            shared,
            tuple(components),
            {"codex": extension} if extension else {},
        )

    def project(self, market: Marketplace, root: Path) -> Projection:
        build = Builder(CODEX, market)
        catalog: JsonObject = {"name": market.name}
        extras = section(market.extensions, "codex", "marketplace")
        if extras is not None:
            catalog.update(without(extras, {"name", "plugins"}))
        else:
            catalog["interface"] = {"displayName": title(market.name)}
            build.note("", Code.DERIVED, "interface.displayName", "Title-cased marketplace name")
        for field, value in (("owner", market.owner), ("description", market.description)):
            if value is not None:
                build.note("", Code.DROPPED, field, "Codex marketplaces have no such field")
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
        entry_extras = build.held_entry(plugin)
        if isinstance(plugin.source, RemoteSource):
            if plugin.source.host != CODEX.name:
                build.note(
                    plugin.name,
                    Code.OMITTED,
                    "source",
                    f"A {plugin.source.host} remote source has no Codex equivalent",
                )
                return None
            return {"name": plugin.name, "source": plugin.source.spec, **(entry_extras or {})}

        place = build.places[plugin.name]
        source: JsonObject = {"source": "local", "path": "./" + place.path}
        source.update(build.held_source(plugin))
        entry: JsonObject = {"name": plugin.name, "source": source}
        if entry_extras is not None:
            entry.update(entry_extras)
        else:
            entry["policy"] = {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}
            entry["category"] = DEFAULT_CATEGORY
            build.note(plugin.name, Code.DERIVED, "entry.policy", "Codex default policy")
            build.note(plugin.name, Code.DERIVED, "entry.category", DEFAULT_CATEGORY)

        skills = build.skills_scan(market, plugin)
        payload = build.unpack(market, plugin, root, Named(skills=skills.directory))
        files = payload.files
        hooks = build.register_hooks(plugin, payload, InPlace.IN_PLACE, entry)
        for key, file in files.items():
            build.put(place, key, file)
        manifest = manifest_fields(plugin)
        manifest.update(self._registration(build, plugin, skills, hooks.paths))
        manifest.update(without(hooks.manifest, set(manifest)))
        if "interface" not in manifest:
            manifest["interface"] = _interface(market, plugin, manifest, entry)
            build.note(plugin.name, Code.DERIVED, "manifest.interface", "From shared metadata")
        build.put_json(place, MANIFEST, manifest)
        build.report_found(plugin, files, with_manifest(Named(), CODEX.name, manifest), hooks)
        return entry

    def _registration(
        self, build: Builder, plugin: Plugin, skills: SkillsScan, hooks: tuple[str, ...]
    ) -> JsonObject:
        """Manifest fields for each registered path. `hooks` are the hook files that were kept."""
        result: JsonObject = {}
        chosen = skills.directory
        if chosen is not None and not skills.kept:
            result["skills"] = "./" + chosen + "/"
        for skill in () if skills.unread else plugin.of(Skill):
            if chosen is None or skill.path != chosen + "/" + skill.name:
                build.note(
                    plugin.name,
                    Code.REFERENCE_ONLY,
                    skill.path,
                    "Codex registers one skills directory per plugin",
                )
        if hooks_named(plugin, CODEX) is HooksNamed.STATED and hooks:
            result["hooks"] = ["./" + path for path in hooks]
        mcp = plugin.of(Mcp)
        if len(mcp) > 1:
            raise Rejected("INVALID_SHAPE", f"{plugin.name}: Codex accepts one MCP file")
        if mcp:
            result["mcpServers"] = "./" + mcp[0].path
        for component in plugin.components:
            reason = _unregistered_reason(component)
            if reason is not None:
                build.note(plugin.name, Code.REFERENCE_ONLY, component.path, reason)
        return result


def _stem(path: str) -> str:
    return path.rsplit("/", 1)[-1].removesuffix(".json")


def _unregistered_reason(component: Component) -> str | None:
    """Why Codex never registers this kind, or None for a kind that the manifest can name."""
    match component:
        case Skill() | Hooks() | Mcp():
            return None
        case Agent() | Command() | Instruction():
            return f"Codex plugins do not register {component.kind.value} components"
    assert_never(component)


def _interface(
    market: Marketplace, plugin: Plugin, manifest: JsonObject, entry: JsonObject
) -> JsonObject:
    developer = plugin.author or market.owner
    category = entry.get("category")
    result: JsonObject = {"displayName": title(plugin.name)}
    if plugin.description is not None:
        short = plugin.description
        if len(short) > SHORT_DESCRIPTION:
            short = short[: SHORT_DESCRIPTION - 3].rstrip() + "..."
        result["shortDescription"] = short
        result["longDescription"] = plugin.description
    if developer is not None:
        result["developerName"] = person_json(developer)["name"]
    result["category"] = category if isinstance(category, str) else DEFAULT_CATEGORY
    writes = "skills" in manifest or "hooks" in manifest
    result["capabilities"] = ["Interactive", "Write"] if writes else ["Interactive"]
    if plugin.homepage is not None:
        result["websiteURL"] = plugin.homepage
    return result
