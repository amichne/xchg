"""Pi packages: `.pi/<marketplace>/` holds a catalog, an aggregate package, and plugin packages.

Each plugin is a Pi package whose `package.json` lists skills, prompts, and a
generated `native.ts` extension. Agents become prompts that keep only their
description, or that have the agent's name when xchg cannot read it. Each ends with the
placeholder for what the user types after the command. An agent with a tool limit also gets a
profile for the `pi-subagents` package, which `pisubagents.py` writes. Commands are prompts
already. `native.ts` takes one of two forms:

- With `extensions.pi.entrypoint.runtime`, a producer-supplied hook runtime inside
  the plugin, it calls that runtime's `register` with the plugin's instructions and
  command hooks. This is Slopsentral's form.
- Without one, it appends instruction files to the system prompt, and hook files
  stay reference material.

Ingest accepts only package resources and an entrypoint that this module would
generate. The shapes follow Slopsentral's Pi projection; native Pi loading is
unverified here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, assert_never

from xchg import agentfile, hookformat, pisubagents
from xchg.agentfile import Instructions, NoInstructions
from xchg.discovery import PACKAGE, Named
from xchg.discovery import PI_ENTRYPOINT as ENTRYPOINT
from xchg.findings import Code
from xchg.headervalue import quoted
from xchg.hookformat import Format
from xchg.hosts.base import (
    PI,
    PROMPT_MODEL,
    Builder,
    Common,
    Convention,
    NoHookFile,
    Projection,
    Redundant,
    common,
    component_file,
    kept_keys,
    locked,
    plugin_from,
    redundant_fields,
    section,
    skill_at,
)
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
    identity,
    load,
    obj,
    text,
    texts,
    without,
)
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
    from pathlib import Path

    from xchg.hookformat import Drop
    from xchg.paths import Root

CATALOG = "marketplace.json"
RUNTIME = "runtime"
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
_SIMPLE_FORM = re.compile(
    r"^const instructions = (?P<instructions>\[.*?\]);$", re.MULTILINE | re.DOTALL
)


def _ignore(_subject: str, _detail: str) -> None:
    return None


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
    """What a plugin's `native.ts` registers, and the runtime module it delegates hooks to."""

    plugin: str
    instructions: list[str]
    hooks: list[Hooks]
    runtime: str | None


def native(entry: Native, files: dict[str, File], *, drop: Drop = _ignore) -> bytes | None:
    """Render `native.ts`, or None when the plugin has nothing for an extension to do."""
    plugin, instructions, hooks, runtime = (
        entry.plugin,
        entry.instructions,
        entry.hooks,
        entry.runtime,
    )
    if runtime is not None:
        if not instructions and not hooks:
            return None
        adapter: JsonObject = {
            "plugin": plugin,
            "instructions": list[Json](instructions),
            "hooks": _hook_entries(plugin, hooks, files, drop),
        }
        return (
            "import { fileURLToPath } from 'node:url';\n"
            f"import type {{ ExtensionAPI }} from '{API}';\n"
            f"import {{ register }} from './{runtime}';\n"
            "export default function (pi: ExtensionAPI) { register(pi, fileURLToPath(new URL('.', "
            + _ADAPTER
            + json.dumps(adapter, indent=2, ensure_ascii=False)
            + "); }\n"
        ).encode()
    if not instructions:
        return None
    listing = json.dumps(list[Json](instructions), indent=2, ensure_ascii=False)
    return (
        "import { readFileSync } from 'node:fs';\n"
        f"import type {{ ExtensionAPI }} from '{API}';\n\n"
        f"const instructions = {listing};\n\n"
        "export default function (pi: ExtensionAPI) {\n"
        "  pi.on('before_agent_start', (event) => ({\n"
        "    systemPrompt: [event.systemPrompt, ...instructions.map(path =>\n"
        "      readFileSync(new URL(path, import.meta.url), 'utf8').trim())].join('\\n\\n'),\n"
        "  }));\n"
        "}\n"
    ).encode()


def _parse_native(name: str, script: str) -> tuple[list[str], list[str], str | None]:
    """Recover instruction paths, hook names, and the runtime from a generated entrypoint."""
    where = f"{name}: {ENTRYPOINT}"
    runtime = _RUNTIME_FORM.search(script)
    if runtime is not None:
        start = script.find(_ADAPTER)
        if start < 0 or not script.endswith("); }\n"):
            raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: native.ts is not generated")
        adapter = obj(load(script[start + len(_ADAPTER) : -5].encode(), where), ENTRYPOINT)
        hooks: list[str] = []
        for item in array(adapter.get("hooks"), ENTRYPOINT + ".hooks"):
            hook = text(obj(item, ENTRYPOINT).get("name"), ENTRYPOINT + ".hooks[].name")
            if hook not in hooks:
                hooks.append(hook)
        return list(texts(adapter.get("instructions"), ENTRYPOINT)), hooks, runtime["runtime"]
    simple = _SIMPLE_FORM.search(script)
    if simple is None:
        raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: native.ts is not generated")
    return list(texts(load(simple["instructions"].encode(), where), where)), [], None


def _resources(skills: list[str], prompts: list[str], *, extension: bool) -> JsonObject:
    return {
        "skills": ["./" + s for s in skills],
        "prompts": ["./" + p for p in prompts],
        "extensions": ["./" + ENTRYPOINT] if extension else [],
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
        has_native = texts(resources.get("extensions", []), "pi.extensions") == ("./" + ENTRYPOINT,)
        instructions: list[str] = []
        hooks: list[str] = []
        runtime: str | None = None
        if has_native:
            where = path + "/" + ENTRYPOINT
            script = utf8(read_required(root, where), where)
            instructions, hooks, runtime = _parse_native(name, script)
        hook_components = [Hooks(h, f"hooks/{h}.hooks.json") for h in hooks]
        if any(h.path not in files for h in hook_components):
            raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: native.ts names a missing hook")
        components: list[Component] = [
            *(skill_at(files, s, PI, name) for s in skills),
            *(Command(_stem(p), p) for p in prompts),
            *(Instruction(_stem(p), relative(p)) for p in instructions),
            *hook_components,
        ]
        regenerated = native(Native(name, instructions, hook_components, runtime), files)
        if (regenerated is not None) != has_native or (
            regenerated is not None and regenerated != files[ENTRYPOINT].data
        ):
            raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: native.ts is not generated")
        if _resources(skills, prompts, extension=has_native) != resources:
            raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: package.json pi is not generated")
        extension = kept_keys(PI, entry)
        extras = without(package, {*GENERATED, "author", *NPM_FIELDS})
        if package.get("name") != f"{market}-pi-{name}":
            extras["name"] = package.get("name")
        if extras:
            extension["package"] = extras
        if runtime is not None:
            extension["entrypoint"] = {RUNTIME: runtime}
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
        for plugin in market.plugins:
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
        return result

    def _project_plugin(
        self, build: Builder, market: Marketplace, plugin: Plugin, root: Path
    ) -> Packaged | None:
        build.dropped(plugin.name, plugin.extensions, redundant_fields(plugin))
        if isinstance(plugin.source, RemoteSource):
            build.note(plugin.name, Code.OMITTED, "source", "Pi catalogs list only local packages")
            return None
        place = build.places[plugin.name]
        files = build.payload(market, plugin, root, Named())
        stored = tuple(files)
        prompts = self._prompts(build, market, plugin, files)
        profiles = self._profiles(build, plugin, files)
        script = self._native(build, plugin, files, report=market.origin != PI.name)
        if script is not None:
            files[ENTRYPOINT] = File(script, 0o644)
        for hooks in plugin.of(HookBindings):
            build.lose_bindings(plugin, hooks, "the Pi extension of xchg does not serve hooks yet")
        for component in plugin.components:
            reason = _unregistered_reason(component)
            if reason is not None:
                build.note(plugin.name, Code.REFERENCE_ONLY, component.path, reason)
        skills = [c.path for c in sorted(plugin.of(Skill), key=lambda c: c.name)]
        package = self._package(build, market, plugin)
        _register_profiles(package, [f"./{pisubagents.DIRECTORY}"] if profiles else [], plugin.name)
        package["pi"] = _resources(skills, prompts, extension=script is not None)
        for key, file in files.items():
            build.put(place, key, file)
        build.report_found(plugin, stored, Named(), NoHookFile.NO_HOOK_FILE)
        build.put_json(place, PACKAGE, package)
        path = place.path.removeprefix(PI.layout.tree(market.name) + "/")
        return Packaged(plugin, path, package, profiles)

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
        self, build: Builder, plugin: Plugin, files: dict[str, File]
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
            data = pisubagents.profile(name, agent, limit, body, skills.named)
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

    def _native(
        self, build: Builder, plugin: Plugin, files: dict[str, File], *, report: bool
    ) -> bytes | None:
        """Generate the entrypoint; a Pi origin already reported its adapter's losses."""
        options = section(plugin.extensions, "pi", "entrypoint") or {}
        runtime = options.get(RUNTIME)
        runtime = relative(runtime) if isinstance(runtime, str) else None
        if runtime is not None and runtime not in files:
            raise Rejected("MISSING_COMPONENT", f"{plugin.name}: Pi runtime {runtime} is missing")
        if runtime is None:
            for instruction in plugin.of(Instruction):  # native.ts reads each one as a file
                _ = component_file(files, instruction, plugin.name)
        registered: list[Hooks] = []
        for hook in plugin.of(Hooks):
            if runtime is not None and hook.path == f"hooks/{hook.name}.hooks.json":
                registered.append(hook)
            else:
                reason = (
                    "Pi registers hooks only through a runtime named in extensions.pi.entrypoint"
                    if runtime is None
                    else "The Pi runtime registers only hooks/<name>.hooks.json"
                )
                build.note(plugin.name, Code.REFERENCE_ONLY, hook.path, reason)

        def drop(subject: str, detail: str) -> None:
            if report:
                build.note(plugin.name, Code.DROPPED, subject, detail)

        instructions = [c.path for c in sorted(plugin.of(Instruction), key=lambda c: c.name)]
        return native(Native(plugin.name, instructions, registered, runtime), files, drop=drop)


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


def _unregistered_reason(component: Component) -> str | None:
    """Why Pi never registers this kind, or None for a kind that a package can hold."""
    match component:
        case Skill() | Agent() | Command() | Hooks() | Instruction():
            return None
        case HookBindings():
            return None  # `_project_plugin` reports each one
        case Mcp():
            return "Pi packages do not register MCP"
    assert_never(component)


def _stem(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[0] if "." in base else base
