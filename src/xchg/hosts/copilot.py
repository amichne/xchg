"""GitHub Copilot CLI plugin marketplaces: `.github/plugin/marketplace.json` plus plugin bundles.

The shapes follow the Copilot output that Slopsentral publishes today and are not
verified against a native Copilot host. A plugin keeps `plugin.json` at its root and
registers one skills directory, one agents directory, and one `hooks.json` in
Copilot's hook format. MCP files and commands are copied as reference material.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, assert_never

from xchg import hookformat
from xchg.discovery import Named, found
from xchg.findings import Code
from xchg.hookformat import Format
from xchg.hosts.base import (
    CONVENTIONS,
    COPILOT,
    Builder,
    Convention,
    HookRoute,
    NoRoute,
    Projection,
    SkillsScan,
    common,
    component_file,
    hook_route,
    kept_keys,
    locked,
    manifest_fields,
    modeled,
    plugin_from,
    redundant_fields,
    section,
    shared_directory,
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
from xchg.paths import File, read_required, read_tree, relative, utf8

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Place
    from xchg.paths import Root

CATALOG = COPILOT.layout.catalog
MANIFEST = "plugin.json"
HOOKS = "hooks.json"
MODEL_LINE = re.compile(r"(?m)^model\s*:.*\n")


class Copilot:
    @property
    def convention(self) -> Convention:
        return COPILOT

    def ingest(self, root: Root) -> Marketplace:
        raw = obj(load(read_required(root, CATALOG), CATALOG), CATALOG)
        metadata = raw.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        description = raw.get("description", metadata.get("description"))
        plugin_root = metadata.get("pluginRoot")
        extras = without(raw, {"name", "owner", "plugins"})
        market = Marketplace(
            origin=COPILOT.name,
            name=identity(raw.get("name"), CATALOG + ".name"),
            owner=None if raw.get("owner") is None else person(raw.get("owner"), "owner"),
            description=description if isinstance(description, str) and description else None,
            extensions={"copilot": {"marketplace": extras}} if extras else {},
            plugins=unique(
                tuple(
                    self._plugin(
                        root,
                        obj(entry, f"{CATALOG}.plugins[{i}]"),
                        plugin_root if isinstance(plugin_root, str) else None,
                    )
                    for i, entry in enumerate(array(raw.get("plugins"), CATALOG + ".plugins"))
                )
            ),
        )
        return locked(root, COPILOT, market)

    def _plugin(self, root: Root, entry: JsonObject, plugin_root: str | None) -> Plugin:
        name = identity(entry.get("name"), "plugin entry name")
        extension = kept_keys(COPILOT, entry)
        source = entry.get("source")
        if isinstance(source, dict):
            return plugin_from(
                name, RemoteSource(COPILOT.name, source), common(entry), (), {"copilot": extension}
            )
        spec = text(source, f"{name}.source")
        if not spec.startswith("./"):
            if plugin_root is None:
                raise Rejected("UNSUPPORTED_SOURCE", f"{name}: bare source needs pluginRoot")
            spec = plugin_root.rstrip("/") + "/" + spec
        path = relative(spec)
        files = read_tree(root, path)
        manifest = obj(
            load(read_required(root, path + "/" + MANIFEST), f"{path}/{MANIFEST}"), MANIFEST
        )
        if manifest.get("name") != name:
            raise Rejected("NAME_MISMATCH", f"{name}: plugin.json names another plugin")
        shared = common(manifest)
        consumed = {"name", *shared.consumed}
        components = _components(name, files, manifest, consumed)
        manifest_extras = without(manifest, consumed)
        if manifest_extras:
            extension["manifest"] = manifest_extras
        return plugin_from(
            name,
            LocalSource(path),
            shared,
            tuple(components),
            {"copilot": extension} if extension else {},
        )

    def project(self, market: Marketplace, root: Path) -> Projection:
        build = Builder(COPILOT, market)
        owner = market.owner
        if owner is None:
            owner = Person(market.name)
            build.note("", Code.DERIVED, "owner", "Copilot catalogs name an owner; used the name")
        catalog: JsonObject = {"name": market.name, "owner": person_json(owner)}
        extras = section(market.extensions, "copilot", "marketplace")
        if extras is not None:
            catalog.update(without(extras, {"name", "owner", "plugins"}))
        metadata = catalog.get("metadata")
        metadata = dict(metadata) if isinstance(metadata, dict) else {}
        if market.description is not None and "description" not in catalog:
            _ = metadata.setdefault("description", market.description)
        if market.origin != COPILOT.name:
            metadata["pluginRoot"] = COPILOT.layout.tree(market.name)
        if metadata:
            catalog["metadata"] = metadata
        plugin_root = metadata.get("pluginRoot")
        plugin_root = plugin_root if isinstance(plugin_root, str) else None
        build.dropped("", market.extensions, {})
        entries: list[Json] = []
        for plugin in market.plugins:
            entry = self._project_plugin(build, plugin, root, plugin_root)
            if entry is not None:
                entries.append(entry)
        catalog["plugins"] = entries
        build.json(CATALOG, catalog)
        return build.done()

    def _project_plugin(
        self, build: Builder, plugin: Plugin, root: Path, plugin_root: str | None
    ) -> JsonObject | None:
        market = build.market
        build.dropped(plugin.name, plugin.extensions, redundant_fields(plugin))
        entry_extras = build.held_entry(plugin)
        if isinstance(plugin.source, RemoteSource):
            if plugin.source.host != COPILOT.name:
                build.note(
                    plugin.name,
                    Code.OMITTED,
                    "source",
                    f"A {plugin.source.host} remote source has no Copilot equivalent",
                )
                return None
            return {"name": plugin.name, "source": plugin.source.spec, **(entry_extras or {})}

        place = build.places[plugin.name]
        entry: JsonObject = {"name": plugin.name, "source": _spelled(place, plugin_root)}
        if entry_extras is not None:
            entry.update(entry_extras)
        else:
            entry.update(without(manifest_fields(plugin), {"name"}))

        skills = build.skills_scan(market, plugin)
        files = build.payload(market, plugin, root, scanned=skills.directory)
        stored = tuple(files)
        registration = self._registration(build, market, plugin, files, skills)
        for key, file in files.items():
            build.put(place, key, file)
        manifest = manifest_fields(plugin)
        manifest.update(registration)
        manifest_extras = section(plugin.extensions, "copilot", "manifest")
        if manifest_extras is not None:
            manifest.update(without(manifest_extras, set(manifest)))
        build.put_json(place, MANIFEST, manifest)
        build.report_found(plugin, stored, Named(agents=_directory(manifest, "agents")))
        return entry

    def _registration(
        self,
        build: Builder,
        market: Marketplace,
        plugin: Plugin,
        files: dict[str, File],
        skills: SkillsScan,
    ) -> JsonObject:
        """Manifest fields for each registered directory; may write hooks.json and agents."""
        result = self._directories(build, market, plugin, files, skills)
        for path in self._hooks(build, market, plugin, files):
            result["hooks"] = "./" + path
        for component in plugin.components:
            reason = _unregistered_reason(component)
            if reason is not None:
                build.note(plugin.name, Code.REFERENCE_ONLY, component.path, reason)
        return result

    def _directories(
        self,
        build: Builder,
        market: Marketplace,
        plugin: Plugin,
        files: dict[str, File],
        skills: SkillsScan,
    ) -> JsonObject:
        """Register one skills and one agents directory; other members are reference-only."""
        result: JsonObject = {}
        agents = shared_directory(plugin.of(Agent), "agents")
        for kind, field, chosen in ((Skill, "skills", skills.directory), (Agent, "agents", agents)):
            members = () if kind is Skill and skills.unread else plugin.of(kind)
            if chosen is not None and not (kind is Skill and skills.kept):
                result[field] = "./" + chosen
            for component in members:
                if chosen is None or component.path.rpartition("/")[0] != chosen:
                    build.note(
                        plugin.name,
                        Code.REFERENCE_ONLY,
                        component.path,
                        f"Copilot registers one {field} directory per plugin",
                    )
                elif isinstance(component, Agent) and market.origin != COPILOT.name:
                    self._strip_model(build, plugin, component, files)
        return result

    def _hooks(
        self, build: Builder, market: Marketplace, plugin: Plugin, files: dict[str, File]
    ) -> tuple[str, ...]:
        """The hook file that Copilot registers, if any. Foreign hook files become hooks.json."""
        hooks = plugin.of(Hooks)
        if not hooks:
            return ()
        if market.origin == COPILOT.name:
            first, *rest = hooks
            if rest:
                raise Rejected("INVALID_SHAPE", f"{plugin.name}: Copilot accepts one hooks file")
            return (first.path,)
        if HOOKS in files:
            raise Rejected("OUTPUT_CONFLICT", f"{plugin.name}: {HOOKS} is not a hook file")
        origin = CONVENTIONS[market.origin]
        detail = f"Translated {len(hooks)} hook file(s) to Copilot's single hooks document"
        match hook_route(origin, COPILOT):
            case HookRoute() as route:
                return build.hooks_in_one(plugin, route, files, HOOKS, detail)
            case NoRoute():
                commands = [
                    c for h in hooks for c in build.hook_commands(plugin, h, files, origin.hooks)
                ]
                files[HOOKS] = File(hookformat.write(commands, Format.COPILOT), 0o644)
                build.note(plugin.name, Code.REWRITTEN, HOOKS, detail)
                return (HOOKS,)

    def _strip_model(
        self, build: Builder, plugin: Plugin, agent: Agent, files: dict[str, File]
    ) -> None:
        file = component_file(files, agent, plugin.name)
        document = utf8(file.data, f"{plugin.name}: {agent.path}")
        if not document.startswith("---\n"):
            return
        end = document.find("\n---", 4)
        if end < 0:
            return
        header = document[: end + 1]
        stripped = MODEL_LINE.sub("", header)
        if stripped != header:
            files[agent.path] = File((stripped + document[end + 1 :]).encode(), file.mode)
            build.note(
                plugin.name,
                Code.REWRITTEN,
                agent.path,
                "Removed the model field; its value names another host's models",
            )


def _spelled(place: Place, plugin_root: str | None) -> str:
    """A catalog's `source`: bare below `pluginRoot`, or else relative to the marketplace."""
    if plugin_root is not None:
        prefix = plugin_root.removeprefix("./").rstrip("/") + "/"
        if place.path.startswith(prefix):
            return place.path.removeprefix(prefix)
    return "./" + place.path


def _unregistered_reason(component: Component) -> str | None:
    """Why Copilot never registers this kind, or None for a kind that the manifest can name."""
    match component:
        case Skill() | Agent() | Hooks():
            return None
        case Command() | Mcp() | Instruction():
            return f"Copilot plugins here do not register {component.kind.value} components"
    assert_never(component)


def _directory(manifest: JsonObject, field: str) -> str | None:
    """The directory that a manifest field tells Copilot to scan."""
    value = manifest.get(field)
    return relative(value) if isinstance(value, str) else None


def _components(
    plugin: str, files: dict[str, File], manifest: JsonObject, consumed: set[str]
) -> list[Component]:
    """Discover registered components; record each manifest field that names one."""
    named = Named(skills=_directory(manifest, "skills"), agents=_directory(manifest, "agents"))
    skills = skills_in(files, named, COPILOT, plugin)
    if named.skills is not None and modeled(skills, named.skills, COPILOT):
        consumed.add("skills")
    if named.agents is not None:
        consumed.add("agents")
    agents = found(files, COPILOT.name, Kind.AGENT, named)
    components: list[Component] = [*skills, *(Agent(_agent_name(key), key) for key in agents)]
    hooks = manifest.get("hooks")
    if isinstance(hooks, str):
        consumed.add("hooks")
        path = relative(hooks)
        components.append(Hooks(_stem(path), path))
    return components


def _stem(path: str) -> str:
    return path.rsplit("/", 1)[-1].removesuffix(".json")


def _agent_name(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return (
        base.removesuffix(".agent.md") if base.endswith(".agent.md") else base.removesuffix(".md")
    )
