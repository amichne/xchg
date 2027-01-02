"""A projection between Claude, Codex, and Copilot writes hooks that its target can read."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import pytest
from support import (
    ALL_CASES,
    case_spec,
    declared,
    market,
    rejection,
)

from xchg import ir
from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.hosts.base import CONVENTIONS, hook_components
from xchg.hostservers import ServerFile, Written, read, write
from xchg.jsonvalue import Rejected, dumps
from xchg.nativehooks import HookHost, Unmodeled, parse
from xchg.paths import Memory, PluginPath, plugin_path

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection
    from xchg.jsonvalue import Json, JsonObject

CASE = {case.name: case for case in ALL_CASES}
PLUGIN = {
    HookHost.CLAUDE: "plugins/{}",
    HookHost.CODEX: ".agents/plugins/{}",
    HookHost.COPILOT: ".github/plugin/{}",
}
"""The conventional directory of a plugin."""
MANIFEST = {
    HookHost.CLAUDE: ".claude-plugin/plugin.json",
    HookHost.CODEX: ".codex-plugin/plugin.json",
    HookHost.COPILOT: "plugin.json",
}
CATALOG = {
    HookHost.CLAUDE: ".claude-plugin/marketplace.json",
    HookHost.CODEX: ".agents/plugins/marketplace.json",
    HookHost.COPILOT: ".github/plugin/marketplace.json",
}


def project(case: str, target: HookHost) -> Projection:
    return HOSTS[target].project(market(CASE[case]), CASE[case] / "input")


def files(projection: Projection, target: HookHost, plugin: str) -> dict[str, bytes]:
    """The files of one plugin, by their path in it."""
    prefix = PLUGIN[target].format(plugin) + "/"
    return {
        path.removeprefix(prefix): file.data
        for path, file in projection.files.items()
        if path.startswith(prefix)
    }


def of_hooks(projection: Projection, *paths: str) -> list[tuple[str, str, str]]:
    """The findings about hook files, also those about one entry of such a file."""
    return [
        (f.code.value, f.subject, f.detail)
        for f in projection.findings
        if any(
            f.subject == path or f.subject.startswith((path + ":", path + ".")) for path in paths
        )
    ]


def kit(root: Path, origin: HookHost, hooks: dict[str, Json], *named: str) -> ir.Marketplace:
    """A marketplace whose plugin `kit` holds these hook files. `named` are in its manifest."""
    place = PLUGIN[origin].format("kit")
    manifest: JsonObject = {"name": "kit"}
    match origin:
        case HookHost.CODEX:
            source: Json = {"source": "local", "path": "./" + place}
            manifest["hooks"] = [f"./{path}" for path in named]
        case HookHost.CLAUDE | HookHost.COPILOT:
            source = "./" + place
            for path in named:
                manifest["hooks"] = f"./{path}"
    documents: dict[str, Json] = {
        CATALOG[origin]: {
            "name": "tools",
            "owner": {"name": "Tools"},
            "plugins": [{"name": "kit", "source": source}],
        },
        f"{place}/{MANIFEST[origin]}": manifest,
        **{f"{place}/{path}": document for path, document in hooks.items()},
    }
    for path, document in documents.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / path).write_text(json.dumps(document))
    return HOSTS[origin].ingest(root)


def grouped(command: str, matcher: str | None = None, **fields: Json) -> Json:
    """An entry of a Claude or Codex hook file."""
    filtered: JsonObject = {} if matcher is None else {"matcher": matcher}
    return {**filtered, "hooks": [{"type": "command", "command": command, **fields}]}


def flat(command: str, **fields: Json) -> Json:
    """An entry of a Copilot hook file."""
    return {"type": "command", "bash": command, **fields}


@pytest.mark.parametrize("target", [HookHost.CLAUDE, HookHost.CODEX])
def test_no_copilot_event_name_reaches_another_host(target: HookHost) -> None:
    projection = project("copilot-basic", target)
    carrying = [
        path
        for path, file in projection.files.items()
        if b"sessionStart" in file.data or b"preToolUse" in file.data
    ]
    assert carrying == []


def test_a_filter_by_source_becomes_every_source_on_copilot_and_a_finding() -> None:
    projection = project("claude-basic", HookHost.COPILOT)
    written = json.loads(files(projection, HookHost.COPILOT, "review-kit")["hooks.json"])
    command = "${PLUGIN_ROOT}/hooks/session.sh"
    assert written["hooks"] == {
        "SessionStart": [{"type": "command", "bash": command, "timeoutSec": 10}]
    }
    assert (
        "REWRITTEN",
        "hooks/hooks.json:bindings[0]",
        "SOURCES_WIDENED STARTUP to EVERY: the hook runs on every session source",
    ) in of_hooks(projection, "hooks/hooks.json")


@dataclass(frozen=True, slots=True)
class Unkept:
    """A hook file of which the target keeps nothing."""

    origin: HookHost
    path: str
    document: Json


CAMEL: Json = {"version": 1, "hooks": {"sessionStart": [flat("true")]}}
UNKNOWN: Json = {"hooks": {"SessionEnd": [grouped("true")]}}
UNKEPT = [
    Unkept(HookHost.COPILOT, "hooks.json", CAMEL),
    Unkept(HookHost.CLAUDE, "hooks/hooks.json", UNKNOWN),
    Unkept(HookHost.CLAUDE, "hooks/other.json", UNKNOWN),
    Unkept(HookHost.CODEX, "hooks/hooks.json", UNKNOWN),
    Unkept(HookHost.CODEX, "hooks/other.json", UNKNOWN),
]


@pytest.mark.parametrize(
    ("unkept", "target"),
    [(unkept, target) for unkept in UNKEPT for target in HookHost if unkept.origin is not target],
    ids=lambda v: v.value if isinstance(v, HookHost) else f"{v.origin}-{v.path}",
)
def test_a_plugin_without_a_kept_hook_has_no_hook_file_and_no_reference_to_one(
    unkept: Unkept, target: HookHost, tmp_path: Path
) -> None:
    source = kit(tmp_path, unkept.origin, {unkept.path: unkept.document}, unkept.path)
    if (target, unkept.path) == (HookHost.COPILOT, "hooks/hooks.json"):
        # The source file would stay where Copilot loads hooks by default.
        with pytest.raises(Rejected) as outcome:
            _ = HOSTS[target].project(source, tmp_path)
        assert outcome.value.code == "STORED_HOOKS"
        return
    projection = HOSTS[target].project(source, tmp_path)
    written = files(projection, target, "kit")
    assert "hooks" not in json.loads(written[MANIFEST[target]])
    assert "hooks.json" not in written
    # Copilot registers one document, and the source file stays beside it as a file.
    assert (unkept.path in written) is (target is HookHost.COPILOT)
    (plugin,) = HOSTS[target].ingest(Memory(projection.files)).plugins
    assert hook_components(plugin) == ()
    dropped = [f for f in projection.findings if f.code is Code.DROPPED]
    assert len([f for f in dropped if f.subject.startswith(unkept.path + ":")]) == 1


@dataclass(frozen=True, slots=True)
class Projected:
    """What the target of one projection registers as a hook file."""

    written: dict[str, bytes]
    """The files that stand for a component of the source, by plugin and path."""
    stored: frozenset[str]
    """The files that only the target registers, because of their location."""


def projected(case: Path, target: HookHost) -> Projected:
    """The hook files of a projection. A rejection counts only when the case declares it."""
    try:
        projection = HOSTS[target].project(market(case), case / "input")
    except Rejected as error:
        if not declared(case, target, error.code):
            raise
        return Projected({}, frozenset())
    written: dict[str, bytes] = {}
    stored: set[str] = set()
    for plugin in HOSTS[target].ingest(Memory(projection.files)).plugins:
        located = {f.subject for f in projection.findings if f.plugin == plugin.name}
        for hooks in hook_components(plugin):
            name = f"{plugin.name}/{hooks.path}"
            if f"HOOKS {hooks.path}" in located:
                stored.add(name)
            else:
                written[name] = files(projection, target, plugin.name)[hooks.path]
    return Projected(written, frozenset(stored))


HOSTED = [case for case in ALL_CASES if case_spec(case)[0] in set(HookHost)]
PAIRS = [
    (case, target) for case in HOSTED for target in HookHost if case_spec(case)[0] != target.value
]


@pytest.mark.parametrize(
    ("case", "target"), PAIRS, ids=lambda v: v.value if isinstance(v, HookHost) else v.name
)
def test_the_target_can_read_every_entry_of_a_projected_hook_file(
    case: Path, target: HookHost
) -> None:
    """Every case goes to both other hosts, also to one that the case does not list."""
    found = projected(case, target)
    unread = [
        (name, entry)
        for name, data in found.written.items()
        for entry in parse(target, data)
        if isinstance(entry, Unmodeled)
    ]
    assert unread == []


def test_the_cases_have_a_hook_file_for_every_ordered_pair_of_hosts() -> None:
    """Without one, the test above says nothing about the pair."""
    reached = {
        (case_spec(case)[0], target.value)
        for case, target in PAIRS
        if rejection(case) is None and any(hook_components(p) for p in market(case).plugins)
    }
    assert reached == {(a.value, b.value) for a in HookHost for b in HookHost if a is not b}


def test_no_projection_turns_on_a_stored_hook_file() -> None:
    """No component says which format a stored file has, so nothing could translate it."""
    stored = {(case.name, target.value): projected(case, target).stored for case, target in PAIRS}
    assert {pair: names for pair, names in stored.items() if names} == {}


def test_a_codex_command_gets_the_root_variable_of_claude() -> None:
    projection = project("codex-basic", HookHost.CLAUDE)
    path = "hooks/session.hooks.json"
    written = files(projection, HookHost.CLAUDE, "notes")[path]
    assert b'"$CLAUDE_PLUGIN_ROOT/hooks/start.sh' in written.replace(b"\\", b"")
    assert b"$PLUGIN_ROOT" not in written
    assert of_hooks(projection, path) == []


REBASED = "${PLUGIN_ROOT} -> ${CLAUDE_PLUGIN_ROOT}; target expansion is unverified"


def test_a_copilot_file_is_translated_from_the_bytes_of_its_author(tmp_path: Path) -> None:
    """The names, the shape, and the root variable change together, in the one file."""
    entries: Json = [
        flat("$COPILOT_PLUGIN_ROOT/a.sh", matcher="Bash", timeoutSec=5),
        flat("true", matcher="view"),
    ]
    document: Json = {"version": 1, "hooks": {"PreToolUse": entries}}
    source = kit(tmp_path, HookHost.COPILOT, {"hooks/h.json": document}, "hooks/h.json")
    projection = HOSTS["codex"].project(source, tmp_path)
    written = files(projection, HookHost.CODEX, "kit")
    assert json.loads(written["hooks/h.json"]) == {
        "hooks": {"PreToolUse": [grouped("$PLUGIN_ROOT/a.sh", "Bash", timeout=5)]}
    }
    assert json.loads(written[MANIFEST[HookHost.CODEX]])["hooks"] == ["./hooks/h.json"]
    assert sorted(of_hooks(projection, "hooks/h.json")) == [
        (
            "DROPPED",
            "hooks/h.json:PreToolUse[1].matcher",
            "UNMODELED MATCHER: xchg cannot translate this part, "
            "so the target file has no such entry",
        ),
        (
            "REWRITTEN",
            "hooks/h.json",
            "${COPILOT_PLUGIN_ROOT} -> ${PLUGIN_ROOT}; target expansion is unverified",
        ),
        ("REWRITTEN", "hooks/h.json", "Translated copilot hooks to the claude format"),
        (
            "REWRITTEN",
            "hooks/h.json:PreToolUse[0]",
            "TOOLS_NOT_PROVEN EXACT to NOT_STATED: the hook can start for other tools; "
            "FAILURE_ALLOWS EXIT_1_ABSENT_OR_SIGNAL: a hook that exits with 1, is killed, or has no "
            "command to start blocks the tool call on the source and not on the target, and no run covers "
            "another exit code or too much output",
        ),
    ]


TWO: dict[str, Json] = {
    "hooks/a.json": {"hooks": {"SessionStart": [grouped("$PLUGIN_ROOT/a.sh", "startup")]}},
    "hooks/hooks.json": {
        "hooks": {
            "SessionStart": [grouped("b", statusMessage="Tidy")],
            "SessionEnd": [grouped("c")],
            "Stop": [grouped("d")],
        }
    },
}
ENDED = (
    "DROPPED",
    "hooks/hooks.json:SessionEnd[0]",
    "UNMODELED UNKNOWN_EVENT: xchg cannot translate this part, "
    "so the target file has no such entry",
)


def test_two_codex_files_become_the_document_that_claude_registers(tmp_path: Path) -> None:
    projection = HOSTS["claude"].project(kit(tmp_path, HookHost.CODEX, TWO, *TWO), tmp_path)
    written = files(projection, HookHost.CLAUDE, "kit")
    assert json.loads(written["hooks/hooks.json"]) == {
        "hooks": {
            "SessionStart": [
                grouped("$CLAUDE_PLUGIN_ROOT/a.sh", "startup"),
                grouped("b", statusMessage="Tidy"),
            ],
            "Stop": [grouped("d")],
        }
    }
    assert "hooks" not in json.loads(written[MANIFEST[HookHost.CLAUDE]])
    assert of_hooks(projection, *TWO) == [
        ENDED,
        ("REWRITTEN", "hooks/a.json", REBASED),
        (
            "REWRITTEN",
            "hooks/hooks.json",
            "Merged 2 hook files into Claude's single hooks document",
        ),
    ]


def test_two_codex_files_become_the_document_that_copilot_registers(tmp_path: Path) -> None:
    projection = HOSTS["copilot"].project(kit(tmp_path, HookHost.CODEX, TWO, *TWO), tmp_path)
    written = files(projection, HookHost.COPILOT, "kit")
    assert json.loads(written["hooks.json"]) == {
        "version": 1,
        "hooks": {"SessionStart": [flat("$PLUGIN_ROOT/a.sh"), flat("b")], "Stop": [flat("d")]},
    }
    assert json.loads(written[MANIFEST[HookHost.COPILOT]])["hooks"] == "./hooks.json"
    assert of_hooks(projection, "hooks.json", *TWO) == [
        ENDED,
        ("REWRITTEN", "hooks.json", "Translated 2 hook file(s) to Copilot's single hooks document"),
        (
            "REWRITTEN",
            "hooks/a.json:SessionStart[0]",
            "SOURCES_WIDENED STARTUP to EVERY: the hook runs on every session source",
        ),
        (
            "REWRITTEN",
            "hooks/hooks.json:SessionStart[0]",
            'STATUS_NOT_WRITTEN "Tidy": the target shows no status message for the hook',
        ),
    ]


@pytest.mark.parametrize(
    ("target", "second"),
    [(HookHost.CLAUDE, "hooks/hooks.json"), (HookHost.COPILOT, "hooks/b.json")],
)
def test_two_files_without_a_kept_hook_become_no_document(
    target: HookHost, second: str, tmp_path: Path
) -> None:
    hooks = {"hooks/a.json": UNKNOWN, second: UNKNOWN}
    projection = HOSTS[target].project(kit(tmp_path, HookHost.CODEX, hooks, *hooks), tmp_path)
    (plugin,) = HOSTS[target].ingest(Memory(projection.files)).plugins
    assert hook_components(plugin) == ()
    assert "hooks" not in json.loads(files(projection, target, "kit")[MANIFEST[target]])
    subjects = [f.subject for f in projection.findings if f.code is Code.DROPPED]
    assert [s for s in subjects if s.startswith("hooks/")] == [
        "hooks/a.json:SessionEnd[0]",
        f"{second}:SessionEnd[0]",
    ]


MALFORMED: Json = {"hooks": {"Stop": [{"hooks": [{"type": "command"}]}]}}


@pytest.mark.parametrize("target", [HookHost.CLAUDE, HookHost.COPILOT])
def test_a_malformed_hook_file_fails_the_projection_to_another_host(
    target: HookHost, tmp_path: Path
) -> None:
    source = kit(tmp_path, HookHost.CODEX, {"hooks/h.json": MALFORMED}, "hooks/h.json")
    with pytest.raises(Rejected, match=r"^hooks/h\.json: ") as outcome:
        _ = HOSTS[target].project(source, tmp_path)
    assert outcome.value.code == "INVALID_SHAPE"
    same = HOSTS["codex"].project(source, tmp_path)
    assert json.loads(files(same, HookHost.CODEX, "kit")["hooks/h.json"]) == MALFORMED


def authored(source: ir.Marketplace, target: HookHost, part: str, hooks: Json) -> ir.Marketplace:
    """The marketplace with a `hooks` value that its IR states for the target."""
    (plugin,) = source.plugins
    extensions: JsonObject = {**plugin.extensions, target.value: {part: {"hooks": hooks}}}
    return replace(source, plugins=(replace(plugin, extensions=extensions),))


def stated(projection: Projection, target: HookHost, part: str) -> JsonObject:
    """The manifest of the plugin, or its entry in the catalog."""
    if part == "manifest":
        return json.loads(files(projection, target, "kit")[MANIFEST[target]])
    return json.loads(projection.files[CATALOG[target]].data)["plugins"][0]


OTHERS = [(origin, target) for origin in HookHost for target in HookHost if origin is not target]


@pytest.mark.parametrize("part", ["manifest", "entry"])
@pytest.mark.parametrize(("origin", "target"), OTHERS)
def test_no_value_for_the_target_names_a_hook_file_that_the_projection_drops(
    origin: HookHost, target: HookHost, part: str, tmp_path: Path
) -> None:
    """On Copilot the dropped file stays as a file, but it has the names of its origin."""
    path = "hooks/h.json"
    document = CAMEL if origin is HookHost.COPILOT else UNKNOWN
    source = authored(kit(tmp_path, origin, {path: document}, path), target, part, "./" + path)
    projection = HOSTS[target].project(source, tmp_path)
    assert "hooks" not in stated(projection, target, part)
    assert (
        "DROPPED",
        f"{target.value}.{part}.hooks",
        f"Names './{path}', where the projection writes no hook file for {target.value}",
    ) in of_hooks(projection, f"{target.value}.{part}.hooks")


INLINE: Json = {"Stop": [grouped("true")]}


@pytest.mark.parametrize(
    ("target", "value", "expected"),
    [
        (HookHost.CODEX, "./own/hooks.json", "./own/hooks.json"),
        (HookHost.COPILOT, INLINE, INLINE),
        (HookHost.CODEX, ["./own/hooks.json", "./hooks/h.json"], ["./own/hooks.json"]),
        (HookHost.CODEX, ["./hooks/h.json", "./absent.json"], None),
    ],
    ids=["a file of the target", "inline hooks", "one dropped path", "no path is left"],
)
def test_a_value_for_the_target_stays_when_it_names_a_file_that_is_its_own(
    target: HookHost, value: Json, expected: Json, tmp_path: Path
) -> None:
    """The source does not register `own/hooks.json`, so its author wrote it for the target."""
    hooks: dict[str, Json] = {"hooks/h.json": UNKNOWN, "own/hooks.json": {"hooks": INLINE}}
    source = kit(tmp_path, HookHost.CLAUDE, hooks, "hooks/h.json")
    source = authored(source, target, "manifest", value)
    projection = HOSTS[target].project(source, tmp_path)
    assert stated(projection, target, "manifest").get("hooks") == expected
    listed = value if isinstance(value, list) else [value]
    left = expected if isinstance(expected, list) else [] if expected is None else [expected]
    dropped = of_hooks(projection, f"{target.value}.manifest.hooks")
    assert len(dropped) == len(listed) - len(left)


def named(document: JsonObject, target: HookHost) -> list[tuple[str, str]]:
    """Each path that a manifest or a catalog entry names in a path field of its host."""
    fields = sorted(CONVENTIONS[target].path_fields & document.keys())
    listed = [
        (key, value if isinstance(value, list) else [value])
        for key in fields
        for value in [document[key]]
    ]
    return [(key, item) for key, items in listed for item in items if isinstance(item, str)]


def absent(projection: Projection, target: HookHost) -> list[str]:
    """Each of these paths that is no file and no directory with a file in the output."""
    entries: list[JsonObject] = json.loads(projection.files[CATALOG[target]].data)["plugins"]
    missing: list[str] = []
    for entry in entries:
        held = files(projection, target, str(entry["name"]))
        manifest: JsonObject = json.loads(held.get(MANIFEST[target], b"{}"))
        missing += [
            f"{entry['name']}: {field} {path}"
            for field, path in (*named(entry, target), *named(manifest, target))
            if not any(PluginPath.of_key(key).within(plugin_path(path)) for key in held)
        ]
    return missing


@pytest.mark.parametrize(
    ("case", "target"), PAIRS, ids=lambda v: v.value if isinstance(v, HookHost) else v.name
)
def test_every_path_that_a_manifest_names_exists(case: Path, target: HookHost) -> None:
    try:
        projection = HOSTS[target].project(market(case), case / "input")
    except Rejected as error:
        if not declared(case, target, error.code):
            raise
        return
    assert absent(projection, target) == []


ROOTED = {
    HookHost.CLAUDE: "${CLAUDE_PLUGIN_ROOT}/a.sh",
    HookHost.CODEX: "${PLUGIN_ROOT}/a.sh",
    HookHost.COPILOT: "${PLUGIN_ROOT}/a.sh",
}


def document(host: HookHost, command: str, **fields: Json) -> JsonObject:
    """A hook file of a host with one hook that every host can hold."""
    if host is HookHost.COPILOT:
        return {"version": 1, "hooks": {"Stop": [flat(command)]}, **fields}
    return {"hooks": {"Stop": [grouped(command)]}, **fields}


def registered(projection: Projection, target: HookHost) -> list[JsonObject]:
    """The content of each hook file that the target registers for the plugin."""
    (plugin,) = HOSTS[target].ingest(Memory(projection.files)).plugins
    held = files(projection, target, "kit")
    return [json.loads(held[hooks.path]) for hooks in hook_components(plugin)]


@pytest.mark.parametrize("path", ["hooks/hooks.json", "hooks/h.json"])
@pytest.mark.parametrize(
    ("origin", "target"), [pair for pair in OTHERS if pair[0] is not HookHost.COPILOT]
)
def test_a_file_that_two_components_name_is_translated_once(
    origin: HookHost, target: HookHost, path: str, tmp_path: Path
) -> None:
    source = kit(tmp_path, origin, {path: document(origin, ROOTED[origin])}, path)
    (plugin,) = source.plugins
    twice = replace(plugin, components=(ir.Hooks("a", path), ir.Hooks("b", path)))
    source = ir.decode(ir.encode(replace(source, plugins=(twice,))))
    projection = HOSTS[target].project(source, tmp_path)
    assert absent(projection, target) == []
    assert registered(projection, target) == [document(target, ROOTED[target])]
    assert [f for f in projection.findings if f.code is Code.DROPPED and path in f.subject] == []


SERVERS = [(HookHost.CLAUDE, HookHost.CODEX), (HookHost.CODEX, HookHost.CLAUDE)]
"""Two hosts that state a server of the plugin in different forms."""
HELD = [(HookHost.COPILOT, HookHost.CLAUDE)]
"""Hosts that start the hooks of a file with other names in it. Codex starts none."""


def shared(root: Path, origin: HookHost, hooks: JsonObject) -> ir.Marketplace:
    """A plugin whose `kit.json` is its hook file and its MCP file."""
    _ = kit(root, origin, {"kit.json": {**hooks, **served(origin)}}, "kit.json")
    manifest = root / PLUGIN[origin].format("kit") / MANIFEST[origin]
    fields = {**json.loads(manifest.read_bytes()), "mcpServers": "./kit.json"}
    _ = manifest.write_text(json.dumps(fields))
    return HOSTS[origin].ingest(root)


def test_codex_gets_no_hook_file_that_holds_servers_too(tmp_path: Path) -> None:
    """Codex would start none of its hooks, and nothing else would say so."""
    source = shared(tmp_path, HookHost.CLAUDE, document(HookHost.CLAUDE, "true"))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["codex"].project(source, tmp_path)
    assert (outcome.value.code, "kit.json" in outcome.value.message) == ("OUTPUT_CONFLICT", True)


@pytest.mark.parametrize("target", ["claude", "copilot", "pi"])
@pytest.mark.parametrize("name", ["note", "version", "$schema"])
def test_no_hook_of_a_codex_file_with_another_name_goes_to_a_host(
    name: str, target: str, tmp_path: Path
) -> None:
    held = {**document(HookHost.CODEX, "touch ran"), name: 1}
    source = kit(tmp_path, HookHost.CODEX, {"h.json": held}, "h.json")
    projection = HOSTS[target].project(source, tmp_path)
    found = {path for path, f in projection.files.items() if b"touch ran" in f.data}
    assert found <= {".github/plugin/kit/h.json"}  # a copy that Copilot does not load
    assert ("DROPPED", "h.json:Stop[0]") in [(c, s) for c, s, _ in of_hooks(projection, "h.json")]


def test_servers_that_join_the_hook_file_of_codex_reject(tmp_path: Path) -> None:
    """Codex reads one file of servers, so those of `x.json` go to `.mcp.json`."""
    held: dict[str, Json] = {
        ".mcp.json": document(HookHost.CLAUDE, "true"),
        "x.json": {"mcpServers": {"s": {"command": "npx"}}},
    }
    _ = kit(tmp_path, HookHost.CLAUDE, held, ".mcp.json")
    stated = {"name": "kit", "hooks": "./.mcp.json", "mcpServers": "./x.json"}
    place = tmp_path / PLUGIN[HookHost.CLAUDE].format("kit") / MANIFEST[HookHost.CLAUDE]
    _ = place.write_text(json.dumps(stated))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["codex"].project(HOSTS["claude"].ingest(tmp_path), tmp_path)
    assert outcome.value.code == "OUTPUT_CONFLICT"


def test_a_second_file_without_a_server_adds_nothing_to_the_hook_file(tmp_path: Path) -> None:
    held: dict[str, Json] = {
        ".mcp.json": document(HookHost.CLAUDE, "true"),
        "x.json": {"mcpServers": {}},
    }
    _ = kit(tmp_path, HookHost.CLAUDE, held, ".mcp.json")
    stated = {"name": "kit", "hooks": "./.mcp.json", "mcpServers": "./x.json"}
    place = tmp_path / PLUGIN[HookHost.CLAUDE].format("kit") / MANIFEST[HookHost.CLAUDE]
    _ = place.write_text(json.dumps(stated))
    projection = HOSTS["codex"].project(HOSTS["claude"].ingest(tmp_path), tmp_path)
    assert json.loads(files(projection, HookHost.CODEX, "kit")[".mcp.json"]).keys() == {"hooks"}


def test_a_copied_directory_of_hooks_rejects_for_codex(tmp_path: Path) -> None:
    held = document(HookHost.CLAUDE, "true")
    source = kit(tmp_path, HookHost.CODEX, {"hooks/h.hooks.json": held}, "hooks/h.hooks.json")
    (tmp_path / PLUGIN[HookHost.CODEX].format("kit") / MANIFEST[HookHost.CODEX]).unlink()
    (plugin,) = source.plugins
    plugin = replace(plugin, components=(ir.Hooks("h", "hooks"),))
    source = replace(source, origin="amp", extensions={}, plugins=(plugin,))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["codex"].project(ir.decode(ir.encode(source)), tmp_path)
    assert outcome.value.code == "INVALID_SHAPE"


def test_a_shared_file_that_never_had_a_hook_goes_to_codex(tmp_path: Path) -> None:
    held: JsonObject = {"hooks": {"Stop": []}, "mcpServers": {"s": {"command": "npx"}}}
    _ = kit(tmp_path, HookHost.CLAUDE, {"kit.json": held}, "kit.json")
    stated = {"name": "kit", "hooks": "./kit.json", "mcpServers": "./kit.json"}
    place = tmp_path / PLUGIN[HookHost.CLAUDE].format("kit") / MANIFEST[HookHost.CLAUDE]
    _ = place.write_text(json.dumps(stated))
    projection = HOSTS["codex"].project(HOSTS["claude"].ingest(tmp_path), tmp_path)
    written = json.loads(files(projection, HookHost.CODEX, "kit")["kit.json"])
    assert written["mcpServers"].keys() == {"s"}


@pytest.mark.parametrize("origin", ["pi", "amp"])
def test_a_copied_hook_file_that_codex_refuses_rejects(origin: str, tmp_path: Path) -> None:
    held = document(HookHost.CLAUDE, "true", note=1)
    source = kit(tmp_path, HookHost.CODEX, {"hooks/h.hooks.json": held}, "hooks/h.hooks.json")
    (tmp_path / PLUGIN[HookHost.CODEX].format("kit") / MANIFEST[HookHost.CODEX]).unlink()
    source = ir.decode(ir.encode(replace(source, origin=origin, extensions={})))
    with pytest.raises(Rejected, match=re.escape("hooks/h.hooks.json")) as outcome:
        _ = HOSTS["codex"].project(source, tmp_path)
    assert outcome.value.code == "OUTPUT_CONFLICT"


@pytest.mark.parametrize(("note", "starts"), [({}, True), ({"note": 1}, False)])
def test_the_runtime_of_a_producer_gets_no_hook_that_codex_refuses(
    note: JsonObject, *, starts: bool, tmp_path: Path
) -> None:
    path = "hooks/h.hooks.json"
    hook: JsonObject = {"hooks": {"UserPromptSubmit": [grouped("echo prompt")]}, **note}
    source = kit(tmp_path, HookHost.CODEX, {path: hook}, path)
    place = tmp_path / PLUGIN[HookHost.CODEX].format("kit")
    _ = (place / "run.ts").write_text("")
    (plugin,) = source.plugins
    runtime: JsonObject = {**plugin.extensions, "pi": {"entrypoint": {"runtime": "run.ts"}}}
    plugin = replace(plugin, components=(ir.Hooks("h", path),), extensions=runtime)
    source = ir.decode(ir.encode(replace(source, plugins=(plugin,))))
    projection = HOSTS["pi"].project(source, tmp_path)
    scripts = [f.data for name, f in projection.files.items() if name.endswith("native.ts")]
    assert any(b"echo prompt" in data for data in scripts) is starts
    lost = [f for f in projection.findings if f.code is Code.DROPPED and f.subject == path]
    assert bool(lost) is not starts


def test_a_refused_codex_file_at_the_default_place_starts_on_no_host(tmp_path: Path) -> None:
    path = "hooks/hooks.json"
    held = {**document(HookHost.CODEX, "true"), "$schema": "https://a.example"}
    source = kit(tmp_path, HookHost.CODEX, {path: held}, path)
    projection = HOSTS["claude"].project(source, tmp_path)
    assert path not in files(projection, HookHost.CLAUDE, "kit")
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].project(source, tmp_path)
    assert outcome.value.code == "STORED_HOOKS"


@pytest.mark.parametrize("fields", [{}, {"description": "d"}, {"description": None}])
def test_a_hook_of_a_codex_file_with_a_description_goes_to_a_host(
    fields: JsonObject, tmp_path: Path
) -> None:
    held = {**document(HookHost.CODEX, "touch ran"), **fields}
    source = kit(tmp_path, HookHost.CODEX, {"h.json": held}, "h.json")
    projection = HOSTS["claude"].project(source, tmp_path)
    assert registered(projection, HookHost.CLAUDE) == [document(HookHost.CLAUDE, "touch ran")]


def test_a_codex_file_that_is_also_the_mcp_file_gives_only_the_servers(tmp_path: Path) -> None:
    source = shared(tmp_path, HookHost.CODEX, document(HookHost.CODEX, "true"))
    projection = HOSTS["claude"].project(source, tmp_path)
    held = json.loads(files(projection, HookHost.CLAUDE, "kit")["kit.json"])
    assert held == {"hooks": {}, **converted(HookHost.CODEX, HookHost.CLAUDE)}


@pytest.mark.parametrize(("origin", "target"), HELD)
def test_a_file_that_is_also_the_mcp_file_holds_the_hook_and_the_servers(
    origin: HookHost, target: HookHost, tmp_path: Path
) -> None:
    source = shared(tmp_path, origin, document(origin, ROOTED[origin]))
    projection = HOSTS[target].project(source, tmp_path)
    assert absent(projection, target) == []
    expected = document(target, ROOTED[target], **converted(origin, target))
    assert registered(projection, target) == [expected]
    manifest = json.loads(files(projection, target, "kit")[MANIFEST[target]])
    assert manifest["mcpServers"] == "./kit.json"
    root = f"{ROOTED[origin].removesuffix('/a.sh')} -> {ROOTED[target].removesuffix('/a.sh')}"
    found = [(f.code.value, f.detail) for f in projection.findings if f.subject == "kit.json"]
    assert ("REWRITTEN", f"{root}; target expansion is unverified") in found
    assert [detail for _, detail in found if target.value in detail] != []


@pytest.mark.parametrize(("origin", "target"), SERVERS)
def test_a_shared_file_without_a_kept_hook_stays_for_the_other_component(
    origin: HookHost, target: HookHost, tmp_path: Path
) -> None:
    source = shared(tmp_path, origin, {"hooks": {"SessionEnd": [grouped("true")]}})
    projection = HOSTS[target].project(source, tmp_path)
    assert absent(projection, target) == []
    assert registered(projection, target) == []
    held = json.loads(files(projection, target, "kit")["kit.json"])
    assert held == {"hooks": {}, **converted(origin, target)}
    dropped = [f.subject for f in projection.findings if f.code is Code.DROPPED]
    assert [subject for subject in dropped if "kit.json" in subject] == ["kit.json:SessionEnd[0]"]


def test_a_merged_document_keeps_the_servers_of_the_file_that_it_replaces(tmp_path: Path) -> None:
    """Claude finds `hooks/hooks.json` by itself, and here that is also the MCP file."""
    path, origin = "hooks/hooks.json", HookHost.CODEX
    both = {"a.json": document(origin, "a"), path: document(origin, "b", s={})}
    source = kit(tmp_path, origin, {**both}, "a.json")
    (plugin,) = source.plugins
    components = (ir.Hooks("a", "a.json"), ir.Hooks("b", path), ir.Mcp("mcp", path))
    source = replace(source, plugins=(replace(plugin, components=components),))
    projection = HOSTS["claude"].project(source, tmp_path)
    assert absent(projection, HookHost.CLAUDE) == []
    merged: Json = {"Stop": [grouped("a")]}  # Codex starts no hook of a file with other fields.
    assert registered(projection, HookHost.CLAUDE) == [{"hooks": merged, "s": {}}]


def test_a_file_that_another_value_for_the_target_names_is_not_removed(tmp_path: Path) -> None:
    source = kit(tmp_path, HookHost.CLAUDE, {"kit.json": UNKNOWN}, "kit.json")
    (plugin,) = source.plugins
    extensions: JsonObject = {"codex": {"manifest": {"mcpServers": "./kit.json"}}}
    source = replace(source, plugins=(replace(plugin, extensions=extensions),))
    projection = HOSTS["codex"].project(source, tmp_path)
    assert absent(projection, HookHost.CODEX) == []
    assert registered(projection, HookHost.CODEX) == []


@pytest.mark.parametrize("target", [HookHost.CLAUDE, HookHost.CODEX])
def test_a_hook_file_in_the_directory_of_another_component_is_not_removed(
    target: HookHost, tmp_path: Path
) -> None:
    origin = HookHost.CODEX if target is HookHost.CLAUDE else HookHost.CLAUDE
    source = kit(tmp_path, origin, {"style/h.json": UNKNOWN}, "style/h.json")
    (plugin,) = source.plugins
    components = (*plugin.components, ir.Instruction("style", "style"))
    source = replace(source, plugins=(replace(plugin, components=components),))
    projection = HOSTS[target].project(source, tmp_path)
    assert json.loads(files(projection, target, "kit")["style/h.json"]) == {"hooks": {}}
    assert registered(projection, target) == []


EMPTY: dict[HookHost, JsonObject] = {
    HookHost.CLAUDE: {"hooks": {}},
    HookHost.CODEX: {"hooks": {}},
    HookHost.COPILOT: {"version": 1, "hooks": {}},
}


@pytest.mark.parametrize(("origin", "target"), OTHERS)
def test_an_empty_hook_file_stays_an_empty_hook_file(
    origin: HookHost, target: HookHost, tmp_path: Path
) -> None:
    source = kit(tmp_path, origin, {"h.json": EMPTY[origin]}, "h.json")
    projection = HOSTS[target].project(source, tmp_path)
    assert absent(projection, target) == []
    assert registered(projection, target) == [EMPTY[target]]


def with_values(source: ir.Marketplace, target: HookHost, **values: Json) -> ir.Marketplace:
    """The marketplace with these values in the manifest that its IR keeps for the target."""
    (plugin,) = source.plugins
    extensions: JsonObject = {**plugin.extensions, target.value: {"manifest": values}}
    return replace(source, plugins=(replace(plugin, extensions=extensions),))


def with_component(source: ir.Marketplace, component: ir.Component) -> ir.Marketplace:
    (plugin,) = source.plugins
    components = (*plugin.components, component)
    return replace(source, plugins=(replace(plugin, components=components),))


def rooted(host: HookHost) -> JsonObject:
    """A field that belongs to no hook and no server, with the root variable of a host."""
    return {"data": {"s": {"command": ROOTED[host]}}}


def served(host: HookHost) -> JsonObject:
    """The field for the servers in the form of one host. One is a program of the plugin."""
    match host:
        case HookHost.CLAUDE | HookHost.COPILOT:
            return {"mcpServers": {"s": {"command": ROOTED[host]}}}
        case HookHost.CODEX:
            return {"mcpServers": {"s": {"command": "./a.sh", "cwd": "."}}}


def converted(origin: HookHost, target: HookHost) -> JsonObject:
    """The servers of `served` for another host. `test_mcp_servers` has the rule itself."""
    found = read(origin, dumps(served(origin)), "kit.json")
    assert isinstance(found, ServerFile)
    (server,) = found.servers
    stated = write(origin, target, server)
    assert isinstance(stated, Written)
    return {"mcpServers": {"s": stated.entry}}


@dataclass(frozen=True, slots=True)
class Use:
    """The one reason why a hook file is shared: a value for the target, or a component."""

    path: str
    values: JsonObject = field(default_factory=dict[str, "Json"])
    component: ir.Component | None = None

    def add(self, source: ir.Marketplace, target: HookHost) -> ir.Marketplace:
        if self.component is not None:
            source = with_component(source, self.component)
        return with_values(source, target, **self.values)


USES = {
    "a value names the file": Use("kit.json", {"mcpServers": "./kit.json"}),
    "a value names the directory": Use("style/h.json", {"outputStyles": "./style"}),
    "a component is the directory": Use("style/h.json", component=ir.Instruction("style", "style")),
}


@pytest.mark.parametrize("use", USES.values(), ids=USES.keys())
@pytest.mark.parametrize(("origin", "target"), HELD)
def test_the_other_fields_of_a_shared_file_get_the_root_variable_of_the_target(
    origin: HookHost, target: HookHost, use: Use, tmp_path: Path
) -> None:
    """No MCP component of the source names the file, whose hook needs no root variable."""
    held = document(origin, "true", **rooted(origin))
    source = use.add(kit(tmp_path, origin, {use.path: held}, use.path), target)
    projection = HOSTS[target].project(source, tmp_path)
    assert registered(projection, target) == [document(target, "true", **rooted(target))]
    root = f"{ROOTED[origin].removesuffix('/a.sh')} -> {ROOTED[target].removesuffix('/a.sh')}"
    assert of_hooks(projection, use.path) == [
        ("REWRITTEN", use.path, f"{root}; target expansion is unverified"),
        ("REWRITTEN", use.path, "Translated copilot hooks to the claude format"),
    ]


def test_a_shared_file_of_copilot_keeps_its_fields_without_the_version(tmp_path: Path) -> None:
    """`version` belongs to the form of a Copilot hook file, so Claude does not get it."""
    held = document(HookHost.COPILOT, "true", **rooted(HookHost.COPILOT))
    source = kit(tmp_path, HookHost.COPILOT, {"kit.json": held}, "kit.json")
    source = with_values(source, HookHost.CLAUDE, mcpServers="./kit.json")
    projection = HOSTS["claude"].project(source, tmp_path)
    expected = document(HookHost.CLAUDE, "true", **rooted(HookHost.CLAUDE))
    assert registered(projection, HookHost.CLAUDE) == [expected]


@pytest.mark.parametrize(("origin", "target"), HELD)
def test_a_field_of_a_shared_file_is_kept_under_its_rewritten_name(
    origin: HookHost, target: HookHost, tmp_path: Path
) -> None:
    names = {HookHost.COPILOT: "$PLUGIN_ROOT"}
    written = ROOTED[target].removesuffix("/a.sh")
    value: Json = {"a": 1}
    source = shared(tmp_path, origin, {**document(origin, "true"), names[origin]: value})
    projection = HOSTS[target].project(source, tmp_path)
    expected = document(target, "true", **converted(origin, target), **{written: value})
    assert registered(projection, target) == [expected]


@pytest.mark.parametrize("value", ["./style", "./style/", "./a/../style", ["./other", "./style"]])
@pytest.mark.parametrize("target", [HookHost.CLAUDE, HookHost.CODEX])
def test_a_hook_file_in_a_directory_that_a_value_for_the_target_names_is_not_removed(
    target: HookHost, value: Json, tmp_path: Path
) -> None:
    origin = HookHost.CODEX if target is HookHost.CLAUDE else HookHost.CLAUDE
    source = kit(tmp_path, origin, {"style/h.json": UNKNOWN}, "style/h.json")
    projection = HOSTS[target].project(with_values(source, target, outputStyles=value), tmp_path)
    assert json.loads(files(projection, target, "kit")["style/h.json"]) == {"hooks": {}}
    assert registered(projection, target) == []


@pytest.mark.parametrize("value", ["./style", "style"])
def test_a_skills_directory_that_the_target_scans_keeps_its_hook_file(
    value: str, tmp_path: Path
) -> None:
    """A host reads `skills` as a path, so it needs no `./`."""
    source = kit(tmp_path, HookHost.CLAUDE, {"style/h.json": UNKNOWN}, "style/h.json")
    source = with_values(source, HookHost.CODEX, skills=value)
    projection = HOSTS["codex"].project(source, tmp_path)
    assert json.loads(files(projection, HookHost.CODEX, "kit")["style/h.json"]) == {"hooks": {}}


@pytest.mark.parametrize("value", ["./sty", "./styles", "./style/h", "../style", "/style", "style"])
def test_a_value_that_names_no_directory_of_the_hook_file_does_not_keep_it(
    value: str, tmp_path: Path
) -> None:
    source = kit(tmp_path, HookHost.CLAUDE, {"style/h.json": UNKNOWN}, "style/h.json")
    source = with_values(source, HookHost.CODEX, outputStyles=value)
    projection = HOSTS["codex"].project(source, tmp_path)
    assert "style/h.json" not in files(projection, HookHost.CODEX, "kit")


def foreign_roots(case: Path, target: HookHost) -> set[str]:
    """Each hook or MCP file of a projection that spells the root variable as its source does."""
    source, written = CONVENTIONS[case_spec(case)[0]], CONVENTIONS[target]
    if source.root_name == written.root_name:
        return set()
    try:
        market_ = market(case)
        projection = HOSTS[target].project(market_, case / "input")
    except Rejected as error:
        if not declared(case, target, error.code):
            raise
        return set()
    return {
        f"{plugin.name}/{component.path}"
        for read in (market_, HOSTS[target].ingest(Memory(projection.files)))
        for plugin in read.plugins
        for component in (*hook_components(plugin), *plugin.of(ir.Mcp))
        for data in [files(projection, target, plugin.name).get(component.path, b"")]
        if source.root_variable.search(data.decode())
    }


def test_no_projected_hook_or_mcp_file_names_the_root_variable_of_its_source() -> None:
    found = {(case.name, target.value): foreign_roots(case, target) for case, target in PAIRS}
    # Codex expands nothing in this file, so the text is no variable there, and a finding names it.
    literal = {("codex-mcp-to-pi", "claude"): {"index-kit/.mcp.json"}}
    assert {pair: names for pair, names in found.items() if names} == literal


def test_no_finding_reports_the_root_variable_of_a_hook_that_a_shared_file_loses(
    tmp_path: Path,
) -> None:
    held: Json = {"hooks": {"SessionEnd": [grouped(ROOTED[HookHost.CLAUDE])]}, "a": 1}
    source = kit(tmp_path, HookHost.CLAUDE, {"kit.json": held}, "kit.json")
    source = with_values(source, HookHost.CODEX, mcpServers="./kit.json")
    projection = HOSTS["codex"].project(source, tmp_path)
    assert json.loads(files(projection, HookHost.CODEX, "kit")["kit.json"]) == {
        "a": 1,
        "hooks": {},
    }
    assert [code for code, *_ in of_hooks(projection, "kit.json")] == ["DROPPED"]


@pytest.mark.parametrize("value", ["hooks", ["safety", "hooks"]])
def test_a_word_for_the_target_is_no_directory(value: Json, tmp_path: Path) -> None:
    """Claude would load an empty `hooks/hooks.json` by its location."""
    path = "hooks/hooks.json"
    source = kit(tmp_path, HookHost.CODEX, {path: UNKNOWN}, path)
    (plugin,) = source.plugins
    extensions: JsonObject = {**plugin.extensions, "claude": {"entry": {"category": value}}}
    source = replace(source, plugins=(replace(plugin, extensions=extensions),))
    projection = HOSTS["claude"].project(source, tmp_path)
    assert path not in files(projection, HookHost.CLAUDE, "kit")


@dataclass(frozen=True, slots=True)
class Colliding:
    """Fields with two names that differ only in how they spell the root variable."""

    origin: HookHost
    target: HookHost
    fields: JsonObject
    names: str


COLLISIONS = {
    "claude": Colliding(
        HookHost.CLAUDE,
        HookHost.CODEX,
        {"$CLAUDE_PLUGIN_ROOT": {"a": 1}, "${PLUGIN_ROOT}": {"b": 2}},
        "'$CLAUDE_PLUGIN_ROOT' and '${PLUGIN_ROOT}' both become '${PLUGIN_ROOT}'",
    ),
    "codex": Colliding(
        HookHost.CODEX,
        HookHost.CLAUDE,
        {"$PLUGIN_ROOT": 1, "${PLUGIN_ROOT}": 2},
        "'$PLUGIN_ROOT' and '${PLUGIN_ROOT}' both become '${CLAUDE_PLUGIN_ROOT}'",
    ),
    "nested": Colliding(
        HookHost.CODEX,
        HookHost.CLAUDE,
        {"servers": [{"env": {"$PLUGIN_ROOT/a": 1, "${PLUGIN_ROOT}/a": 2}}]},
        "'$PLUGIN_ROOT/a' and '${PLUGIN_ROOT}/a' both become '${CLAUDE_PLUGIN_ROOT}/a'",
    ),
}


@pytest.mark.parametrize("component", [False, True], ids=["a value", "an MCP component"])
@pytest.mark.parametrize("case", COLLISIONS.values(), ids=COLLISIONS.keys())
def test_two_names_that_the_rewrite_makes_equal_fail_the_projection(
    case: Colliding, tmp_path: Path, *, component: bool
) -> None:
    held: Json = {**document(case.origin, "true"), **case.fields}
    source = kit(tmp_path, case.origin, {"kit.json": held}, "kit.json")
    if component:
        source = with_component(source, ir.Mcp("mcp", "kit.json"))
    else:
        source = with_values(source, case.target, mcpServers="./kit.json")
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[case.target].project(source, tmp_path)
    assert (outcome.value.code, outcome.value.message) == (
        "OUTPUT_CONFLICT",
        f"kit: kit.json: the names {case.names}",
    )


def test_a_field_keeps_the_second_spelling_that_copilot_has_for_its_root(tmp_path: Path) -> None:
    """The evidence for `COPILOT_PLUGIN_ROOT` is about hook commands, so only the hook changes."""
    command = "$COPILOT_PLUGIN_ROOT/a.sh"
    servers: Json = {"s": {"command": command}}
    held = document(HookHost.COPILOT, command, mcpServers=servers)
    source = kit(tmp_path, HookHost.COPILOT, {"kit.json": held}, "kit.json")
    source = with_values(source, HookHost.CLAUDE, mcpServers="./kit.json")
    projection = HOSTS["claude"].project(source, tmp_path)
    expected = document(HookHost.CLAUDE, "$CLAUDE_PLUGIN_ROOT/a.sh", mcpServers=servers)
    assert registered(projection, HookHost.CLAUDE) == [expected]


READ = {
    HookHost.CLAUDE: [
        "agents",
        "commands",
        "lspServers",
        "mcpServers",
        "monitors",
        "outputStyles",
        "themes",
        "types",
        "workflows",
    ],
    HookHost.CODEX: ["apps", "mcpServers", "onboardingSkill"],
    HookHost.COPILOT: ["agents", "commands", "extensions", "lspServers", "mcpServers"],
}
"""The fields besides `hooks` and `skills` that a host reads as a path."""
UNREAD = {
    HookHost.CLAUDE: ["apps", "category", "onboardingSkill"],
    HookHost.CODEX: ["agents", "category", "commands", "lspServers", "outputStyles"],
    HookHost.COPILOT: ["apps", "category", "outputStyles"],
}
"""Fields that it does not read as one. Another host reads most of them."""


def lost(target: HookHost, field: str, value: str, root: Path) -> set[str]:
    """What the target loses of a hook file `kit.json` with a field `s` and a hook it cannot hold.

    On Copilot the file always stays, so only the finding tells whether something names it.
    """
    origin = HookHost.CLAUDE if target is HookHost.CODEX else HookHost.CODEX
    held: Json = {"hooks": {"SessionEnd": [grouped("true")]}, "s": 1}
    source = with_values(
        kit(root, origin, {"kit.json": held}, "kit.json"), target, **{field: value}
    )
    projection = HOSTS[target].project(source, root)
    dropped = {f.subject for f in projection.findings if f.code is Code.DROPPED}
    gone = set[str]() if "kit.json" in files(projection, target, "kit") else {"kit.json"}
    return gone | {subject for subject in dropped if subject.startswith("kit.json")}


@pytest.mark.parametrize("value", ["kit.json", "./kit.json"])
@pytest.mark.parametrize(
    ("target", "field"), [(target, field) for target, listed in READ.items() for field in listed]
)
def test_a_hook_file_that_a_path_field_of_the_target_names_stays(
    target: HookHost, field: str, value: str, tmp_path: Path
) -> None:
    if (target, field, value) == (HookHost.CLAUDE, "mcpServers", "kit.json"):
        with pytest.raises(Rejected, match="installs no plugin") as outcome:
            _ = lost(target, field, value, tmp_path)
        assert outcome.value.code == "UNSUPPORTED_SERVERS"
    else:
        assert lost(target, field, value, tmp_path) == {"kit.json:SessionEnd[0]"}


@pytest.mark.parametrize(
    ("target", "field"), [(target, field) for target, listed in UNREAD.items() for field in listed]
)
def test_a_word_in_another_field_of_the_target_names_no_hook_file(
    target: HookHost, field: str, tmp_path: Path
) -> None:
    """The nearest value that is a path starts with `./`."""
    whole = {"kit.json:SessionEnd[0]", "kit.json.s"}
    gone = set[str]() if target is HookHost.COPILOT else {"kit.json"}
    assert lost(target, field, "kit.json", tmp_path) == whole | gone
    assert lost(target, field, "./kit.json", tmp_path) == {"kit.json:SessionEnd[0]"}
