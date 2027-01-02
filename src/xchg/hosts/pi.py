"""Pi packages: `.pi/<marketplace>/` holds a catalog, an aggregate package, and plugin packages.

Each plugin is a Pi package whose `package.json` lists skills, prompts, and at most one extension.
Agents become prompts that keep only their
description, or that have the agent's name when xchg cannot read it. Each ends with the
placeholder for what the user types after the command. An agent with a tool limit also gets a
profile for the `pi-subagents` package, which `pisubagents.py` writes. Commands are prompts
already. The extension is one of two:

- `xchg/extension.mjs`, which xchg owns, serves the hooks, the instructions and the MCP servers
  that `xchg/plugin.json` states. `pientry.py` writes and reads both files. With
  `extensions.pi.entrypoint.instructions`, the hooks of the plugin deliver the instructions.
- With `extensions.pi.entrypoint.runtime`, a producer-supplied hook runtime inside
  the plugin, a generated `native.ts` calls that runtime's `register` with the plugin's
  instructions and command hooks. This is Slopsentral's form.

Ingest accepts only package resources and an entrypoint that this module would
generate. The shapes follow Slopsentral's Pi projection. `docs/evaluation.md` says what ran on Pi.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import TYPE_CHECKING

from xchg import agentfile, codexshape, hookformat, mcpservers, piextension, pisubagents
from xchg.agentfile import Instructions, NoInstructions
from xchg.claudehooks import NoManifest
from xchg.discovery import CLAUDE_MCP, PACKAGE, PI_DATA, PI_EXTENSION, HostName, Named, steps_back
from xchg.discovery import PI_ENTRYPOINT as ENTRYPOINT
from xchg.findings import Code
from xchg.headervalue import quoted
from xchg.hookbinding import EverySource, OnlySources, SessionSource, SessionStart
from xchg.hookformat import Format
from xchg.hooktranslate import KeptBinding
from xchg.hosts import pientry
from xchg.hosts.base import (
    CLAUDE,
    PI,
    PROMPT_MODEL,
    Builder,
    Common,
    Convention,
    NoHookFile,
    Projection,
    Redundant,
    ServedPayload,
    claude_manifest,
    common,
    component_file,
    hook_components,
    kept_keys,
    locked,
    plugin_from,
    redundant_fields,
    section,
    skill_at,
)
from xchg.hostservers import SERVERS
from xchg.ir import (
    Agent,
    Command,
    Component,
    HookBindings,
    Hooks,
    InheritedModel,
    Instruction,
    LocalSource,
    Marketplace,
    Mcp,
    NativeModel,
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
    dumps,
    identity,
    load,
    obj,
    text,
    texts,
    without,
)
from xchg.lock import EXECUTABLE
from xchg.paths import (
    File,
    PluginPath,
    canonical,
    holders,
    read_required,
    read_tree,
    relative,
    utf8,
)
from xchg.yamltext import Missing, Text, Unread

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from xchg.hookformat import Drop
    from xchg.paths import Root
    from xchg.piextension import ServerName

CATALOG = "marketplace.json"
RUNTIME = "runtime"
INSTRUCTIONS = "instructions"
API = "@earendil-works/pi-coding-agent"
KEYWORD = "pi-package"
EVENTS = ("SessionStart", "UserPromptSubmit", "Stop")
DEFAULT_TIMEOUT = 30
ARGUMENTS = "$ARGUMENTS"
"""Where Pi puts what the user types after a command. A prompt without it loses the text."""
_TOKEN = re.compile(
    r"\$(?:ARGUMENTS|@|[0-9]+|\{(?P<default>(?:ARGUMENTS|@|[0-9]+):-)|\{@:[0-9]+(?::[0-9]+)?\})"
)
"""Each text that Pi replaces in a prompt. One with a default needs a later `}`, which ends it."""
_DOLLAR = "${0:-$}"
"""The argument with the number 0, which Pi never has, and its default: one dollar sign.

Pi has no other escape. It replaces a prompt once, so what follows the sign stays as it is.
"""
GENERATED = {"name", "version", "description", "type", "keywords", "pi"}
NPM_FIELDS = ("homepage", "repository", "license")
_RUNTIME_FORM = re.compile(r"^import \{ register \} from '\./(?P<runtime>[^']+)';$", re.MULTILINE)
_ADAPTER = "import.meta.url)), "


def _ignore(_subject: str, _detail: str) -> None:
    return None


def _refused_by_codex(plugin: Plugin, hooks: Hooks, files: dict[str, File]) -> bool:
    where = f"{plugin.name}: {hooks.path}"
    return codexshape.refuses(
        obj(load(component_file(files, hooks, plugin.name).data, where), where)
    )


def _hook_entries(
    plugin: str, hooks: list[Hooks], files: dict[str, File], drop: Drop
) -> list[Json]:
    """Flatten command hooks for the runtime; matchers and other events have no slot."""
    entries: list[Json] = []
    for component in hooks:
        file = component_file(files, component, plugin)
        commands = hookformat.read(file.data, Format.CLAUDE, component.path, drop)
        for command in commands:
            subject = f"{component.path}:{command.event}"
            if command.event not in EVENTS:
                drop(subject, f"The {plugin} Pi runtime runs only {', '.join(EVENTS)} hooks")
                continue
            if command.matcher is not None:
                drop(subject + ".matcher", "Pi runtime hooks run without matchers")
            entries.append(
                {
                    "name": component.name,
                    "event": command.event,
                    "command": command.command,
                    "timeout": command.timeout or DEFAULT_TIMEOUT,
                }
            )
    return entries


@dataclass(frozen=True, slots=True)
class Native:
    """What a plugin's `native.ts` registers, and the runtime of the producer that it calls."""

    plugin: str
    instructions: list[str]
    hooks: list[Hooks]
    runtime: str


def native(entry: Native, files: dict[str, File], *, drop: Drop = _ignore) -> bytes | None:
    """Render `native.ts`, or None when the plugin has nothing for an extension to do."""
    if not entry.instructions and not entry.hooks:
        return None
    adapter: JsonObject = {
        "plugin": entry.plugin,
        "instructions": list[Json](entry.instructions),
        "hooks": _hook_entries(entry.plugin, entry.hooks, files, drop),
    }
    return (
        "import { fileURLToPath } from 'node:url';\n"
        f"import type {{ ExtensionAPI }} from '{API}';\n"
        f"import {{ register }} from './{entry.runtime}';\n"
        "export default function (pi: ExtensionAPI) { register(pi, fileURLToPath(new URL('.', "
        + _ADAPTER
        + json.dumps(adapter, indent=2, ensure_ascii=False)
        + "); }\n"
    ).encode()


def _parse_native(name: str, script: str) -> Native:
    """Recover instruction paths, hooks, and the runtime from a generated entrypoint."""
    where = f"{name}: {ENTRYPOINT}"
    runtime = _RUNTIME_FORM.search(script)
    start = script.find(_ADAPTER)
    if runtime is None or start < 0 or not script.endswith("); }\n"):
        raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: native.ts is not generated")
    adapter = obj(load(script[start + len(_ADAPTER) : -5].encode(), where), ENTRYPOINT)
    names = dict.fromkeys(
        text(obj(item, ENTRYPOINT).get("name"), ENTRYPOINT + ".hooks[].name")
        for item in array(adapter.get("hooks"), ENTRYPOINT + ".hooks")
    )
    hooks = [Hooks(hook, f"hooks/{hook}.hooks.json") for hook in names]
    return Native(
        name, list(texts(adapter.get("instructions"), ENTRYPOINT)), hooks, runtime["runtime"]
    )


@dataclass(frozen=True, slots=True)
class Entry:
    """The extension of a package: the components that it serves, and the options that the IR keeps."""

    components: tuple[Component, ...]
    options: JsonObject


def _entry(name: str, listed: tuple[str, ...], files: dict[str, File], where: str) -> Entry:
    """Read the extension that `package.json` lists. Only one that xchg writes is legal."""
    unlisted = _entry_files(files)
    if listed == ("./" + PI_EXTENSION,):
        unlisted -= {PI_EXTENSION, PI_DATA}
        found = Entry(pientry.read(name, files, where), {})
    elif listed == ("./" + ENTRYPOINT,):
        unlisted -= {ENTRYPOINT}
        found = _native_entry(name, files, where)
    elif not listed:
        found = Entry((), {})
    else:
        raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: xchg writes no {', '.join(listed)}")
    if unlisted:
        raise Rejected(
            "UNSUPPORTED_ENTRYPOINT",
            f"{name}: package.json does not list {', '.join(sorted(unlisted))}, and xchg writes "
            "such a file only for Pi to load it",
        )
    return found


def _entry_files(files: Mapping[str, File]) -> set[str]:
    """The files at or below each path that only an extension of xchg can have."""
    places = [PluginPath.of_key(path) for path in (ENTRYPOINT, PI_EXTENSION, PI_DATA)]
    return {path for path in files if any(PluginPath.of_key(path).within(one) for one in places)}


def _native_entry(name: str, files: dict[str, File], where: str) -> Entry:
    if ENTRYPOINT not in files:
        raise Rejected("MISSING_FILE", f"{name}: package.json needs {ENTRYPOINT}")
    entry = _parse_native(name, utf8(files[ENTRYPOINT].data, f"{where}/{ENTRYPOINT}"))
    if any(hook.path not in files for hook in entry.hooks):
        raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: native.ts names a missing hook")
    if native(entry, files) != files[ENTRYPOINT].data:
        raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: native.ts is not generated")
    instructions = [Instruction(_stem(p), relative(p)) for p in entry.instructions]
    return Entry((*instructions, *entry.hooks), {RUNTIME: entry.runtime})


def _resources(skills: list[str], prompts: list[str], extensions: list[str]) -> JsonObject:
    return {
        "skills": ["./" + s for s in skills],
        "prompts": ["./" + p for p in prompts],
        "extensions": ["./" + e for e in extensions],
    }


@dataclass(frozen=True, slots=True)
class Profiled:
    """An agent with a profile for `pi-subagents`, and the skills that the profile names."""

    agent: str
    target: str
    skills: tuple[Skill, ...]


@dataclass(frozen=True, slots=True)
class Packaged:
    """The package of a plugin, and its path below the aggregate package."""

    plugin: Plugin
    path: str
    package: JsonObject
    profiles: tuple[Profiled, ...]
    servers: tuple[Registered, ...]


@dataclass(frozen=True, slots=True)
class Registered:
    """An MCP server that the extension of a package registers, and the file that states it."""

    path: str
    name: ServerName


@dataclass(frozen=True, slots=True)
class Entrypoint:
    """What a package has for its extension, and what follows from it."""

    files: Mapping[str, File]
    guard: pisubagents.Guard
    """What a child of `pi-subagents` must load."""
    servers: tuple[Registered, ...]


class Pi:
    @property
    def convention(self) -> Convention:
        return PI

    def ingest(self, root: Root) -> Marketplace:
        candidates = holders(root, ".pi", CATALOG)
        if len(candidates) != 1:
            raise Rejected(
                "MISSING_FILE", "Expected exactly one .pi/<marketplace>/marketplace.json"
            )
        base = PI.layout.tree(identity(candidates[0], ".pi/<marketplace>"))
        raw = obj(load(read_required(root, base + "/" + CATALOG), f"{base}/{CATALOG}"), CATALOG)
        name = identity(raw.get("name"), CATALOG + ".name")
        if name != candidates[0]:
            raise Rejected("NAME_MISMATCH", f"{base}/{CATALOG} names another marketplace")
        aggregate = obj(
            load(read_required(root, base + "/" + PACKAGE), f"{base}/{PACKAGE}"), PACKAGE
        )
        extension: JsonObject = {}
        catalog_extras = without(raw, {"name", "plugins"})
        if catalog_extras:
            extension["marketplace"] = catalog_extras
        package_extras = without(aggregate, GENERATED)
        if aggregate.get("name") != name + "-pi":
            package_extras["name"] = aggregate.get("name")
        if package_extras:
            extension["package"] = package_extras
        description = aggregate.get("description")
        market = Marketplace(
            origin=PI.name,
            name=name,
            description=description if isinstance(description, str) and description else None,
            extensions={"pi": extension} if extension else {},
            plugins=unique(
                tuple(
                    self._plugin(root, base, name, obj(entry, f"{CATALOG}.plugins[{i}]"))
                    for i, entry in enumerate(array(raw.get("plugins"), CATALOG + ".plugins"))
                )
            ),
        )
        return locked(root, PI, market)

    def _plugin(self, root: Root, base: str, market: str, entry: JsonObject) -> Plugin:
        name = identity(entry.get("name"), "plugin entry name")
        path = base + "/" + relative(text(entry.get("path"), f"{name}.path"))
        files = read_tree(root, path)
        package = obj(load(read_required(root, path + "/" + PACKAGE), f"{path}/{PACKAGE}"), PACKAGE)
        resources = obj(package.get("pi"), PACKAGE + ".pi")
        skills = [relative(p) for p in texts(resources.get("skills", []), "pi.skills")]
        prompts = [relative(p) for p in texts(resources.get("prompts", []), "pi.prompts")]
        listed = texts(resources.get("extensions", []), "pi.extensions")
        entry_read = _entry(name, listed, files, path)
        components: list[Component] = [
            *(skill_at(files, s, PI, name) for s in skills),
            *(Command(_stem(p), p) for p in prompts),
            *entry_read.components,
        ]
        if _resources(skills, prompts, [relative(e) for e in listed]) != resources:
            raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: package.json pi is not generated")
        extension = kept_keys(PI, entry)
        extras = without(package, {*GENERATED, "author", *NPM_FIELDS})
        if package.get("name") != f"{market}-pi-{name}":
            extras["name"] = package.get("name")
        if extras:
            extension["package"] = extras
        if entry_read.options:
            extension["entrypoint"] = entry_read.options
        shared = common(package)
        keywords = tuple(k for k in shared.keywords if k != KEYWORD)
        shared = Common(
            version=shared.version,
            description=shared.description,
            author=shared.author,
            homepage=shared.homepage,
            repository=shared.repository,
            license=shared.license,
            keywords=keywords,
        )
        return plugin_from(
            name,
            LocalSource(path),
            shared,
            tuple(components),
            {"pi": extension} if extension else {},
        )

    def project(self, market: Marketplace, root: Path) -> Projection:
        build = Builder(PI, market)
        base = PI.layout.tree(market.name)
        catalog: JsonObject = {"name": market.name}
        extras = section(market.extensions, "pi", "marketplace")
        if extras is not None:
            catalog.update(without(extras, {"name", "plugins"}))
        if market.owner is not None:
            build.note("", Code.DROPPED, "owner", "Pi catalogs have no such field")
        build.dropped("", market.extensions, Redundant())
        entries: list[Json] = []
        packages: list[Packaged] = []
        for plugin in build.plugins(root):
            projected = self._project_plugin(build, market, plugin, root)
            if projected is not None:
                entry: JsonObject = {"name": plugin.name, "path": projected.path}
                entry.update(build.held_entry(plugin) or {})
                entries.append(entry)
                packages.append(projected)
        catalog["plugins"] = entries
        build.json(base + "/" + CATALOG, catalog)
        build.json(base + "/" + PACKAGE, self._aggregate(build, market, packages))
        return build.done()

    def _aggregate(
        self, build: Builder, market: Marketplace, packages: list[Packaged]
    ) -> JsonObject:
        """One package that installs every plugin from its path; a skill name registers once."""
        versions = sorted({p.plugin.version for p in packages if p.plugin.version is not None})
        if len(versions) > 1:
            raise Rejected("INVALID_SHAPE", "A Pi aggregate package needs one shared version")
        skills: dict[str, Json] = {}
        prompts: list[str] = []
        extensions: list[Json] = []
        profiles: list[str] = []
        for packaged in packages:
            path = packaged.path
            resources = obj(packaged.package["pi"], "pi")
            for skill in texts(resources["skills"], "pi.skills"):
                _ = skills.setdefault(skill.rsplit("/", 1)[-1], f"./{path}/" + skill[2:])
            prompts += [f"./{path}/" + p[2:] for p in texts(resources["prompts"], "pi")]
            extensions += [f"./{path}/" + e[2:] for e in texts(resources["extensions"], "pi")]
            if packaged.profiles:
                profiles.append(f"./{path}/{pisubagents.DIRECTORY}")
        if not versions:
            build.note(
                "", Code.DERIVED, "package.version", "Pi packages need a version; used 0.0.0"
            )
        result: JsonObject = {
            "name": f"{market.name}-pi",
            "version": versions[0] if versions else "0.0.0",
            "description": market.description or "",
            "type": "module",
            "keywords": [KEYWORD],
            "pi": {
                "skills": [skills[k] for k in sorted(skills)],
                "prompts": list[Json](sorted(prompts)),
                "extensions": extensions,
            },
        }
        extras = section(market.extensions, "pi", "package")
        if extras is not None:
            result.update(without(extras, {"pi"}))
        _register_profiles(result, sorted(profiles), market.name)
        _note_same_names(build, packages, skills)
        _note_same_servers(build, packages)
        return result

    def _project_plugin(
        self, build: Builder, market: Marketplace, plugin: Plugin, root: Path
    ) -> Packaged | None:
        build.dropped(plugin.name, plugin.extensions, redundant_fields(plugin))
        build.note_unshown(plugin, frozenset())
        if isinstance(plugin.source, RemoteSource):
            build.note(plugin.name, Code.OMITTED, "source", "Pi catalogs list only local packages")
            return None
        place = build.places[plugin.name]
        match _stated_entry(plugin):
            case _Delivery() as delivery:
                files, script = self._serve(build, market, plugin, root, delivery)
            case _ProducerRuntime(path=runtime):
                foreign = market.origin != PI.name
                files = build.payload(market, plugin, root, Named())
                script = self._native(build, plugin, files, runtime, report=foreign)
        for path in sorted(_entry_files(files)):
            raise pientry.taken(plugin.name, path)
        stored = tuple(files)
        prompts = self._prompts(build, market, plugin, files)
        profiles = self._profiles(build, plugin, files, script.guard)
        files.update(script.files)
        skills = [c.path for c in sorted(plugin.of(Skill), key=lambda c: c.name)]
        package = self._package(build, market, plugin)
        _register_profiles(package, [f"./{pisubagents.DIRECTORY}"] if profiles else [], plugin.name)
        listed = [path for path in (PI_EXTENSION, ENTRYPOINT) if path in script.files]
        package["pi"] = _resources(skills, prompts, listed)
        for key, file in files.items():
            build.put(place, key, file)
        build.report_found(plugin, stored, Named(), NoHookFile.NO_HOOK_FILE)
        build.put_json(place, PACKAGE, package)
        path = place.path.removeprefix(PI.layout.tree(market.name) + "/")
        return Packaged(plugin, path, package, profiles, script.servers)

    def _package(self, build: Builder, market: Marketplace, plugin: Plugin) -> JsonObject:
        if plugin.version is None:
            build.note(
                plugin.name, Code.DERIVED, "version", "Pi packages need a version; used 0.0.0"
            )
        package: JsonObject = {
            "name": f"{market.name}-pi-{plugin.name}",
            "version": plugin.version or "0.0.0",
            "description": plugin.description or "",
            "type": "module",
            "keywords": [KEYWORD, *(k for k in plugin.keywords if k != KEYWORD)],
        }
        if plugin.author is not None:
            package["author"] = person_json(plugin.author)
        for field, value in zip(
            NPM_FIELDS, (plugin.homepage, plugin.repository, plugin.license), strict=True
        ):
            if value is not None:
                package[field] = value
        extras = section(plugin.extensions, "pi", "package")
        if extras is not None:
            package.update(without(extras, {"pi"}))
        return package

    def _prompts(
        self, build: Builder, market: Marketplace, plugin: Plugin, files: dict[str, File]
    ) -> list[str]:
        """Register commands as prompts and convert each agent into one."""
        prompts = [c.path for c in plugin.of(Command) if c.path.endswith(".md")]
        for command in plugin.of(Command):
            if not command.path.endswith(".md"):
                build.note(plugin.name, Code.REFERENCE_ONLY, command.path, "Pi prompts are .md")
        for agent in plugin.of(Agent):
            target = _prompt_path(market.name, agent)
            source = component_file(files, agent, plugin.name).data
            document = utf8(source, f"{plugin.name}: {agent.path}")
            converted = f"Converted {agent.path} to a Pi prompt"
            if _note_description(build, plugin, agent, source, _Written(_Form.PROMPT, target)):
                converted += " that keeps only its description"
            header = f"---\ndescription: {quoted(agent.description)}\n---\n"
            body, replaced = literal(_prompt_body(document))
            data = f"{header}{body}\n{ARGUMENTS}\n".encode()
            existing = files.get(target)
            if existing is not None and existing.data != data:
                raise Rejected("OUTPUT_CONFLICT", f"{plugin.name}: {target} already exists")
            files[target] = File(data, 0o644)
            prompts.append(target)
            build.note(plugin.name, Code.REWRITTEN, target, converted)
            if replaced:
                detail = (
                    f"Pi replaces {', '.join(replaced)} in a prompt, so each of them has an escape"
                )
                build.note(plugin.name, Code.REWRITTEN, target, detail)
        return sorted(prompts)

    def _profiles(
        self,
        build: Builder,
        plugin: Plugin,
        files: dict[str, File],
        guard: pisubagents.Guard,
    ) -> tuple[Profiled, ...]:
        """Write a profile for each agent with a tool limit.

        `pi-subagents` loads every agent file below the directory. So another file there rejects:
        it could be an agent that the origin does not load.
        """
        written: dict[str, File] = {}
        profiles: list[Profiled] = []
        registered = sorted(plugin.of(Skill), key=lambda skill: skill.name)
        for agent in plugin.of(Agent):
            limit = pisubagents.limit(agent.tools)
            if limit is None:
                continue
            source = component_file(files, agent, plugin.name).data
            match agentfile.instructions(utf8(source, f"{plugin.name}: {agent.path}")):
                case Instructions(body):
                    pass
                case NoInstructions():
                    body = ""
            skills = pisubagents.skills(agent, limit, registered)
            name = pisubagents.profile_name(agent.name)
            if isinstance(name, pisubagents.NoProfile):
                _note_no_profile(build, plugin, agent, name)
                continue
            data = pisubagents.profile(name, agent, limit, body, skills.named, guard)
            if isinstance(data, pisubagents.NoProfile):
                _note_no_profile(build, plugin, agent, data)
                continue
            target = f"{pisubagents.DIRECTORY}/{name.value}.md"
            if target in written and written[target].data != data:
                raise Rejected("OUTPUT_CONFLICT", f"{plugin.name}: two agents claim {target}")
            written[target] = File(data, 0o644)
            _ = _note_description(build, plugin, agent, source, _Written(_Form.PROFILE, target))
            _note_profile(build, plugin, agent, limit, target)
            _note_model(build, plugin, agent, target, LAUNCH_MODEL)
            _note_skills(build, plugin, agent, skills, target)
            profiles.append(Profiled(name.value, target, skills.stated))
        if not written:
            return ()
        _only_profiles(plugin, files, written)
        files.update(written)
        return tuple(profiles)

    def _serve(
        self,
        build: Builder,
        market: Marketplace,
        plugin: Plugin,
        root: Path,
        delivery: _Delivery,
    ) -> tuple[dict[str, File], Entrypoint]:
        """The files of the plugin, and the extension of xchg."""
        payload = build.unpack_served(market, plugin, root, Named())
        names = {component.path: component.name for component in reversed(hook_components(plugin))}
        bound = {component.path for component in plugin.of(HookBindings)}
        served: list[pientry.HooksOf] = []
        known: set[str] = set()
        for found in build.serve_hooks(plugin, payload):
            known.add(found.path)
            kept = tuple(one.binding for one in found.entries if isinstance(one, KeptBinding))
            if kept:
                served.append(pientry.HooksOf(names[found.path], found.path, kept))
            if found.path not in bound:
                _note_hook_file(build, plugin, found.path, kept=bool(kept))
        for hook in plugin.of(Hooks):
            if hook.path not in known:
                reason = f"{market.origin} registers no hook file, so Pi gets no hook of this one"
                build.note(plugin.name, Code.REFERENCE_ONLY, hook.path, reason)
        started = _start_servers(build, market, plugin, payload)
        registered = tuple(
            Registered(one.path, server.name) for one in started for server in one.servers
        )
        texts = _added_texts(build, plugin, delivery, served, payload.files)
        match pientry.write(plugin.name, texts, served, started, payload.files):
            case pientry.NothingToServe():
                return payload.files, Entrypoint({}, pisubagents.Guard.NONE, registered)
            case pientry.Written(files=files, renamed=renamed, guards=guards):
                for one in renamed:
                    detail = (
                        f"{PI_DATA} has the name {one.written!r} for {one.name!r}, because each "
                        "name there occurs once and can be the name of a file"
                    )
                    build.note(plugin.name, Code.DERIVED, one.path, detail)
                if guards and market.origin != PI.name:
                    build.note(plugin.name, Code.UNSUPPORTED, PI_DATA, CHILD_HOOKS)
                guard = pisubagents.Guard.EXTENSION if guards else pisubagents.Guard.NONE
                return payload.files, Entrypoint(files, guard, registered)

    def _native(
        self,
        build: Builder,
        plugin: Plugin,
        files: dict[str, File],
        runtime: str,
        *,
        report: bool,
    ) -> Entrypoint:
        """Generate the entrypoint; a Pi origin already reported its adapter's losses."""
        if runtime not in files:
            raise Rejected("MISSING_COMPONENT", f"{plugin.name}: Pi runtime {runtime} is missing")
        registered: list[Hooks] = []
        for hook in plugin.of(Hooks):
            if hook.path != f"hooks/{hook.name}.hooks.json":
                reason = "The Pi runtime registers only hooks/<name>.hooks.json"
                build.note(plugin.name, Code.REFERENCE_ONLY, hook.path, reason)
            elif build.market.origin == HostName.CODEX and _refused_by_codex(plugin, hook, files):
                reason = "Codex starts no hook of this file, because it refuses a value of the file"
                build.note(plugin.name, Code.DROPPED, hook.path, reason)
            else:
                registered.append(hook)
        for hooks in plugin.of(HookBindings):
            build.lose_bindings(
                plugin, hooks, "the runtime of extensions.pi.entrypoint runs only hook files"
            )
        for mcp in plugin.of(Mcp):
            reason = "The runtime of extensions.pi.entrypoint starts no MCP server"
            build.note(plugin.name, Code.REFERENCE_ONLY, mcp.path, reason)

        def drop(subject: str, detail: str) -> None:
            if report:
                build.note(plugin.name, Code.DROPPED, subject, detail)

        instructions = [c.path for c in sorted(plugin.of(Instruction), key=lambda c: c.name)]
        script = native(Native(plugin.name, instructions, registered, runtime), files, drop=drop)
        made = {} if script is None else {ENTRYPOINT: File(script, 0o644)}
        return Entrypoint(made, pisubagents.Guard.NONE, ())


CHILD_HOOKS = (
    "A hook before a tool runs in the session, in a child process of it, and in each child whose "
    "profile xchg wrote for this plugin. A child of pi-subagents that runs in the process of the "
    "session loads no extension of its parent, so no hook of this plugin runs there for an agent "
    "of another plugin or package, such as the built-in 'worker'"
)


class _Delivery(StrEnum):
    """What brings the instructions of a plugin into a session of Pi."""

    EXTENSION = "EXTENSION"
    FROM_HOOKS = "FROM_HOOKS"


@dataclass(frozen=True, slots=True)
class _ProducerRuntime:
    """The hook runtime that a producer keeps inside the plugin."""

    path: str


def _stated_entry(plugin: Plugin) -> _ProducerRuntime | _Delivery:
    """What a producer states in `extensions.pi.entrypoint`, or the default of xchg."""
    options = section(plugin.extensions, "pi", "entrypoint") or {}
    if INSTRUCTIONS not in options:
        runtime = options.get(RUNTIME)
        return (
            _ProducerRuntime(relative(runtime)) if isinstance(runtime, str) else _Delivery.EXTENSION
        )
    where = f"{plugin.name}: extensions.pi.entrypoint.{INSTRUCTIONS}"
    if options[INSTRUCTIONS] != _Delivery.FROM_HOOKS.value:
        raise Rejected("INVALID_EXTENSION", f"{where} must be {_Delivery.FROM_HOOKS.value!r}")
    if RUNTIME in options:
        raise Rejected("INVALID_EXTENSION", f"{where} has no effect beside {RUNTIME!r}")
    return _Delivery.FROM_HOOKS


def _added_texts(
    build: Builder,
    plugin: Plugin,
    delivery: _Delivery,
    served: list[pientry.HooksOf],
    files: Mapping[str, File],
) -> tuple[Instruction, ...]:
    """The instructions that the extension adds, and a finding for each that a hook delivers.

    xchg does not read what a command prints. It takes the word of the producer only when a hook of
    the plugin runs on Pi at each start of a session, so no session is sure to lack the texts.
    """
    instructions = plugin.of(Instruction)
    match delivery:
        case _Delivery.EXTENSION:
            return instructions
        case _Delivery.FROM_HOOKS:
            pass
    left = sorted(frozenset(SessionSource) - _start_sources(served))
    if left:
        raise Rejected(
            "INVALID_EXTENSION",
            f"{plugin.name}: extensions.pi.entrypoint.{INSTRUCTIONS} says that the hooks deliver "
            f"the instructions, but Pi runs no SESSION_START hook for {', '.join(left)}",
        )
    for instruction in instructions:
        _ = component_file(files, instruction, plugin.name)
        reason = (
            f"The extension does not add this text, because extensions.pi.entrypoint.{INSTRUCTIONS} "
            "says that a SESSION_START hook of the plugin delivers it"
        )
        build.note(plugin.name, Code.REFERENCE_ONLY, instruction.path, reason)
    return ()


def _start_sources(served: list[pientry.HooksOf]) -> frozenset[SessionSource]:
    """Each source for which Pi runs a session start hook of the plugin."""
    found: set[SessionSource] = set()
    for hooks in served:
        for binding in hooks.bindings:
            if isinstance(binding, SessionStart):
                match binding.sources:
                    case EverySource():
                        found.update(SessionSource)
                    case OnlySources(members=members):
                        found.update(members)
    return frozenset(found)


def _note_hook_file(build: Builder, plugin: Plugin, path: str, *, kept: bool) -> None:
    """Say where the hooks of a file are, because Pi reads no hook file."""
    if kept:
        detail = f"Pi gets the hooks of this file as bindings in {PI_DATA}"
        build.note(plugin.name, Code.REWRITTEN, path, detail)
    else:
        detail = "Pi gets no hook of this file"
        build.note(plugin.name, Code.DROPPED, path, detail)


def _start_servers(
    build: Builder, market: Marketplace, plugin: Plugin, payload: ServedPayload
) -> list[pientry.ServersOf]:
    """The servers that the extension starts, and a finding for each other one.

    The MCP file in the package then has the same servers, so another host gets only those back.
    """
    named = plugin.of(Mcp)
    read: dict[str, mcpservers.Read] = {}
    for mcp in named:
        match _read_servers(build, market, plugin, payload, mcp.path):
            case mcpservers.NoServers(detail=detail):
                reason = f"Pi starts no server of this file: {detail}"
                build.note(plugin.name, Code.REFERENCE_ONLY, mcp.path, reason)
            case mcpservers.Read() as found:
                read[mcp.path] = found
    started: list[pientry.ServersOf] = []
    for path, found in mcpservers.distinct(read).items():
        for loss in found.losses:
            _note_server_loss(build, plugin, path, loss)
        if found.servers:
            name = next(mcp.name for mcp in named if mcp.path == path)
            started.append(pientry.ServersOf(name, path, found.servers))
            reason = f"The extension starts the servers that {PI_DATA} and this file now state"
        else:
            build.note(plugin.name, Code.REFERENCE_ONLY, path, "Pi starts no server of this file")
            reason = (
                "It has no server now, so a later conversion starts none that Pi does not start"
            )
        data, file = mcpservers.encode(found.servers), payload.files[path]
        payload.files[path] = File(data, 0o644)
        if file.data != data or file.mode & EXECUTABLE:
            build.note(plugin.name, Code.REWRITTEN, path, reason)
    return started


def _read_servers(
    build: Builder, market: Marketplace, plugin: Plugin, payload: ServedPayload, path: str
) -> mcpservers.Read | mcpservers.NoServers:
    """What Pi can have of one MCP component."""
    others = (c.path for c in plugin.components if not isinstance(c, Mcp))
    hooks = {source.path for source in payload.hooks.sources}
    if path in hooks or build.named_by(plugin, path, others):
        return mcpservers.NoServers("another component has it too")
    if not piextension.is_path(path):
        return mcpservers.NoServers(f"{PI_DATA} cannot state its path")
    data = payload.hooks.servers.get(path)
    if data is None:
        return mcpservers.NoServers("it is a directory")
    match mcpservers.read(HostName(market.origin), data):
        case mcpservers.NoServers() as none:
            return none
        case mcpservers.Read() as found if market.origin == HostName.CLAUDE.value:
            return _beside_manifest(plugin, payload, path, found)
        case mcpservers.Read() as found:
            return found


def _beside_manifest(
    plugin: Plugin, payload: ServedPayload, path: str, found: mcpservers.Read
) -> mcpservers.Read:
    """The servers of `.mcp.json` that `mcpServers` of the plugin does not replace.

    Claude reads that field in the catalog entry only when the plugin has no manifest.
    """
    if path != CLAUDE_MCP:
        return found
    files: dict[str, bytes | None] = {
        other: data for other, data in payload.hooks.servers.items() if other != path
    }
    manifest = claude_manifest(plugin)
    match manifest:
        case NoManifest():
            source = section(plugin.extensions, HostName.CLAUDE.value, "entry") or {}
        case dict():
            source = manifest
    stated = source.get("mcpServers")
    # A run covers such a path in plugin.json. Claude then starts no server of the file.
    passed_over = (
        isinstance(manifest, dict)
        and isinstance(stated, str)
        and stated.startswith("./")
        and steps_back(stated)
    )
    inline: list[tuple[str, bytes]] = []
    for item in stated if isinstance(stated, list) else [stated]:
        match item:
            case dict():
                inline.append((SERVERS, dumps({SERVERS: item})))
            case str() if passed_over:
                pass
            case str() if (named := item.removeprefix("./")) != path:
                file = payload.files.get(named)
                data = None if file is None else file.data
                # A run covers one path in plugin.json without a file, which Claude passes over.
                spelled = {"", ".", ".."}.isdisjoint(named.split("/"))
                owned = CLAUDE.owns(PluginPath.of_key(named))
                known = isinstance(stated, str) and isinstance(manifest, dict)
                if not (data is None and known and spelled and not owned):
                    files[named] = data
            case str() | list() | None | bool() | int() | float():
                pass
    return mcpservers.replaced(found, [*files.items(), *inline])


def _note_server_loss(
    build: Builder,
    plugin: Plugin,
    path: str,
    loss: mcpservers.Left | mcpservers.Lost | mcpservers.Idle,
) -> None:
    match loss:
        case mcpservers.Left(subject=subject, detail=detail):
            pass
        case (
            mcpservers.Lost(subject=subject, detail=why)
            | mcpservers.Idle(subject=subject, detail=why)
        ):
            detail = f"Pi does not get this server: {why}"
    build.note(plugin.name, Code.DROPPED, path + subject, detail)


def _only_profiles(plugin: Plugin, files: dict[str, File], written: dict[str, File]) -> None:
    """Reject another file in the directory of the profiles."""
    directory = PluginPath.of_key(pisubagents.DIRECTORY)
    for key, file in files.items():
        if PluginPath.of_key(key).within(directory) and (
            key not in written or file.data != written[key].data
        ):
            raise Rejected(
                "OUTPUT_CONFLICT",
                f"{plugin.name}: {key} is in {pisubagents.DIRECTORY}/, which holds only the "
                f"profiles that xchg writes for {pisubagents.KEY}",
            )


def _register_profiles(package: JsonObject, directories: list[str], owner: str) -> None:
    """Name the directories of the profiles. A value of the producer must already say the same."""
    if not directories:
        return
    value: JsonObject = {"agents": list[Json](directories)}
    if package.get(pisubagents.KEY, value) != value:
        raise Rejected(
            "OUTPUT_CONFLICT",
            f"{owner}: extensions.pi.package has another {pisubagents.KEY!r} value than the one "
            "that registers the profiles of xchg",
        )
    package[pisubagents.KEY] = value


class _Form(Enum):
    PROMPT = "prompt"
    PROFILE = "profile"


@dataclass(frozen=True, slots=True)
class _Written:
    """A file that xchg makes from an agent."""

    form: _Form
    path: str


def _note_description(
    build: Builder, plugin: Plugin, agent: Agent, source: bytes, made: _Written
) -> bool:
    """Whether the file has the description of the agent file, or none for none. Report the rest."""
    if agent.description != agent.name:
        return True
    match agentfile.described(source):
        case Text():
            return True
        case Missing():
            build.note(plugin.name, Code.DERIVED, made.path, "The agent has no description")
            return True
        case Unread(reason):
            detail = (
                f"The {made.form.value} has the agent's name as its description, because xchg "
                f"cannot read the one in {agent.path}: {reason}"
            )
            build.note(plugin.name, Code.DERIVED, made.path, detail)
            return False


def _note_profile(
    build: Builder, plugin: Plugin, agent: Agent, limit: pisubagents.Limit, target: str
) -> None:
    """Report the profile, and each fact of the agent that it does not state as the IR does."""
    tools = f"only {', '.join(limit.tools)}" if limit.tools else "no tool"
    detail = (
        f"Converted {agent.path} to a profile for the {pisubagents.KEY} package, in which the "
        f"agent has {tools}; Pi without that package has only the prompt"
    )
    build.note(plugin.name, Code.REWRITTEN, target, detail)
    for name in limit.left_out:
        detail = (
            f"Agent {agent.name!r} may use {name!r}: xchg knows no Pi tool for it, so the profile "
            "does not have it"
        )
        build.note(plugin.name, Code.DROPPED, target, detail)
    for larger in limit.larger:
        detail = (
            f"Agent {agent.name!r} may use {', '.join(larger.names)}: the profile has "
            f"{', '.join(larger.written)} for it, and so also the work of {', '.join(larger.more)}"
        )
        build.note(plugin.name, Code.UNSUPPORTED, target, detail)


LAUNCH_MODEL = (
    "a model name of another host can fail the launch of the agent, so xchg writes no 'model' line"
)


def _prompt_path(market: str, agent: Agent) -> str:
    """The file of a prompt, directly in `prompts/`. A name that leads elsewhere rejects."""
    path = canonical(f"prompts/{market}-{agent.name}.md")
    if "/" in agent.name:
        raise Rejected("UNSAFE_PATH", f"agent {agent.name!r} has a name that is a path")
    return path


def _note_no_profile(
    build: Builder, plugin: Plugin, agent: Agent, reason: pisubagents.NoProfile
) -> None:
    detail = (
        f"Agent {agent.name!r} gets no profile for {pisubagents.KEY}, so on Pi it is only a "
        f"prompt: {reason.value}"
    )
    build.note(plugin.name, Code.DROPPED, agent.path, detail)
    _note_model(build, plugin, agent, agent.path, PROMPT_MODEL)


def _note_model(build: Builder, plugin: Plugin, agent: Agent, subject: str, reason: str) -> None:
    """Report the model of an agent with a tool limit. `base` reports that of each other one."""
    match agent.model:
        case InheritedModel():
            return
        case NativeModel(host=host, name=model):
            detail = f"Agent {agent.name!r} runs on the {host} model {model!r}: {reason}"
            build.note(plugin.name, Code.DROPPED, subject, detail)


def _note_skills(
    build: Builder, plugin: Plugin, agent: Agent, skills: pisubagents.Skills, target: str
) -> None:
    if skills.stated:
        names = ", ".join(skill.name for skill in skills.stated)
        detail = (
            f"Agent {agent.name!r} preloads {names}: in {pisubagents.KEY} the agent starts with "
            "the name, description, and location of each skill, and it must read the text itself"
        )
        build.note(plugin.name, Code.UNSUPPORTED, target, detail)
    for skill, reason in skills.refused:
        detail = (
            f"Agent {agent.name!r} preloads {skill.name}: {reason.value}, so the profile does not "
            "name it"
        )
        build.note(plugin.name, Code.DROPPED, target, detail)


def _note_same_names(build: Builder, packages: list[Packaged], skills: dict[str, Json]) -> None:
    """Report what the aggregate package takes from another plugin, because it has the name first.

    `pi-subagents` keeps the first agent of a name, in the order of the listed directories, and an
    aggregate package lists only the first skill of a name.
    """
    first: dict[str, str] = {}
    owners = {
        f"./{packaged.path}/{skill.path}": packaged.plugin.name
        for packaged in packages
        for skill in packaged.plugin.of(Skill)
    }
    for packaged in sorted(packages, key=lambda one: f"./{one.path}/{pisubagents.DIRECTORY}"):
        plugin = packaged.plugin.name
        for profile in packaged.profiles:
            owner = first.setdefault(profile.agent, plugin)
            if owner != plugin:
                detail = (
                    f"Agent {profile.agent!r} is in {owner} too: the aggregate package registers "
                    f"only the profile of {owner}"
                )
                build.note(plugin, Code.DUPLICATE_NAME, profile.target, detail)
                continue
            for skill in profile.skills:
                owner = owners[str(skills[pisubagents.skill_name(skill)])]
                if owner != plugin:
                    detail = (
                        f"Agent {profile.agent!r} preloads {skill.path}: the aggregate package has "
                        f"the skill of {owner} under this name, so the agent gets that one there"
                    )
                    build.note(plugin, Code.DUPLICATE_NAME, profile.target, detail)


def _note_same_servers(build: Builder, packages: list[Packaged]) -> None:
    """Report each server whose name an earlier plugin of the market has too.

    Pi refuses the second one, in the aggregate package and when both plugins are installed.
    """
    first: dict[str, str] = {}
    for packaged in packages:
        plugin = packaged.plugin.name
        for server in packaged.servers:
            owner = first.setdefault(server.name.namespace, plugin)
            if owner != plugin:
                detail = (
                    f"The plugin {owner!r} has a server with this name too, and Pi starts only the "
                    "first one that it loads"
                )
                subject = f"{server.path}:{server.name.text}"
                build.note(plugin, Code.DUPLICATE_NAME, subject, detail)


def _prompt_body(document: str) -> str:
    """The text of a prompt. An agent without instructions gives an empty line."""
    match agentfile.instructions(document):
        case Instructions(text):
            return text
        case NoInstructions():
            return "\n"


def literal(body: str) -> tuple[str, tuple[str, ...]]:
    """The body that Pi gives to the model as this text, and what Pi would replace in it.

    An escape has a `}`, which can end a default that was open. So one escape needs all of them.
    """
    last = body.rfind("}")
    tokens = tuple(
        dict.fromkeys(
            token[0]
            for token in _TOKEN.finditer(body)
            if token["default"] is None or token.end() <= last
        )
    )
    if not tokens:
        return body, ()
    return _TOKEN.sub(lambda token: _DOLLAR + token[0][1:], body), tokens


def _stem(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[0] if "." in base else base
