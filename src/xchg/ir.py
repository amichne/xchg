"""The host-neutral marketplace representation and its strict JSON codec.

The IR is referential: components name paths inside a plugin directory, and the
bytes stay in the source tree. Only `HookBindings` states its content itself.
`origin` names the host whose conventions those bytes follow, so a projection
knows which files it must translate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, ClassVar

from xchg import governs, hookbinding
from xchg import presentation as presented
from xchg import skillpresentation as skilllooks
from xchg.jsonvalue import (
    MAX_DEPTH,
    Json,
    JsonObject,
    Rejected,
    array,
    exact,
    identity,
    member,
    obj,
    optional_text,
    string,
    text,
    texts,
)
from xchg.layout import LAYOUTS
from xchg.paths import SKIPPED, PluginPath, canonical, first_nested

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Set as AbstractSet

    from xchg.governs import GovernedAction
    from xchg.hookbinding import Binding
    from xchg.presentation import Presentation
    from xchg.skillpresentation import SkillPresentation

TYPE = "XCHG_MARKETPLACE"
SCHEMA_VERSION = 9
MAX_IR_DEPTH = MAX_DEPTH + 5
"""The depth of the deepest IR that ingest prints.

One object holds a value in a plugin manifest. Six levels hold it in the IR: marketplace,
plugins, plugin, extensions, host, and section. Every other host value moves fewer levels.
"""


class Kind(StrEnum):
    SKILL = "SKILL"
    AGENT = "AGENT"
    COMMAND = "COMMAND"
    HOOKS = "HOOKS"
    """A hook file in the form of the origin host."""
    HOOK_BINDINGS = "HOOK_BINDINGS"
    """Hooks without a host, which the component itself states."""
    MCP = "MCP"
    INSTRUCTION = "INSTRUCTION"
    """Plain guidance text that a host may load as context; no shared registration exists."""


class Invocation(StrEnum):
    """Who may start a skill."""

    IMPLICIT = "IMPLICIT"
    """The user by name, or the model on its own."""
    EXPLICIT_ONLY = "EXPLICIT_ONLY"
    """Only the user."""
    MODEL_ONLY = "MODEL_ONLY"
    """Only the model."""


@dataclass(frozen=True, slots=True)
class Person:
    name: str
    email: str | None = None
    url: str | None = None


@dataclass(frozen=True, slots=True)
class LocalSource:
    """A plugin directory relative to the marketplace root."""

    path: str


@dataclass(frozen=True, slots=True)
class RemoteSource:
    """A host-native source spec that xchg carries but does not fetch.

    So the plugin has no component: a projection would copy none, and no finding would say it.
    """

    host: str
    spec: JsonObject


@dataclass(frozen=True, slots=True)
class ComposedSource:
    """A plugin with no directory: its components and files name their own sources."""


type Source = LocalSource | RemoteSource | ComposedSource


@dataclass(frozen=True, slots=True)
class FileRef:
    """A support file or directory copied into a composed plugin without registration."""

    path: str
    source: str
    host: str | None = None
    """The one host that gets the file, such as a module that only its runtime loads. None is
    every host."""


@dataclass(frozen=True, slots=True)
class _Unit:
    """What every component has. A fact of one kind is a required field on that kind's type."""

    kind: ClassVar[Kind]
    name: str
    path: str


@dataclass(frozen=True, slots=True)
class _Placed(_Unit):
    """A component whose bytes are at its path in the source tree."""

    source: str | None = None
    """For a composed plugin, the marketplace-relative file or directory copied to `path`."""


@dataclass(frozen=True, slots=True)
class Skill(_Placed):
    kind: ClassVar[Kind] = Kind.SKILL
    invocation: Invocation = field(kw_only=True)
    governs: tuple[GovernedAction, ...] = field(kw_only=True)
    """The edits and commands that the skill has the procedure for; it may be empty."""
    presentation: SkillPresentation | None = field(default=None, kw_only=True)


class Capability(StrEnum):
    """One thing that an agent can do with tools. The order here is the order in `OnlyTools`."""

    READ = "READ"
    """Read a file."""
    SEARCH = "SEARCH"
    """Find files by name, and text in files."""
    FILE_EDIT = "FILE_EDIT"
    """Create a file, and change one."""
    SHELL = "SHELL"
    """Run a shell command."""


@dataclass(frozen=True, slots=True)
class EveryTool:
    """The agent has every tool of its host."""


@dataclass(frozen=True, slots=True)
class NoTool:
    """The agent has no tool at all."""


@dataclass(frozen=True, slots=True)
class OnlyTools:
    """The agent has only these. One set of capabilities has one spelling: no repeat, one order."""

    names: tuple[Capability, ...]

    def __post_init__(self) -> None:
        if not self.names:
            raise Rejected("EMPTY_TOOLS", "ONLY must name at least one capability")
        repeated = next((n for i, n in enumerate(self.names) if n in self.names[:i]), None)
        if repeated is not None:
            raise Rejected("DUPLICATE_TOOL", f"ONLY names {repeated.value} twice")
        ordered = [name for name in Capability if name in self.names]
        if list(self.names) != ordered:
            raise Rejected("UNORDERED_TOOLS", f"ONLY must have the order {', '.join(ordered)}")


@dataclass(frozen=True, slots=True)
class NativeTools:
    """The tool names of one host, verbatim, because no `OnlyTools` says the same."""

    host: str
    names: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.names:
            raise Rejected("EMPTY_TOOLS", f"NATIVE must name at least one tool of {self.host}")


type Tools = EveryTool | NoTool | OnlyTools | NativeTools


@dataclass(frozen=True, slots=True)
class InheritedModel:
    """The host chooses the model, as it does for an agent that names none."""


@dataclass(frozen=True, slots=True)
class NativeModel:
    """A model by the name that one host has for it. No name is good on every host."""

    host: str
    name: str


type Model = InheritedModel | NativeModel


class Apps(StrEnum):
    """Whether an agent can use the app connectors of its session, such as one for GitHub.

    There is no `ON`: the documentation of Codex lets an agent file reduce what the session has,
    and names no way to add to it.
    """

    HOST_DEFAULT = "HOST_DEFAULT"
    """The author states nothing, so the host decides."""
    OFF = "OFF"
    """The agent uses none of them."""


@dataclass(frozen=True, slots=True)
class Agent(_Placed):
    kind: ClassVar[Kind] = Kind.AGENT
    description: str = field(kw_only=True)
    """When to use the agent, as a host reads it. It is not empty, and it can have line breaks."""
    tools: Tools = field(kw_only=True)
    model: Model = field(kw_only=True)
    skills: tuple[str, ...] = field(kw_only=True)
    """The names of the skills that the agent preloads, in the order of its author.

    `Plugin` admits only names of its own skills, each once. It may be empty.
    """
    apps: Apps = field(kw_only=True)

    def __post_init__(self) -> None:
        if not self.description:
            raise Rejected("EMPTY_DESCRIPTION", f"agent {self.path!r} has an empty description")


@dataclass(frozen=True, slots=True)
class Command(_Placed):
    kind: ClassVar[Kind] = Kind.COMMAND


@dataclass(frozen=True, slots=True)
class Hooks(_Placed):
    kind: ClassVar[Kind] = Kind.HOOKS


type SomeBindings = tuple[Binding, *tuple[Binding, ...]]


@dataclass(frozen=True, slots=True)
class HookBindings(_Unit):
    """Hooks that the IR states itself, so the component has no `source` and no file is read for it.

    An ingest gives them for a hook file that xchg writes back with the same bytes, and for the hooks
    of a Pi package. `path` is the file that a host with one hook file for each component gets. No other component and no support file of
    the plugin has it.
    """

    kind: ClassVar[Kind] = Kind.HOOK_BINDINGS
    bindings: SomeBindings

    def __post_init__(self) -> None:
        _ = some_bindings(self.bindings, f"{self.kind.value} {self.path!r}")


def some_bindings(bindings: tuple[Binding, ...], where: str) -> SomeBindings:
    """At least one binding. A component without one would state nothing that a host can run."""
    if not bindings:
        raise Rejected("EMPTY_HOOKS", f"{where} must state at least one binding")
    first, *others = bindings
    return (first, *others)


@dataclass(frozen=True, slots=True)
class Mcp(_Placed):
    kind: ClassVar[Kind] = Kind.MCP


@dataclass(frozen=True, slots=True)
class Instruction(_Placed):
    kind: ClassVar[Kind] = Kind.INSTRUCTION


type PlacedComponent = Skill | Agent | Command | Hooks | Mcp | Instruction
"""Each kind whose bytes the source tree holds."""
type Component = PlacedComponent | HookBindings


@dataclass(frozen=True, slots=True)
class Plugin:
    name: str
    source: Source
    version: str | None = None
    description: str | None = None
    author: Person | None = None
    homepage: str | None = None
    repository: str | None = None
    license: str | None = None
    keywords: tuple[str, ...] = ()
    presentation: Presentation | None = None
    components: tuple[Component, ...] = ()
    files: tuple[FileRef, ...] = ()
    extensions: JsonObject = field(default_factory=dict[str, Json])

    def __post_init__(self) -> None:
        admit_preloads(self.name, self.of(Agent), {skill.name for skill in self.of(Skill)})
        _admit_hook_paths(self)
        if self.presentation is not None and isinstance(self.source, RemoteSource):
            raise Rejected(
                "INVALID_SHAPE",
                f"{self.name}: xchg writes a REMOTE plugin as its host states it, so its "
                "presentation stays in the extension of that host",
            )

    def of[C: Component](self, kind: type[C]) -> tuple[C, ...]:
        return tuple(c for c in self.components if isinstance(c, kind))

    def files_for(self, host: str) -> tuple[FileRef, ...]:
        """The support files that this host gets."""
        return tuple(file for file in self.files if file.host in (None, host))

    @property
    def placed(self) -> tuple[PlacedComponent, ...]:
        """The components that the source tree holds, and so those that can name a source."""
        return tuple(c for c in self.components if not isinstance(c, HookBindings))


def admit_preloads(plugin: str, agents: Iterable[Agent], skills: AbstractSet[str]) -> None:
    """Reject an agent that preloads a name that is no skill of its plugin, or one name twice.

    Ingest and `decode` both build a `Plugin`, so neither can go around this check.
    """
    for agent in agents:
        seen: set[str] = set()
        for name in agent.skills:
            if name not in skills:
                raise Rejected(
                    "UNKNOWN_PRELOAD",
                    f"{plugin}: agent {agent.path!r} preloads {name!r}, "
                    "which is the name of no SKILL component of this plugin",
                )
            if name in seen:
                raise Rejected(
                    "DUPLICATE_PRELOAD", f"{plugin}: agent {agent.path!r} preloads {name!r} twice"
                )
            seen.add(name)


def _admit_hook_paths(plugin: Plugin) -> None:
    """Reject another use of the path of a `HookBindings`, whose file a projection would write.

    A directory in `files` can also hold a file at the path. Only a projection reads it.

    Ingest and `decode` both build a `Plugin`, so neither can go around this check.
    """
    for hooks in plugin.of(HookBindings):
        sharing = [component for component in plugin.components if component.path == hooks.path]
        if len(sharing) > 1:
            kinds = " and ".join(component.kind.value for component in sharing)
            raise Rejected(
                "DUPLICATE_HOOKS",
                f"{plugin.name}: {kinds} components share the path {hooks.path!r}, which is for "
                "the hooks of one HOOK_BINDINGS component",
            )
        if any(file.path == hooks.path for file in plugin.files):
            raise Rejected(
                "OUTPUT_CONFLICT",
                f"{plugin.name}: 'files' names the path {hooks.path!r}, which is for the hooks of "
                "one HOOK_BINDINGS component",
            )


@dataclass(frozen=True, slots=True)
class Provenance:
    """Where the marketplace came from, as stated by its producer; xchg never invents it."""

    source_digest: str | None = None
    generated_at: str | None = None


@dataclass(frozen=True, slots=True)
class Marketplace:
    """Every `LOCAL` plugin has a directory of its own, where its origin host keeps no file."""

    origin: str
    name: str
    plugins: tuple[Plugin, ...]
    owner: Person | None = None
    description: str | None = None
    provenance: Provenance | None = None
    extensions: JsonObject = field(default_factory=dict[str, Json])

    def __post_init__(self) -> None:
        _admit_directories(self)
        _admit_files(self)


def _admit_files(market: Marketplace) -> None:
    """Reject a path that Git owns: it commits nothing there, and reads its settings and hooks."""
    for plugin in market.plugins:
        for unit in (*plugin.components, *plugin.files):
            if SKIPPED in PluginPath.of_key(unit.path).parts:
                raise Rejected(
                    "UNSAFE_PATH", f"{plugin.name}: {unit.path} is inside a {SKIPPED} directory"
                )


def _admit_directories(market: Marketplace) -> None:
    """Reject a plugin directory that a projection to the origin host could not write back.

    Ingest and `decode` both build a `Marketplace`, so neither can go around this check.
    """
    layout = LAYOUTS.get(market.origin)
    host_files = () if layout is None else layout.files(market.name)
    directories: list[tuple[PluginPath, str]] = []
    for plugin in market.plugins:
        if not isinstance(plugin.source, LocalSource):
            continue
        path = PluginPath.of_key(canonical(plugin.source.path))
        if SKIPPED in path.parts:
            raise Rejected("UNSAFE_PATH", f"{plugin.name}: {path} is inside a {SKIPPED} directory")
        for name in host_files:
            file = PluginPath.of_key(name)
            if file.within(path) or path.within(file):
                raise Rejected(
                    "UNSAFE_PATH", f"{plugin.name}: {path} is the place of {name}, a host file"
                )
        directories.append((path, plugin.name))
    nested = first_nested(directories)
    if nested is not None:
        (outer, holder), (inner, name) = nested
        raise Rejected("UNSAFE_PATH", f"{name}: {inner} is in {outer}, the directory of {holder}")


def person(value: Json, where: str) -> Person:
    raw = exact(obj(value, where), {"name", "email", "url"}, where)
    return Person(
        text(raw.get("name"), where + ".name"),
        optional_text(raw, "email", where),
        optional_text(raw, "url", where),
    )


def person_json(value: Person) -> JsonObject:
    result: JsonObject = {"name": value.name}
    if value.email is not None:
        result["email"] = value.email
    if value.url is not None:
        result["url"] = value.url
    return result


def tools(value: Json, where: str) -> Tools:
    raw = obj(value, where)
    match raw.get("type"):
        case "EVERY":
            _ = exact(raw, {"type"}, where)
            return EveryTool()
        case "NONE":
            _ = exact(raw, {"type"}, where)
            return NoTool()
        case "ONLY":
            names = texts(exact(raw, {"type", "names"}, where).get("names"), where + ".names")
            return OnlyTools(tuple(_capability(name, where + ".names[]") for name in names))
        case "NATIVE":
            _ = exact(raw, {"type", "host", "names"}, where)
            host = identity(raw.get("host"), where + ".host")
            return NativeTools(host, texts(raw.get("names"), where + ".names"))
        case _:
            raise Rejected("INVALID_SHAPE", f"{where}.type must be EVERY, NONE, ONLY, or NATIVE")


def _capability(name: str, where: str) -> Capability:
    try:
        return Capability(name)
    except ValueError as error:
        raise Rejected(
            "UNKNOWN_CAPABILITY", f"{where} is {name!r}, not one of {', '.join(Capability)}"
        ) from error


def tools_json(value: Tools) -> JsonObject:
    match value:
        case EveryTool():
            return {"type": "EVERY"}
        case NoTool():
            return {"type": "NONE"}
        case OnlyTools(names):
            return {"type": "ONLY", "names": [name.value for name in names]}
        case NativeTools(host, names):
            return {"type": "NATIVE", "host": host, "names": list[Json](names)}


def model(value: Json, where: str) -> Model:
    raw = obj(value, where)
    match raw.get("type"):
        case "INHERIT":
            _ = exact(raw, {"type"}, where)
            return InheritedModel()
        case "NATIVE":
            _ = exact(raw, {"type", "host", "name"}, where)
            return NativeModel(
                identity(raw.get("host"), where + ".host"), text(raw.get("name"), where + ".name")
            )
        case _:
            raise Rejected("INVALID_SHAPE", f"{where}.type must be INHERIT or NATIVE")


def model_json(value: Model) -> JsonObject:
    match value:
        case InheritedModel():
            return {"type": "INHERIT"}
        case NativeModel(host, name):
            return {"type": "NATIVE", "host": host, "name": name}


def provenance(value: Json, where: str) -> Provenance:
    raw = exact(obj(value, where), {"sourceDigest", "generatedAt"}, where)
    result = Provenance(
        optional_text(raw, "sourceDigest", where), optional_text(raw, "generatedAt", where)
    )
    if result == Provenance():
        raise Rejected("INVALID_SHAPE", f"{where} must state at least one value")
    return result


def provenance_json(value: Provenance) -> JsonObject:
    result: JsonObject = {}
    if value.source_digest is not None:
        result["sourceDigest"] = value.source_digest
    if value.generated_at is not None:
        result["generatedAt"] = value.generated_at
    return result


def _optional(result: JsonObject, key: str, value: Json) -> None:
    if value is not None and value not in ([], {}):
        result[key] = value


def encode(market: Marketplace) -> JsonObject:
    result: JsonObject = {
        "type": TYPE,
        "schemaVersion": SCHEMA_VERSION,
        "origin": market.origin,
        "name": market.name,
    }
    _optional(result, "owner", None if market.owner is None else person_json(market.owner))
    _optional(result, "description", market.description)
    _optional(
        result,
        "provenance",
        None if market.provenance is None else provenance_json(market.provenance),
    )
    _optional(result, "extensions", market.extensions)
    result["plugins"] = [_plugin_json(p) for p in market.plugins]
    return result


def _plugin_json(plugin: Plugin) -> JsonObject:
    match plugin.source:
        case LocalSource(path):
            source: JsonObject = {"type": "LOCAL", "path": path}
        case RemoteSource(host, spec):
            source = {"type": "REMOTE", "host": host, "spec": spec}
        case ComposedSource():
            source = {"type": "COMPOSED"}
    result: JsonObject = {"name": plugin.name, "source": source}
    _optional(result, "version", plugin.version)
    _optional(result, "description", plugin.description)
    _optional(result, "author", None if plugin.author is None else person_json(plugin.author))
    _optional(result, "homepage", plugin.homepage)
    _optional(result, "repository", plugin.repository)
    _optional(result, "license", plugin.license)
    _optional(result, "keywords", list(plugin.keywords))
    stated = plugin.presentation
    _optional(result, "presentation", None if stated is None else presented.encode(stated))
    _optional(result, "components", [_component_json(c) for c in plugin.components])
    _optional(result, "files", [_file_json(file) for file in plugin.files])
    _optional(result, "extensions", plugin.extensions)
    return result


def _file_json(file: FileRef) -> JsonObject:
    result: JsonObject = {"path": file.path, "source": file.source}
    _optional(result, "host", file.host)
    return result


def _component_json(component: Component) -> JsonObject:
    result: JsonObject = {
        "kind": component.kind.value,
        "name": component.name,
        "path": component.path,
    }
    if isinstance(component, HookBindings):
        result["bindings"] = hookbinding.encode(component.bindings)
        return result
    _optional(result, "source", component.source)
    match component:
        case Skill():
            result["invocation"] = component.invocation.value
            result["governs"] = governs.encode(component.governs)
            looks = component.presentation
            _optional(result, "presentation", None if looks is None else skilllooks.to_json(looks))
        case Agent():
            result["description"] = component.description
            result["tools"] = tools_json(component.tools)
            result["model"] = model_json(component.model)
            result["skills"] = list[Json](component.skills)
            result["apps"] = component.apps.value
        case Command() | Hooks() | Mcp() | Instruction():
            pass
    return result


def decode(value: Json) -> Marketplace:
    where = "ir"
    raw = exact(
        obj(value, where),
        {
            "type",
            "schemaVersion",
            "origin",
            "name",
            "owner",
            "description",
            "provenance",
            "extensions",
            "plugins",
        },
        where,
    )
    version = raw.get("schemaVersion")
    if raw.get("type") != TYPE or not isinstance(version, int) or version != SCHEMA_VERSION:
        raise Rejected("UNSUPPORTED_IR", f"Expected {TYPE} schemaVersion {SCHEMA_VERSION}")
    plugins = tuple(
        _plugin(item, f"ir.plugins[{i}]") for i, item in enumerate(array(raw.get("plugins"), "ir"))
    )
    return Marketplace(
        origin=identity(raw.get("origin"), "ir.origin"),
        name=identity(raw.get("name"), "ir.name"),
        plugins=unique(plugins),
        owner=None if raw.get("owner") is None else person(raw.get("owner"), "ir.owner"),
        description=optional_text(raw, "description", where),
        provenance=(
            None
            if raw.get("provenance") is None
            else provenance(raw.get("provenance"), "ir.provenance")
        ),
        extensions=obj(raw.get("extensions", {}), "ir.extensions"),
    )


def _plugin(value: Json, where: str) -> Plugin:
    raw = exact(
        obj(value, where),
        {
            "name",
            "source",
            "version",
            "description",
            "author",
            "homepage",
            "repository",
            "license",
            "keywords",
            "presentation",
            "components",
            "files",
            "extensions",
        },
        where,
    )
    plugin = Plugin(
        name=identity(raw.get("name"), where + ".name"),
        source=_source(raw.get("source"), where + ".source"),
        version=optional_text(raw, "version", where),
        description=optional_text(raw, "description", where),
        author=None if raw.get("author") is None else person(raw.get("author"), where + ".author"),
        homepage=optional_text(raw, "homepage", where),
        repository=optional_text(raw, "repository", where),
        license=optional_text(raw, "license", where),
        keywords=texts(raw.get("keywords", []), where + ".keywords"),
        presentation=(
            None
            if raw.get("presentation") is None
            else presented.decode(raw.get("presentation"), where + ".presentation")
        ),
        components=distinct_paths(
            tuple(
                _component(item, f"{where}.components[{i}]")
                for i, item in enumerate(array(raw.get("components", []), where))
            ),
            where,
        ),
        files=tuple(
            _file(item, f"{where}.files[{i}]")
            for i, item in enumerate(array(raw.get("files", []), where))
        ),
        extensions=obj(raw.get("extensions", {}), where + ".extensions"),
    )
    if isinstance(plugin.source, RemoteSource) and plugin.components:
        raise Rejected(
            "INVALID_SHAPE", f"{where}: xchg fetches no REMOTE plugin, so it has no components"
        )
    if isinstance(plugin.source, ComposedSource):
        if any(c.source is None for c in plugin.placed):
            raise Rejected(
                "INVALID_SHAPE",
                f"{where}: every COMPOSED component but {Kind.HOOK_BINDINGS.value} names a source",
            )
    elif plugin.files or any(c.source is not None for c in plugin.placed):
        raise Rejected("INVALID_SHAPE", f"{where}: only a COMPOSED plugin names sources or files")
    return plugin


def _source(value: Json, where: str) -> Source:
    raw = obj(value, where)
    if raw.get("type") == "LOCAL":
        return LocalSource(canonical(text(exact(raw, {"type", "path"}, where).get("path"), where)))
    if raw.get("type") == "REMOTE":
        _ = exact(raw, {"type", "host", "spec"}, where)
        return RemoteSource(identity(raw.get("host"), where), obj(raw.get("spec"), where))
    if raw.get("type") == "COMPOSED":
        _ = exact(raw, {"type"}, where)
        return ComposedSource()
    raise Rejected("INVALID_SHAPE", f"{where}.type must be LOCAL, REMOTE, or COMPOSED")


def _component(value: Json, where: str) -> Component:  # noqa: PLR0911 - one return for each kind.
    raw = obj(value, where)
    match member(Kind, raw.get("kind"), where + ".kind"):
        case Kind.SKILL:
            placed = _placed(raw, where, {"invocation", "governs", "presentation"})
            invocation = member(Invocation, raw.get("invocation"), where + ".invocation")
            governed = governs.decode(raw.get("governs"), where + ".governs")
            looks = raw.get("presentation")
            return Skill(
                *placed,
                invocation=invocation,
                governs=governed,
                presentation=(
                    None if looks is None else skilllooks.decode(looks, where + ".presentation")
                ),
            )
        case Kind.AGENT:
            placed = _placed(raw, where, {"description", "tools", "model", "skills", "apps"})
            return Agent(
                *placed,
                description=string(raw.get("description"), where + ".description"),
                tools=tools(raw.get("tools"), where + ".tools"),
                model=model(raw.get("model"), where + ".model"),
                skills=texts(raw.get("skills"), where + ".skills"),
                apps=member(Apps, raw.get("apps"), where + ".apps"),
            )
        case Kind.COMMAND:
            return Command(*_placed(raw, where))
        case Kind.HOOKS:
            return Hooks(*_placed(raw, where))
        case Kind.HOOK_BINDINGS:
            _ = exact(raw, {"kind", "name", "path", "bindings"}, where)
            at = where + ".bindings"
            stated = hookbinding.decode(raw.get("bindings"), at)
            return HookBindings(*_unit(raw, where), some_bindings(stated, at))
        case Kind.MCP:
            return Mcp(*_placed(raw, where))
        case Kind.INSTRUCTION:
            return Instruction(*_placed(raw, where))


def _placed(
    raw: JsonObject, where: str, facts: frozenset[str] | set[str] = frozenset()
) -> tuple[str, str, str | None]:
    """Decode the shared fields; `facts` names the fields only this kind may also hold."""
    _ = exact(raw, {"kind", "name", "path", "source", *facts}, where)
    source = optional_text(raw, "source", where)
    return (*_unit(raw, where), None if source is None else canonical(source))


def _unit(raw: JsonObject, where: str) -> tuple[str, str]:
    return (
        text(raw.get("name"), where + ".name"),
        canonical(text(raw.get("path"), where + ".path")),
    )


def _file(value: Json, where: str) -> FileRef:
    raw = exact(obj(value, where), {"path", "source", "host"}, where)
    host = raw.get("host")
    return FileRef(
        canonical(text(raw.get("path"), where + ".path")),
        canonical(text(raw.get("source"), where + ".source")),
        None if host is None else identity(host, where + ".host"),
    )


def distinct_paths(components: tuple[Component, ...], where: str) -> tuple[Component, ...]:
    """One directory holds one skill, so it has one policy. One file states one agent's list."""
    skills: set[str] = set()
    agents: set[str] = set()
    for component in components:
        match component:
            case Skill():
                seen, code = skills, "DUPLICATE_SKILL"
            case Agent():
                seen, code = agents, "DUPLICATE_AGENT"
            case Command() | Hooks() | HookBindings() | Mcp() | Instruction():
                continue  # `Plugin` admits the path of a `HookBindings`
        if component.path in seen:
            raise Rejected(
                code,
                f"{where}: two {component.kind.value} components share the path {component.path!r}",
            )
        seen.add(component.path)
    return components


def unique(plugins: tuple[Plugin, ...]) -> tuple[Plugin, ...]:
    names = [p.name for p in plugins]
    if len(set(names)) != len(names):
        raise Rejected("DUPLICATE_PLUGIN", "Plugin names must be unique within a marketplace")
    return plugins
