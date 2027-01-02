"""Codex plugin marketplaces: `.agents/plugins/marketplace.json` plus `.codex-plugin` bundles.

The shapes follow the Codex output that Slopsentral publishes today. Codex
registers skills, hook files, and an MCP file through the plugin manifest;
other component kinds are reference material. An agent becomes the TOML file that
Codex reads in other places, and the rest is copied.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, assert_never

from xchg import agentfile, agenttoml, presentation
from xchg.agentfile import Instructions, NoInstructions
from xchg.discovery import (
    CODEX_HOOKS,
    CODEX_MANIFEST,
    CODEX_MCP,
    CodexDefault,
    CodexEmpty,
    CodexPaths,
    CodexUnmodeled,
    HostName,
    McpPlace,
    Named,
    codex_mcp,
    found,
    started_servers,
    with_manifest,
)
from xchg.findings import Code
from xchg.hosts.base import (
    CODEX,
    Builder,
    Convention,
    HooksNamed,
    InPlace,
    Projection,
    Redundant,
    SkillsScan,
    bind_hooks,
    codex_check_kept_hooks,
    codex_modeled_hooks,
    codex_unmodeled,
    common,
    component_file,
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
    ComposedSource,
    HookBindings,
    Hooks,
    Instruction,
    Kind,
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
    without,
)
from xchg.paths import File, read_required, read_tree, relative, utf8
from xchg.presentation import INTERFACE, INTERFACE_TEXTS, MAX_PROMPTS, in_interface, is_color
from xchg.yamltext import Missing, Text, Unread

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from xchg.paths import Root
    from xchg.presentation import Presentation

CATALOG = CODEX.layout.catalog
MANIFEST = CODEX_MANIFEST
SHORT_DESCRIPTION = 72
DEFAULT_CATEGORY = "Productivity"


class Codex:
    @property
    def convention(self) -> Convention:
        return CODEX

    def ingest(self, root: Root) -> Marketplace:
        raw = obj(load(read_required(root, CATALOG), CATALOG), CATALOG)
        extras = without(raw, {"name", "plugins"})
        name = identity(raw.get("name"), CATALOG + ".name")
        market = Marketplace(
            origin=CODEX.name,
            name=name,
            extensions={"codex": {"marketplace": extras}} if extras else {},
            plugins=unique(
                tuple(
                    self._plugin(root, name, obj(entry, f"{CATALOG}.plugins[{i}]"))
                    for i, entry in enumerate(array(raw.get("plugins"), CATALOG + ".plugins"))
                )
            ),
        )
        return locked(root, CODEX, market)

    def _plugin(self, root: Root, market: str, entry: JsonObject) -> Plugin:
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
        look, interface = _look(entry, manifest.get("interface"))
        shared = replace(common(manifest), presentation=look)
        consumed = {"name", *shared.consumed}
        components: list[Component] = []
        if isinstance(manifest.get("skills"), str):
            directory = relative(str(manifest["skills"]))
            skills = skills_in(files, Named(skills=directory), CODEX, name)
            if modeled(skills, directory, CODEX):
                consumed.add("skills")
            components += skills
        hook_paths = _registered_hooks(name, manifest, files)
        if "hooks" in manifest:
            consumed.add("hooks")
        elif hook_paths:
            mark_default(extension, CODEX, manifest)
        components += [Hooks(_stem(hook), hook) for hook in hook_paths]
        components += _servers(manifest, files, consumed, extension)
        manifest_extras = without(manifest, consumed)
        if "interface" in manifest_extras:
            manifest_extras["interface"] = interface
        if manifest_extras:
            extension["manifest"] = manifest_extras
        plugin = plugin_from(
            name,
            LocalSource(path),
            shared,
            tuple(components),
            {"codex": extension} if extension else {},
        )
        return bind_hooks(market, CODEX, plugin, manifest, files)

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
        build.dropped("", market.extensions, Redundant())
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

        codex_check_kept_hooks(plugin)
        place = build.places[plugin.name]
        source: JsonObject = {"source": "local", "path": "./" + place.path}
        source.update(build.held_source(plugin))
        entry: JsonObject = {"name": plugin.name, "source": source}
        if entry_extras is not None:
            entry.update(entry_extras)
        else:
            entry["policy"] = {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}
            build.note(plugin.name, Code.DERIVED, "entry.policy", "Codex default policy")
        build.put_category(plugin, entry)
        if entry_extras is None and "category" not in entry:
            entry["category"] = DEFAULT_CATEGORY
            build.note(plugin.name, Code.DERIVED, "entry.category", DEFAULT_CATEGORY)

        skills = build.skills_scan(market, plugin)
        named = Named(skills=skills.directory)
        payload = build.unpack(market, plugin, root, named)
        files = payload.files
        _write_agents(build, plugin, named, files)
        hooks = build.register_hooks(plugin, payload, InPlace.IN_PLACE, entry)
        for key, file in files.items():
            build.put(place, key, file)
        manifest = manifest_fields(plugin)
        registration = self._registration(build, plugin, skills, hooks.paths)
        build.note_replaced_hooks(plugin, hooks, registration)
        manifest.update(registration)
        manifest.update(without(hooks.manifest, set(manifest)))
        if "interface" not in manifest:
            manifest["interface"] = _interface(market, plugin, manifest, entry)
            build.note(plugin.name, Code.DERIVED, "manifest.interface", "From shared metadata")
        else:
            manifest["interface"] = _stated_interface(build, plugin, entry, manifest["interface"])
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
        result.update(_server_file(build, plugin))
        for component in plugin.components:
            reason = _unregistered_reason(component)
            if reason is not None:
                build.note(plugin.name, Code.REFERENCE_ONLY, component.path, reason)
        return result


def _registered_hooks(
    plugin: str, manifest: JsonObject, files: Mapping[str, File]
) -> tuple[str, ...]:
    """The hook files that Codex loads for a plugin, by a path in the manifest or by default."""
    where = f"{plugin}: the 'hooks' value of {MANIFEST}"
    match codex_modeled_hooks(manifest, "UNSUPPORTED_HOOKS", where):
        case CodexDefault():
            return tuple(default_hooks(files, CODEX, manifest, plugin))
        case CodexPaths(paths):
            return paths
        case CodexEmpty():
            if CODEX_HOOKS in files:
                raise codex_unmodeled("UNSUPPORTED_HOOKS", where, CodexUnmodeled.IGNORES_VALUE)
            return ()


def _servers(
    manifest: JsonObject, files: Mapping[str, File], consumed: set[str], extension: JsonObject
) -> list[Mcp]:
    """The MCP file that Codex starts: the one that the manifest names, or the default one."""
    named = with_manifest(Named(), CODEX.name, manifest)
    stated = manifest.get("mcpServers")
    if isinstance(stated, str) and named.mcp is McpPlace.REPLACED:
        consumed.add("mcpServers")
        return [Mcp("mcp", relative(stated))]
    default = [Mcp("mcp", path) for path in found(files, CODEX.name, Kind.MCP, named)]
    if default:
        extension["mcpServers"] = McpPlace.DEFAULT.value
    return default


def _server_file(build: Builder, plugin: Plugin) -> JsonObject:
    """The field for the MCP file. Codex starts one, and a named one replaces the default one."""
    paths = [mcp.path for mcp in plugin.of(Mcp)]
    match started_servers(HostName.CODEX, paths):
        case ():
            field: JsonObject = {}
        case (started, *others):
            if others:
                raise Rejected("INVALID_SHAPE", f"{plugin.name}: Codex accepts one MCP file")
            for path in paths:
                if path != started:
                    reason = (
                        "Codex starts the servers of one MCP file, and the plugin also names "
                        f"{started}"
                    )
                    build.note(plugin.name, Code.REFERENCE_ONLY, path, reason)
            field = {"mcpServers": "./" + started}
    return {} if _names_no_file(plugin) else field


def _names_no_file(plugin: Plugin) -> bool:
    """Whether the IR says that the manifest of Codex leaves the default MCP file in force.

    A mark that the rest of the IR contradicts rejects, so no component stays unregistered.
    """
    kept = plugin.extensions.get(CODEX.name)
    if not isinstance(kept, dict) or "mcpServers" not in kept:
        return False
    where = f"{plugin.name}: extensions.codex.mcpServers"
    if kept["mcpServers"] != McpPlace.DEFAULT.value:
        raise Rejected("INVALID_EXTENSION", f"{where} must be {McpPlace.DEFAULT.value!r}")
    manifest = section(plugin.extensions, CODEX.name, "manifest") or {}
    default = codex_mcp(manifest) is McpPlace.DEFAULT
    if not default or [mcp.path for mcp in plugin.of(Mcp)] != [CODEX_MCP]:
        raise Rejected(
            "INVALID_EXTENSION",
            f"{where} says that Codex starts {CODEX_MCP} by default, but the manifest or the "
            "components of the plugin say something else",
        )
    return True


def _stem(path: str) -> str:
    return path.rsplit("/", 1)[-1].removesuffix(".json")


def _write_agents(build: Builder, plugin: Plugin, named: Named, files: dict[str, File]) -> None:
    """Write each agent that has instructions as the file that Codex reads, and report each agent.

    The file takes the place of the Markdown file, which stays when it is also a file of another
    component. An agent without instructions keeps its Markdown file, because no file registers it.
    """
    for agent in plugin.of(Agent):
        path = agenttoml.path(agent.path, plugin.name)
        file = component_file(files, agent, plugin.name)
        match agentfile.instructions(utf8(file.data, f"{plugin.name}: {agent.path}")):
            case NoInstructions():
                detail = (
                    f"Codex registers no agent without instructions, and agent {agent.name!r} has "
                    "none. So xchg writes no agent file of Codex for it, and the Markdown file "
                    "stays as it is"
                )
            case Instructions() as instructions:
                name = _agent_name(build, plugin, agent, file)
                description = _agent_description(build, plugin, agent)
                data = agenttoml.document(name, description, instructions, agent.apps)
                _check_free(files, path, data, plugin.name)
                build.leave_header(plugin, agent, file)
                others = [component.path for component in plugin.components if component != agent]
                others += found(files, CODEX.name, Kind.SKILL, named)
                if not build.named_by(plugin, agent.path, others):
                    del files[agent.path]
                files[path] = File(data, 0o644)
                detail = (
                    f"Codex registers no agent from a plugin. {path!r} is the agent file that "
                    "Codex reads, and Codex registers it from $CODEX_HOME/agents/ or from "
                    ".codex/agents/ of a trusted project"
                )
        build.note(plugin.name, Code.REFERENCE_ONLY, agent.path, detail)


def _check_free(files: Mapping[str, File], path: str, data: bytes, plugin: str) -> None:
    """Reject a path at which the plugin stores other bytes or a directory."""
    existing = files.get(path)
    if any(key.startswith(path + "/") for key in files) or (
        existing is not None and existing.data != data
    ):
        raise Rejected("OUTPUT_CONFLICT", f"{plugin}: {path} already exists")


def _agent_description(build: Builder, plugin: Plugin, agent: Agent) -> str:
    """The description in the IR, which is not empty but can be only white space."""
    if agent.description.strip():
        return agent.description
    detail = "The description of the agent is only white space, so the file states its name"
    build.note(plugin.name, Code.DERIVED, agent.path, detail)
    return agent.name


def _agent_name(build: Builder, plugin: Plugin, agent: Agent, file: File) -> str:
    """The name in the IR for a composed agent. Ingest names a local one after its file."""
    if isinstance(plugin.source, ComposedSource):
        return agent.name
    match agentfile.stated(file.data, "name"):
        case Text(name) if name.strip():
            return name
        case Missing():
            return agent.name
        case Text():
            reason = f"the one in {agent.path} is only white space"
        case Unread(unread):
            reason = f"xchg cannot read the one in {agent.path}: {unread}"
    detail = f"The file states the name that the agent has in the IR, because {reason}"
    build.note(plugin.name, Code.DERIVED, agent.path, detail)
    return agent.name


def _unregistered_reason(component: Component) -> str | None:
    """Why Codex never registers this kind, or None for one that is registered or reported."""
    match component:
        case Skill() | Hooks() | HookBindings() | Mcp():
            return None
        case Agent():
            return None  # `_write_agents` reports each one
        case Command() | Instruction():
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
    result.update(_displayed(plugin, entry))
    return result


_ORDER = (
    "displayName",
    "shortDescription",
    "longDescription",
    "developerName",
    "category",
    "capabilities",
    "websiteURL",
    "privacyPolicyURL",
    "termsOfServiceURL",
    "brandColor",
    "defaultPrompt",
)
"""The order that xchg writes. Another key stands after these, in the order of its author."""


def _displayed(plugin: Plugin, entry: JsonObject) -> JsonObject:
    """The stated values by their Codex key. Codex shows the category of the entry."""
    stated = in_interface(plugin.presentation)
    category = _words(entry.get("category"))
    return stated | {"category": category} if "category" in stated and category else stated


def _stated_interface(build: Builder, plugin: Plugin, entry: JsonObject, kept: Json) -> Json:
    """The kept `interface` of the plugin with the values that the IR states."""
    displayed = _displayed(plugin, entry)
    if not displayed:
        return kept
    lost = "The presentation of the IR or the catalog entry states another value"
    if not isinstance(kept, dict):
        build.note(plugin.name, Code.DROPPED, "codex.manifest.interface", lost)
        return displayed
    for key, value in displayed.items():
        if kept.get(key, value) != value:
            build.note(plugin.name, Code.DROPPED, f"codex.manifest.interface.{key}", lost)
    merged = {**kept, **displayed}
    first: JsonObject = {key: merged[key] for key in _ORDER if key in merged}
    return first | merged


def _look(entry: JsonObject, interface: Json) -> tuple[Presentation | None, Json]:
    """The neutral values of an `interface`, and the rest of it, which stays an extension.

    A value is neutral only in the form that a projection writes: the category stands in the entry
    too, a color has six digits, and the prompts are a list of one to three texts.
    """
    if not isinstance(interface, dict):
        return None, interface
    found = {field: _words(interface.get(key)) for field, key in INTERFACE_TEXTS.items()}
    category, color = found["category"], found["brandColor"]
    found["category"] = category if category == entry.get("category") else None
    found["brandColor"] = color if color is not None and is_color(color) else None
    stated: JsonObject = {field: value for field, value in found.items() if value is not None}
    prompts = _prompts(interface.get(INTERFACE["defaultPrompts"]))
    if prompts:
        stated["defaultPrompts"] = prompts
    if not stated:
        return None, interface
    taken = {INTERFACE[field] for field in stated}
    return presentation.decode(stated, "interface"), without(interface, taken)


def _words(value: Json) -> str | None:
    return value if isinstance(value, str) and value else None


def _prompts(value: Json) -> list[Json]:
    """The prompts that the IR can state, or none of them."""
    if not isinstance(value, list) or len(value) > MAX_PROMPTS:
        return []
    return value if all(isinstance(prompt, str) and prompt for prompt in value) else []
