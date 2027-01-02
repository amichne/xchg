"""Amp directory plugins: `.amp/plugins/marketplace.json` plus bundles with a generated `index.js`.

The entrypoint registers every skill and returns every instruction file as hidden
context when an agent starts, read directly or through a producer-supplied loader
module (`extensions.amp.entrypoint.instructionLoader`). Agents, commands, `HOOKS` files, and MCP files
are copied as reference material. Hooks that the IR states as bindings are dropped. The shapes follow
Slopsentral's published `harness/amp` output; native Amp discovery is unverified here.

Ingest accepts only an `index.js` that this module would generate: it parses the
registered lists, regenerates the file, and requires identical bytes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xchg.discovery import AMP_ENTRYPOINT as ENTRYPOINT
from xchg.discovery import PACKAGE, Named
from xchg.findings import Code
from xchg.hosts.base import (
    AMP,
    Builder,
    Common,
    Convention,
    NoHookFile,
    Projection,
    Redundant,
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
    Instruction,
    LocalSource,
    Marketplace,
    Mcp,
    Plugin,
    RemoteSource,
    Skill,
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
from xchg.paths import File, read_required, read_tree, relative, utf8

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.paths import Root

CATALOG = AMP.layout.catalog
DESCRIPTION_LIMIT = 300
GUIDANCE = "skillResultGuidance"
LOADER = "instructionLoader"
LOADER_CALL = "loadInstructions(new URL('.', import.meta.url), "

_PARTS = re.compile(
    r"export const description = (?P<description>\".*\");\n.*?"
    r"const instructions = (?:loadInstructions\(new URL\('\.', import\.meta\.url\), )?"
    r"(?P<instructions>\[.*?\])(?:\);\n|\n    \.map).*?"
    r"for \(const path of (?P<skills>\[.*?\])\) \{"
    r"(?:.*?const guidance = (?P<guidance>\".*?\");\n)?",
    re.DOTALL,
)
_LOADER_IMPORT = re.compile(
    r"^import \{ loadInstructions \} from '\./(?P<loader>[^']+)';$", re.MULTILINE
)


def _literal(value: Json) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class Options:
    """Optional entrypoint behavior, from `extensions.amp.entrypoint`.

    `guidance` is text appended to scripted skill loads. `loader` is a module inside the
    plugin that exports `loadInstructions(baseUrl, paths)`; it returns the context blocks
    in place of reading each instruction file.
    """

    guidance: str | None = None
    loader: str | None = None


def entrypoint(
    plugin: str,
    description: str,
    instructions: list[str],
    skills: list[str],
    options: Options,
) -> bytes:
    """Render the Amp entrypoint."""
    guidance, loader = options.guidance, options.loader
    if loader is None:
        head = (
            "import { existsSync, readFileSync } from 'node:fs';\n"
            if guidance is not None
            else "import { readFileSync } from 'node:fs';\n"
        )
        load = (
            f"  const instructions = {_literal(list[Json](instructions))}\n"
            "    .map(path => readFileSync(new URL(path, import.meta.url), 'utf8').trim());\n"
        )
    else:
        head = ("import { existsSync } from 'node:fs';\n" if guidance is not None else "") + (
            f"import {{ loadInstructions }} from './{loader}';\n"
        )
        load = f"  const instructions = {LOADER_CALL}{_literal(list[Json](instructions))});\n"
    body = (
        f"\nexport const description = {_literal(description)};\n\n"
        "export default async function (amp) {\n"
        "  // Read required context before registering anything; a missing payload fails loading.\n"
        + load
    )
    if guidance is None:
        body += (
            f"  for (const path of {_literal(list[Json](skills))}) {{\n"
            "    await amp.registerSkill({ path });\n"
            "  }\n"
        )
    else:
        body += (
            "  const scriptedSkills = new Set();\n"
            f"  for (const path of {_literal(list[Json](skills))}) {{\n"
            "    await amp.registerSkill({ path });\n"
            "    if (existsSync(new URL(path + '/scripts/', import.meta.url))) {\n"
            f"      scriptedSkills.add({_literal(plugin + ':')} + path.slice('skills/'.length));\n"
            "    }\n"
            "  }\n"
        )
    body += (
        "  amp.on('agent.start', () => instructions.length === 0 ? undefined : ({\n"
        "    message: { content: instructions.join('\\n\\n'), display: false },\n"
        "  }));\n"
    )
    if guidance is not None:
        body += (
            "  if (scriptedSkills.size === 0) return;\n"
            f"  const guidance = {_literal(guidance)};\n"
            "  amp.on('tool.result', ({ tool, input, status, output }) => {\n"
            "    if (tool !== 'skill' || status !== 'done' || !scriptedSkills.has(input?.name)\n"
            "      || !Array.isArray(output?.content) "
            "|| output.content.some(part => part?.text === guidance)) return;\n"
            "    return { status, output: { ...output, content: [...output.content, "
            "{ type: 'text', text: guidance }] } };\n"
            "  });\n"
        )
    return (head + body + "}\n").encode()


class Amp:
    @property
    def convention(self) -> Convention:
        return AMP

    def ingest(self, root: Root) -> Marketplace:
        raw = obj(load(read_required(root, CATALOG), CATALOG), CATALOG)
        extras = without(raw, {"name", "plugins"})
        market = Marketplace(
            origin=AMP.name,
            name=identity(raw.get("name"), CATALOG + ".name"),
            extensions={"amp": {"marketplace": extras}} if extras else {},
            plugins=unique(
                tuple(
                    self._plugin(root, obj(entry, f"{CATALOG}.plugins[{i}]"))
                    for i, entry in enumerate(array(raw.get("plugins"), CATALOG + ".plugins"))
                )
            ),
        )
        return locked(root, AMP, market)

    def _plugin(self, root: Root, entry: JsonObject) -> Plugin:
        name = identity(entry.get("name"), "plugin entry name")
        path = AMP.layout.plugins + "/" + relative(text(entry.get("path"), f"{name}.path"))
        extension = kept_keys(AMP, entry)
        files = read_tree(root, path)
        package = obj(load(read_required(root, path + "/" + PACKAGE), f"{path}/{PACKAGE}"), PACKAGE)
        version = package.get("version")
        package_extras = without(package, {"type", "version"})
        if package_extras:
            extension["package"] = package_extras
        where = f"{path}/{ENTRYPOINT}"
        script = read_required(root, where)
        document = utf8(script, where)
        parts = _PARTS.search(document)
        if parts is None:
            raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: index.js is not a generated entry")
        description = str(load(parts["description"].encode(), where))
        instructions = list(texts(load(parts["instructions"].encode(), where), where))
        skills = list(texts(load(parts["skills"].encode(), where), where))
        stated = parts["guidance"]
        guidance = None if stated is None else str(load(stated.encode(), where))
        found = _LOADER_IMPORT.search(document)
        loader = None if found is None else relative(found["loader"])
        if entrypoint(name, description, instructions, skills, Options(guidance, loader)) != script:
            raise Rejected("UNSUPPORTED_ENTRYPOINT", f"{name}: index.js is not a generated entry")
        options: JsonObject = {}
        if guidance is not None:
            options[GUIDANCE] = guidance
        if loader is not None:
            options[LOADER] = loader
        if options:
            extension["entrypoint"] = options
        components: list[Component] = [
            *(skill_at(files, relative(p), AMP, name) for p in skills),
            *(Instruction(_stem(relative(p)), relative(p)) for p in instructions),
        ]
        shared = Common(
            version=version if isinstance(version, str) and version else None,
            description=description or None,
        )
        return plugin_from(
            name,
            LocalSource(path),
            shared,
            tuple(components),
            {"amp": extension} if extension else {},
        )

    def project(self, market: Marketplace, root: Path) -> Projection:
        build = Builder(AMP, market)
        catalog: JsonObject = {"name": market.name}
        extras = section(market.extensions, "amp", "marketplace")
        if extras is not None:
            catalog.update(without(extras, {"name", "plugins"}))
        for field, value in (("owner", market.owner), ("description", market.description)):
            if value is not None:
                build.note("", Code.DROPPED, field, "Amp catalogs have no such field")
        build.dropped("", market.extensions, Redundant())
        entries: list[Json] = []
        for plugin in build.plugins(root):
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
        build.note_unshown(plugin, frozenset())
        if isinstance(plugin.source, RemoteSource):
            build.note(plugin.name, Code.OMITTED, "source", "Amp catalogs list only local bundles")
            return None
        for field, value in (
            ("author", plugin.author),
            ("homepage", plugin.homepage),
            ("repository", plugin.repository),
            ("license", plugin.license),
            ("keywords", plugin.keywords or None),
        ):
            if value is not None:
                build.note(plugin.name, Code.DROPPED, field, "Amp bundles have no such field")
        place = build.places[plugin.name]
        path = place.path.removeprefix(AMP.layout.plugins + "/")
        entry: JsonObject = {"name": plugin.name, "path": path}
        entry.update(build.held_entry(plugin) or {})
        files = build.payload(market, plugin, root, Named())
        for key, file in files.items():
            build.put(place, key, file)
        build.report_found(plugin, files, Named(), NoHookFile.NO_HOOK_FILE)
        package: JsonObject = {"type": "module"}
        if plugin.version is not None:
            package["version"] = plugin.version
        package_extras = section(plugin.extensions, "amp", "package")
        if package_extras is not None:
            package.update(without(package_extras, {"type", "version"}))
        build.put_json(place, PACKAGE, package)
        build.put(place, ENTRYPOINT, File(self._entrypoint(build, plugin, files), 0o644))
        return entry

    def _entrypoint(  # noqa: C901 - one arm for each answer about a kind.
        self, build: Builder, plugin: Plugin, files: dict[str, File]
    ) -> bytes:
        description = plugin.description or ""
        if plugin.description is None:
            build.note(plugin.name, Code.DERIVED, "description", "Amp exports an empty description")
        elif len(description) > DESCRIPTION_LIMIT:
            description = description[:DESCRIPTION_LIMIT]
            build.note(
                plugin.name,
                Code.REWRITTEN,
                "description",
                f"Truncated to {DESCRIPTION_LIMIT} characters for the Amp export",
            )
        options = section(plugin.extensions, "amp", "entrypoint") or {}
        guidance = options.get(GUIDANCE)
        loader = options.get(LOADER)
        if loader is not None:
            if not isinstance(loader, str):
                raise Rejected("INVALID_EXTENSION", f"{plugin.name}: {LOADER} must be a path")
            loader = relative(loader)
            if loader not in files:
                raise Rejected(
                    "INVALID_EXTENSION", f"{plugin.name}: {LOADER} {loader} is not a plugin file"
                )
        else:
            for instruction in plugin.of(Instruction):  # the entrypoint reads each one as a file
                _ = component_file(files, instruction, plugin.name)
        for component in plugin.components:
            match component:
                case Skill() | Instruction():
                    pass
                case HookBindings():
                    build.lose_bindings(plugin, component, "amp registers no hook from a bundle")
                case Agent() | Command() | Hooks() | Mcp():
                    build.note(
                        plugin.name,
                        Code.REFERENCE_ONLY,
                        component.path,
                        f"Amp bundles do not register {component.kind.value} components",
                    )
        return entrypoint(
            plugin.name,
            description,
            [c.path for c in sorted(plugin.of(Instruction), key=lambda c: c.name)],
            [c.path for c in sorted(plugin.of(Skill), key=lambda c: c.name)],
            Options(guidance if isinstance(guidance, str) else None, loader),
        )


def _stem(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[0] if "." in base else base
