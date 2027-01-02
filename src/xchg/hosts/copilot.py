"""GitHub Copilot CLI plugin marketplaces: `.github/plugin/marketplace.json` plus plugin bundles.

The shapes follow the Copilot output that Slopsentral publishes today. `docs/evaluation.md` says
which of them a run of Copilot CLI covers. A plugin keeps `plugin.json` at its root and registers
one skills directory, a list of agent files, one MCP file, and one `hooks.json` in Copilot's hook
format. Commands are copied as reference material.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, assert_never

from xchg import agenttools, copilotheader
from xchg.agentlist import Fate
from xchg.copilotheader import Doubtful, PassedOver, Registers
from xchg.discovery import (
    COPILOT_AGENT_PLUGINS_AGENTS,
    COPILOT_AGENTS,
    COPILOT_DEFAULT_AGENTS,
    COPILOT_HOOKS,
    COPILOT_MANIFEST,
    COPILOT_MCP,
    AgentsUndecided,
    CopilotAgents,
    CopilotAgentsRefused,
    CopilotManifest,
    Named,
    SameId,
    copilot_agent_id,
    copilot_agents,
    copilot_manifest,
    copilot_registers,
    copilot_server_file,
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
    Redundant,
    RegisteredHooks,
    SkillsScan,
    agent_at,
    bind_hooks,
    common,
    component_file,
    copilot_nameable,
    copilot_no_portable,
    copilot_one_file,
    copilot_ranked,
    copilot_read_first,
    copilot_supported,
    default_hooks,
    hook_components,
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
)
from xchg.hostservers import SERVERS, NoServerFile, Server, ServerFile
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
    dumps,
    identity,
    load,
    obj,
    text,
    without,
)
from xchg.paths import File, read_required, read_tree, relative
from xchg.presentation import labelled

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from xchg.hosts.base import Place
    from xchg.paths import Root

CATALOG = COPILOT.layout.catalog
MANIFEST = COPILOT_MANIFEST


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
        name = identity(raw.get("name"), CATALOG + ".name")
        market = Marketplace(
            origin=COPILOT.name,
            name=name,
            owner=None if raw.get("owner") is None else person(raw.get("owner"), "owner"),
            description=description if isinstance(description, str) and description else None,
            extensions={"copilot": {"marketplace": extras}} if extras else {},
            plugins=unique(
                tuple(
                    self._plugin(
                        root,
                        name,
                        obj(entry, f"{CATALOG}.plugins[{i}]"),
                        plugin_root if isinstance(plugin_root, str) else None,
                    )
                    for i, entry in enumerate(array(raw.get("plugins"), CATALOG + ".plugins"))
                )
            ),
        )
        return locked(root, COPILOT, market)

    def _plugin(
        self, root: Root, market: str, entry: JsonObject, plugin_root: str | None
    ) -> Plugin:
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
        shared = replace(common(manifest), presentation=labelled(None, entry.get("category")))
        consumed = {"name", *shared.consumed}
        agents = _agents(name, files, manifest)
        components = _components(name, files, manifest, agents, consumed)
        _keep_value(extension, manifest, files, agents, consumed)
        copilot_supported(name, manifest)
        copilot_read_first(name, files, manifest)
        copilot_no_portable(name, files, manifest)
        by_default = default_hooks(files, COPILOT, manifest, name)
        if by_default:
            copilot_ranked(name, entry, by_default[0])
            mark_default(extension, COPILOT, manifest)
        components += [Hooks(_stem(path), path) for path in by_default]
        manifest_extras = without(manifest, consumed)
        if manifest_extras:
            extension["manifest"] = manifest_extras
        plugin = plugin_from(
            name,
            LocalSource(path),
            shared,
            tuple(components),
            {"copilot": extension} if extension else {},
        )
        return bind_hooks(market, COPILOT, plugin, manifest, files)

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
        build.dropped("", market.extensions, Redundant())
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
        build.note_unshown(plugin, {"category"})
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
        build.put_category(plugin, entry)

        skills = build.skills_scan(market, plugin)
        named = Named(skills=skills.directory, copilot_agents=_wanted(plugin))
        payload = build.unpack(market, plugin, root, named)
        files = payload.files
        stored = tuple(files)
        registration = self._registration(build, plugin, skills, payload)
        hooks = self._hooks(build, market, plugin, payload, entry)
        build.write_servers(plugin, payload)
        _leave_out_replaced(build, plugin, payload)
        copilot_nameable(plugin.name, hooks.manifest, hooks.paths)
        match hooks_named(plugin, COPILOT):
            case HooksNamed.STATED:
                for path in hooks.paths:
                    registration["hooks"] = "./" + path
            case HooksNamed.DEFAULT:
                for path in hooks.paths:
                    copilot_ranked(plugin.name, entry, path)
        for key, file in files.items():
            build.put(place, key, file)
        manifest = manifest_fields(plugin)
        build.note_replaced_hooks(plugin, hooks, registration)
        manifest.update(registration)
        manifest.update(without(hooks.manifest, {*manifest, COPILOT_AGENTS}))
        copilot_read_first(plugin.name, files, manifest)
        copilot_no_portable(plugin.name, files, manifest)
        _names_a_file(plugin.name, files, manifest)
        agents = _read(plugin.name, _modeled(plugin.name, manifest), files)
        build.put_json(place, MANIFEST, manifest)
        named = Named(skills=skills.directory, copilot_agents=agents)
        named = with_manifest(named, COPILOT.name, manifest)
        build.report_found(plugin, stored, named, hooks)
        return entry

    def _registration(
        self, build: Builder, plugin: Plugin, skills: SkillsScan, payload: Payload
    ) -> JsonObject:
        """Manifest fields for the skills directory and for the agents."""
        result: JsonObject = {}
        if skills.directory is not None and not skills.kept:
            result["skills"] = "./" + skills.directory
        for skill in () if skills.unread else plugin.of(Skill):
            if skills.directory is None or skill.path.rpartition("/")[0] != skills.directory:
                detail = "Copilot registers one skills directory per plugin"
                build.note(plugin.name, Code.REFERENCE_ONLY, skill.path, detail)
        result.update(_agents_field(build, plugin, payload))
        result.update(_server_field(build, plugin, payload))
        for component in plugin.components:
            reason = _unregistered_reason(component)
            if reason is not None:
                build.note(plugin.name, Code.REFERENCE_ONLY, component.path, reason)
        return result

    def _hooks(
        self,
        build: Builder,
        market: Marketplace,
        plugin: Plugin,
        payload: Payload,
        entry: JsonObject,
    ) -> RegisteredHooks:
        """The hook file that Copilot registers, if any. Foreign hooks become hooks.json."""
        hooks = hook_components(plugin)
        if market.origin == COPILOT.name:
            copilot_one_file(plugin)
        if market.origin == COPILOT.name or not hooks:
            return build.register_hooks(plugin, payload, InPlace.IN_PLACE, entry)
        if COPILOT_HOOKS in payload.files:
            raise Rejected("OUTPUT_CONFLICT", f"{plugin.name}: {COPILOT_HOOKS} is not a hook file")
        files = len({component.path for component in plugin.of(Hooks)})
        detail = f"Translated {files} hook file(s) to Copilot's single hooks document"
        return build.register_hooks(plugin, payload, OneDocument(COPILOT_HOOKS, detail), entry)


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
        case Skill() | Agent() | Hooks() | HookBindings() | Mcp():
            return None
        case Command() | Instruction():
            return f"Copilot plugins here do not register {component.kind.value} components"
    assert_never(component)


def _modeled(plugin: str, manifest: JsonObject) -> CopilotAgents:
    """Where a manifest names agents, or a rejection of a value that Copilot or xchg refuses."""
    match copilot_agents(manifest):
        case CopilotAgents() as agents:
            return agents
        case CopilotAgentsRefused() as refused:
            raise Rejected(
                "UNSUPPORTED_AGENTS",
                f"{plugin}: {COPILOT_AGENTS!r} in a legacy manifest of copilot is {refused.value}",
            )


def _read(plugin: str, agents: CopilotAgents, files: Mapping[str, File]) -> tuple[str, ...]:
    """The files that Copilot registers, or a rejection when xchg cannot say."""
    match copilot_registers(agents, files):
        case AgentsUndecided(path, doubt):
            # A fact that xchg cannot read in the file rejects with its own code.
            _ = agent_at(files, copilot_agent_id(path), path, agenttools.COPILOT, plugin)
            raise Rejected(
                "UNDECIDABLE_AGENTS",
                f"{plugin}: xchg cannot say whether copilot registers {path}: {_doubt(doubt)}",
            )
        case tuple() as registered:
            return registered


def _doubt(doubt: Doubtful | SameId) -> str:
    match doubt:
        case Doubtful(reason):
            return f"its frontmatter is unclear: {reason}"
        case SameId():
            return "another file gives an agent of the same name, and not in the same place"


def _agents(plugin: str, files: Mapping[str, File], manifest: JsonObject) -> tuple[str, ...]:
    """The agents of an author. An absent `.md` file rejects like an absent hook file.

    Copilot registers nothing for it. Another absent path can be a directory, and is accepted.
    """
    agents = _modeled(plugin, manifest)
    absent = _absent_file(agents, files)
    if absent is not None:
        raise Rejected("MISSING_COMPONENT", f"{plugin}: AGENT {absent!r} has no file")
    return _read(plugin, agents, files)


def _absent_file(agents: CopilotAgents, files: Iterable[str]) -> str | None:
    """A place with the name of an agent file, where the plugin has no file and no directory."""
    held = tuple(files)
    for place in agents.places:
        exists = any(key == place or key.startswith(place + "/") for key in held)
        if place.endswith(".md") and not exists:
            return place
    return None


DEFAULT = "DEFAULT"
"""The mark in the IR of a manifest without `agents`, for a plugin to which xchg would write one."""


def _keep_value(
    extension: JsonObject,
    manifest: JsonObject,
    files: Mapping[str, File],
    agents: tuple[str, ...],
    consumed: set[str],
) -> None:
    """Keep in the IR how the author named the agents, unless a projection writes the same."""
    if copilot_manifest(manifest) is not CopilotManifest.LEGACY:
        return
    written = _own_field(tuple(sorted(agents)), files)
    if COPILOT_AGENTS not in manifest:
        if written:
            extension[COPILOT_AGENTS] = DEFAULT
    elif written == {COPILOT_AGENTS: manifest[COPILOT_AGENTS]}:
        consumed.add(COPILOT_AGENTS)


def _own_field(agents: tuple[str, ...], files: Mapping[str, File]) -> JsonObject:
    """The `agents` field with which a legacy manifest registers exactly these agents.

    An empty list keeps Copilot from the default, also from a file that no run covers. When the
    default registers nothing, no field is needed.
    """
    if agents:
        return {COPILOT_AGENTS: [f"./{path}" for path in agents]}
    return {} if copilot_registers(COPILOT_DEFAULT_AGENTS, files) == () else {COPILOT_AGENTS: []}


def _wanted(plugin: Plugin) -> tuple[str, ...]:
    """The agents of the IR that the manifest of the projection can register, by their paths.

    Copilot has one agent for each id, so the first path of an id wins, as in a scan.
    """
    manifest = section(plugin.extensions, COPILOT.name, "manifest") or {}
    legacy = copilot_manifest(manifest) is CopilotManifest.LEGACY
    first: dict[str, str] = {}
    for path in sorted(agent.path for agent in plugin.of(Agent)):
        if path.endswith(".md") and (legacy or _modeled(plugin.name, manifest).reaches(path)):
            _ = first.setdefault(copilot_agent_id(path), path)
    return tuple(first.values())


def _agents_field(build: Builder, plugin: Plugin, payload: Payload) -> JsonObject:
    """The `agents` field for a manifest that registers each agent of the IR and no other file."""
    kept = section(plugin.extensions, COPILOT.name, "manifest") or {}
    value = {COPILOT_AGENTS: kept[COPILOT_AGENTS]} if COPILOT_AGENTS in kept else {}
    marked = _marked(plugin, kept)
    if copilot_manifest(kept) is not CopilotManifest.LEGACY:
        _fixed(plugin, payload)
        return value  # Copilot ignores the field
    agents = _registrable(build, plugin, payload)
    if marked:
        if not _registers(COPILOT_DEFAULT_AGENTS, agents, payload.files):
            raise _contradicted(plugin, "other files than the agents of the plugin are there")
        return {}
    if value:
        match copilot_agents(kept):
            case CopilotAgents() as named if _registers(named, agents, payload.files):
                return value
            case CopilotAgents() | CopilotAgentsRefused():
                detail = (
                    "xchg cannot say that this value registers exactly the agents of the plugin, so "
                    "the projection writes its own"
                )
                subject = f"{COPILOT.name}.manifest.{COPILOT_AGENTS}"
                build.note(plugin.name, Code.DROPPED, subject, detail)
    return _own_field(agents, payload.files)


def _registrable(build: Builder, plugin: Plugin, payload: Payload) -> tuple[str, ...]:
    """The agents that a list can register, with a finding for each other one."""
    wanted = [a for a in plugin.of(Agent) if payload.agents[a.path] is Fate.REGISTERED]
    for agent in wanted:
        _ = component_file(payload.files, agent, plugin.name)
    lost = {agent.path: _lost(agent.path, payload.files) for agent in wanted}
    registered = tuple(sorted(path for path, why in lost.items() if why is None))
    for agent in plugin.of(Agent):
        if agent.path not in registered:
            detail = lost.get(agent.path) or (
                "Copilot registers an agent only from a '.md' file with frontmatter, and only one "
                f"agent with the name {copilot_agent_id(agent.path)!r}"
            )
            build.note(plugin.name, Code.REFERENCE_ONLY, agent.path, detail)
    return registered


def _lost(path: str, files: Mapping[str, File]) -> str | None:
    """Why the manifest does not list this file, or None for one that Copilot registers."""
    match copilotheader.judge(path, files[path].data):
        case Registers():
            return None
        case PassedOver(reason):
            return f"Copilot registers no agent from this file: {reason.value}"
        case Doubtful(reason):
            return (
                "The manifest does not list this file, because xchg cannot say whether Copilot "
                f"reads its frontmatter: {reason}"
            )


def _registers(named: CopilotAgents, agents: tuple[str, ...], files: Mapping[str, File]) -> bool:
    """Whether Copilot registers exactly these agents from a plugin with these files."""
    match copilot_registers(named, files):
        case AgentsUndecided():
            return False
        case tuple() as registered:
            return set(registered) == set(agents) and _absent_file(named, files) is None


def _marked(plugin: Plugin, manifest: JsonObject) -> bool:
    """Whether the IR says that the manifest has no `agents`, and Copilot scans its default."""
    sections = plugin.extensions.get(COPILOT.name)
    if not isinstance(sections, dict) or COPILOT_AGENTS not in sections:
        return False
    if sections[COPILOT_AGENTS] != DEFAULT:
        raise _contradicted(plugin, f"the value must be {DEFAULT!r}")
    if COPILOT_AGENTS in manifest or copilot_manifest(manifest) is not CopilotManifest.LEGACY:
        raise _contradicted(plugin, "the IR keeps a value or another format for the manifest")
    return True


def _contradicted(plugin: Plugin, why: str) -> Rejected:
    return Rejected(
        "INVALID_EXTENSION",
        f"{plugin.name}: extensions.{COPILOT.name}.{COPILOT_AGENTS} says that copilot registers the "
        f"agents in {COPILOT_AGENTS}/ by default, but {why}",
    )


def _fixed(plugin: Plugin, payload: Payload) -> None:
    """Reject an Agent Plugins manifest with which Copilot would register another set of agents."""
    place = _modeled(plugin.name, section(plugin.extensions, COPILOT.name, "manifest") or {})
    found = set(_read(plugin.name, place, payload.files))
    wrong = sorted(found ^ {agent.path for agent in plugin.of(Agent)})
    if wrong:
        raise Rejected(
            "UNSUPPORTED_MANIFEST",
            f"{plugin.name}: with an Agent Plugins manifest, copilot registers exactly the agent "
            f"files directly in {COPILOT_AGENT_PLUGINS_AGENTS}, and no field changes that, so "
            f"{wrong[0]} must be there if, and only if, it is an agent of the plugin",
        )


def _directory(manifest: JsonObject, field: str) -> str | None:
    """The directory that a manifest field tells Copilot to scan."""
    value = manifest.get(field)
    return relative(value) if isinstance(value, str) else None


def _components(
    plugin: str,
    files: dict[str, File],
    manifest: JsonObject,
    agents: tuple[str, ...],
    consumed: set[str],
) -> list[Component]:
    """Discover registered components; record each manifest field that names one."""
    named = Named(skills=_directory(manifest, "skills"), copilot_agents=agents)
    skills = skills_in(files, named, COPILOT, plugin)
    if named.skills is not None and modeled(skills, named.skills, COPILOT):
        consumed.add("skills")
    components: list[Component] = [
        *skills,
        *(
            agent_at(files, copilot_agent_id(key), key, agenttools.COPILOT, plugin)
            for key in agents
        ),
    ]
    hooks = manifest.get("hooks")
    if isinstance(hooks, str) and copilot_manifest(manifest) is CopilotManifest.LEGACY:
        consumed.add("hooks")
        path = relative(hooks)
        components.append(Hooks(_stem(path), path))
    servers = manifest.get("mcpServers")
    if isinstance(servers, str) and copilot_manifest(manifest) is CopilotManifest.LEGACY:
        path = relative(servers)
        if copilot_server_file(path, files) == path:
            consumed.add("mcpServers")
            components.append(Mcp("mcp", path))
    return components


def _server_field(build: Builder, plugin: Plugin, payload: Payload) -> JsonObject:
    """The field for the one MCP file that Copilot reads, with a finding for each other one."""
    paths = [component.path for component in plugin.of(Mcp)]
    if len(paths) > 1 and COPILOT_MCP not in paths:
        raise Rejected("INVALID_SHAPE", f"{plugin.name}: Copilot accepts one MCP file")
    kept = section(plugin.extensions, COPILOT.name, "manifest") or {}
    result: JsonObject = {}
    for path in paths:
        read = copilot_server_file(path, payload.files)
        if copilot_manifest(kept) is not CopilotManifest.LEGACY:
            detail = "An Agent Plugins manifest has no field that names an MCP file"
            build.note(plugin.name, Code.REFERENCE_ONLY, path, detail)
        elif read == path:
            result["mcpServers"] = "./" + path
        elif read in paths:
            detail = f"Copilot reads {read} in place of this file"
            build.note(plugin.name, Code.REFERENCE_ONLY, path, detail)
        else:
            raise Rejected(
                "STORED_SERVERS",
                f"{plugin.name}: Copilot reads {read} in place of {path}, so the servers that the "
                "manifest names do not start",
            )
    return result


def _leave_out_replaced(build: Builder, plugin: Plugin, payload: Payload) -> None:
    """Take from `.mcp.json` each server whose name a second file has too.

    Claude starts the one of the second file, unless that one cannot start. `write_servers`
    comes first, because it states the servers anew.
    """
    if all(source.path != COPILOT_MCP for source in payload.servers):
        return
    file = payload.files[COPILOT_MCP]
    document = obj(load(file.data, COPILOT_MCP), COPILOT_MCP)
    servers = obj(document.get(SERVERS, {}), COPILOT_MCP)
    for source in payload.servers:
        if source.path == COPILOT_MCP or isinstance(source.found, NoServerFile):
            continue
        for name in sorted(_started(source.found) & servers.keys()):
            del servers[name]
            detail = (
                f"Claude starts the server with this name of {source.path}, and Copilot does not "
                "read that file"
            )
            build.note(plugin.name, Code.DROPPED, f"{COPILOT_MCP}:{name}", detail)
            payload.files[COPILOT_MCP] = File(dumps({**document, SERVERS: servers}), file.mode)


def _started(found: ServerFile) -> set[str]:
    return {each.name for each in found.servers if isinstance(each, Server)}


def _stem(path: str) -> str:
    return path.rsplit("/", 1)[-1].removesuffix(".json")
