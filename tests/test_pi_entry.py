"""The two files by which a Pi package serves hooks and instructions, and what reads them back."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from support import CASES, ROOT, declared, market
from test_project_hook_bindings import before, start, stop

from xchg import piextension
from xchg.discovery import PI_DATA, PI_EXTENSION
from xchg.findings import Code
from xchg.hookbinding import Tool
from xchg.hosts import HOSTS, pientry
from xchg.hosts.base import hook_components, section
from xchg.hosts.pientry import HooksOf, NothingToServe, Renamed, Written
from xchg.ir import HookBindings, Hooks, Instruction, LocalSource, Marketplace, Plugin
from xchg.jsonvalue import Rejected
from xchg.nativehooks import HookHost, Unmodeled, parse
from xchg.paths import File, Memory, read_tree

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hookbinding import Binding
    from xchg.jsonvalue import Json, JsonObject

EXTENSION = (ROOT / "src/xchg/piruntime/extension.mjs").read_bytes()
TEXT = {"a.md": File(b"A\n", 0o644), "b.md": File(b"B\n", 0o644)}


def hooks(name: str, *bindings: Binding) -> HooksOf:
    return HooksOf(name, f"{name}.source.json", bindings or (stop("true"),))


def written(*served: HooksOf, texts: tuple[Instruction, ...] = ()) -> Written:
    found = pientry.write("kit", texts, served, (), TEXT)
    assert isinstance(found, Written)
    return found


def data(found: Written) -> piextension.PiExtension:
    document = piextension.decode(found.files[PI_DATA].data)
    assert isinstance(document, piextension.PiExtension)
    return document


def rejected(*served: HooksOf, texts: tuple[Instruction, ...] = (), **more: bytes) -> Rejected:
    extra = {path.replace("__", "/").replace("_", "."): File(d, 0o644) for path, d in more.items()}
    with pytest.raises(Rejected) as outcome:
        _ = pientry.write("kit", texts, served, (), {**TEXT, **extra})
    return outcome.value


def test_every_copy_of_the_extension_in_the_cases_is_the_shipped_file() -> None:
    """The one exception is the case about a changed file."""
    copies = list((ROOT / "conformance/cases").rglob("extension.mjs"))
    other = {
        c.relative_to(ROOT / "conformance/cases").parts[0]
        for c in copies
        if c.read_bytes() != EXTENSION
    }
    assert other == {"pi-extension-changed-runtime"}
    assert len(copies) > len(other)


def test_a_plugin_without_hooks_and_instructions_gets_no_extension() -> None:
    assert isinstance(pientry.write("kit", (), (), (), TEXT), NothingToServe)


def test_both_files_and_what_reads_them_back() -> None:
    texts = (Instruction("b", "b.md"), Instruction("a", "a.md"))
    found = written(hooks("z"), hooks("c", stop("x"), stop("y")), texts=texts)
    assert found.files.keys() == {PI_EXTENSION, PI_DATA}
    assert found.files[PI_EXTENSION] == File(EXTENSION, 0o644)
    assert found.renamed == ()
    assert pientry.read("kit", {**TEXT, **found.files}, "kit") == (
        Instruction("a", "a.md"),
        Instruction("b", "b.md"),
        HookBindings("c", "hooks/c.json", (stop("x"), stop("y"))),
        HookBindings("z", "hooks/z.json", (stop("true"),)),
    )


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (("a", "a"), ("a", "a-2")),
        (("a", "a-2", "a"), ("a", "a-2", "a-3")),
        (("a", "a", "a-2"), ("a", "a-3", "a-2")),
        (("my hooks", "my/hooks"), ("my-hooks", "my-hooks-2")),
        (("é", ".x", "n" * 200), ("component", "x", "n" * 100)),
    ],
)
def test_each_name_is_there_once_and_can_be_a_file(
    names: tuple[str, ...], expected: tuple[str, ...]
) -> None:
    served = [replace(hooks(name), path=str(i)) for i, name in enumerate(names)]
    found = written(*served)
    assert {hook.name.text for hook in data(found).hooks} == set(expected)
    assert set(found.renamed) == {
        Renamed(str(i), name, new)
        for i, (name, new) in enumerate(zip(names, expected, strict=True))
        if name != new
    }
    assert len(pientry.read("kit", found.files, "kit")) == len(names)


@pytest.mark.parametrize("stored", ["hooks/a.json", "hooks/a.json/x", "hooks"])
def test_a_hook_component_never_gets_the_path_of_a_file(stored: str) -> None:
    files = {**written(hooks("a")).files, stored: File(b"{}", 0o644)}
    if stored == "hooks":  # No path below a file is free.
        with pytest.raises(Rejected) as outcome:
            _ = pientry.read("kit", files, "kit")
        assert outcome.value.code == "OUTPUT_CONFLICT"
        return
    (found,) = pientry.read("kit", files, "kit")
    assert found.path == "hooks/a-2.json"


@pytest.mark.parametrize(
    ("bindings", "guards"),
    [
        ((stop("a"),), False),
        ((start("a"),), False),
        ((stop("a"), before("a", Tool.SHELL)), True),
    ],
)
def test_only_a_hook_before_a_tool_is_for_a_child(
    bindings: tuple[Binding, ...], *, guards: bool
) -> None:
    assert written(hooks("a", *bindings)).guards is guards


def test_what_the_data_file_cannot_state_rejects_with_its_code() -> None:
    assert rejected(hooks("a"), xchg__plugin_json=b"{}").code == "OUTPUT_CONFLICT"
    assert rejected(hooks("a"), xchg__extension_mjs=b"").code == "OUTPUT_CONFLICT"
    assert rejected(hooks("a", stop("x" * 8193))).code == "TOO_LONG"
    assert rejected(texts=(Instruction("c", "c.md"),), c_md=b"\xff").code == "NOT_UTF_8"
    odd = Instruction("odd", "100%.md")
    with pytest.raises(Rejected) as outcome:
        _ = pientry.write("kit", (odd,), (), (), {odd.path: File(b"", 0o644)})
    assert outcome.value.code == "UNSAFE_PATH"
    assert outcome.value.message.startswith("kit: xchg/plugin.json $.instructions[0].path: ")


SERVER: Json = {
    "name": "s",
    "type": "HTTP",
    "url": "https://example.com/",
    "headers": {},
}


def refused(change: dict[str, Json]) -> Rejected:
    files = dict(written(hooks("a")).files)
    raw = json.loads(files[PI_DATA].data)
    files[PI_DATA] = File(json.dumps({**raw, **change}, indent=2).encode() + b"\n", 0o644)
    with pytest.raises(Rejected) as outcome:
        _ = pientry.read("kit", files, "kit")
    return outcome.value


def test_a_data_file_that_xchg_did_not_write_rejects() -> None:
    changes: tuple[tuple[dict[str, Json], str], ...] = (
        ({"plugin": "other"}, "it is for the plugin 'other'"),
        ({"runtime": 2}, "UNSUPPORTED_RUNTIME at $.runtime"),
        ({"mcp": [{"name": "m", "source": "m.json", "servers": [SERVER]}]}, "m.json is absent"),
        ({"hooks": []}, "EMPTY_EXTENSION"),
    )
    for change, reason in changes:
        outcome = refused(change)
        assert outcome.code == "UNSUPPORTED_PI_EXTENSION"
        assert reason in outcome.message


@pytest.mark.parametrize("absent", [PI_EXTENSION, PI_DATA])
def test_a_package_with_one_of_the_files_rejects(absent: str) -> None:
    files = {path: file for path, file in written(hooks("a")).files.items() if path != absent}
    with pytest.raises(Rejected, match=absent) as outcome:
        _ = pientry.read("kit", files, "kit")
    assert outcome.value.code == "MISSING_FILE"


def served_cases() -> list[tuple[Path, Plugin]]:
    """Each plugin with hooks that the extension of xchg gets, and that is a directory on disk."""
    return [
        (case, plugin)
        for case in CASES
        for source in (market(case),)
        if source.origin in {"claude", "codex", "copilot"}
        for plugin in source.plugins
        if isinstance(plugin.source, LocalSource)
        and hook_components(plugin)
        and section(plugin.extensions, "pi", "entrypoint") is None
    ]


SERVED = served_cases()


def test_the_cases_have_hooks_of_each_kind() -> None:
    assert {kind for _, plugin in SERVED for kind in map(type, hook_components(plugin))} == {
        Hooks,
        HookBindings,
    }


@pytest.mark.parametrize(
    ("case", "origin"), SERVED, ids=lambda value: value.name if isinstance(value, Plugin) else None
)
def test_every_hook_is_served_once_or_a_finding_drops_it(case: Path, origin: Plugin) -> None:
    """The count of `parse` is the one of the source, and the count of an ingest the one of Pi."""
    source = market(case)
    try:
        projection = HOSTS["pi"].project(source, case / "input")
    except Rejected as rejection:
        if not declared(case, "pi", rejection.code):
            raise
        return
    assert isinstance(origin.source, LocalSource)
    files = read_tree(case / "input", origin.source.path)
    paths = {hooks.path for hooks in hook_components(origin)}
    parsed = [
        entry
        for path in {hooks.path for hooks in origin.of(Hooks)}
        for entry in parse(HookHost(source.origin), files[path].data)
    ]
    bindings = [binding for hooks in origin.of(HookBindings) for binding in hooks.bindings]
    commands = Counter(
        binding.command
        for binding in (*bindings, *(e.binding for e in parsed if not isinstance(e, Unmodeled)))
    )
    lost = [
        finding
        for finding in projection.findings
        if finding.plugin == origin.name
        and finding.code is Code.DROPPED
        and any(finding.subject.startswith((f"{path}:", f"{path}.")) for path in paths)
    ]
    (got,) = (
        plugin
        for plugin in HOSTS["pi"].ingest(Memory(projection.files)).plugins
        if plugin.name == origin.name
    )
    served = [binding.command for hooks in got.of(HookBindings) for binding in hooks.bindings]
    assert len(served) + len(lost) == len(bindings) + len(parsed)
    assert Counter(served) <= commands
    assert len({finding.subject for finding in lost}) == len(lost)


PLUGIN = "plugins/kit"
STOP = b'{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}]}}'


def claude(
    root: Path, *components: Hooks, files: dict[str, bytes], **extensions: Json
) -> Marketplace:
    """A Claude marketplace on disk. `extensions` is what the IR keeps for its one plugin."""
    for path, document in files.items():
        file = root / PLUGIN / path
        file.parent.mkdir(parents=True, exist_ok=True)
        _ = file.write_bytes(document)
    kit = Plugin("kit", LocalSource(PLUGIN), components=components, extensions=extensions)
    return Marketplace("claude", "tools", plugins=(kit,))


@pytest.mark.parametrize(
    ("path", "kept"),
    [
        ("hooks/hooks.json", {"manifestless": True, "entry": {"hooks": {"Stop": []}}}),
        ("other.json", {"manifestless": True}),
        ("other.json", {"manifest": {"hooks": "./third.json"}}),
    ],
)
def test_pi_gets_no_hook_of_a_file_that_the_origin_does_not_load(
    path: str, kept: Json, tmp_path: Path
) -> None:
    source = claude(tmp_path, Hooks("h", path), files={path: STOP, "third.json": STOP}, claude=kept)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["pi"].project(source, tmp_path)
    assert outcome.value.code == "INVALID_EXTENSION"


OWN = ["native.ts", "native.ts/a.md", PI_EXTENSION, PI_DATA, f"{PI_DATA}/a.md"]


@pytest.mark.parametrize("path", OWN)
@pytest.mark.parametrize("with_hook", [True, False])
def test_a_file_of_the_plugin_where_xchg_writes_the_entrypoint_rejects(
    path: str, tmp_path: Path, *, with_hook: bool
) -> None:
    """Without this, the ingest would refuse a package that the projection wrote."""
    hook = (Hooks("h", "h.json"),) if with_hook else ()
    source = claude(tmp_path, *hook, files={path: b"{}", "h.json": STOP})
    with pytest.raises(Rejected, match="is a place of xchg") as outcome:
        _ = HOSTS["pi"].project(source, tmp_path)
    assert outcome.value.code == "OUTPUT_CONFLICT"


def test_a_file_in_place_of_the_directory_rejects_only_when_xchg_writes_there(
    tmp_path: Path,
) -> None:
    files = {"xchg": b"", "h.json": STOP}
    with pytest.raises(Rejected, match="is a place of xchg") as outcome:
        _ = HOSTS["pi"].project(claude(tmp_path, Hooks("h", "h.json"), files=files), tmp_path)
    assert outcome.value.code == "OUTPUT_CONFLICT"
    projection = HOSTS["pi"].project(claude(tmp_path, files=files), tmp_path)
    (plugin,) = HOSTS["pi"].ingest(Memory(projection.files)).plugins
    assert plugin.components == ()


@pytest.mark.parametrize("path", ["native.ts/a.md", f"{PI_DATA}/a.md", f"{PI_EXTENSION}/a.md"])
def test_an_ingest_refuses_a_file_that_a_projection_would_leave_out(
    path: str, tmp_path: Path
) -> None:
    projection = HOSTS["pi"].project(claude(tmp_path, files={"a.md": b""}), tmp_path)
    files = {**projection.files, f".pi/tools/kit/{path}": File(b"", 0o644)}
    del files[".pi/tools/xchg-lock.json"]
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["pi"].ingest(Memory(files))
    assert outcome.value.code == "UNSUPPORTED_ENTRYPOINT"


@pytest.mark.parametrize("path", ["package.json", "native.ts"])
def test_an_instruction_at_a_path_that_pi_owns_rejects(path: str) -> None:
    files = {path: File(b"{}", 0o644)}
    found = pientry.write("kit", (Instruction("x", path),), (), (), files)
    assert isinstance(found, Written)
    with pytest.raises(Rejected, match="reads it for something else") as outcome:
        _ = pientry.read("kit", {**files, **found.files}, "kit")
    assert outcome.value.code == "UNSUPPORTED_PI_EXTENSION"


@pytest.mark.parametrize(
    ("path", "code"),
    [(PI_EXTENSION, "PI_RUNTIME_CHANGED"), (PI_DATA, "UNSUPPORTED_PI_EXTENSION")],
)
def test_a_file_with_another_mode_rejects(path: str, code: str) -> None:
    files = dict(written(hooks("a")).files)
    files[path] = File(files[path].data, 0o755)
    with pytest.raises(Rejected) as outcome:
        _ = pientry.read("kit", files, "kit")
    assert outcome.value.code == code


@pytest.mark.parametrize("mode", [0o664, 0o600])
def test_the_umask_of_a_checkout_changes_nothing(mode: int) -> None:
    """Git keeps only whether a file is executable."""
    made = written(hooks("a")).files
    files = {path: File(file.data, mode) for path, file in made.items()}
    assert pientry.read("kit", files, "kit") == pientry.read("kit", made, "kit")


def claude_kit(root: Path, value: Json) -> Path:
    """A Claude plugin with a default hook file, and with this value of `hooks` in `plugin.json`."""
    for path, document in {
        ".claude-plugin/marketplace.json": {
            "name": "tools",
            "owner": {"name": "A"},
            "plugins": [{"name": "kit", "source": f"./{PLUGIN}"}],
        },
        f"{PLUGIN}/.claude-plugin/plugin.json": {"name": "kit", "version": "1.0.0", "hooks": value},
        f"{PLUGIN}/hooks/hooks.json": json.loads(STOP),
        f"{PLUGIN}/extra.json": json.loads(STOP),
    }.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        _ = file.write_text(json.dumps(document))
    return root


REFUSED_BY_CLAUDE: list[Json] = [
    *(None, 5, True, False, "", "extra.json", "./notes.txt"),
    *([5], [None], ["extra.json"], ["./extra.json", 5], [["./extra.json"]]),
]
"""Claude Code 2.1.358 installs no plugin with one of these values, so none of its hooks run."""


@pytest.mark.parametrize("value", REFUSED_BY_CLAUDE, ids=json.dumps)
def test_a_hooks_value_with_which_claude_refuses_the_plugin_rejects(
    value: Json, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["claude"].ingest(claude_kit(tmp_path, value))
    assert outcome.value.code == "UNSUPPORTED_HOOKS"


@pytest.mark.parametrize("value", REFUSED_BY_CLAUDE, ids=json.dumps)
def test_pi_gets_no_hook_of_an_ir_that_keeps_such_a_value(value: Json, tmp_path: Path) -> None:
    source = HOSTS["claude"].ingest(claude_kit(tmp_path, {}))
    (plugin,) = source.plugins
    extensions: JsonObject = {"claude": {"manifest": {"hooks": value}}}
    market = replace(source, plugins=(replace(plugin, extensions=extensions),))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["pi"].project(market, tmp_path)
    assert outcome.value.code == "INVALID_EXTENSION"


@pytest.mark.parametrize(
    "value",
    [{"Stop": []}, {"Stop": 5}, {}, [], [{}], ["./extra.json"], [{"Stop": []}], "./extra.json"],
    ids=json.dumps,
)
def test_pi_gets_the_default_hook_file_beside_a_hooks_value_of_claude(
    value: Json, tmp_path: Path
) -> None:
    """Claude Code 2.1.358 ran that file beside each of these. A finding reports a kept value."""
    _ = claude_kit(tmp_path, value)
    source = HOSTS["claude"].ingest(tmp_path)
    projection = HOSTS["pi"].project(source, tmp_path)
    (got,) = HOSTS["pi"].ingest(Memory(projection.files)).plugins
    assert len(got.of(HookBindings)) == len(source.plugins[0].of(Hooks)) > 0
    kept = section(source.plugins[0].extensions, "claude", "manifest") or {}
    lost = [f for f in projection.findings if f.subject == "claude.manifest.hooks"]
    assert len(lost) == ("hooks" in kept)


def test_hooks_beside_a_stored_skill_come_back_at_a_path_that_every_host_takes(
    tmp_path: Path,
) -> None:
    """In `hooks/skill.json` xchg would read the facts of the skill that `hooks/SKILL.md` stores."""
    guard = {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}]}
    package = tmp_path / "kit"
    (package / "hooks").mkdir(parents=True)
    _ = (package / "hooks/skill.json").write_text(json.dumps({"hooks": guard}))
    _ = (package / "hooks/SKILL.md").write_text("---\nname: hooks\ndescription: A skill.\n---\n")
    source = Marketplace(
        origin="claude",
        name="tools",
        plugins=(
            Plugin(
                "kit",
                LocalSource("kit"),
                version="1.0.0",
                components=(Hooks("skill", "hooks/skill.json"),),
            ),
        ),
    )
    first = HOSTS["pi"].project(source, tmp_path).files
    for path, file in first.items():
        (tmp_path / "pi" / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (tmp_path / "pi" / path).write_bytes(file.data)
    again = HOSTS["pi"].ingest(tmp_path / "pi")
    for target in ("claude", "codex", "copilot", "amp"):
        _ = HOSTS[target].project(again, tmp_path / "pi")
    assert HOSTS["pi"].project(again, tmp_path / "pi").files == first
