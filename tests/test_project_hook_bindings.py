"""A projection writes the hooks that a component states, and the target loads no other ones."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from itertools import product
from typing import TYPE_CHECKING

import pytest
from support import INGEST_CASES, market
from test_hook_serve import STATED

from xchg.findings import Code
from xchg.hookbinding import (
    Command,
    EverySource,
    OnlySources,
    Payload,
    PreTool,
    SessionSource,
    SessionStart,
    Status,
    Stop,
    Tool,
)
from xchg.hosts import HOSTS
from xchg.hosts.base import CONVENTIONS, section
from xchg.ir import (
    ComposedSource,
    FileRef,
    HookBindings,
    Hooks,
    Instruction,
    LocalSource,
    Marketplace,
    Mcp,
    Plugin,
)
from xchg.jsonvalue import Rejected
from xchg.nativehooks import Exact, HookHost, Rendered, Respelled, SpellingOnly, parse, render
from xchg.normal import check
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hookbinding import Binding
    from xchg.hosts.base import Projection
    from xchg.ir import Component
    from xchg.jsonvalue import Json, JsonObject

PLUGIN = {
    "claude": "plugins/kit",
    "codex": ".agents/plugins/kit",
    "copilot": ".github/plugin/kit",
    "amp": ".amp/plugins/kit",
    "pi": ".pi/tools/kit",
}
MANIFEST = {
    "claude": ".claude-plugin/plugin.json",
    "codex": ".codex-plugin/plugin.json",
    "copilot": "plugin.json",
    "amp": "package.json",
    "pi": "package.json",
}
DEFAULT = {"claude": "hooks/hooks.json", "codex": "hooks/hooks.json", "copilot": "hooks.json"}
GENERATED = {*MANIFEST.values(), "index.js"}
SERVED = {"xchg/extension.mjs", "xchg/plugin.json"}
SNAKE, CAMEL = Payload
GUARD = "hooks/guard.hooks.json"
OTHER = "hooks/other.hooks.json"


def command(text: str) -> Command:
    return Command(text, "test")


def start(text: str, payload: Payload = SNAKE, *sources: SessionSource) -> SessionStart:
    only = OnlySources(frozenset(sources), "test") if sources else EverySource()
    return SessionStart(
        sources=only, payload=payload, command=command(text), timeout=None, status=None
    )


def before(text: str, tool: Tool = Tool.FILE_EDIT, payload: Payload = SNAKE) -> PreTool:
    return PreTool(tool=tool, payload=payload, command=command(text), timeout=None, status=None)


def stop(text: str, payload: Payload = SNAKE) -> Stop:
    return Stop(payload=payload, command=command(text), timeout=None, status=None)


def bound(path: str, first: Binding, *others: Binding) -> HookBindings:
    return HookBindings(path.rpartition("/")[2].partition(".")[0], path, (first, *others))


def kit(
    root: Path,
    origin: str,
    *components: Component,
    stored: dict[str, Json] | None = None,
    extensions: JsonObject | None = None,
) -> Marketplace:
    """A marketplace whose plugin has these components, and these files beside `rules.md`."""
    place = PLUGIN[origin]
    (root / place).mkdir(parents=True, exist_ok=True)
    _ = (root / place / "rules.md").write_text("Be kind.\n")
    for path, document in (stored or {}).items():
        file = root / place / path
        file.parent.mkdir(parents=True, exist_ok=True)
        _ = file.write_text(json.dumps(document))
    plugin = Plugin(
        "kit",
        LocalSource(place),
        version="1.0.0",
        description="A kit.",
        components=(Instruction("rules", "rules.md"), *components),
        extensions=extensions or {},
    )
    return Marketplace(origin, "tools", (plugin,))


def project(source: Marketplace, target: str, root: Path) -> Projection:
    return HOSTS[target].project(source, root)


def files(projection: Projection, target: str) -> dict[str, bytes]:
    """The files of the plugin, by their path in it."""
    prefix = PLUGIN[target] + "/"
    return {
        path.removeprefix(prefix): file.data
        for path, file in projection.files.items()
        if path.startswith(prefix)
    }


def manifest(projection: Projection, target: str) -> JsonObject:
    return json.loads(files(projection, target)[MANIFEST[target]])


def of_hooks(projection: Projection, *paths: str) -> list[tuple[str, str, str]]:
    return [
        (f.code.value, f.subject, f.detail)
        for f in projection.findings
        if f.subject.partition(":")[0] in paths
    ]


def read(host: HookHost, data: bytes) -> list[Binding]:
    found: list[Binding] = []
    for entry in parse(host, data):
        assert isinstance(entry, Exact | SpellingOnly | Respelled), entry
        found.append(entry.binding)
    return found


def rendered(host: HookHost, *bindings: Binding) -> bytes:
    written = render(host, bindings)
    assert isinstance(written, Rendered)
    return written.data


def refusal(source: Marketplace, target: str, root: Path) -> Rejected:
    with pytest.raises(Rejected) as rejection:
        _ = project(source, target, root)
    return rejection.value


SHAPES = (1, 2, 3)
"""How many components share the hooks of a plugin."""


def numbered(binding: Binding, path: str, index: int) -> Binding:
    """The binding with a command that no other one has, so that a file tells which hook it holds."""
    name = f'"$XCHG_PLUGIN_ROOT/{path}.{index}.py"'
    return replace(binding, command=command(name))


def sampled(host: HookHost, size: int) -> tuple[HookBindings, ...]:
    """Every kind of binding that the host can state, dealt out to this number of components."""
    kinds = {str(replace(b, command=command("true"))): b for b in STATED[host]}
    dealt: list[HookBindings] = []
    for number in range(size):
        path = f"hooks/part-{number}.hooks.json"
        first, *others = (
            numbered(binding, path, i)
            for i, binding in enumerate(list(kinds.values())[number::size])
        )
        dealt.append(bound(path, first, *others))
    return tuple(dealt)


def names_of(bindings: list[Binding]) -> Counter[str]:
    return Counter(binding.command.text for binding in bindings)


PAIRS = [
    (origin, target, size)
    for origin, target, size in product(HookHost, HOSTS, SHAPES)
    if not (origin is HookHost.COPILOT and size > 1)
]
"""Every origin with every target. Copilot loads the hooks of one component, so more reject."""


def dropped(projection: Projection, hooks: HookBindings) -> list[Binding]:
    """Each binding that a `DROPPED` finding names, alone or with its whole component."""
    found: list[Binding] = []
    for finding in projection.findings:
        if finding.code is not Code.DROPPED:
            continue
        if finding.subject == hooks.path:
            found += hooks.bindings
        for index, binding in enumerate(hooks.bindings):
            if finding.subject == f"{hooks.path}:bindings[{index}]":
                found.append(binding)
    return found


def registered(projection: Projection, target: str) -> dict[str, bytes]:
    """Each hook file that an ingest of the output says the target loads."""
    (plugin,) = HOSTS[target].ingest(Memory(projection.files)).plugins
    written = files(projection, target)
    return {hooks.path: written[hooks.path] for hooks in plugin.of(Hooks)}


def served(projection: Projection, target: str) -> list[Binding]:
    """Each binding that an ingest of the output says the extension of xchg runs."""
    (plugin,) = HOSTS[target].ingest(Memory(projection.files)).plugins
    return [binding for hooks in plugin.of(HookBindings) for binding in hooks.bindings]


def loaded_paths(projection: Projection, target: HookHost) -> set[str]:
    """Each hook file that the target loads, also one that a list of Claude names.

    An ingest of Claude keeps such a list as it is, and has no component for its files.
    """
    written = files(projection, target)
    fields: JsonObject = json.loads(written.get(MANIFEST[target], b"{}"))
    value = fields.get("hooks")
    listed = value if isinstance(value, list) else []
    return {*registered(projection, target), *(str(item).removeprefix("./") for item in listed)}


@pytest.mark.parametrize(("origin", "target", "size"), PAIRS)
def test_each_binding_is_in_a_registered_file_or_in_a_dropped_finding(
    origin: HookHost, target: str, size: int, tmp_path: Path
) -> None:
    components = sampled(origin, size)
    projection = project(kit(tmp_path, origin.value, *components), target, tmp_path)
    kept: list[Binding] = []
    match CONVENTIONS[target].hook_host:
        case HookHost() as host:
            for data in registered(projection, target).values():
                kept += read(host, data)
            assert kept
        case _:
            assert registered(projection, target) == {}
            kept += served(projection, target)
            assert (kept != []) == (target == "pi")
    lost = [binding for hooks in components for binding in dropped(projection, hooks)]
    stated = [binding for hooks in components for binding in hooks.bindings]
    assert names_of(kept) + names_of(lost) == names_of(stated)


@pytest.mark.parametrize(("origin", "target", "size"), PAIRS)
def test_the_target_loads_each_written_hook_file_and_no_other_one(
    origin: HookHost, target: str, size: int, tmp_path: Path
) -> None:
    stored: dict[str, Json] = {"docs/hooks.json": {"hooks": {}}}
    source = kit(tmp_path, origin.value, *sampled(origin, size), stored=stored)
    projection = project(source, target, tmp_path)
    written = files(projection, target).keys() - GENERATED - {"rules.md", *SERVED, *stored}
    assert registered(projection, target).keys() == written
    value = manifest(projection, target).get("hooks", [])
    stated = {str(path)[2:] for path in (value if isinstance(value, list) else [value])}
    assert written == stated or (stated == set() and written <= {DEFAULT.get(target)})


@pytest.mark.parametrize("size", SHAPES)
@pytest.mark.parametrize("origin", HookHost)
def test_a_projection_to_the_origin_gives_back_the_same_bindings(
    origin: HookHost, size: int, tmp_path: Path
) -> None:
    """The order of the hooks of one event stays. Hooks of two events have none."""
    components = sampled(origin, size)
    source = kit(tmp_path, origin.value, *components)
    if origin is HookHost.COPILOT and size > 1:
        assert refusal(source, origin.value, tmp_path).code == "INVALID_SHAPE"
        return
    projection = project(source, origin.value, tmp_path)
    written = [b for data in registered(projection, origin).values() for b in read(origin, data)]
    stated = [binding for hooks in components for binding in hooks.bindings]
    for event in {(binding.event, binding.payload) for binding in stated}:
        assert [b for b in written if (b.event, b.payload) == event] == [
            b for b in stated if (b.event, b.payload) == event
        ]
    assert len(written) == len(stated)
    assert of_hooks(projection, *(hooks.path for hooks in components)) == []


SAME_HOST = {
    HookHost.CLAUDE: ("./" + GUARD, before('"$XCHG_PLUGIN_ROOT/a.py"', Tool.SHELL)),
    HookHost.CODEX: (["./" + GUARD], start("true", SNAKE, SessionSource.STARTUP)),
    HookHost.COPILOT: ("./" + GUARD, before("true", Tool.SHELL, CAMEL)),
}


@pytest.mark.parametrize("host", HookHost)
def test_the_origin_gets_the_bytes_of_its_own_writer(host: HookHost, tmp_path: Path) -> None:
    named, binding = SAME_HOST[host]
    source = kit(tmp_path, host.value, bound(GUARD, binding, stop("true")))
    projection = project(source, host.value, tmp_path)
    assert files(projection, host)[GUARD] == rendered(host, binding, stop("true"))
    assert manifest(projection, host)["hooks"] == named
    assert of_hooks(projection, GUARD) == []


def test_a_status_and_a_list_of_sources_do_not_pass_through_the_form_of_the_origin(
    tmp_path: Path,
) -> None:
    binding = replace(
        start("true", SNAKE, SessionSource.RESUME), status=Status("Loading the rules", "test")
    )
    projection = project(kit(tmp_path, "pi", bound(GUARD, binding)), "claude", tmp_path)
    assert files(projection, "claude")[GUARD] == rendered(HookHost.CLAUDE, binding)


@pytest.mark.parametrize("target", ["claude", "codex"])
def test_a_camel_case_hook_of_copilot_is_dropped_elsewhere(target: str, tmp_path: Path) -> None:
    hooks = bound(GUARD, start("true", CAMEL), stop("true"))
    projection = project(kit(tmp_path, "copilot", hooks), target, tmp_path)
    assert [(code, subject) for code, subject, _ in of_hooks(projection, GUARD)] == [
        ("DROPPED", GUARD + ":bindings[0]")
    ]
    assert "MISSING_ROWS PAYLOAD CAMEL_CASE" in of_hooks(projection, GUARD)[0][2]
    assert read(HookHost(target), files(projection, target)[GUARD]) == [stop("true")]


@pytest.mark.parametrize("target", ["claude", "codex"])
def test_no_file_and_no_manifest_value_stands_for_hooks_that_are_all_dropped(
    target: str, tmp_path: Path
) -> None:
    source = kit(tmp_path, "copilot", bound(GUARD, stop("true", CAMEL)))
    projection = project(source, target, tmp_path)
    assert files(projection, target).keys() == {"rules.md", MANIFEST[target]}
    assert "hooks" not in manifest(projection, target)


def test_no_document_stands_for_several_components_without_a_kept_hook(tmp_path: Path) -> None:
    """Copilot holds each binding of Claude, so the hooks that it cannot hold are in files."""
    handlers: list[Json] = [{"type": "command", "command": text} for text in ("a", "b")]
    unmodeled: Json = {"hooks": {"Stop": [{"hooks": handlers}]}}
    stored: dict[str, Json] = {GUARD: unmodeled, OTHER: unmodeled}
    hooks = (Hooks("guard", GUARD), Hooks("other", OTHER))
    projection = project(kit(tmp_path, "claude", *hooks, stored=stored), "copilot", tmp_path)
    assert files(projection, "copilot").keys() == {"rules.md", "plugin.json", GUARD, OTHER}
    assert "hooks" not in manifest(projection, "copilot")


def test_amp_gets_one_finding_for_each_component(tmp_path: Path) -> None:
    hooks = (bound(GUARD, stop("true")), bound(OTHER, stop("a"), stop("b")))
    projection = project(kit(tmp_path, "codex", *hooks), "amp", tmp_path)
    why = "amp registers no hook from a bundle"
    assert of_hooks(projection, GUARD, OTHER) == [
        ("DROPPED", GUARD, f"{why}, so no file there has this hook"),
        ("DROPPED", OTHER, f"{why}, so no file there has these 2 hooks"),
    ]
    assert not {GUARD, OTHER} & files(projection, "amp").keys()


@pytest.mark.parametrize("target", HOSTS)
def test_a_binding_that_its_origin_cannot_load_rejects_for_every_target(
    target: str, tmp_path: Path
) -> None:
    source = kit(tmp_path, "claude", bound(GUARD, stop("true", CAMEL)))
    refused = refusal(source, target, tmp_path)
    assert refused.code == "UNSUPPORTED_HOOK_ORIGIN"
    assert refused.message.startswith(f"kit: {GUARD}:bindings[0]: claude cannot load this hook")


@pytest.mark.parametrize("target", HOSTS)
def test_no_hook_can_come_from_amp(target: str, tmp_path: Path) -> None:
    source = kit(tmp_path, "amp", bound(GUARD, stop("true")))
    assert refusal(source, target, tmp_path).code == "UNSUPPORTED_HOOK_ORIGIN"
    (plugin,) = source.plugins
    without = replace(source, plugins=(replace(plugin, components=plugin.components[:1]),))
    _ = project(without, target, tmp_path)


def test_hooks_of_pi_keep_the_rule_about_an_unknown_failure(tmp_path: Path) -> None:
    source = kit(tmp_path, "pi", bound(GUARD, before("true"), stop("true")))
    projection = project(source, "claude", tmp_path)
    assert read(HookHost.CLAUDE, files(projection, "claude")[GUARD]) == [
        before("true"),
        stop("true"),
    ]
    assert [(code, subject) for code, subject, _ in of_hooks(projection, GUARD)] == [
        ("REWRITTEN", GUARD + ":bindings[0]")
    ]
    assert files(project(source, "pi", tmp_path), "pi").keys() == {
        "rules.md",
        "package.json",
        *SERVED,
    }


FILE: JsonObject = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "file"}]}]}}
NATIVE = "hooks/native.json"
IN_FORM: dict[str, JsonObject] = {
    "claude": FILE,
    "codex": FILE,
    "copilot": {"version": 1, "hooks": {"Stop": [{"type": "command", "bash": "file"}]}},
    "pi": FILE,
}


@pytest.mark.parametrize("target", ["claude", "codex", "copilot"])
@pytest.mark.parametrize("origin", ["claude", "codex", "copilot", "pi"])
@pytest.mark.parametrize("first", [Hooks, HookBindings])
def test_a_file_and_bindings_of_one_plugin_become_the_hooks_of_the_target(
    first: type[Component], origin: str, target: str, tmp_path: Path
) -> None:
    """Every hook is there once, those of one event in the order of the components."""
    both = (Hooks("native", NATIVE), bound(GUARD, stop("bound")))
    ordered = sorted(both, key=lambda component: not isinstance(component, first))
    source = kit(tmp_path, origin, *ordered, stored={NATIVE: IN_FORM[origin]})
    if origin == "copilot":
        assert refusal(source, target, tmp_path).code == "INVALID_SHAPE"
        return
    projection = project(source, target, tmp_path)
    found = registered(projection, target)
    assert found.keys() == ({NATIVE, GUARD} if target == "codex" else {DEFAULT[target]})
    texts = {c.path: text for c, text in zip(both, ["file", "bound"], strict=True)}
    wanted = [texts[component.path] for component in ordered]
    hooks = [b.command.text for data in found.values() for b in read(HookHost(target), data)]
    assert sorted(hooks) == sorted(wanted) if target == "codex" else hooks == wanted
    assert NATIVE in files(projection, target)
    assert (GUARD in files(projection, target)) == (target == "codex")
    merged = {
        "claude": "Merged 1 hook file into Claude's single hooks document",
        "codex": None,
        "copilot": "Translated 1 hook file(s) to Copilot's single hooks document",
    }[target]
    assert merged is None or ("REWRITTEN", DEFAULT[target], merged) in of_hooks(
        projection, DEFAULT[target]
    )
    assert of_hooks(projection, GUARD) == []


@pytest.mark.parametrize("target", ["claude", "copilot"])
def test_no_finding_speaks_of_a_merged_file_when_there_was_none(
    target: str, tmp_path: Path
) -> None:
    hooks = (bound(GUARD, stop('"$XCHG_PLUGIN_ROOT/a"')), bound(OTHER, stop("b")))
    projection = project(kit(tmp_path, "codex", *hooks), target, tmp_path)
    assert of_hooks(projection, GUARD, OTHER, DEFAULT[target]) == []


STORED = "The plugin stores a file here that does not hold the hooks of the IR as"


@pytest.mark.parametrize("target", HOSTS)
def test_the_ir_wins_over_a_stored_file_at_the_path(target: str, tmp_path: Path) -> None:
    hooks = bound(GUARD, stop("bound"))
    plain = project(kit(tmp_path, "codex", hooks), target, tmp_path)
    source = kit(tmp_path, "codex", hooks, stored={GUARD: FILE})
    projection = project(source, target, tmp_path)
    assert projection.files == plain.files
    reported = set(projection.findings) - set(plain.findings)
    assert [(f.code, f.subject) for f in reported] == [(Code.REWRITTEN, GUARD)]
    assert all(f.detail.startswith(f"{STORED} codex gets them") for f in reported)
    _ = (tmp_path / PLUGIN["codex"] / GUARD).write_bytes(rendered(HookHost.CODEX, stop("bound")))
    assert project(source, target, tmp_path) == plain


def composed(root: Path, *placed: FileRef, origin: str = "codex") -> Marketplace:
    (root / "source").mkdir(exist_ok=True)
    for name in ("guard.hooks.json", "guard.py"):
        _ = (root / "source" / name).write_text("{}")
    plugin = Plugin("kit", ComposedSource(), components=(bound(GUARD, stop("true")),), files=placed)
    return Marketplace(origin, "tools", (plugin,))


def test_no_support_file_names_the_path_of_bindings(tmp_path: Path) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = composed(tmp_path, FileRef(GUARD, "source/guard.py"))
    assert rejection.value.code == "OUTPUT_CONFLICT"
    assert GUARD in rejection.value.message


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize(
    "placed",
    [
        FileRef("hooks", "source"),
        FileRef("hooks", "source/guard.py"),
        FileRef(GUARD + "/guard.py", "source/guard.py"),
    ],
    ids=["a directory that holds it", "a file above it", "a file below it"],
)
def test_no_support_file_takes_the_path_of_bindings_through_a_directory(
    placed: FileRef, target: str, tmp_path: Path
) -> None:
    refused = refusal(composed(tmp_path, placed), target, tmp_path)
    assert refused.code == "OUTPUT_CONFLICT"
    assert GUARD in refused.message


def test_a_support_file_beside_the_path_is_copied(tmp_path: Path) -> None:
    source = composed(tmp_path, FileRef("hooks/guard.py", "source/guard.py"))
    written = files(project(source, "claude", tmp_path), "claude")
    assert {GUARD, "hooks/guard.py"} <= written.keys()


@pytest.mark.parametrize("target", HOSTS)
def test_the_path_of_bindings_is_no_place_below_another_one_or_git(
    target: str, tmp_path: Path
) -> None:
    below = (bound(GUARD, stop("a")), bound(GUARD + "/b.json", stop("b")))
    assert refusal(kit(tmp_path, "codex", *below), target, tmp_path).code == "OUTPUT_CONFLICT"
    git = bound(".git/hooks/h.json", stop("a"))
    assert refusal(kit(tmp_path, "codex", git), target, tmp_path).code == "UNSAFE_PATH"


@pytest.mark.parametrize("target", ["claude", "codex", "copilot"])
def test_a_stored_hook_file_never_runs_beside_the_written_one(target: str, tmp_path: Path) -> None:
    """`hooks/hooks.json` is a default place on each target, and the source does not load it."""
    stored: dict[str, Json] = {"hooks/hooks.json": FILE}
    source = kit(tmp_path, "codex", bound(GUARD, stop("bound")), stored=stored)
    if target == "claude":
        assert refusal(source, target, tmp_path).code == "STORED_HOOKS"
        return
    found = registered(project(source, target, tmp_path), target)
    assert found.keys() == {GUARD if target == "codex" else "hooks.json"}


ALL_DROPPED: list[tuple[str, str, Component]] = [
    ("copilot", "claude", bound(GUARD, stop("true", CAMEL))),
    ("copilot", "codex", bound(GUARD, stop("true", CAMEL))),
    ("codex", "copilot", Hooks("guard", GUARD)),
]
"""Copilot can hold every binding of another host, so its row has a file with an unknown event."""


@pytest.mark.parametrize(("origin", "target", "hooks"), ALL_DROPPED)
def test_a_stored_hook_file_does_not_replace_hooks_that_are_all_dropped(
    origin: str, target: str, hooks: Component, tmp_path: Path
) -> None:
    stored: dict[str, Json] = {"hooks/hooks.json": FILE}
    if isinstance(hooks, Hooks):
        end: Json = {"hooks": [{"type": "command", "command": "true"}]}
        stored[GUARD] = {"hooks": {"SessionEnd": [end]}}
    source = kit(tmp_path, origin, hooks, stored=stored)
    assert refusal(source, target, tmp_path).code == "STORED_HOOKS"


def test_a_mark_for_the_default_place_needs_the_bindings_to_be_there(tmp_path: Path) -> None:
    extensions: JsonObject = {"codex": {"hooks": "DEFAULT"}}
    at_default = kit(tmp_path, "codex", bound("hooks/hooks.json", stop("a")), extensions=extensions)
    projection = project(at_default, "codex", tmp_path)
    assert "hooks" not in manifest(projection, "codex")
    assert registered(projection, "codex").keys() == {"hooks/hooks.json"}
    elsewhere = kit(tmp_path, "codex", bound(GUARD, stop("a")), extensions=extensions)
    assert refusal(elsewhere, "codex", tmp_path).code == "INVALID_EXTENSION"


def test_an_agent_plugins_manifest_names_no_path_for_bindings(tmp_path: Path) -> None:
    basic = next(case for case in INGEST_CASES if case.name == "copilot-agent-plugin")
    (plugin,) = market(basic).plugins
    extensions: JsonObject = {"copilot": plugin.extensions["copilot"]}
    fixed = "com.github.copilot/hooks/hooks.json"
    source = kit(tmp_path, "copilot", bound(fixed, stop("a")), extensions=extensions)
    projection = project(source, "copilot", tmp_path)
    assert "hooks" not in manifest(projection, "copilot")
    assert registered(projection, "copilot").keys() == {fixed}


INLINE: JsonObject = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "entry"}]}]}}


@pytest.mark.parametrize("path", [GUARD, "hooks/hooks.json"])
@pytest.mark.parametrize("entry", [{}, INLINE], ids=["no hooks", "inline hooks"])
@pytest.mark.parametrize(
    ("origin", "target"), [("claude", "codex"), ("claude", "claude"), ("codex", "claude")]
)
def test_no_bindings_stand_for_a_file_that_claude_does_not_load(
    path: str, entry: JsonObject, origin: str, target: str, tmp_path: Path
) -> None:
    """Without a `plugin.json`, Claude loads only the default file, and none beside inline hooks."""
    extensions: JsonObject = {"claude": {"manifestless": True, "entry": entry}}
    source = kit(tmp_path, origin, bound(path, stop("a")), extensions=extensions)
    if entry or path == GUARD:
        assert refusal(source, target, tmp_path).code == "INVALID_EXTENSION"
    else:
        assert registered(project(source, target, tmp_path), target).keys() == {path}


@pytest.mark.parametrize(
    ("target", "code"), [("claude", "REFERENCE_ONLY"), ("codex", "DERIVED"), ("amp", "DERIVED")]
)
def test_events_that_the_entry_of_claude_replaces_are_reported(
    target: str, code: str, tmp_path: Path
) -> None:
    extensions: JsonObject = {"claude": {"entry": INLINE}}
    hooks = bound(GUARD, stop("a"), start("b"))
    projection = project(kit(tmp_path, "claude", hooks, extensions=extensions), target, tmp_path)
    ((found, subject, detail),) = [
        finding for finding in of_hooks(projection, GUARD) if finding[0] == code
    ]
    assert (found, subject) == (code, GUARD)
    assert "hooks for Stop," in detail


@pytest.mark.parametrize("target", ["claude", "codex"])
def test_a_kept_value_names_no_file_that_only_the_bindings_would_have(
    target: str, tmp_path: Path
) -> None:
    extensions: JsonObject = {target: {"manifest": {"hooks": "./" + GUARD}}}
    hooks = bound(GUARD, stop("true", CAMEL))
    source = kit(tmp_path, "copilot", hooks, extensions=extensions)
    projection = project(source, target, tmp_path)
    assert "hooks" not in manifest(projection, target)
    assert f"{target}.manifest.hooks" in {f.subject for f in projection.findings}


LOST_VALUES: list[tuple[str, Json]] = [
    ("claude", {"Stop": []}),
    ("copilot", {"Stop": []}),
    ("claude", "./rules.md"),
    ("claude", []),
    ("copilot", "./rules.md"),
    ("codex", "./rules.md"),
]


@pytest.mark.parametrize(("target", "value"), LOST_VALUES)
def test_a_value_of_the_target_that_the_hooks_replace_is_reported(
    target: str, value: Json, tmp_path: Path
) -> None:
    extensions: JsonObject = {target: {"manifest": {"hooks": value}}}
    source = kit(tmp_path, "pi", bound(GUARD, stop("a")), extensions=extensions)
    projection = project(source, target, tmp_path)
    assert manifest(projection, target)["hooks"] != value
    dropped = [f.code for f in projection.findings if f.subject == f"{target}.manifest.hooks"]
    assert dropped == [Code.DROPPED]


def test_a_value_of_the_target_with_the_same_path_is_no_loss(tmp_path: Path) -> None:
    extensions: JsonObject = {"codex": {"manifest": {"hooks": "./" + GUARD}}}
    source = kit(tmp_path, "pi", bound(GUARD, stop("a")), extensions=extensions)
    projection = project(source, "codex", tmp_path)
    assert manifest(projection, "codex")["hooks"] == ["./" + GUARD]
    assert "codex.manifest.hooks" not in {f.subject for f in projection.findings}


def test_a_hook_file_also_replaces_a_value_of_the_target(tmp_path: Path) -> None:
    stored: dict[str, Json] = {GUARD: FILE, "own.json": FILE}
    hooks = Hooks("guard", GUARD)
    plain = project(kit(tmp_path, "claude", hooks, stored=stored), "codex", tmp_path)
    extensions: JsonObject = {"codex": {"manifest": {"hooks": "./own.json"}}}
    source = kit(tmp_path, "claude", hooks, stored=stored, extensions=extensions)
    projection = project(source, "codex", tmp_path)
    assert files(projection, "codex") == files(plain, "codex")
    assert manifest(projection, "codex")["hooks"] == ["./" + GUARD]
    dropped = [f.subject for f in projection.findings if f.code is Code.DROPPED]
    assert dropped == ["codex.manifest.hooks"]


def test_claude_keeps_each_file_that_its_own_manifest_names(tmp_path: Path) -> None:
    extensions: JsonObject = {"claude": {"manifest": {"hooks": ["./" + GUARD, "./" + OTHER]}}}
    hooks = (bound(GUARD, stop("a")), bound(OTHER, stop("b")))
    projection = project(kit(tmp_path, "claude", *hooks, extensions=extensions), "claude", tmp_path)
    assert manifest(projection, "claude")["hooks"] == ["./" + GUARD, "./" + OTHER]
    assert loaded_paths(projection, HookHost.CLAUDE) == {GUARD, OTHER}
    assert "claude.manifest.hooks" not in {f.subject for f in projection.findings}


def test_an_mcp_file_stays_beside_the_bindings(tmp_path: Path) -> None:
    servers: dict[str, Json] = {".mcp.json": {"mcpServers": {"a": {"cwd": "${PLUGIN_ROOT}"}}}}
    source = kit(
        tmp_path, "codex", Mcp("mcp", ".mcp.json"), bound(GUARD, stop("a")), stored=servers
    )
    written = files(project(source, "claude", tmp_path), "claude")
    assert b"${CLAUDE_PLUGIN_ROOT}" in written[".mcp.json"]


@pytest.mark.parametrize("case", INGEST_CASES, ids=lambda case: case.name)
def test_only_an_ingest_of_pi_and_so_its_check_gives_the_kind(case: Path) -> None:
    """`check.json` of each case states the rest of what `check` says about its tree."""
    source = market(case)
    checked = check(HOSTS[source.origin], case / "input").market
    for plugin in (*source.plugins, *checked.plugins):
        served = source.origin == "pi" and section(plugin.extensions, "pi", "entrypoint") is None
        assert plugin.of(Hooks if served else HookBindings) == ()
