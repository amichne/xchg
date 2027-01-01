"""GitHub Copilot CLI plugin marketplaces: `.github/plugin/marketplace.json` plus plugin bundles.

The shapes follow the Copilot output that Slopsentral publishes today and are not
verified against a native Copilot host. A plugin keeps `plugin.json` at its root and
registers one skills directory, one agents directory, and one `hooks.json` in
Copilot's hook format. MCP files and commands are copied as reference material.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, assert_never

from xchg import agenttools
from xchg.discovery import (
    COPILOT_AGENT_PLUGINS_HOOKS,
    COPILOT_HOOKS,
    CopilotManifest,
    FixedHooks,
    Named,
    component_at,
    copilot_manifest,
    copilot_portable,
    copilot_preferred,
    found,
    with_manifest,
)
from xchg.findings import Code
from xchg.hosts.base import (
    COPILOT,
    Builder,
    Convention,
    HooksNamed,
    InPlace,
    OneDocument,
    Payload,
    Projection,
    RegisteredHooks,
    SkillsScan,
    agent_at,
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
from xchg.paths import File, read_required, read_tree, relative

if TYPE_CHECKING:
    from collections.abc import Container, Mapping
    from pathlib import Path

    from xchg.hosts.base import Place
    from xchg.paths import Root

CATALOG = COPILOT.layout.catalog
MANIFEST = "plugin.json"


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
        _supported(name, manifest)
        _read_first(name, files, manifest)
        _no_portable(name, files, manifest)
        by_default = default_hooks(files, COPILOT, manifest, name)
        if by_default:
            _ranked(name, entry, by_default[0])
            mark_default(extension, COPILOT, manifest)
        components += [Hooks(_stem(path), path) for path in by_default]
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
        named = Named(skills=skills.directory, agents=_agents_directory(plugin))
        payload = build.unpack(market, plugin, root, named)
        files = payload.files
        stored = tuple(files)
        registration = self._registration(build, plugin, skills)
        hooks = self._hooks(build, market, plugin, payload, entry)
        _nameable(plugin, hooks)
        match hooks_named(plugin, COPILOT):
            case HooksNamed.STATED:
                for path in hooks.paths:
                    registration["hooks"] = "./" + path
            case HooksNamed.DEFAULT:
                for path in hooks.paths:
                    _ranked(plugin.name, entry, path)
        for key, file in files.items():
            build.put(place, key, file)
        manifest = manifest_fields(plugin)
        manifest.update(registration)
        manifest.update(without(hooks.manifest, set(manifest)))
        _read_first(plugin.name, files, manifest)
        _no_portable(plugin.name, files, manifest)
        _names_a_file(plugin.name, files, manifest)
        build.put_json(place, MANIFEST, manifest)
        named = Named(
            skills=skills.directory,
            agents=_directory(manifest, "agents"),
        )
        named = with_manifest(named, COPILOT.name, manifest)
        build.report_found(plugin, stored, named, hooks)
        return entry

    def _registration(self, build: Builder, plugin: Plugin, skills: SkillsScan) -> JsonObject:
        """Manifest fields for each registered directory."""
        result = self._directories(build, plugin, skills)
        for component in plugin.components:
            reason = _unregistered_reason(component)
            if reason is not None:
                build.note(plugin.name, Code.REFERENCE_ONLY, component.path, reason)
        return result

    def _directories(self, build: Builder, plugin: Plugin, skills: SkillsScan) -> JsonObject:
        """Register one skills and one agents directory; other members are reference-only."""
        result: JsonObject = {}
        agents = _agents_directory(plugin)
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
        return result

    def _hooks(
        self,
        build: Builder,
        market: Marketplace,
        plugin: Plugin,
        payload: Payload,
        entry: JsonObject,
    ) -> RegisteredHooks:
        """The hook file that Copilot registers, if any. Foreign hook files become hooks.json."""
        hooks = plugin.of(Hooks)
        if market.origin == COPILOT.name and len(hooks) > 1:
            raise Rejected("INVALID_SHAPE", f"{plugin.name}: Copilot accepts one hooks file")
        if market.origin == COPILOT.name or not hooks:
            return build.register_hooks(plugin, payload, InPlace.IN_PLACE, entry)
        if COPILOT_HOOKS in payload.files:
            raise Rejected("OUTPUT_CONFLICT", f"{plugin.name}: {COPILOT_HOOKS} is not a hook file")
        files = len({component.path for component in hooks})
        detail = f"Translated {files} hook file(s) to Copilot's single hooks document"
        return build.register_hooks(plugin, payload, OneDocument(COPILOT_HOOKS, detail), entry)


def _supported(plugin: str, manifest: JsonObject) -> None:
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


def _read_first(plugin: str, files: Container[str], manifest: JsonObject) -> None:
    """Reject a plugin in which Copilot reads another manifest than the one at the root."""
    preferred = copilot_preferred(files, manifest)
    if preferred is not None:
        raise Rejected(
            "UNSUPPORTED_MANIFEST",
            f"{plugin}: copilot reads {preferred} before a legacy {MANIFEST} at the root, so "
            f"{preferred} says what copilot loads, and xchg reads only the one at the root",
        )


def _no_portable(plugin: str, files: Container[str], manifest: JsonObject) -> None:
    """Reject a hook file that Copilot can load in a form that xchg does not model."""
    path = copilot_portable(files, manifest)
    if path is not None:
        raise Rejected(
            "UNSUPPORTED_HOOKS",
            f"{plugin}: with an Agent Plugins 1.1.0 manifest, copilot also loads a {path} at the root "
            "in the portable form, which xchg does not model",
        )


def _names_a_file(plugin: str, files: Mapping[str, File], manifest: JsonObject) -> None:
    """Reject a `hooks` path of a legacy manifest without a file, beside a default hook file.

    Copilot then loads the default file, so such a value does not replace it.
    """
    value = manifest.get("hooks")
    legacy = copilot_manifest(manifest) is CopilotManifest.LEGACY
    absent = legacy and isinstance(value, str) and relative(value) not in files
    if absent and found(files, COPILOT.name, Kind.HOOKS, Named()):
        raise Rejected(
            "INVALID_EXTENSION",
            f"{plugin}: extensions.copilot.manifest.hooks names {value!r}, where the output has no "
            "file, and Copilot CLI 1.0.129 then loads the default hook file",
        )


def _ranked(plugin: str, entry: JsonObject, path: str) -> None:
    """Reject a hook file that Copilot loads by default when the catalog entry has hooks too."""
    if "hooks" in entry:
        raise Rejected(
            "UNDECIDABLE_HOOKS",
            f"{plugin}: the page of copilot documents a 'hooks' value in the catalog entry, and xchg "
            f"does not model one beside {path}; Copilot CLI 1.0.129 ignored the value",
        )


def _nameable(plugin: Plugin, hooks: RegisteredHooks) -> None:
    """Reject hooks that the manifest in the IR cannot make Copilot load."""
    _supported(plugin.name, hooks.manifest)
    named = with_manifest(Named(), COPILOT.name, hooks.manifest)
    for path in hooks.paths:
        loads = component_at(COPILOT.name, Kind.HOOKS, path, named) == path
        if isinstance(named.hooks, FixedHooks) and not loads:
            raise Rejected(
                "UNSUPPORTED_MANIFEST",
                f"{plugin.name}: an Agent Plugins manifest of copilot cannot name {path}, and "
                "copilot loads the hooks that xchg can write only from "
                f"{COPILOT_AGENT_PLUGINS_HOOKS}",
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


def _agents_directory(plugin: Plugin) -> str | None:
    """The one directory of agents that the manifest registers for the components."""
    return shared_directory(plugin.of(Agent), "agents")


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
    components: list[Component] = [
        *skills,
        *(agent_at(files, _agent_name(key), key, agenttools.COPILOT, plugin) for key in agents),
    ]
    hooks = manifest.get("hooks")
    if isinstance(hooks, str) and copilot_manifest(manifest) is CopilotManifest.LEGACY:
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
