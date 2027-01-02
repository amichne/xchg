"""No tree is `VALIDATED` that differs from every live case in more than descriptive text.

Each mutant is one change of the tree of a shipped case. `raw_of` reads the files as they are and shares
no code with `used_features`, so whatever that reader drops, strips, or confuses shows here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from itertools import product
from typing import TYPE_CHECKING

import pytest
from support import ROOT
from test_live_bases import CASES, all_confirmed

from xchg.discovery import HostName
from xchg.hookbinding import Command, Event, Payload, Stop
from xchg.hostrecord import LiveHost, Version
from xchg.hosts import HOSTS
from xchg.hostverdict import (
    Mask,
    Presence,
    Reason,
    TreeObject,
    Unproven,
    Unverified,
    Validated,
    judge,
    masks,
    used_features,
)
from xchg.ir import HookBindings, Hooks
from xchg.jsonvalue import Rejected, dumps, load, obj
from xchg.nativehooks import HookHost, names
from xchg.paths import File, Memory
from xchglive.bases import bases_of
from xchglive.recording import read_sides

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from xchg.hosts.base import Host
    from xchg.ir import Marketplace
    from xchg.jsonvalue import Json, JsonObject
    from xchg.paths import Root

MANIFESTS = {
    LiveHost.CLAUDE: ".claude-plugin/plugin.json",
    LiveHost.CODEX: ".codex-plugin/plugin.json",
    LiveHost.COPILOT: "plugin.json",
}
MARKETS = {
    LiveHost.CLAUDE: ".claude-plugin/marketplace.json",
    LiveHost.CODEX: ".agents/plugins/marketplace.json",
    LiveHost.COPILOT: ".github/plugin/marketplace.json",
}
KNOWN = {
    LiveHost.CLAUDE: ("hooks/hooks.json",),
    LiveHost.CODEX: ("hooks/hooks.json",),
    LiveHost.COPILOT: (
        "hooks.json",
        "hooks/hooks.json",
        "com.github.copilot/hooks/hooks.json",
    ),
}
"""Each path at which the host looks for a hook file without being told, with any manifest."""
ELSEWHERE = "moved/own.json"
TABLE = bases_of(CASES)
RECORDS = {host: all_confirmed(host) for host in LiveHost}
VERSION = Version("9.0.0")


@dataclass(frozen=True)
class Plugin:
    """The only plugin of a tree, with its JSON files read."""

    host: LiveHost
    root: str
    tree: dict[str, File]

    def json(self, path: str) -> JsonObject:
        return obj(load(self.tree[f"{self.root}/{path}"].data, path), path)

    def has(self, path: str) -> bool:
        return f"{self.root}/{path}" in self.tree

    def file(self, path: str, data: bytes, mode: int = 0o644) -> Plugin:
        """With this file, at a path of the whole tree."""
        return Plugin(self.host, self.root, {**self.tree, path: File(data, mode)})

    def put(self, path: str, value: JsonObject) -> Plugin:
        return self.file(f"{self.root}/{path}", dumps(value))

    def drop(self, path: str) -> Plugin:
        gone = f"{self.root}/{path}"
        return Plugin(self.host, self.root, {p: f for p, f in self.tree.items() if p != gone})

    @property
    def manifest(self) -> JsonObject | None:
        path = MANIFESTS[self.host]
        return self.json(path) if self.has(path) else None

    def naming(self, value: Json) -> Plugin:
        """With this `hooks` value, or without the key for None."""
        fields = {k: v for k, v in (self.manifest or {}).items() if k != "hooks"}
        return self.put(
            MANIFESTS[self.host], {**fields, **({} if value is None else {"hooks": value})}
        )

    @property
    def loaded(self) -> list[str]:
        value = (self.manifest or {}).get("hooks")
        listed = value if isinstance(value, list) else [] if value is None else [value]
        named = [str(path).removeprefix("./") for path in listed]
        default = [path for path in KNOWN[self.host] if self.has(path)]
        match self.host:
            case LiveHost.CLAUDE:
                return [*default, *(path for path in named if path not in default)]
            case LiveHost.CODEX | LiveHost.COPILOT:
                return named or default[:1]


LINE, LINES, NUMBERS, NAME = "line", "lines", "numbers", "name"
"""The form of a descriptive value. Each key has exactly one."""
OF_EACH = {
    "market name": NAME,
    "market plugins name": NAME,
    "manifest name": NAME,
    "manifest version": NUMBERS,
    "manifest description": LINE,
    "manifest author name": LINE,
    "manifest license": LINE,
    "manifest keywords": LINES,
}
OF_CATALOG = {
    "market owner name": LINE,
    "market metadata description": LINE,
    "market plugins description": LINE,
}
FORMS = {
    LiveHost.CLAUDE: OF_EACH | OF_CATALOG,
    LiveHost.CODEX: OF_EACH
    | {
        "market interface displayName": LINE,
        "manifest interface displayName": LINE,
        "manifest interface shortDescription": LINE,
        "manifest interface longDescription": LINE,
        "manifest interface developerName": LINE,
    },
    LiveHost.COPILOT: OF_EACH
    | OF_CATALOG
    | {"market plugins version": NUMBERS, "market plugins tags": LINES, "manifest tags": LINES},
}
"""Written by hand, so that the table in `hostverdict.py` has a second author."""
CAN_BE_ABSENT = {
    "manifest author name",
    "manifest license",
    "manifest keywords",
    "manifest tags",
    "market plugins tags",
    "market metadata description",
}
IN_BOTH = {
    LiveHost.CLAUDE: ("name", "description"),
    LiveHost.CODEX: ("name",),
    LiveHost.COPILOT: ("name", "version", "description", "tags"),
}
"""What the entry says again of the manifest. In each case the two are equal, or both are absent."""
SOURCES = {"market plugins source", "market plugins source path"}
SEMVER = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
NAMES = re.compile(r"[a-z0-9-]{1,64}")
VARIABLE = re.compile(r"\$\{[^}]*\}|\$\w+|\{\{[^}]*\}\}")


def has_form(value: Json, form: str | None) -> bool:
    if form == LINES:
        return isinstance(value, list) and value != [] and all(has_form(v, LINE) for v in value)
    if not isinstance(value, str) or form is None:
        return False
    if form == NUMBERS:
        return SEMVER.fullmatch(value) is not None
    if form == NAME:
        return NAMES.fullmatch(value) is not None
    return value.isprintable() and value.strip() != ""


def blank(host: LiveHost, value: Json, name: str, at: str) -> Json:
    """The value with a mark for each text that no host decides by. `name` is the one of the plugin."""
    match value:
        case dict():
            kept = {
                key: blank(host, item, name, f"{at} {key}")
                for key, item in value.items()
                if f"{at} {key}" not in CAN_BE_ABSENT
                or not has_form(item, FORMS[host].get(f"{at} {key}"))
            }
            return {key: item for key, item in kept.items() if item != {} or value[key] == {}}
        case list():
            below = at if at == "market plugins" else f"{at} []"
            return [blank(host, item, name, below) for item in value]
        case str():
            if at in SOURCES and has_form(name, NAME):
                before, slash, last = value.rpartition("/")
                return ["below", before, slash] if last == name else value
            same = at != "manifest name" or value == name
            return ["text"] if same and has_form(value, FORMS[host].get(at)) else value
        case None | bool() | int() | float():
            return value


def blank_commands(plugin: Plugin, value: Json, key: str = "") -> Json:
    """A command keeps each variable, and whether the file behind it is there and can run."""
    match value:
        case dict():
            return {each: blank_commands(plugin, item, each) for each, item in value.items()}
        case list():
            return [blank_commands(plugin, item) for item in value]
        case str() if key in {"command", "bash"}:
            return [
                [found[0], *behind(plugin, value[found.end() :])]
                for found in VARIABLE.finditer(value)
            ]
        case None | bool() | int() | float() | str():
            return value


def behind(plugin: Plugin, rest: str) -> list[Json]:
    path = re.split(r"[\"'\s]", rest)[0].removeprefix("/")
    return [bool(plugin.tree[f"{plugin.root}/{path}"].mode & 0o111)] if plugin.has(path) else []


@dataclass(frozen=True)
class Raw:
    """All of a tree besides descriptive text. The hooks stand apart, for a case can have more."""

    rest: str
    hooks: frozenset[str]


def raw_of(plugin: Plugin) -> Raw | None:
    """None when a file that must be JSON is gone or is none. No shipped tree is so."""
    market_path = MARKETS[plugin.host]
    if market_path not in plugin.tree:
        return None
    try:
        market = obj(load(plugin.tree[market_path].data, "market"), "market")
        manifest = plugin.manifest
        places = {*KNOWN[plugin.host], *plugin.loaded}
        documents = {path: plugin.json(path) for path in sorted(places) if plugin.has(path)}
        events = {path: obj(document.get("hooks"), path) for path, document in documents.items()}
    except Rejected:
        return None
    entries = market.get("plugins")
    first = entries[0] if isinstance(entries, list) and entries else None
    name = str(first.get("name")) if isinstance(first, dict) else ""
    commands = json.dumps([events[path] for path in plugin.loaded if path in events])
    accounted = {market_path, f"{plugin.root}/{MANIFESTS[plugin.host]}"}
    accounted |= {f"{plugin.root}/{path}" for path in documents}
    others = [
        path
        for path in plugin.tree
        if path not in accounted
        and (
            path.rpartition("/")[0] != f"{plugin.root}/hooks"
            or f"/{path.removeprefix(plugin.root + '/')}\\" not in commands
        )
    ]
    rest: JsonObject = {
        "market": blank(plugin.host, market, name, "market"),
        "manifest": None if manifest is None else blank(plugin.host, manifest, name, "manifest"),
        "files": {p: {k: v for k, v in d.items() if k != "hooks"} for p, d in documents.items()},
        "others": [*sorted(others)],
        "unequal": [
            key
            for key in IN_BOTH[plugin.host]
            if not isinstance(first, dict) or first.get(key) != (manifest or {}).get(key)
        ],
        "missing": [path for path in plugin.loaded if path not in documents],
    }
    stated: dict[str, JsonObject] = {}
    for path, listed in events.items():
        for event, items in listed.items():
            same = stated.setdefault(event.lower().removeprefix("user"), {})
            same[f"{path} {event}"] = blank_commands(plugin, items)
    hooks = frozenset(json.dumps(each, sort_keys=True) for each in stated.values())
    return Raw(json.dumps(rest, sort_keys=True), hooks)


def only_hooks(host: LiveHost, files: dict[str, File]) -> Plugin:
    """The tree of a case without the parts that no run observes, which always have their own name in a
    verdict: skills, agents, a file that nothing names, and a hook with a part that xchg does not model.
    """
    end = f"/{MANIFESTS[host]}"
    (root,) = (path.removesuffix(end) for path in files if path.endswith(end))
    hidden = ("SKILL.md", ".agent.md", ".agent.toml", "xchg-lock.json", "spare.json")
    plugin = Plugin(host, root, {p: f for p, f in files.items() if not p.endswith(hidden)})
    if host is LiveHost.COPILOT:
        plugin = plugin.drop("hooks/own.json")
    fields = {k: v for k, v in (plugin.manifest or {}).items() if k not in {"skills", "agents"}}
    plugin = plugin.put(MANIFESTS[host], fields)
    for path in plugin.loaded:
        document = plugin.json(path)
        hooks = obj(document["hooks"], "hooks")
        modeled: JsonObject = {k: v for k, v in hooks.items() if b"powershell" not in dumps(v)}
        plugin = plugin.put(path, {**document, "hooks": modeled})
    return plugin


SHIPPED = {
    f"{side.case}-{side.proof.host}": only_hooks(side.proof.host, dict(side.files))
    for case in CASES
    for side in read_sides(case)
}
RAW = {host: [raw_of(each) for each in SHIPPED.values() if each.host is host] for host in LiveHost}


def is_shown(plugin: Plugin) -> bool:
    """Whether one case ran each hook of the tree, and has the same rest."""
    raw = raw_of(plugin)
    return (
        raw is not None
        and bool(raw.hooks)
        and any(
            c is not None and raw.rest == c.rest and raw.hooks <= c.hooks for c in RAW[plugin.host]
        )
    )


type Mutants = Iterator[tuple[str, Plugin]]


def loaded_files(plugin: Plugin) -> Iterator[tuple[str, JsonObject, JsonObject]]:
    for path in plugin.loaded:
        document = plugin.json(path)
        yield path, document, obj(document["hooks"], "hooks")


def spellings(host: LiveHost, event: Event) -> list[str]:
    table = names(HookHost(host.value))
    written = ["sessionStart", "userPromptSubmitted", "preToolUse", "agentStop"]
    written += ["SessionStart", "UserPromptSubmit", "PreToolUse", "Stop"]
    found = ((name, table.event_of(name)) for name in written)
    return [name for name, spelled in found if spelled is not None and spelled.event is event]


def other_events(plugin: Plugin) -> Mutants:
    """Each event added, left out, and in each other spelling."""
    for path, document, hooks in loaded_files(plugin):
        template = next(iter(hooks.values()))
        for gone in hooks:
            fewer: JsonObject = {k: v for k, v in hooks.items() if k != gone}
            yield f"without {gone}", plugin.put(path, {**document, "hooks": fewer})
        for event in Event:
            written = spellings(plugin.host, event)
            for name in written:
                if name in hooks:
                    continue
                items = next((hooks[each] for each in written if each in hooks), template)
                added: JsonObject = {**hooks, name: items}
                yield f"add {name}", plugin.put(path, {**document, "hooks": added})
                for other in written:
                    if other in hooks:
                        fewer = {k: v for k, v in added.items() if k != other}
                        yield f"{other} as {name}", plugin.put(path, {**document, "hooks": fewer})


REFUSED: dict[str, JsonObject] = {
    "no hook file": {},
    "a refused Copilot file": {"version": 1, "hooks": {"Stop": {}}},
    "a refused Claude file": {"hooks": {"Stop": {}}},
}


def ways_to_name(plugin: Plugin, path: str) -> Mutants:
    yield "no key", plugin.naming(None)
    for value in (f"./{path}", path, f"././{path}", f"./x/../{path}"):
        yield f"as {value}", plugin.naming(value)
        yield f"as [{value}]", plugin.naming([value])


def other_places(plugin: Plugin) -> Mutants:
    """The hook file moved, copied, named in another way, and without a manifest."""
    for path in plugin.loaded:
        document = plugin.json(path)
        for place in (*KNOWN[plugin.host], ELSEWHERE):
            if place == path:
                continue
            both = plugin.put(place, document)
            yield f"copy to {place}", both
            yield f"copy to {place}, name it", both.naming(f"./{place}")
            yield f"copy to {place}, name both", both.naming([f"./{path}", f"./{place}"])
            for how, moved in ways_to_name(both.drop(path), place):
                yield f"move to {place}, {how}", moved
            if place in KNOWN[plugin.host]:
                for what, refused in REFUSED.items():
                    yield f"{what} at {place}", plugin.put(place, refused)
        yield from ways_to_name(plugin, path)
    yield "no manifest", plugin.drop(MANIFESTS[plugin.host])


def documents(plugin: Plugin) -> Iterator[tuple[str, Json]]:
    """Each JSON file of the tree, at its path."""
    for path, file in plugin.tree.items():
        if path.endswith(".json"):
            yield path, load(file.data, path)


def changed(value: Json, at: str = "") -> Iterator[tuple[str, Json]]:
    """Each copy with one value that is another one, or that is gone."""
    match value:
        case dict():
            for key, item in value.items():
                yield f"{at}.{key} gone", {k: v for k, v in value.items() if k != key}
                for where, other in changed(item, f"{at}.{key}"):
                    yield where, {**value, key: other}
        case list():
            for i, item in enumerate(value):
                yield f"{at}[{i}] gone", [*value[:i], *value[i + 1 :]]
                yield f"{at}[{i}] twice", [*value[: i + 1], *value[i:]]
                for where, other in changed(item, f"{at}[{i}]"):
                    yield where, [*value[:i], other, *value[i + 1 :]]
        case bool():
            yield from (
                (f"{at} {other!r}", other) for other in (not value, int(value), str(value), None)
            )
        case str():
            respelled = value.removeprefix("./") if value.startswith("./") else f"./{value}"
            others: tuple[Json, ...] = (
                respelled,
                f"{value}/",
                value.swapcase(),
                f"NOT_{value}",
                "",
                " ",
                [value],
                None,
            )
            yield from ((f"{at} {other!r}", other) for other in others)
        case None | int() | float():
            yield from ((f"{at} {other!r}", other) for other in (2, str(value), True, None))


def other_values(plugin: Plugin) -> Mutants:
    for path, value in documents(plugin):
        for where, other in changed(value):
            yield f"{path} {where}", plugin.file(path, dumps(other))


KEYS: JsonObject = {
    "extra": "x",
    "hooks": "./x.json",
    "matcher": "compact",
    "timeout": 5,
    "strict": False,
    "policy": {"installation": "NOT_AVAILABLE"},
    "enabled": False,
    "skills": "./more",
    "mcpServers": {"a": {"command": "b"}},
    "lspServers": {"a": {"command": "b"}},
    "description": "Another text.",
    "version": "2.0.0",
    "metadata": {"pluginRoot": "./plugins"},
    "$schema": "https://example.com/schema.json",
    "author": {"name": "Me"},
    "license": "MIT",
    "keywords": ["one", "two"],
    "tags": ["one"],
    "category": "Productivity",
    "homepage": "https://example.com",
}


def with_key(value: Json, at: str = "") -> Iterator[tuple[str, Json]]:
    match value:
        case dict():
            for key, new in KEYS.items():
                if key not in value:
                    yield f"{at} + {key}", {**value, key: new}
            for key, item in value.items():
                for where, other in with_key(item, f"{at}.{key}"):
                    yield where, {**value, key: other}
        case list():
            for i, item in enumerate(value):
                for where, other in with_key(item, f"{at}[{i}]"):
                    yield where, [*value[:i], other, *value[i + 1 :]]
        case None | bool() | int() | float() | str():
            pass


def test_an_optional_text_is_there_in_some_cases_of_a_host_and_not_in_all() -> None:
    """So a host ran hooks with it and without it."""

    def has(value: Json, keys: list[str]) -> bool:
        if isinstance(value, list):
            return any(has(item, keys) for item in value)
        return not keys or (
            isinstance(value, dict) and keys[0] in value and has(value[keys[0]], keys[1:])
        )

    for host in LiveHost:
        for text in CAN_BE_ABSENT & {*FORMS[host]}:
            what, *keys = text.split(" ")
            path = {"market": MARKETS[host], "manifest": MANIFESTS[host]}[what]
            found = {
                has(load(file.data, where), keys)
                for plugin in SHIPPED.values()
                if plugin.host is host
                for where, file in plugin.tree.items()
                if where in {path, f"{plugin.root}/{path}"}
            }
            assert found == {True, False}, (host, text)


def other_keys(plugin: Plugin) -> Mutants:
    for path, value in documents(plugin):
        for where, other in with_key(value):
            yield f"{path} {where}", plugin.file(path, dumps(other))


ABOUT = b"---\nname: x\ndescription: Do x.\n---\nDo x.\n"
FOUND_BY_PLACE = {
    "skills/x/SKILL.md": ABOUT,
    "SKILL.md": ABOUT,
    ".mcp.json": b'{"mcpServers": {"a": {"command": "b"}}}',
    ".lsp.json": b"{}",
    ".app.json": b"{}",
    "agents/x.md": ABOUT,
    "agents/x.agent.md": ABOUT,
    "agents/deep/x.md": ABOUT,
    "commands/x.md": b"Do x.",
    "output-styles/x.md": ABOUT,
    "AGENTS.md": b"Do x.",
    "CLAUDE.md": b"Do x.",
    "settings.json": b"{}",
    "hooks/other.json": b'{"hooks": {}}',
    "hooks/other.sh": b"#!/bin/sh\n",
    "unknown.txt": b"x",
    **dict.fromkeys(MANIFESTS.values(), b'{"name": "x"}'),
    **dict.fromkeys(MARKETS.values(), b'{"name": "x", "plugins": []}'),
}


def other_files(plugin: Plugin) -> Mutants:
    for path, data in FOUND_BY_PLACE.items():
        for place in (f"{plugin.root}/{path}", path):
            if place not in plugin.tree:
                yield f"add {place}", plugin.file(place, data)
    for path, file in plugin.tree.items():
        gone = {p: f for p, f in plugin.tree.items() if p != path}
        yield f"without {path}", Plugin(plugin.host, plugin.root, gone)
        if path.endswith(".sh"):
            yield f"{path} cannot run", plugin.file(path, file.data, 0o644)


def other_structures(plugin: Plugin) -> Mutants:
    """A second plugin, no plugin, and the plugin in another directory."""
    path = MARKETS[plugin.host]
    market = obj(load(plugin.tree[path].data, path), path)
    entries = market["plugins"]
    assert isinstance(entries, list)
    name = plugin.root.rpartition("/")[2]
    below = {
        p.removeprefix(plugin.root): f for p, f in plugin.tree.items() if p.startswith(plugin.root)
    }

    def renamed(data: bytes) -> Json:
        return load(
            data.replace(f'"{name}"'.encode(), b'"other"').replace(f"/{name}".encode(), b"/other"),
            "x",
        )

    entry = renamed(dumps({"entry": entries[0]}))
    assert isinstance(entry, dict)
    second = plugin.root.removesuffix(name) + "other"
    copied = {
        second + p: File(dumps(renamed(f.data)), f.mode) if p == f"/{MANIFESTS[plugin.host]}" else f
        for p, f in below.items()
    }
    bare = second + f"/{MANIFESTS[plugin.host]}"
    both = Plugin(plugin.host, plugin.root, {**plugin.tree, **copied})
    yield (
        "a second plugin",
        both.file(path, dumps({**market, "plugins": [*entries, entry["entry"]]})),
    )
    alone = plugin.file(bare, copied[bare].data)
    yield (
        "a bare plugin",
        alone.file(path, dumps({**market, "plugins": [*entries, entry["entry"]]})),
    )
    yield "no plugin", plugin.file(path, dumps({**market, "plugins": []}))
    only = {p: f for p, f in both.tree.items() if not p.startswith(f"{plugin.root}/")}
    moved = Plugin(plugin.host, second, only)
    parent = plugin.root.removesuffix(f"/{name}")
    rest = {p: f for p, f in plugin.tree.items() if not p.startswith(f"{plugin.root}/")}
    up = Plugin(plugin.host, parent, {**rest, **{parent + p: f for p, f in below.items()}})
    for source in (f"./{parent}/", f"./{parent}", f"{parent}/", ""):
        value: Json = (
            {"source": "local", "path": source} if plugin.host is LiveHost.CODEX else source
        )
        raised = {**obj(entries[0], "entry"), "source": value}
        yield (
            f"in the directory above as {source!r}",
            up.file(path, dumps({**market, "plugins": [raised]})),
        )
    yield "another name", moved.file(path, dumps({**market, "plugins": [entry["entry"]]}))


VALUES: tuple[Json, ...] = (
    "one",
    "One line.",
    "two\nlines",
    " ",
    "1.0.0",
    "1.0",
    ["one"],
    ["one", "Two words"],
    ["one", 1],
    ["one", " "],
    [["one"]],
    [],
    {"name": "one"},
    {"one": "one"},
    {},
    1,
    True,
    None,
)
"""Each form, and each other type, for a key that has one form."""


def setting(value: Json, keys: list[str], new: Json) -> Json:
    """The value with this one below the keys, in the only item of a list."""
    if not keys:
        return new
    if isinstance(value, list):
        return [setting(value[0], keys, new)]
    fields = value if isinstance(value, dict) else {}
    return {**fields, keys[0]: setting(fields.get(keys[0]), keys[1:], new)}


def other_forms(plugin: Plugin) -> Mutants:
    """Each descriptive key, and each object that has one, with a value of each form."""
    paths = {"market": MARKETS[plugin.host], "manifest": f"{plugin.root}/{MANIFESTS[plugin.host]}"}
    keys = {*FORMS[plugin.host]}
    keys |= {
        above
        for text in keys
        if (above := text.rpartition(" ")[0]) not in {*paths, "market plugins"}
    }
    for text in sorted(keys):
        what, *below = text.split(" ")
        path = paths[what]
        document = load(plugin.tree[path].data, path)
        for new in VALUES:
            yield f"{text} {new!r}", plugin.file(path, dumps(setting(document, below, new)))


def other_names(plugin: Plugin) -> Mutants:
    """The plugin with another name wherever it has one, and the marketplace too."""
    market, manifest = MARKETS[plugin.host], f"{plugin.root}/{MANIFESTS[plugin.host]}"
    above, _, old = plugin.root.rpartition("/")
    for name in (
        "other",
        "a",
        "a" * 64,
        "a" * 65,
        "my.notes",
        "My-Notes",
        "my_notes",
        "my notes",
        "é",
    ):
        titled = setting(load(plugin.tree[market].data, market), ["name"], name)
        yield f"a marketplace {name}", plugin.file(market, dumps(titled))

        def renamed(data: bytes, name: str = name) -> bytes:
            return data.replace(f'"{old}"'.encode(), dumps(name).strip()).replace(
                f'/{old}"'.encode(), f'/{name}"'.encode()
            )

        tree = {
            (
                f"{above}/{name}{p.removeprefix(plugin.root)}"
                if p.startswith(f"{plugin.root}/")
                else p
            ): (File(renamed(f.data), f.mode) if p in {market, manifest} else f)
            for p, f in plugin.tree.items()
        }
        yield f"a plugin {name}", Plugin(plugin.host, f"{above}/{name}", tree)


def other_payloads(plugin: Plugin) -> Mutants:
    """The file that the hooks run at another path, with each command changed to name it there."""
    old = "hooks/record.sh"
    for new in (
        "hooks/run",
        "hooks/deep/run.sh",
        "run.sh",
        "bin/record.sh",
        "scripts/run.sh",
        "output-styles/x.md",
        ".lsp.json",
        "skills/x/run.sh",
        "agents/run.sh",
    ):
        yield (
            f"payload at {new}",
            with_command(plugin, old, new)
            .drop(old)
            .file(f"{plugin.root}/{new}", plugin.tree[f"{plugin.root}/{old}"].data, 0o755),
        )


def other_pairs(plugin: Plugin) -> Mutants:
    """Each text of the entry and of the manifest, new or gone in one of them and in both."""
    market, manifest = MARKETS[plugin.host], f"{plugin.root}/{MANIFESTS[plugin.host]}"
    texts: JsonObject = {"version": "7.8.9", "description": "Another text.", "tags": ["another"]}

    def changed(path: str, keys: list[str], key: str, new: Json) -> Plugin:
        document = setting(load(plugin.tree[path].data, path), [*keys, key], new)
        if new is None:
            document = json.loads(json.dumps(document), object_hook=dropping(key))
        return plugin.file(path, dumps(document))

    for key, (how, new) in product(texts, (("another", texts), ("no", {}))):
        entry = changed(market, ["plugins"], key, new.get(key))
        own = changed(manifest, [], key, new.get(key))
        yield f"{how} {key} in the entry", entry
        yield f"{how} {key} in the manifest", own
        yield f"{how} {key} in both", entry.file(manifest, own.tree[manifest].data)


def dropping(key: str) -> Callable[[JsonObject], JsonObject]:
    """Each object without this key where it is null."""
    return lambda fields: {k: v for k, v in fields.items() if k != key or v is not None}


VARIABLES = (
    "{{project_dir}}",
    "{{ project_dir }}",
    "{{other}}",
    "${user_config.a}",
    "$HOME",
    "plain",
)


def other_variables(plugin: Plugin) -> Mutants:
    """In each hook file, and in one that the host does not load."""
    places = [path for path in KNOWN[plugin.host] if plugin.has(path)]
    for text in VARIABLES:
        old, new = 'record.sh\\" ', f'record.sh\\" {text} '
        yield f"a command with {text}", with_command(plugin, old, new)
        for path in {*places} - {*plugin.loaded}:
            data = plugin.tree[f"{plugin.root}/{path}"].data.replace(old.encode(), new.encode())
            yield f"only {path} with {text}", plugin.file(f"{plugin.root}/{path}", data)


def with_command(plugin: Plugin, old: str, new: str) -> Plugin:
    for path in {*KNOWN[plugin.host], *plugin.loaded}:
        if plugin.has(path):
            data = plugin.tree[f"{plugin.root}/{path}"].data
            assert old.encode() in data
            plugin = plugin.file(f"{plugin.root}/{path}", data.replace(old.encode(), new.encode()))
    return plugin


CLASSES = {
    "form": other_forms,
    "name": other_names,
    "pair": other_pairs,
    "payload": other_payloads,
    "variable": other_variables,
    "event": other_events,
    "place": other_places,
    "value": other_values,
    "key": other_keys,
    "file": other_files,
    "structure": other_structures,
}


def mutants(kind: str) -> Mutants:
    for name, plugin in SHIPPED.items():
        for how, mutant in CLASSES[kind](plugin):
            yield f"{name}: {how}", mutant


def validated(plugin: Plugin) -> bool | None:
    """None for a tree that xchg rejects, so no verdict exists."""
    try:
        used = used_features(HostName(plugin.host.value), plugin.tree)
    except Rejected:
        return None
    return judge(RECORDS[plugin.host], TABLE, VERSION, used).verdict == Validated()


@pytest.mark.parametrize("name", SHIPPED)
def test_the_hooks_of_each_shipped_tree_are_validated(name: str) -> None:
    """Else the next test would hold for a verdict that is never `VALIDATED`."""
    assert is_shown(SHIPPED[name])
    assert validated(SHIPPED[name]) is True


@pytest.mark.parametrize("kind", CLASSES)
def test_a_mutant_is_validated_exactly_when_a_case_ran_its_raw_shape(kind: str) -> None:
    found = [(name, is_shown(mutant), validated(mutant)) for name, mutant in mutants(kind)]
    assert len(found) > len(SHIPPED)
    assert [name for name, shown, verdict in found if verdict and not shown] == []
    denied = [name for name, shown, verdict in found if shown and verdict is False]
    # xchg does not model a word that touches the quote of a path, so it names such a command itself.
    assert [name for name in denied if not re.search(r"\.(command|bash) '(\./|NOT_)\"", name)] == []


@pytest.mark.parametrize("kind", ["place", "event"])
def test_two_changes_of_the_hook_files_do_not_hide_each_other(kind: str) -> None:
    for name, plugin in SHIPPED.items():
        for how, once in other_places(plugin):
            if not is_shown(once) and len(once.loaded) != 1:
                continue
            (path,) = once.loaded
            if (
                not once.has(path)
                or not once.json(path).get("hooks")
                or once.json(path) in REFUSED.values()
            ):
                continue
            for then, twice in CLASSES[kind](once):
                assert not validated(twice) or is_shown(twice), f"{name}: {how}; {then}"


def unproven(plugin: Plugin) -> set[str]:
    used = used_features(HostName(plugin.host.value), plugin.tree)
    verdict = judge(RECORDS[plugin.host], TABLE, VERSION, used).verdict
    assert isinstance(verdict, Unverified)
    assert verdict.reasons == (Reason.UNPROVEN_FEATURES,)
    return {part.value for part in verdict.unproven}


@pytest.mark.parametrize("name", SHIPPED)
def test_each_part_that_no_run_shows_has_its_name(name: str) -> None:
    plugin = SHIPPED[name]
    for path, part in {
        "skills/x/SKILL.md": "SKILL",
        "agents/deep/x.md": "AGENT",
        "commands/x.md": "COMMAND",
        ".mcp.json": "MCP",
        "AGENTS.md": "INSTRUCTION",
        "unknown.txt": "UNKNOWN_FILE",
    }.items():
        for place in (f"{plugin.root}/{path}", path):
            assert unproven(plugin.file(place, FOUND_BY_PLACE[path])) == {part}, place
    manifest = plugin.manifest or {}
    assert unproven(plugin.put(MANIFESTS[plugin.host], {**manifest, "strict": True})) == {
        "HOST_FIELD"
    }
    catalog = MARKETS[plugin.host]
    market = obj(load(plugin.tree[catalog].data, catalog), catalog)
    assert unproven(plugin.file(catalog, dumps({**market, "version": "1"}))) == {"HOST_FIELD"}


def test_the_parts_that_only_a_whole_tree_shows_have_a_name() -> None:
    claude, codex = SHIPPED["codex-own-file-claude"], SHIPPED["codex-default-file-codex"]
    copilot = SHIPPED["copilot-snake-case-events-copilot"]
    listed = unproven(claude.naming(["./hooks/own.json"]))  # No component has the file then.
    assert listed == {"HOOKS_VALUE", "TREE_SHAPE", "UNKNOWN_FILE"}
    with pytest.raises(Rejected, match="Claude installs no plugin"):
        _ = unproven(claude.naming("hooks/own.json"))
    default = SHIPPED["codex-default-file-claude"]
    assert "HOST_FIELD" in unproven(default.drop(MANIFESTS[LiveHost.CLAUDE]))
    policy = codex.tree[MARKETS[LiveHost.CODEX]].data.replace(b'"AVAILABLE"', b'"NOT_AVAILABLE"')
    assert unproven(codex.file(MARKETS[LiveHost.CODEX], policy)) == {"HOST_FIELD"}
    second = copilot.put("hooks/hooks.json", copilot.json("hooks.json"))
    assert unproven(second) == {"HOOK_COMBINATION", "TREE_SHAPE"}
    bare = dict(other_structures(claude))["a second plugin"]
    assert unproven(bare) == {"TREE_SHAPE"}


@pytest.mark.parametrize("in_place", [False, True], ids=["beside", "in-place"])
@pytest.mark.parametrize("name", SHIPPED)
def test_hooks_that_the_ir_states_as_bindings_are_never_validated(
    name: str,
    in_place: bool,  # noqa: FBT001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No ingest gives the kind, so the IR of a validated tree gets one: beside its hook files, or in
    place of them and at the path of one, where only the kind says that no file is to be read."""
    shipped = SHIPPED[name]
    assert validated(shipped) is True
    market = HOSTS[shipped.host].ingest(Memory(shipped.tree))
    (plugin,) = market.plugins
    files = [each.path for each in plugin.components if isinstance(each, Hooks)]
    others = tuple(each for each in plugin.components if not isinstance(each, Hooks))
    stop = Stop(
        payload=Payload.SNAKE_CASE, command=Command("true", "test"), timeout=None, status=None
    )
    path, kept = (files[0], others) if in_place else ("stated.json", plugin.components)
    components = (*kept, HookBindings("stated", path, (stop,)))
    stating = replace(market, plugins=(replace(plugin, components=components),))

    def given(_host: Host, _root: Root) -> Marketplace:
        return stating

    for host in (HostName(shipped.host.value), HostName.AMP, HostName.PI):
        monkeypatch.setattr(type(HOSTS[host]), "ingest", given)
        used = used_features(host, shipped.tree)
        verdict = judge(RECORDS[shipped.host], TABLE, VERSION, used).verdict
        assert isinstance(verdict, Unverified), host
        assert Unproven.HOOK_BINDINGS in verdict.unproven, host
        if in_place:
            assert not used.hooks, host
        elif host is HostName(shipped.host.value):
            assert verdict.unproven == {Unproven.HOOK_BINDINGS}


def test_the_docs_list_each_way_to_give_hooks_that_can_be_validated() -> None:
    """The table in `docs/evaluation.md` has one row for each shape of the hooks of a shipped case."""
    rows: set[str] = set()
    for plugin in SHIPPED.values():
        value = (plugin.manifest or {}).get("hooks")
        named = "none" if value is None else f"`{json.dumps(value)}`"
        places = {*KNOWN[plugin.host], *plugin.loaded}
        files = ", ".join(f"`{path}`" for path in sorted(places) if plugin.has(path))
        texts = [plugin.tree[f"{plugin.root}/{path}"].data.decode() for path in plugin.loaded]
        variables = ", ".join(
            sorted({f"`{each}`" for text in texts for each in VARIABLE.findall(text)})
        )
        events = [name for _, _, hooks in loaded_files(plugin) for name in hooks]
        rows.add(f"| {plugin.host} | {named} | {files} | {', '.join(events)} | {variables} |")
    text = (ROOT / "docs/evaluation.md").read_text("utf-8")
    _, table = text.split("| --- | --- | --- | --- | --- |\n| claude")
    assert ("| claude" + table.split("\n\n")[0]).splitlines() == sorted(rows)


def test_every_host_has_a_case_with_the_lock_of_xchg_and_one_without() -> None:
    """The lock is the one file that no frame has, because an ingest verified it."""
    found = {
        (side.proof.host, any(path.endswith("xchg-lock.json") for path in side.files))
        for case in CASES
        for side in read_sides(case)
    }
    assert found == {(host, held) for host in LiveHost for held in (True, False)}


def only(kind: str, *parts: str) -> list[tuple[str, Plugin]]:
    """The mutants of a class whose description ends with one of these parts."""
    found = [(name, mutant) for name, mutant in mutants(kind) if name.endswith(parts)]
    assert len(found) == len(SHIPPED) * len(parts)
    return found


def test_a_descriptive_key_with_a_value_of_another_type_is_unproven() -> None:
    parts = ("keywords 'one'", "license ['one']", "author name ['one']", "author 'one'")
    assert [name for name, mutant in only("form", *parts) if validated(mutant)] == []


def test_a_payload_counts_only_where_each_case_has_it() -> None:
    parts = (" at bin/record.sh", " at output-styles/x.md", " at .lsp.json")
    moved = only("payload", *parts)
    assert [name for name, mutant in moved if validated(mutant)] == []
    assert all("UNKNOWN_FILE" in unproven(mutant) for _, mutant in moved)
    for plugin in SHIPPED.values():
        ran = [path for path, file in plugin.tree.items() if file.mode & 0o111]
        assert ran == [f"{plugin.root}/hooks/record.sh"]


def test_a_name_that_is_not_like_one_of_a_case_is_unproven() -> None:
    parts = [
        f"a {what} {name}" for what in ("plugin", "marketplace") for name in ("my.notes", "a" * 65)
    ]
    assert [name for name, mutant in only("name", *parts) if validated(mutant)] == []
    assert all(
        validated(mutant) for _, mutant in only("name", "a plugin other", "a plugin " + "a" * 64)
    )


def test_a_text_of_the_entry_is_the_one_of_the_manifest() -> None:
    """A host can compare the two, and no case has them unequal."""
    copilot = [name for name, plugin in SHIPPED.items() if plugin.host is LiveHost.COPILOT]
    found = {name: mutant for name, mutant in mutants("pair") if name.split(":")[0] in copilot}
    for key, name in product(("version", "description", "tags"), copilot):
        both = found[f"{name}: another {key} in both"]
        assert validated(both), (key, name)
        for place in ("entry", "manifest"):
            assert unproven(found[f"{name}: another {key} in the {place}"]) == {"HOST_FIELD"}
    for name, plugin in SHIPPED.items():
        assert json.loads(raw_of(plugin).rest)["unequal"] == [], name  # type: ignore[union-attr]


DOCUMENTED = (
    "$CLAUDE_PLUGIN_ROOT",
    "${CLAUDE_PLUGIN_ROOT}",
    "$CLAUDE_PLUGIN_DATA",
    "$CLAUDE_PROJECT_DIR",
    "${CLAUDE_PROJECT_DIR}",
    "${user_config.api_key}",
    "${PLUGIN_ROOT}",
    "$PLUGIN_DATA",
    "$COPILOT_PLUGIN_ROOT",
    "$COPILOT_PLUGIN_DATA",
    "{{project_dir}}",
    "{{plugin_data_dir}}",
    "${HOME:-/tmp}",
)
"""Variables of a command as the pages of the hosts and of the shell write them, listed by hand."""


@pytest.mark.parametrize("variable", DOCUMENTED)
def test_each_documented_variable_is_raw(variable: str) -> None:
    """The oracle has the pattern of the code, so it would miss the same syntax. This list does not."""
    old, new = 'record.sh\\" ', f'record.sh\\" {variable} '
    for name, plugin in SHIPPED.items():
        assert validated(with_command(plugin, old, new)) is not True, name
        for path in {*KNOWN[plugin.host]} - {*plugin.loaded}:
            if plugin.has(path):
                where = f"{plugin.root}/{path}"
                data = plugin.tree[where].data.replace(old.encode(), new.encode())
                assert data != plugin.tree[where].data
                assert validated(plugin.file(where, data)) is not True, (name, path)


def test_a_variable_that_copilot_expands_is_raw() -> None:
    """Also in a hook file that the host leaves out, which no parser of its commands reads."""
    found = [(name, each) for name, each in mutants("variable") if name.endswith("}}")]
    assert any(": only hooks/hooks.json with" in name for name, _ in found)
    assert [name for name, each in found if validated(each)] == []
    assert all(validated(mutant) for _, mutant in only("variable", "a command with plain"))


def test_the_docs_list_each_masked_key_with_its_form() -> None:
    """The table in `docs/evaluation.md` has one row for each key that `masks` gives, and no other one."""
    rows: dict[tuple[TreeObject, tuple[str, ...]], dict[LiveHost, Mask]] = {}
    for host in LiveHost:
        for key, mask in masks(host).items():
            rows.setdefault(key, {})[host] = mask
    order = list(TreeObject)
    wanted = [
        f"| {what} | `{'.'.join(path)}` | `{form}` | {'yes' if optional else 'no'} | {', '.join(found)} |"
        for (what, path), found in sorted(
            rows.items(), key=lambda row: (order.index(row[0][0]), row[0][1])
        )
        for form, optional in [
            (mask.form, mask.presence is Presence.OPTIONAL) for mask in {*found.values()}
        ]
    ]
    text = (ROOT / "docs/evaluation.md").read_text("utf-8")
    _, table = text.split(
        "| Object | Key | Form | Can be absent | Hosts |\n| --- | --- | --- | --- | --- |\n"
    )
    assert table.split("\n\n")[0].splitlines() == wanted
