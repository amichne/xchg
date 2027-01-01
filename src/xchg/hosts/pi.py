"""Pi packages: `.pi/<marketplace>/` holds a catalog, an aggregate package, and plugin packages.

Each plugin is a Pi package whose `package.json` lists skills, prompts, and a
generated `native.ts` extension. Agents become prompts that keep only their
description, or that have the agent's name when xchg cannot read it. Commands are prompts already. `native.ts` takes one of two forms:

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
from typing import TYPE_CHECKING, assert_never

from xchg import blockyaml, hookformat, yamltext
from xchg.discovery import Named
from xchg.findings import Code
from xchg.frontmatter import DELIMITER, Framed, Unclear, Unframed, split
from xchg.hookformat import Format
from xchg.hosts.base import (
    PI,
    Builder,
    Common,
    Convention,
    Projection,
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
from xchg.paths import File, holders, read_required, read_tree, relative, utf8
from xchg.yamltext import Missing, Text, Unread

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hookformat import Drop
    from xchg.paths import Root
    from xchg.yamltext import Reading

CATALOG = "marketplace.json"
PACKAGE = "package.json"
ENTRYPOINT = "native.ts"
RUNTIME = "runtime"
API = "@earendil-works/pi-coding-agent"
KEYWORD = "pi-package"
EVENTS = ("SessionStart", "UserPromptSubmit", "Stop")
DEFAULT_TIMEOUT = 30
GENERATED = {"name", "version", "description", "type", "keywords", "pi"}
NPM_FIELDS = ("homepage", "repository", "license")
_RUNTIME_FORM = re.compile(r"^import \{ register \} from '\./(?P<runtime>[^']+)';$", re.MULTILINE)
_NOT_RAW = re.compile("[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]")
"""The characters that JSON keeps in a string, and that end a line or are refused in some YAML."""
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
        build.dropped("", market.extensions, {})
        entries: list[Json] = []
        packages: list[tuple[Plugin, str, JsonObject]] = []
        for plugin in market.plugins:
            projected = self._project_plugin(build, market, plugin, root)
            if projected is not None:
                path = build.places[plugin.name].path.removeprefix(base + "/")
                entry: JsonObject = {"name": plugin.name, "path": path}
                entry.update(build.held_entry(plugin) or {})
                entries.append(entry)
                packages.append((plugin, path, projected))
        catalog["plugins"] = entries
        build.json(base + "/" + CATALOG, catalog)
        build.json(base + "/" + PACKAGE, self._aggregate(build, market, packages))
        return build.done()

    def _aggregate(
        self, build: Builder, market: Marketplace, packages: list[tuple[Plugin, str, JsonObject]]
    ) -> JsonObject:
        """One package that installs every plugin from its path; a skill name registers once."""
        versions = sorted({p.version for p, _, _ in packages if p.version is not None})
        if len(versions) > 1:
            raise Rejected("INVALID_SHAPE", "A Pi aggregate package needs one shared version")
        skills: dict[str, Json] = {}
        prompts: list[str] = []
        extensions: list[Json] = []
        for _, path, package in packages:
            resources = obj(package["pi"], "pi")
            for skill in texts(resources["skills"], "pi.skills"):
                _ = skills.setdefault(skill.rsplit("/", 1)[-1], f"./{path}/" + skill[2:])
            prompts += [f"./{path}/" + p[2:] for p in texts(resources["prompts"], "pi")]
            extensions += [f"./{path}/" + e[2:] for e in texts(resources["extensions"], "pi")]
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
        return result

    def _project_plugin(
        self, build: Builder, market: Marketplace, plugin: Plugin, root: Path
    ) -> JsonObject | None:
        build.dropped(plugin.name, plugin.extensions, redundant_fields(plugin))
        if isinstance(plugin.source, RemoteSource):
            build.note(plugin.name, Code.OMITTED, "source", "Pi catalogs list only local packages")
            return None
        place = build.places[plugin.name]
        files = build.payload(market, plugin, root, Named())
        stored = tuple(files)
        prompts = self._prompts(build, market, plugin, files)
        script = self._native(build, plugin, files, report=market.origin != PI.name)
        if script is not None:
            files[ENTRYPOINT] = File(script, 0o644)
        for component in plugin.components:
            reason = _unregistered_reason(component)
            if reason is not None:
                build.note(plugin.name, Code.REFERENCE_ONLY, component.path, reason)
        skills = [c.path for c in sorted(plugin.of(Skill), key=lambda c: c.name)]
        package = self._package(build, market, plugin)
        package["pi"] = _resources(skills, prompts, extension=script is not None)
        for key, file in files.items():
            build.put(place, key, file)
        build.report_found(plugin, stored, Named())
        build.put_json(place, PACKAGE, package)
        return package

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
            target = f"prompts/{market.name}-{agent.name}.md"
            reading, body = _agent(
                utf8(
                    component_file(files, agent, plugin.name).data,
                    f"{plugin.name}: {agent.path}",
                )
            )
            converted = f"Converted {agent.path} to a Pi prompt that keeps only its description"
            match reading:
                case Text(description):
                    pass
                case Missing():
                    description = agent.name
                    build.note(plugin.name, Code.DERIVED, target, "The agent has no description")
                case Unread(reason):
                    description = agent.name
                    converted = f"Converted {agent.path} to a Pi prompt"
                    build.note(
                        plugin.name,
                        Code.DERIVED,
                        target,
                        f"The prompt has the agent's name as its description, because xchg cannot"
                        f" read the one in {agent.path}: {reason}",
                    )
            header = f"---\ndescription: {_double_quoted(description)}\n---\n"
            data = (header + body).encode()
            existing = files.get(target)
            if existing is not None and existing.data != data:
                raise Rejected("OUTPUT_CONFLICT", f"{plugin.name}: {target} already exists")
            files[target] = File(data, 0o644)
            prompts.append(target)
            build.note(plugin.name, Code.REWRITTEN, target, converted)
        return sorted(prompts)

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


def _unregistered_reason(component: Component) -> str | None:
    """Why Pi never registers this kind, or None for a kind that a package can hold."""
    match component:
        case Skill() | Agent() | Command() | Hooks() | Instruction():
            return None
        case Mcp():
            return "Pi packages do not register MCP"
    assert_never(component)


def _double_quoted(text: str) -> str:
    """A string that JSON and each YAML version read as this text."""
    quoted = json.dumps(text, ensure_ascii=False)
    return _NOT_RAW.sub(lambda match: f"\\u{ord(match[0]):04x}", quoted)


def _agent(document: str) -> tuple[Reading, str]:
    """The description of an agent file, and its body.

    The body is the whole file when xchg does not know where the frontmatter ends.
    """
    description, body = _parts(document)
    return description, body.strip() + "\n"


def _with_plain_end(document: str) -> str:
    """The document without the spaces after the `---` that closes its frontmatter.

    YAML ends the first document at that line too.
    """
    lines = blockyaml.split(document)
    if not lines or blockyaml.bare(lines[0]) != DELIMITER:
        return document
    for number, line in enumerate(lines[1:], start=1):
        bare = blockyaml.bare(line)
        if bare.rstrip(" \t") == DELIMITER:
            lines[number] = DELIMITER + line[len(bare) :]
            break
    return "".join(lines)


def _parts(document: str) -> tuple[Reading, str]:
    match split(_with_plain_end(document)):
        case Unframed():
            return Missing(), document
        case Unclear(reason):
            return Unread(reason), document
        case Framed(lines, end) as frame:
            if any(line.startswith(DELIMITER) for line in frame.inner):
                return Unread("the frontmatter has another line that starts with '---'"), document
            return yamltext.read(frame.inner, "description"), "".join(lines[end + 1 :])


def _stem(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[0] if "." in base else base
