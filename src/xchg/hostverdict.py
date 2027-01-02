"""What the host record says about one exact version of a host, for what one projected tree uses.

`used_features` reads the tree, `decode_bases` reads the table of the live cases, and `judge` holds
both against the record. Nothing here opens a file, a socket, or a host: the caller passes the
documents. `HostVerdict.pkl` is the contract of the table and of the answer.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from enum import Enum, StrEnum
from typing import TYPE_CHECKING, Literal

from xchg import agentlist
from xchg.claudehooks import NoManifest
from xchg.discovery import (
    COPILOT_HOOKS,
    CodexDefault,
    CodexEmpty,
    CodexPaths,
    CodexUnmodeled,
    FixedHooks,
    HookPlace,
    HooksKey,
    HostName,
    Named,
    codex_hooks,
    found,
    hook_places,
    hooks_rule,
    registers_agent,
)
from xchg.hookbinding import Event, Payload
from xchg.hostrecord import (
    ArtifactKey,
    Basis,
    Binary,
    Concluded,
    Confirmed,
    Contradicted,
    Difference,
    FileDigest,
    Inconclusive,
    LiveHost,
    NoKey,
    NoOtherDifference,
    NoRow,
    PlaceFeature,
    Record,
    Regressed,
    Row,
    Subject,
    Unstable,
    Withheld,
    current_row,
    event_feature,
    key_of,
    rows_of,
)
from xchg.hostrecordjson import runs_json
from xchg.hosts import HOSTS
from xchg.hosts import claude as claude_host
from xchg.hosts import codex as codex_host
from xchg.hosts import copilot as copilot_host
from xchg.hosts.base import (
    claude_manifest,
    component_file,
    hook_components,
    hook_paths,
    section,
)
from xchg.ir import ComposedSource, HookBindings, Hooks, Kind, LocalSource, Plugin, RemoteSource
from xchg.jsonvalue import Rejected, array, exact, identity, load, member, obj, text, texts, without
from xchg.layout import LAYOUTS
from xchg.nativehooks import HookHost, Unmodeled, names, parse
from xchg.paths import Memory, relative

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

    from xchg.hostrecord import Conclusive, Feature, Version, WithheldReason
    from xchg.jsonvalue import Json, JsonObject
    from xchg.nativehooks import Entry
    from xchg.paths import File

SCHEMA_VERSION = 1


class Unproven(StrEnum):
    """A part of a tree that no live case can prove, because no `Feature` stands for it.

    The names of the features and of these parts are one space of names.
    """

    SKILL = "SKILL"
    AGENT = "AGENT"
    COMMAND = "COMMAND"
    MCP = "MCP"
    INSTRUCTION = "INSTRUCTION"
    HOOKS = "HOOKS"
    """The hooks of a host without a driver. On another host, features stand for them."""
    HOOK_BINDINGS = "HOOK_BINDINGS"
    """The same, where the ingest gives the hooks as bindings. Pi is one."""
    HOOK_PART = "HOOK_PART"
    """A part of a hook file that xchg does not model, such as another event or a prompt hook."""
    HOOKS_VALUE = "HOOKS_VALUE"
    """Hooks that stand in a manifest or a catalog entry, or that it names in another way."""
    HOOKS_FIXED_PLACE = "HOOKS_FIXED_PLACE"
    """The one hook file that Copilot loads with an Agent Plugins manifest."""
    HOOKS_SECOND_PLACE = "HOOKS_SECOND_PLACE"
    """`hooks/hooks.json` with a legacy manifest of Copilot, named or not.

    Copilot takes the root `hooks.json` first, and every live case has its hooks there.
    """
    HOST_FIELD = "HOST_FIELD"
    """A key or a value of a marketplace, an entry, or a manifest that no live case has there."""
    HOOK_COMBINATION = "HOOK_COMBINATION"
    """A hook that no live case runs in this way, although cases prove each of its features. Also hook
    files that are laid out as in no live case."""
    REMOTE_PLUGIN = "REMOTE_PLUGIN"
    """The tree names the plugin and does not hold it."""
    UNKNOWN_FILE = "UNKNOWN_FILE"
    """A file that no hook runs and that has no name or place of another part."""
    TREE_SHAPE = "TREE_SHAPE"
    """A tree that is put together as in no live case, although cases have each part of it. Also a
    tree without a hook, or with another number of plugins than one."""


class ManifestHooks(StrEnum):
    """What the manifest of a plugin says about its hook files."""

    NO_MANIFEST = "NO_MANIFEST"
    """Only Claude takes such a plugin."""
    NOT_NAMED = "NOT_NAMED"
    """It has no `hooks`."""
    ONE_PATH = "ONE_PATH"
    PATH_LIST = "PATH_LIST"
    OTHER = "OTHER"
    """Any other value, also an empty one."""


class FilePlace(StrEnum):
    """Where a hook file is: each `HookPlace` of `discovery`, or another path."""

    ROOT = HookPlace.ROOT.value
    HOOKS = HookPlace.HOOKS.value
    COPILOT = HookPlace.AGENT_PLUGINS.value
    ELSEWHERE = "ELSEWHERE"
    """At a path that only a manifest leads to."""


class FileState(StrEnum):
    LOADED = "LOADED"
    LEFT_OUT = "LEFT_OUT"
    """The host could read the hooks of this file, and by the rules of `discovery` it does not."""
    FOREIGN = "FOREIGN"
    """The host does not load this one either, and it is a whole hook file of another host."""
    UNREADABLE = "UNREADABLE"
    """Any other file at such a place. Nothing says what the host makes of it."""


@dataclass(frozen=True, slots=True, order=True)
class HookFile:
    place: FilePlace
    state: FileState


@dataclass(frozen=True, slots=True)
class Layout:
    """All that tells a host which hook files of one plugin to load.

    A host decides about one file with the manifest and the other files in view. So what a run shows
    about a hook holds for this layout, and no rule here carries it over to another one.
    """

    manifest: ManifestHooks
    files: tuple[HookFile, ...]
    """Each file that the host loads, and each other one at a place where it can look."""

    def __post_init__(self) -> None:
        if not self.files:
            raise Rejected("INVALID_LAYOUT", "A layout has a hook file")
        object.__setattr__(self, "files", tuple(sorted(self.files)))


@dataclass(frozen=True, slots=True)
class Hook:
    """One hook with everything that decides whether its host runs it.

    Two features that two hooks prove say nothing about a third hook that needs both. So a live case
    proves a hook only when it ran one that is equal to this one.
    """

    event: Event
    places: frozenset[PlaceFeature]
    """How the host gets to the file, and on Copilot the spelling of the event name."""
    layout: Layout
    form: FileDigest
    """Of all that the hook files of the layout hold for the event, as `_event_form` writes it."""

    @property
    def features(self) -> frozenset[Feature]:
        return self.places | {event_feature(self.event)}


@dataclass(frozen=True, slots=True)
class LoadedHook:
    """A hook of a tree, with what the hook file has below one name of its event."""

    hook: Hook
    entries: Json


@dataclass(frozen=True, slots=True)
class Frame:
    """All of a tree besides its hooks, as digests of raw values.

    Only the text that `masks` lists is masked. So two frames are equal only when the trees differ in
    nothing else, and whatever no rule here knows makes a frame that no live case has.
    """

    marketplace: FileDigest
    """Without its plugins."""
    entry: FileDigest
    """With each key of `said_twice` whose value is another one than in the manifest."""
    manifest: FileDigest
    """Without `hooks`."""
    hooks: FileDigest
    """The value of `hooks` in the manifest, or that there is none."""
    files: FileDigest
    """The path and the top level of each file of the layout."""


class NoFrame(Enum):
    """The tree does not hold exactly one plugin. Each live case has one."""

    NO_FRAME = "NO_FRAME"


@dataclass(frozen=True, slots=True)
class Used:
    """What one host needs to do for one tree. `used_features` makes it."""

    host: HostName
    hooks: frozenset[Hook]
    places: frozenset[PlaceFeature]
    """How the host gets to each hook file, also to one without a hook that xchg models."""
    frame: Frame | NoFrame
    unproven: frozenset[Unproven]

    @property
    def features(self) -> frozenset[Feature]:
        return self.places.union(*(hook.features for hook in self.hooks))


type _Part = LoadedHook | PlaceFeature | Unproven


class NoDriver(Enum):
    """No live run gives the host a row: none starts Amp, and Pi is not in the record."""

    NO_DRIVER = "NO_DRIVER"


def live_host(host: HostName) -> LiveHost | NoDriver:
    match host:
        case HostName.CLAUDE:
            return LiveHost.CLAUDE
        case HostName.CODEX:
            return LiveHost.CODEX
        case HostName.COPILOT:
            return LiveHost.COPILOT
        case HostName.AMP | HostName.PI:
            return NoDriver.NO_DRIVER


def used_features(host: HostName, files: Mapping[str, File]) -> Used:
    """What a host relies on for a projected tree, such as `Projection.files`.

    It reads the tree as the host does, through the ingest of the host and `discovery`. Beside that it
    gives each file one class and keeps each raw value in the frame or in the form of a hook, so a part
    that an ingest drops counts too.
    """
    tree = Memory(files)
    live = live_host(host)
    market = HOSTS[host].ingest(tree)
    parts = [part for plugin in market.plugins for part in _of_plugin(live, plugin, tree)]
    frame: Frame | NoFrame = NoFrame.NO_FRAME
    match live:
        case LiveHost():
            parts += _of_each_file(live, market.plugins, files)
            frame = _frame(live, market.plugins, files)
        case NoDriver():
            pass
    return Used(
        host,
        frozenset(part.hook for part in parts if isinstance(part, LoadedHook)),
        frozenset(part for part in parts if isinstance(part, PlaceFeature)),
        frame,
        frozenset(part for part in parts if isinstance(part, Unproven)),
    )


def frame_of(host: LiveHost, files: Mapping[str, File]) -> Frame | NoFrame:
    """The frame of a tree, as `used_features` has it."""
    return used_features(HostName(host.value), files).frame


class FileClass(Enum):
    """What a file of a tree is for its host. Each file has one class, and nothing leaves one out."""

    MARKETPLACE = "MARKETPLACE"
    LOCK = "LOCK"
    """The lock that xchg writes and that an ingest verified. No host knows it."""
    MANIFEST = "MANIFEST"
    HOOK_FILE = "HOOK_FILE"
    """A file of the layout."""
    PAYLOAD = "PAYLOAD"
    """A file that the command of a loaded hook runs, in the directory where each case has its own."""
    OTHER = "OTHER"


def _of_each_file(
    host: LiveHost, plugins: Iterable[Plugin], files: Mapping[str, File]
) -> Iterator[Unproven]:
    """What stands for each file that no run accounts for."""
    shape = LAYOUTS[host.value]
    classes = {shape.catalog: FileClass.MARKETPLACE, shape.lock: FileClass.LOCK}
    roots: list[str] = []
    for plugin in plugins:
        match plugin.source:
            case LocalSource(path):
                roots.append(path)
                below = Memory(files).below(path)
                found_here = _classes(host, plugin, below)
                classes |= {f"{path}/{each}": what for each, what in found_here.items()}
            case RemoteSource() | ComposedSource():
                pass
    for path in files:
        match classes.get(path, FileClass.OTHER):
            case (
                FileClass.MARKETPLACE
                | FileClass.LOCK
                | FileClass.MANIFEST
                | FileClass.HOOK_FILE
                | FileClass.PAYLOAD
            ):
                pass
            case FileClass.OTHER:
                root = next((each for each in roots if path.startswith(f"{each}/")), "")
                yield _by_place(path.removeprefix(f"{root}/"))


def _classes(host: LiveHost, plugin: Plugin, files: Mapping[str, File]) -> dict[str, FileClass]:
    """The class of each file below a plugin that is not `OTHER`."""
    documents = _hook_documents(host, hook_paths(plugin), files)
    found = {
        path: FileClass.PAYLOAD
        for path in _payload(plugin, files)
        if path.rpartition("/")[0] == PAYLOAD_DIRECTORY and _by_place(path) is Unproven.UNKNOWN_FILE
    }
    found |= dict.fromkeys(documents, FileClass.HOOK_FILE)
    return found | {_manifest_path(host): FileClass.MANIFEST}


PAYLOAD_DIRECTORY = "hooks"
"""Below the plugin. A host can read a file in another directory, such as `bin`, for its own reasons."""


def _by_place(path: str) -> Unproven:
    """What a file is by its name or its directory on some host, whether this one looks or not.

    This is no copy of the places in `discovery`: it says which name an unproven file gets. Such a file
    denies `VALIDATED` with any of the names.
    """
    *folders, name = path.split("/")
    if "skills" in folders or name == "SKILL.md":
        return Unproven.SKILL
    if "agents" in folders or name.endswith(".agent.md"):
        return Unproven.AGENT
    if not {"commands", "prompts"}.isdisjoint(folders):
        return Unproven.COMMAND
    if name in {".mcp.json", "mcp.json"}:
        return Unproven.MCP
    if name in {"AGENTS.md", "CLAUDE.md", "GEMINI.md"} or name.endswith("instructions.md"):
        return Unproven.INSTRUCTION
    return Unproven.UNKNOWN_FILE


def _hook_documents(
    host: LiveHost, loaded: frozenset[str], files: Mapping[str, File]
) -> dict[str, File]:
    """Each file of the layout, at its path."""
    places = loaded | {place.value for place in hook_places(HostName(host.value))}
    return {path: files[path] for path in sorted(places) if path in files}


def _payload(plugin: Plugin, files: Mapping[str, File]) -> Iterator[str]:
    for path in hook_paths(plugin):
        for _, ran in _runs_in(files[path].data, files):
            if ran is not None:
                yield ran


_VARIABLE = re.compile(r"\$\{[^}]*\}|\$\w+|\{\{[^}]*\}\}")
"""The shell expands some of these, and a host others. Copilot expands `{{project_dir}}`."""
_COMMANDS = frozenset({"bash", "command"})


def _runs_in(data: bytes, files: Mapping[str, File]) -> Iterator[tuple[str, str | None]]:
    """For each variable in a command of a hook file, the file of the plugin behind it."""
    try:
        value = load(data, "hook file")
    except Rejected:
        return
    for command in _commands(value):
        yield from _behind(command, files)


def _commands(value: Json) -> Iterator[str]:
    match value:
        case dict():
            for key, item in value.items():
                if key in _COMMANDS and isinstance(item, str):
                    yield item
                else:
                    yield from _commands(item)
        case list():
            for item in value:
                yield from _commands(item)
        case None | bool() | int() | float() | str():
            pass


def _behind(command: str, files: Mapping[str, File]) -> Iterator[tuple[str, str | None]]:
    for variable in _VARIABLE.finditer(command):
        word = re.split(r"[\"'\s]", command[variable.end() :], maxsplit=1)[0]
        path = word.removeprefix("/")
        yield variable[0], path if word.startswith("/") and path in files else None


class TreeObject(StrEnum):
    """An object of a tree that has descriptive text."""

    MARKETPLACE = "marketplace"
    ENTRY = "entry"
    MANIFEST = "manifest"


class TextForm(StrEnum):
    """The one form that the value of a masked key has. A value of any other form or type is raw."""

    LINE = "LINE"
    """A string: one line of printable characters that is not blank."""
    LINES = "LINES"
    """A list with one or more of these, and nothing else."""
    VERSION = "VERSION"
    """A string: three numbers with dots between them."""
    NAME = "NAME"
    """A string: 1 to 64 of the characters `a` to `z`, `0` to `9`, and `-`, as each case has it."""
    PLUGIN_NAME = "PLUGIN_NAME"
    """The same, and equal to the `name` of the entry."""
    ROOT = "ROOT"
    """A string: a path whose last segment is the `name` of the entry, in that form. Only this segment is
    masked, and the path before it is raw."""


class Presence(StrEnum):
    REQUIRED = "REQUIRED"
    """A tree without the key differs from a case that has it."""
    OPTIONAL = "OPTIONAL"
    """The host has a case with the key and one without, so a tree can have it or not."""


@dataclass(frozen=True, slots=True)
class Mask:
    form: TextForm
    presence: Presence = Presence.REQUIRED


type KeyPath = tuple[str, ...]


def masks(host: LiveHost) -> Mapping[tuple[TreeObject, KeyPath], Mask]:
    """Each key of a tree whose value is not compared with the cases. No other function masks one.

    This is what `VALIDATED` takes on trust besides the text of a command: that no host decides by a
    value of this form at this key whether it runs a hook.
    """
    market, entry, manifest = TreeObject.MARKETPLACE, TreeObject.ENTRY, TreeObject.MANIFEST
    line, lines = Mask(TextForm.LINE), Mask(TextForm.LINES, Presence.OPTIONAL)
    optional_line = Mask(TextForm.LINE, Presence.OPTIONAL)
    shared = {
        (market, ("name",)): Mask(TextForm.NAME),
        (entry, ("name",)): Mask(TextForm.PLUGIN_NAME),
        (manifest, ("name",)): Mask(TextForm.PLUGIN_NAME),
        (manifest, ("version",)): Mask(TextForm.VERSION),
        (manifest, ("description",)): line,
        (manifest, ("author", "name")): optional_line,
        (manifest, ("license",)): optional_line,
        (manifest, ("keywords",)): lines,
    }
    of_catalog = {
        (market, ("owner", "name")): line,
        (market, ("metadata", "description")): optional_line,
        (entry, ("source",)): Mask(TextForm.ROOT),
        (entry, ("description",)): line,
    }
    match host:
        case LiveHost.CLAUDE:
            return shared | of_catalog
        case LiveHost.CODEX:
            return shared | {
                (market, ("interface", "displayName")): line,
                (entry, ("source", "path")): Mask(TextForm.ROOT),
                (manifest, ("interface", "displayName")): line,
                (manifest, ("interface", "shortDescription")): line,
                (manifest, ("interface", "longDescription")): line,
                (manifest, ("interface", "developerName")): line,
            }
        case LiveHost.COPILOT:
            return (
                shared
                | of_catalog
                | {
                    (entry, ("version",)): Mask(TextForm.VERSION),
                    (entry, ("tags",)): lines,
                    (manifest, ("tags",)): lines,
                }
            )


def said_twice(host: LiveHost) -> tuple[str, ...]:
    """Each masked key that the entry and the manifest both have. A host can compare the two texts, so the
    frame has the keys whose values differ, or that only one of the two has."""
    known = masks(host)
    return tuple(
        sorted(
            path[0]
            for what, path in known
            if what is TreeObject.ENTRY and len(path) == 1 and (TreeObject.MANIFEST, path) in known
        )
    )


_NAME = re.compile(r"[a-z0-9-]{1,64}")
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


@dataclass(frozen=True, slots=True)
class _Masker:
    """Masks one object of a tree."""

    masks: Mapping[KeyPath, Mask]
    name: str
    """The name of the plugin in its entry."""

    def masked(self, value: Json, at: KeyPath = ()) -> Json:
        """The value with each kept part in its own wrapping, so no raw value looks like a mask."""
        mask = self.masks.get(at)
        if mask is not None and (hidden := self._hidden(value, mask.form)) is not None:
            return hidden
        match value:
            case dict():
                kept = {
                    key: self.masked(item, (*at, key))
                    for key, item in value.items()
                    if not self._is_absent(item, (*at, key))
                }
                return {"object": kept}
            case list():
                return {"list": [_raw(item) for item in value]}
            case None | bool() | int() | float() | str():
                return _raw(value)

    def _is_absent(self, value: Json, at: KeyPath) -> bool:
        """Whether this is an optional text in its form, or an object that has nothing else."""
        mask = self.masks.get(at)
        if mask is not None:
            optional = mask.presence is Presence.OPTIONAL
            return optional and self._hidden(value, mask.form) is not None
        return (
            isinstance(value, dict)
            and bool(value)
            and all(self._is_absent(item, (*at, key)) for key, item in value.items())
        )

    def _hidden(self, value: Json, form: TextForm) -> JsonObject | None:
        """What stands for a value of this form. None for any other value."""
        text: JsonObject = {"text": form.value}
        named = _NAME.fullmatch(self.name) is not None
        match form:
            case TextForm.LINE:
                fits = _is_line(value)
            case TextForm.LINES:
                fits = isinstance(value, list) and bool(value) and all(map(_is_line, value))
            case TextForm.VERSION:
                fits = isinstance(value, str) and _VERSION.fullmatch(value) is not None
            case TextForm.NAME:
                fits = isinstance(value, str) and _NAME.fullmatch(value) is not None
            case TextForm.PLUGIN_NAME:
                fits = named and value == self.name
            case TextForm.ROOT:
                before, slash, last = (value if isinstance(value, str) else "").rpartition("/")
                fits = named and last == self.name
                text = {"before": before + slash}
        return text if fits else None


def _raw(value: Json) -> Json:
    return {"raw": value}


def _is_line(value: Json) -> bool:
    return isinstance(value, str) and value.isprintable() and bool(value.strip())


def _digest(value: Json) -> FileDigest:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return FileDigest(f"sha256:{hashlib.sha256(data.encode()).hexdigest()}")


def _frame(
    host: LiveHost, plugins: tuple[Plugin, ...], tree: Mapping[str, File]
) -> Frame | NoFrame:
    path = LAYOUTS[host.value].catalog
    market = obj(load(tree[path].data, path), path)
    entries = [obj(each, "entry") for each in array(market.get("plugins"), "plugins")]
    if len(plugins) != 1 or len(entries) != 1:
        return NoFrame.NO_FRAME
    match plugins[0].source:
        case RemoteSource() | ComposedSource():
            return NoFrame.NO_FRAME
        case LocalSource(below):
            return _framed(host, plugins[0], market, entries[0], Memory(tree).below(below))


def _framed(
    host: LiveHost,
    plugin: Plugin,
    market: JsonObject,
    entry: JsonObject,
    files: Mapping[str, File],
) -> Frame:
    bare = host is LiveHost.CLAUDE and isinstance(claude_manifest(plugin), NoManifest)
    manifest = _manifest(host, plugin, files)

    def masked(where: TreeObject, value: JsonObject) -> Json:
        below = {at: mask for (what, at), mask in masks(host).items() if what is where}
        return _Masker(below, plugin.name).masked(value)

    tops: JsonObject = {}
    for each, file in _hook_documents(host, hook_paths(plugin), files).items():
        try:
            tops[each] = {"top": without(obj(load(file.data, each), each), {"hooks"})}
        except Rejected:
            tops[each] = {"no": "object"}
    named: JsonObject = {"raw": manifest["hooks"]} if "hooks" in manifest else {"no": "key"}
    return Frame(
        _digest(masked(TreeObject.MARKETPLACE, without(market, {"plugins"}))),
        _digest(
            {
                "entry": masked(TreeObject.ENTRY, _without_parts(entry)),
                "unequal": [key for key in said_twice(host) if entry.get(key) != manifest.get(key)],
            }
        ),
        _digest(
            {"no": "manifest"}
            if bare
            else masked(TreeObject.MANIFEST, without(_without_parts(manifest), {"hooks"}))
        ),
        _digest(named),
        _digest(tops),
    )


def loaded_hooks(host: LiveHost, files: Mapping[str, File]) -> tuple[LoadedHook, ...]:
    """Each hook that a host loads from a tree, as `used_features` counts it."""
    tree = Memory(files)
    plugins = HOSTS[host.value].ingest(tree).plugins
    parts = (part for plugin in plugins for part in _of_plugin(host, plugin, tree))
    return tuple(part for part in parts if isinstance(part, LoadedHook))


def _of_plugin(live: LiveHost | NoDriver, plugin: Plugin, tree: Memory) -> Iterator[_Part]:
    match plugin.source:
        case RemoteSource() | ComposedSource():
            yield Unproven.REMOTE_PLUGIN
        case LocalSource(path):
            match live:
                case NoDriver():
                    yield from (_of_kind(component.kind) for component in plugin.components)
                case LiveHost():
                    yield from _of_files(live, plugin, tree.below(path))


def _of_kind(kind: Kind) -> Unproven:  # noqa: PLR0911 - one return for each kind.
    """What stands for a component that no feature covers."""
    match kind:
        case Kind.SKILL:
            return Unproven.SKILL
        case Kind.AGENT:
            return Unproven.AGENT
        case Kind.COMMAND:
            return Unproven.COMMAND
        case Kind.MCP:
            return Unproven.MCP
        case Kind.INSTRUCTION:
            return Unproven.INSTRUCTION
        case Kind.HOOKS:
            return Unproven.HOOKS
        case Kind.HOOK_BINDINGS:
            return Unproven.HOOK_BINDINGS


def _of_files(host: LiveHost, plugin: Plugin, files: Mapping[str, File]) -> Iterator[_Part]:
    manifest = _manifest(host, plugin, files)
    entry = section(plugin.extensions, host.value, "entry") or {}
    hooks = hook_components(plugin)  # The tree has the file of each, also of one with bindings.
    others = (each for each in plugin.components if not isinstance(each, Hooks | HookBindings))
    yield from (_of_kind(component.kind) for component in others)
    if not _says_nothing(entry.get("hooks")):
        yield Unproven.HOOKS_VALUE  # Also a value that Claude refuses: no live case has one.
    stated = _stated(host, manifest)
    if isinstance(stated, Unproven):
        yield stated
        stated = frozenset[str]()
    yield from (_FIELD_KINDS[key] for fields in (manifest, entry) for key in _parts_of(fields))
    stored = _hook_files(host, {hook.path for hook in hooks}, files)
    if stored:
        layout = Layout(_manifest_hooks(host, plugin, manifest), stored)
        documents = _hook_documents(host, hook_paths(plugin), files)
        forms = _event_forms(documents, files)
        ran: set[Event] = set()
        for hook in hooks:
            places = frozenset(_hook_places(host, manifest, hook.path, stated, files))
            yield from places
            found_at = frozenset(place for place in places if isinstance(place, PlaceFeature))
            data = component_file(files, hook, plugin.name).data
            for part in _hooks_of(host, data, found_at, layout, forms):
                yield part
                if isinstance(part, LoadedHook):
                    ran.add(part.hook.event)
        if None in forms or forms.keys() - ran:
            yield Unproven.HOOK_PART  # An event that only a file has which the host does not load.
    if host is LiveHost.CLAUDE:
        # An ingest lists no agent in a subfolder, but Claude registers it.
        named = Named(claude_agents=agentlist.read(manifest, entry))
        if any(registers_agent(HostName.CLAUDE, path, named) for path in files):
            yield Unproven.AGENT


_FIELD_KINDS = {
    "agents": Unproven.AGENT,
    "commands": Unproven.COMMAND,
    "mcpServers": Unproven.MCP,
    "skills": Unproven.SKILL,
}
"""The keys that name a part which no case proves. The part has its own name in each answer, so the key
is in no frame: the hooks of a case prove the ones of a tree without that part."""


def _parts_of(fields: JsonObject) -> list[str]:
    return [key for key in _FIELD_KINDS if not _says_nothing(fields.get(key))]


def _without_parts(fields: JsonObject) -> JsonObject:
    return without(fields, frozenset(_parts_of(fields)))


def _event_forms(
    documents: Mapping[str, File], files: Mapping[str, File]
) -> dict[Event | None, FileDigest]:
    """What all hook files of a plugin say about each event, whole and in each spelling of its name.

    Below None is what stands at a name that is no event here. A command keeps its variables, and
    whether the file behind each one is there and can run. The rest of its text is no host's business.
    """
    found: dict[Event | None, JsonObject] = {}
    for path, file in documents.items():
        try:
            document = obj(load(file.data, path), path)
            events = obj(document.get("hooks"), path)
        except Rejected:
            continue  # The state of the file is `UNREADABLE`, or the host loads it: `HOOK_PART`.
        for native, entries in events.items():
            below = found.setdefault(_event_of(native), {})
            below[f"{path} {native}"] = _masked_commands(entries, files)
    return {event: _digest(value) for event, value in found.items()}


def _event_of(native: str) -> Event | None:
    """The event that any host means by this name."""
    spelled = (names(host).event_of(native) for host in HookHost)
    return next((each.event for each in spelled if each is not None), None)


def _masked_commands(value: Json, files: Mapping[str, File]) -> Json:
    match value:
        case dict():
            return {
                "object": {
                    key: _masked_command(item, files)
                    if key in _COMMANDS and isinstance(item, str)
                    else _masked_commands(item, files)
                    for key, item in value.items()
                }
            }
        case list():
            return {"list": [_masked_commands(item, files) for item in value]}
        case None | bool() | int() | float() | str():
            return {"raw": value}


def _masked_command(command: str, files: Mapping[str, File]) -> Json:
    return {
        "command": [
            [variable, None if path is None else bool(files[path].mode & _EXECUTABLE)]
            for variable, path in _behind(command, files)
        ]
    }


_EXECUTABLE = 0o111


def _manifest_path(host: LiveHost) -> str:
    match host:
        case LiveHost.CLAUDE:
            return claude_host.MANIFEST
        case LiveHost.CODEX:
            return codex_host.MANIFEST
        case LiveHost.COPILOT:
            return copilot_host.MANIFEST


def _manifest(host: LiveHost, plugin: Plugin, files: Mapping[str, File]) -> JsonObject:
    """The manifest as it is in the tree. The IR does not keep how it names a hook file."""
    if host is LiveHost.CLAUDE and isinstance(claude_manifest(plugin), NoManifest):
        return {}
    path = _manifest_path(host)
    return obj(load(files[path].data, path), path)


def _manifest_hooks(host: LiveHost, plugin: Plugin, manifest: JsonObject) -> ManifestHooks:
    if host is LiveHost.CLAUDE and isinstance(claude_manifest(plugin), NoManifest):
        return ManifestHooks.NO_MANIFEST
    if "hooks" not in manifest:
        return ManifestHooks.NOT_NAMED
    match manifest["hooks"]:
        case str() as path if path:
            return ManifestHooks.ONE_PATH
        case list() as paths if paths:
            return ManifestHooks.PATH_LIST
        case None | bool() | int() | float() | str() | list() | dict():
            return ManifestHooks.OTHER


def _file_place(place: HookPlace) -> FilePlace:
    """A place that `discovery` adds fails type checking here until it has a name in the table of the cases."""
    match place:
        case HookPlace.ROOT:
            return FilePlace.ROOT
        case HookPlace.HOOKS:
            return FilePlace.HOOKS
        case HookPlace.AGENT_PLUGINS:
            return FilePlace.COPILOT


def _hook_files(
    host: LiveHost, loaded: set[str], files: Mapping[str, File]
) -> tuple[HookFile, ...]:
    """The files of a `Layout`. `loaded` are the paths that the ingest of the host registers."""
    looked_at = {place.value: _file_place(place) for place in hook_places(HostName(host.value))}
    here = (path for path in looked_at if path in files and path not in loaded)
    return (
        *(HookFile(looked_at.get(path, FilePlace.ELSEWHERE), FileState.LOADED) for path in loaded),
        *(HookFile(looked_at[path], _state(host, files[path].data)) for path in here),
    )


def _state(host: LiveHost, data: bytes) -> FileState:
    """What a file is that the host does not load."""
    if _entries(HookHost(host.value), data) is not None:
        return FileState.LEFT_OUT
    for other in HookHost:
        entries = _entries(other, data)
        if entries and not any(isinstance(entry, Unmodeled) for entry in entries):
            return FileState.FOREIGN
    return FileState.UNREADABLE


def _entries(table: HookHost, data: bytes) -> tuple[Entry, ...] | None:
    """What the file holds in the format of this host. None when it is no such file."""
    try:
        return parse(table, data)
    except Rejected:
        return None


def _hook_places(
    host: LiveHost,
    manifest: JsonObject,
    path: str,
    stated: frozenset[str],
    files: Mapping[str, File],
) -> Iterator[PlaceFeature | Unproven]:
    """How the host gets to a hook file that it loads, in the terms of `proves`."""
    name = HostName(host.value)
    match hooks_rule(name, manifest):
        case FixedHooks():
            yield Unproven.HOOKS_FIXED_PLACE
            return
        case HooksKey():
            defaults = frozenset(found(files, name, Kind.HOOKS, Named()))
    yield _place(host, path, by_default=path in defaults, stated=path in stated)
    match host:
        case LiveHost.CODEX:
            replaced = not defaults <= {path} and not defaults & stated
        case LiveHost.COPILOT:
            # The root file comes before the other one, so no manifest needs to replace that one.
            replaced = path != COPILOT_HOOKS and not defaults <= {path}
        case LiveHost.CLAUDE:
            replaced = False  # It also loads the default file.
    if replaced:
        yield PlaceFeature.HOOKS_DEFAULT_PLACE_REPLACED


def _place(host: LiveHost, path: str, *, by_default: bool, stated: bool) -> PlaceFeature | Unproven:
    """A default feature stands for one path of a host, because a run shows only the path it had."""
    if not by_default:
        return PlaceFeature.HOOKS_MANIFEST_FILE
    match host:
        case LiveHost.COPILOT if path != COPILOT_HOOKS:
            return Unproven.HOOKS_SECOND_PLACE
        case LiveHost.CLAUDE | LiveHost.CODEX | LiveHost.COPILOT:
            pass  # Claude and Codex have one default path.
    return PlaceFeature.HOOKS_DEFAULT_PLACE_NAMED if stated else PlaceFeature.HOOKS_DEFAULT_PLACE


def _stated(host: LiveHost, manifest: JsonObject) -> frozenset[str] | Unproven:
    """The hook files that the manifest names, or that its value does something else."""
    match host:
        case LiveHost.CODEX:
            match codex_hooks(manifest):
                case CodexPaths(paths):
                    return frozenset(paths)
                case CodexDefault() | CodexEmpty():
                    return frozenset()
                case CodexUnmodeled():
                    return Unproven.HOOKS_VALUE
        case LiveHost.CLAUDE | LiveHost.COPILOT:
            value = manifest.get("hooks")
            if _says_nothing(value):
                return frozenset()
            fixed = isinstance(hooks_rule(HostName(host.value), manifest), FixedHooks)
            if fixed or not isinstance(value, str):
                return Unproven.HOOKS_VALUE
            return frozenset({relative(value)})


def _hooks_of(
    host: LiveHost,
    data: bytes,
    places: frozenset[PlaceFeature],
    layout: Layout,
    forms: Mapping[Event | None, FileDigest],
) -> Iterator[LoadedHook | Unproven]:
    """Each entry of a hook file whose event xchg models."""
    table = HookHost(host.value)
    try:
        entries = parse(table, data)
    except Rejected:
        yield Unproven.HOOK_PART  # A projection to the same host copies such a file.
        return
    if any(isinstance(entry, Unmodeled) for entry in entries):
        yield Unproven.HOOK_PART
    # An entry that xchg does not model has an event too, and the host may run it.
    events = obj(obj(load(data, "hook file"), "hook file").get("hooks"), "hooks")
    for native, items in events.items():
        spelled = names(table).event_of(native)
        if spelled is None:
            continue
        found_by = places | _spelling(host, spelled.payload)
        yield LoadedHook(Hook(spelled.event, found_by, layout, forms[spelled.event]), items)


def _spelling(host: LiveHost, payload: Payload) -> frozenset[PlaceFeature]:
    """Only Copilot has two names for one event."""
    match host, payload:
        case LiveHost.COPILOT, Payload.SNAKE_CASE:
            return frozenset({PlaceFeature.HOOKS_SNAKE_CASE_EVENTS})
        case LiveHost.COPILOT, Payload.CAMEL_CASE:
            return frozenset({PlaceFeature.HOOKS_CAMEL_CASE_EVENTS})
        case ((LiveHost.CLAUDE | LiveHost.CODEX), _):
            return frozenset()


def _says_nothing(value: Json) -> bool:
    return value is None or value in ("", [], {})


@dataclass(frozen=True, slots=True)
class CaseBasis:
    """One live case on one host, as this xchg has it."""

    host: LiveHost
    case: str
    basis: Basis
    frame: Frame
    proves: frozenset[Hook]
    """The hook behind each run that the case expects."""

    def __post_init__(self) -> None:
        _ = identity(self.case, "case")
        if not self.proves or not all(hook.places for hook in self.proves):
            raise Rejected("INVALID_BASES", f"{self.host} {self.case} proves nothing")


@dataclass(frozen=True, slots=True)
class Bases:
    """Every live case of this xchg. Each host that has a driver has one."""

    cases: tuple[CaseBasis, ...]

    def __post_init__(self) -> None:
        if len({(each.host, each.case) for each in self.cases}) != len(self.cases):
            raise Rejected("INVALID_BASES", "The table has one case twice for a host")
        missing = sorted(set(LiveHost) - {each.host for each in self.cases})
        if missing:
            raise Rejected("INVALID_BASES", f"The table has no case for {missing[0]}")

    def of(self, host: LiveHost) -> tuple[CaseBasis, ...]:
        return tuple(each for each in self.cases if each.host is host)


def decode_bases(value: Json) -> Bases:
    """Read `conformance/live/bases.json`, which `xchglive.bases` writes."""
    raw = obj(value, "bases")
    version = raw.get("schemaVersion")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise Rejected("SCHEMA_VERSION", f"bases.schemaVersion must be {SCHEMA_VERSION}")
    _ = exact(raw, {"schemaVersion", "cases"}, "bases")
    return Bases(tuple(_case(item) for item in array(raw.get("cases"), "bases.cases")))


def _case(value: Json) -> CaseBasis:
    where = "bases.cases[]"
    raw = exact(obj(value, where), {"host", "case", "basis", "frame", "proves"}, where)
    listed = [_hook(item) for item in array(raw.get("proves"), f"{where}.proves")]
    proves = frozenset(listed)
    if len(proves) != len(listed):
        raise Rejected("REPEATED_HOOK", f"{where}.proves has one hook twice")
    return CaseBasis(
        member(LiveHost, raw.get("host"), f"{where}.host"),
        text(raw.get("case"), f"{where}.case"),
        Basis(text(raw.get("basis"), f"{where}.basis")),
        _decoded_frame(raw.get("frame")),
        proves,
    )


def _decoded_frame(value: Json) -> Frame:
    where = "bases.cases[].frame"
    keys = ("marketplace", "entry", "manifest", "hooks", "files")
    raw = exact(obj(value, where), set(keys), where)
    return Frame(*(FileDigest(text(raw.get(key), f"{where}.{key}")) for key in keys))


def _hook(value: Json) -> Hook:
    where = "bases.cases[].proves[]"
    raw = exact(obj(value, where), {"event", "places", "manifest", "files", "form"}, where)
    listed = texts(raw.get("places"), f"{where}.places")
    unknown = sorted(set(listed) - set(PlaceFeature))
    if unknown:
        raise Rejected("UNKNOWN_FEATURE", f"{where}.places has {unknown[0]!r}")
    places = frozenset(map(PlaceFeature, listed))
    if len(places) != len(listed):
        raise Rejected("REPEATED_FEATURE", f"{where}.places names a feature twice")
    stored = [_hook_file(item) for item in array(raw.get("files"), f"{where}.files")]
    layout = Layout(member(ManifestHooks, raw.get("manifest"), f"{where}.manifest"), tuple(stored))
    form = FileDigest(text(raw.get("form"), f"{where}.form"))
    return Hook(member(Event, raw.get("event"), f"{where}.event"), places, layout, form)


def _hook_file(value: Json) -> HookFile:
    where = "bases.cases[].proves[].files[]"
    raw = exact(obj(value, where), {"place", "state"}, where)
    return HookFile(
        member(FilePlace, raw.get("place"), f"{where}.place"),
        member(FileState, raw.get("state"), f"{where}.state"),
    )


class Reason(StrEnum):
    """Why a version is not verified for a tree. An answer has each one that holds, in this order:
    the host, then its runs, then the tree.
    """

    NO_DRIVER = "NO_DRIVER"
    """The host is not in the record. It has no row, so no reason about a run comes with this one."""
    NOT_RUN = "NOT_RUN"
    """A case that could prove a used feature has no row for this exact version."""
    STALE_BASIS = "STALE_BASIS"
    """Such a case has rows for the version, and each stood on another tree or session."""
    INCONCLUSIVE = "INCONCLUSIVE"
    """Each run of such a case gave no observation."""
    WITHHELD = "WITHHELD"
    """A case of this version ran or was to run, and the record does not count it."""
    UNSTABLE = "UNSTABLE"
    """Of two runs of a case, one matched and one differed in a feature that the tree uses. Also when such
    a case is the one that could prove the tree, whatever it differed in."""
    CONTRADICTED = "CONTRADICTED"
    """A run of this binary had another outcome than the record, so no row tells what it does."""
    REGRESSED_ELSEWHERE = "REGRESSED_ELSEWHERE"
    """Such a case regressed in features that the tree does not use, so it is not confirmed. Also when a
    contradicted case holds such a regression, whatever another case says."""
    UNPROVEN_FEATURES = "UNPROVEN_FEATURES"
    """The tree uses a part, a feature on this host, or a hook that no live case shows."""


@dataclass(frozen=True, slots=True)
class Regression:
    """A row that says `REGRESSED`, with its outcome. It can be of another version with the same binary."""

    row: Row
    outcome: Regressed


@dataclass(frozen=True, slots=True)
class UnstableCase:
    """A row that says `UNSTABLE`, with its outcome. Its scope has the features that are in doubt. It can be
    of another version with the same binary."""

    row: Row
    outcome: Unstable


@dataclass(frozen=True, slots=True)
class WithheldCase:
    """A row that says `WITHHELD`, with its reason, where no conclusive row stands. It can be of another
    version with the same binary."""

    row: Row
    reason: WithheldReason


class Held(StrEnum):
    """The outcome that a contradiction put in doubt: the one of this version, else the first one that the
    record has for its binary at another version."""

    CONFIRMED = "CONFIRMED"
    REGRESSED = "REGRESSED"
    UNSTABLE = "UNSTABLE"
    NONE = "NONE"
    """The record has no outcome for the binary at any version."""


@dataclass(frozen=True, slots=True)
class ContradictedCase:
    """A case whose outcome for this version is in doubt."""

    held: Held
    by: Row
    """The row that says so. It can be of another version with the same binary."""


type Doubt = UnstableCase | WithheldCase | ContradictedCase


def _reason_of(doubt: Doubt) -> Reason:
    match doubt:
        case UnstableCase():
            return Reason.UNSTABLE
        case WithheldCase():
            return Reason.WITHHELD
        case ContradictedCase():
            return Reason.CONTRADICTED


@dataclass(frozen=True, slots=True)
class Hit:
    """A regression that the tree meets."""

    regression: Regression
    features: frozenset[Feature]
    """Those that the tree uses, of the ones that the regression puts in doubt."""

    def __post_init__(self) -> None:
        if not self.features or not self.features <= self.regression.outcome.scope:
            raise Rejected("INVALID_VERDICT", "A regression meets the tree in its own scope")


@dataclass(frozen=True, slots=True)
class HostRegressed:
    """The host does something else than a live case expects, in a feature that the tree uses."""

    hits: tuple[Hit, ...]

    def __post_init__(self) -> None:
        if not self.hits:
            raise Rejected("INVALID_VERDICT", "A regressed host has a row that says so")


@dataclass(frozen=True, slots=True)
class Validated:
    """One case of this version is confirmed, has each hook of the tree, and has an equal frame. No other
    part is there. So the tree differs from that case in descriptive text, and in hooks or other parts
    of the case that it does not have."""


@dataclass(frozen=True, slots=True)
class Unverified:
    reasons: tuple[Reason, ...]
    unproven: frozenset[Feature | Unproven]
    """What `UNPROVEN_FEATURES` is about, and nothing without that reason."""
    doubts: tuple[Doubt, ...] = ()
    """What `WITHHELD`, `UNSTABLE`, and `CONTRADICTED` are about: each of these reasons has one."""

    def __post_init__(self) -> None:
        if not self.reasons or self.reasons != tuple(r for r in Reason if r in self.reasons):
            raise Rejected("INVALID_VERDICT", "The reasons are each there once, in their order")
        if (Reason.UNPROVEN_FEATURES in self.reasons) != bool(self.unproven):
            raise Rejected("INVALID_VERDICT", "UNPROVEN_FEATURES names what is unproven")
        doubted = {Reason.WITHHELD, Reason.UNSTABLE, Reason.CONTRADICTED}
        if {_reason_of(doubt) for doubt in self.doubts} != doubted & {*self.reasons}:
            raise Rejected("INVALID_VERDICT", "Each reason about a doubt names the case")


type Verdict = HostRegressed | Validated | Unverified


@dataclass(frozen=True, slots=True)
class HostVerdict:
    host: HostName
    version: Version
    verdict: Verdict


def judge(record: Record, bases: Bases, version: Version, used: Used) -> HostVerdict:
    """What the record says about the host of `used` at this version.

    What the record says of a case is about a binary, so it counts for each version that has the binary.
    Only what `_Local` names is about one version: a case is confirmed by a row of this exact version, at the
    basis that it has now, and a version between two confirmed ones is `NOT_RUN` like any other one.
    """
    match live_host(used.host):
        case NoDriver():
            verdict = _unverified([Reason.NO_DRIVER], used.unproven)
        case LiveHost() as host:
            cases = bases.of(host)
            standings = _standings(record, cases, version, lambda _: record)
            verdict = _judged(cases, standings, used)
    return HostVerdict(used.host, version, verdict)


def _judged(
    cases: tuple[CaseBasis, ...], standings: tuple[tuple[CaseBasis, _Standing], ...], used: Used
) -> HostRegressed | Validated | Unverified:
    """The one function that answers `Validated`. It sees no row, so it cannot pass over a binary."""
    hits: dict[tuple[str, Regressed], Hit] = {}
    for case, standing in standings:
        for regression in _regressions(standing):
            if common := regression.outcome.scope & used.features:
                _ = hits.setdefault((case.case, regression.outcome), Hit(regression, common))
    if hits:
        return HostRegressed(tuple(hits.values()))
    proven = frozenset(
        feature for case in cases for hook in case.proves for feature in hook.features
    )
    # One case accounts for the whole tree. Two of them never add up.
    provers: list[_Standing] = [
        standing
        for case, standing in standings
        if used.hooks and case.frame == used.frame and used.hooks <= case.proves
    ]
    unproven = used.unproven | (used.features - proven)
    if not provers:
        unproven = unproven.union(_unlike(used, cases, proven)) or frozenset({Unproven.TREE_SHAPE})
    # A tree that no case accounts for still needs a version that ran.
    asked = provers or [standing for _, standing in standings]
    ran = any(isinstance(standing, Confirmed) for standing in asked)
    against: list[_Standing] = [
        standing for _, standing in standings if _denies(standing, used.features)
    ]
    if provers and ran and not unproven and not against:
        return Validated()
    told: list[_Standing] = (
        against if ran else [*asked, *(each for each in against if each not in asked)]
    )
    return _unverified([each for standing in told for each in _told(standing)], unproven)


def _unlike(
    used: Used, cases: tuple[CaseBasis, ...], proven: frozenset[Feature]
) -> Iterator[Unproven]:
    """The name of each thing in the tree that is in no case. Empty when only the whole is in none."""
    shown = frozenset(hook for case in cases for hook in case.proves)
    # A hook with an unproven feature has the name of that in the answer already.
    if any(hook.features <= proven for hook in used.hooks - shown):
        yield Unproven.HOOK_COMBINATION
    match used.frame:
        case NoFrame():
            yield Unproven.TREE_SHAPE
        case Frame(marketplace, entry, manifest, hooks, files):
            frames = [case.frame for case in cases]
            if (
                marketplace not in {each.marketplace for each in frames}
                or entry not in {each.entry for each in frames}
                or manifest not in {each.manifest for each in frames}
            ):
                yield Unproven.HOST_FIELD
            if hooks not in {each.hooks for each in frames}:
                yield Unproven.HOOKS_VALUE
            if files not in {each.files for each in frames}:
                yield Unproven.TREE_SHAPE


@dataclass(frozen=True, slots=True)
class _InDoubt:
    """A contradiction, with what the record says all the same."""

    held: Confirmed | Regression | UnstableCase | NoRow
    by: Row


type _Absence = Literal[Reason.NOT_RUN, Reason.STALE_BASIS, Reason.INCONCLUSIVE]
"""Why a version has no row with a result for a case."""
type _Local = Confirmed | _Absence
"""All that is about one version and no other one with the same binary. `CONFIRMED` is here because it
proves only a version that has its row, if as a copy. `_Absence` says what was not seen."""
type _Crossing = Regression | UnstableCase | WithheldCase | _InDoubt
"""All that is about a binary, so each version that has it takes it from the row of any version."""
type _Standing = _Crossing | _Local
"""What the record says about one case."""


def _crosses(standing: _Standing) -> bool:
    """Whether it is about the binary. A new kind of a standing must take a side here."""
    match standing:
        case Regression() | UnstableCase() | WithheldCase() | _InDoubt():
            return True
        case Confirmed() | Reason.NOT_RUN | Reason.STALE_BASIS | Reason.INCONCLUSIVE:
            return False


def _standings(
    record: Record,
    cases: tuple[CaseBasis, ...],
    version: Version,
    of_case: Callable[[str], Record],
) -> tuple[tuple[CaseBasis, _Standing], ...]:
    """What the record says of each case, for each binary that a row of this version has.

    `of_case` gives the record, or the part of it that has each row of the case. Any row of the version
    shows a binary, so that comes from the whole record.
    """
    keys = _binaries(record, cases, version)
    return tuple(
        (case, standing)
        for case in cases
        for standing in _of_case(of_case(case.case), _subject(version, case), keys)
    )


def _binaries(
    record: Record, cases: tuple[CaseBasis, ...], version: Version
) -> tuple[ArtifactKey, ...]:
    """Any row of the version shows a binary, whatever its result and its case. A version that was published
    again has more than one."""
    here = {_subject(version, case) for case in cases}
    shown = (key_of(row.artifact) for row in record.rows if row.subject in here)
    return tuple(dict.fromkeys(key for key in shown if isinstance(key, ArtifactKey)))


def _of_case(record: Record, about: Subject, keys: tuple[ArtifactKey, ...]) -> Iterator[_Standing]:
    """The absence of this version, if it has no result, and then what stands for each binary.

    A contradiction stands before a conclusive row, that one before the newest withheld one, and that one
    before an inconclusive one. So a run without a result never changes what the record says.
    """
    own = rows_of(record, about)
    if not own:
        stale = any(replace(each.subject, basis=about.basis) == about for each in record.rows)
        yield Reason.STALE_BASIS if stale else Reason.NOT_RUN
    elif all(isinstance(row.result, Inconclusive) for row in own):
        yield Reason.INCONCLUSIVE
    in_doubt = False
    match current_row(record, about):
        case Contradicted(held, by):
            yield _InDoubt(_held(held), by)
            in_doubt = True
        case Row() | NoRow():
            pass
    if not in_doubt:
        # A row without a key gives way to a row of this version only.
        yield from _that_stand(
            (
                row
                for row in own
                if isinstance(key_of(row.artifact), NoKey) or isinstance(row.result, Concluded)
            ),
            about,
        )
    for key in keys:
        match current_row(record, Binary(key, about.basis, about.case)):
            case Contradicted(held, by):
                yield _InDoubt(_held(_of_binary(held, key)), by)
            case Row() | NoRow():
                counted = [row for row in record.rows if _counts(row, about, key)]
                if in_doubt:
                    counted = [row for row in counted if row.subject != about]
                yield from _that_stand(counted, about)


def _of_binary(held: Row | NoRow, key: ArtifactKey) -> Row | NoRow:
    """A binary can contradict the row that another one has at the same version. That row says nothing about
    this binary, which is in doubt all the same."""
    match held:
        case Row(artifact=artifact) if key_of(artifact) == key:
            return held
        case Row() | NoRow():
            return NoRow()


def _counts(row: Row, about: Subject, key: ArtifactKey) -> bool:
    """Whether the row says something here about this binary.

    A row of this version without a key can be of any of its binaries. One of another version needs the
    key, and counts unless what it says is local to that version.
    """
    found = key_of(row.artifact)
    if row.subject == about:
        return found == key or isinstance(found, NoKey)
    same_question = replace(row.subject, version=about.version) == about
    return same_question and found == key and _crosses(_of_row(row))


def _that_stand(rows: Iterable[Row], about: Subject) -> Iterable[_Standing]:
    """Each conclusive row, the ones of this version first, else the newest withheld one."""
    own: list[_Standing] = []
    others: list[_Standing] = []
    withheld: list[_Standing] = []
    for row in rows:
        match _of_row(row):
            case Confirmed() | Regression() | UnstableCase() as standing:
                (own if row.subject == about else others).append(standing)
            case WithheldCase() as standing:
                withheld.append(standing)
            case Reason.INCONCLUSIVE:
                pass
    return [*own, *others] or withheld[-1:]


def _of_row(
    row: Row,
) -> Confirmed | Regression | UnstableCase | WithheldCase | Literal[Reason.INCONCLUSIVE]:
    match row.result:
        case Concluded(outcome=outcome):
            return _concluded(row, outcome)
        case Withheld(reason):
            return WithheldCase(row, reason)
        case Inconclusive():
            return Reason.INCONCLUSIVE


def _regressions(standing: _Standing) -> Iterator[Regression]:
    """A contradiction does not clear what the record knows to be broken."""
    match standing:
        case Regression():
            yield standing
        case _InDoubt(held=Regression() as held):
            yield held
        case _InDoubt() | Confirmed() | UnstableCase() | WithheldCase():
            pass
        case Reason.NOT_RUN | Reason.STALE_BASIS | Reason.INCONCLUSIVE:
            pass


def _denies(standing: _Standing, features: frozenset[Feature]) -> bool:
    """Whether the version is not validated for these features, also when another case is confirmed.

    The scope of an unstable row bounds its doubt, like the one of a regression. A withheld row and a
    contradiction have no scope, so they bear on each tree.
    """
    match standing:
        case UnstableCase(outcome=outcome):
            return not outcome.scope.isdisjoint(features)
        case WithheldCase() | _InDoubt():
            return True
        case Confirmed() | Regression():
            return False
        case Reason.NOT_RUN | Reason.STALE_BASIS | Reason.INCONCLUSIVE:
            return False


def _told(standing: _Standing) -> Iterator[Reason | Doubt]:
    """What an answer says about a case that confirms nothing."""
    match standing:
        case Confirmed():
            pass
        case Regression():
            yield Reason.REGRESSED_ELSEWHERE
        case UnstableCase() | WithheldCase():
            yield standing
        case Reason.NOT_RUN | Reason.STALE_BASIS | Reason.INCONCLUSIVE:
            yield standing
        case _InDoubt(held, by):
            match held:
                case Confirmed():
                    yield ContradictedCase(Held.CONFIRMED, by)
                case Regression():
                    yield Reason.REGRESSED_ELSEWHERE
                    yield ContradictedCase(Held.REGRESSED, by)
                case UnstableCase():
                    yield held
                    yield ContradictedCase(Held.UNSTABLE, by)
                case NoRow():
                    yield ContradictedCase(Held.NONE, by)


def _unverified(
    told: Iterable[Reason | Doubt], unproven: frozenset[Feature | Unproven]
) -> Unverified:
    why = list(told)
    first: dict[tuple[str, object], Doubt] = {}
    for each in why:
        if not isinstance(each, Reason):
            _ = first.setdefault(_same_doubt(each), each)
    doubts = tuple(first.values())
    held = {each if isinstance(each, Reason) else _reason_of(each) for each in why}
    if unproven:
        held.add(Reason.UNPROVEN_FEATURES)
    return Unverified(tuple(reason for reason in Reason if reason in held), unproven, doubts)


def _same_doubt(doubt: Doubt) -> tuple[str, object]:
    """What is equal for two doubts that say one thing, from two versions or from two binaries.

    `HostVerdict.pkl` and `hostverdictjson.py` ask for less of two unstable cases: another version. Here one
    outcome at two versions of a binary is one doubt, and the first row stands for both.
    """
    match doubt:
        case UnstableCase(row, outcome):
            return row.subject.case, outcome
        case WithheldCase(row, reason):
            return row.subject.case, (row.subject.version, reason)
        case ContradictedCase(held, by):
            return by.subject.case, held


def _held(row: Row | NoRow) -> Confirmed | Regression | UnstableCase | NoRow:
    """The outcome of a row. A row without one says as little as no row."""
    if isinstance(row, NoRow):
        return row
    match row.result:
        case Concluded(outcome=outcome):
            return _concluded(row, outcome)
        case Inconclusive() | Withheld():
            return NoRow()


def _concluded(row: Row, outcome: Conclusive) -> Confirmed | Regression | UnstableCase:
    match outcome:
        case Confirmed():
            return outcome
        case Regressed():
            return Regression(row, outcome)
        case Unstable():
            return UnstableCase(row, outcome)


def _subject(version: Version, case: CaseBasis) -> Subject:
    return Subject(case.host, version, case.case, case.basis)


class Said(StrEnum):
    """What the record says of one case at one version."""

    CONFIRMED = "CONFIRMED"
    REGRESSED = "REGRESSED"
    UNSTABLE = "UNSTABLE"
    CONTRADICTED = "CONTRADICTED"
    WITHHELD = "WITHHELD"
    INCONCLUSIVE = "INCONCLUSIVE"
    STALE_BASIS = "STALE_BASIS"
    NOT_RUN = "NOT_RUN"


def _said(standing: _Standing) -> Iterator[Said]:
    """The kind of what stands."""
    match standing:
        case Confirmed():
            yield Said.CONFIRMED
        case Regression():
            yield Said.REGRESSED
        case UnstableCase():
            yield Said.UNSTABLE
        case _InDoubt(held):
            yield Said.CONTRADICTED
            yield from _still_said(held)
        case WithheldCase():
            yield Said.WITHHELD
        case Reason.INCONCLUSIVE:
            yield Said.INCONCLUSIVE
        case Reason.STALE_BASIS:
            yield Said.STALE_BASIS
        case Reason.NOT_RUN:
            yield Said.NOT_RUN


def _still_said(held: Confirmed | Regression | UnstableCase | NoRow) -> Iterator[Said]:
    """A contradiction does not clear what the record knows against the version."""
    match held:
        case Regression() | UnstableCase():
            yield from _said(held)
        case Confirmed() | NoRow():
            pass


@dataclass(frozen=True, slots=True)
class KnownVersion:
    """A version with a row, and the kind of each standing that `judge` takes from the record for it."""

    host: LiveHost
    version: Version
    cases: Mapping[str, frozenset[Said]]
    """Each case of this xchg for the host. One can say two things, such as for two binaries."""

    def to_json(self) -> JsonObject:
        cases: list[Json] = [
            {"case": case, "says": [each.value for each in Said if each in said]}
            for case, said in self.cases.items()
        ]
        return {"host": self.host.value, "version": self.version.text, "cases": cases}


def known_versions(record: Record, bases: Bases) -> tuple[KnownVersion, ...]:
    """Each version that has a row, by host and then from the lowest version.

    Each case reads only its own rows. With the whole record for each, a few thousand rows take most of a
    minute.
    """
    parts = {
        case: Record(record.sequence, tuple(r for r in record.rows if r.subject.case == case))
        for case in {each.case for each in bases.cases}
    }
    return tuple(
        KnownVersion(
            host,
            version,
            _by_case(_standings(record, bases.of(host), version, parts.__getitem__)),
        )
        for host in LiveHost
        for version in sorted({r.subject.version for r in record.rows if r.subject.host is host})
    )


def _by_case(
    standings: tuple[tuple[CaseBasis, _Standing], ...],
) -> Mapping[str, frozenset[Said]]:
    found: dict[str, frozenset[Said]] = {}
    for case, standing in standings:
        found[case.case] = found.get(case.case, frozenset()) | {*_said(standing)}
    return found


class _VerdictType(StrEnum):
    REGRESSED = "REGRESSED"
    VALIDATED = "VALIDATED"
    UNVERIFIED = "UNVERIFIED"


def encode_verdict(answer: HostVerdict) -> JsonObject:
    """One item of the `hosts` field of an outcome. It is no finding."""
    about: JsonObject = {"host": answer.host.value, "version": answer.version.text}
    match answer.verdict:
        case HostRegressed(hits):
            regressions: list[Json] = [_hit_json(hit) for hit in hits]
            return {**about, "type": _VerdictType.REGRESSED.value, "regressions": regressions}
        case Validated():
            return {**about, "type": _VerdictType.VALIDATED.value}
        case Unverified(reasons, unproven, doubts):
            return {
                **about,
                "type": _VerdictType.UNVERIFIED.value,
                "reasons": [reason.value for reason in reasons],
                "unproven": [part.value for part in sorted(unproven)],
                "doubts": [_doubt_json(doubt) for doubt in doubts],
            }


def _hit_json(hit: Hit) -> JsonObject:
    """The case, what the tree shares with its regression, and the version and the run that showed it."""
    row, outcome = hit.regression.row, hit.regression.outcome
    return {
        "case": row.subject.case,
        "features": [feature.value for feature in sorted(hit.features)],
        "missing": runs_json(outcome.missing),
        "unexpected": runs_json(outcome.unexpected),
        "other": _other_json(outcome.other),
        "version": row.subject.version.text,
        "run": row.run.url,
    }


def _other_json(other: Difference | NoOtherDifference) -> JsonObject:
    """As the row of the record has it."""
    match other:
        case NoOtherDifference():
            return {"type": "NONE"}
        case Difference(missing, unexpected):
            return {
                "type": "DIFFERENCE",
                "missing": runs_json(missing),
                "unexpected": runs_json(unexpected),
            }


def _doubt_json(doubt: Doubt) -> JsonObject:
    kind: JsonObject = {"type": _reason_of(doubt).value}
    match doubt:
        case UnstableCase(row, outcome):
            return {
                **kind,
                "case": row.subject.case,
                "features": [feature.value for feature in sorted(outcome.scope)],
                "missing": runs_json(outcome.missing),
                "unexpected": runs_json(outcome.unexpected),
                "version": row.subject.version.text,
                "run": row.run.url,
            }
        case WithheldCase(row, reason):
            return {
                **kind,
                "case": row.subject.case,
                "reason": reason.value,
                "version": row.subject.version.text,
                "run": row.run.url,
            }
        case ContradictedCase(held, by):
            return {
                **kind,
                "case": by.subject.case,
                "held": held.value,
                "by": {"version": by.subject.version.text, "run": by.run.url},
            }
