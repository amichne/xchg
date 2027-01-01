"""No projection puts a hook file where its target loads hooks by default, unless xchg registers it.

Claude, Codex, and Copilot each document such a place. docs/evaluation.md cites the pages. No Codex or
Copilot binary ran here.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from xchg.hosts import HOSTS
from xchg.ir import ComposedSource, FileRef, Hooks, Marketplace, Plugin
from xchg.jsonvalue import Rejected, dumps
from xchg.normal import check
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject

FILE = "hooks/hooks.json"
ROOT_FILE = "hooks.json"
OWN = "own/start.json"
TREES = {
    "claude": (".claude-plugin/marketplace.json", "plugins/kit", ".claude-plugin/plugin.json"),
    "codex": (
        ".agents/plugins/marketplace.json",
        ".agents/plugins/kit",
        ".codex-plugin/plugin.json",
    ),
    "copilot": (".github/plugin/marketplace.json", ".github/plugin/kit", "plugin.json"),
}
DEFAULTS = [("claude", FILE), ("codex", FILE), ("copilot", FILE), ("copilot", ROOT_FILE)]
WHY = {
    "claude": "no manifest keeps Claude from that",
    "codex": "the projection has no 'hooks' value for the manifest, which would replace the default",
    "copilot": "the projection has no 'hooks' value for the manifest, which would replace the default",
}


def event(*names: str) -> JsonObject:
    return {name: [{"hooks": [{"type": "command", "command": f"echo {name}"}]}] for name in names}


def composed(
    root: Path,
    *stored: str,
    hooks: tuple[str, ...] = (),
    origin: str = "pi",
    sections: JsonObject | None = None,
) -> Marketplace:
    """A plugin that stores a hook file as a plain file, and registers the one in `hooks`."""
    (root / "source").mkdir(exist_ok=True)
    _ = (root / "source/stored.json").write_bytes(dumps({"hooks": event("Stop")}))
    _ = (root / "source/own.json").write_bytes(dumps({"hooks": event("SessionStart")}))
    plugin = Plugin(
        "kit",
        ComposedSource(),
        components=tuple(Hooks(f"h{i}", p, "source/own.json") for i, p in enumerate(hooks)),
        files=tuple(FileRef(path, "source/stored.json") for path in stored),
        extensions=sections or {},
    )
    return Marketplace(origin, "tools", (plugin,))


def refused(target: str, source: Marketplace, root: Path, path: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(source, root)
    assert outcome.value.code == "STORED_HOOKS"
    assert outcome.value.message == (
        f"kit: {target} loads hooks from {path} by default, but xchg registers no hooks there for "
        f"the plugin, and {WHY[target]}"
    )


def tree(root: Path, host: str, manifest: JsonObject, entry: JsonObject, *files: str) -> Path:
    """A native tree whose hook files each have `Stop` and `SessionStart`."""
    catalog, place, own = TREES[host]
    source: Json = {"source": "local", "path": f"./{place}"} if host == "codex" else f"./{place}"
    form: JsonObject = {"hooks": event("Stop", "SessionStart")}
    if host == "copilot":
        flat: Json = [{"type": "command", "bash": "true"}]
        form = {"version": 1, "hooks": {"Stop": flat}}
    shown: JsonObject = {"interface": {"displayName": "Kit"}} if host == "codex" else {}
    written: dict[str, Json] = {
        catalog: {
            "name": "tools",
            "owner": {"name": "Tools"},
            "plugins": [{"name": "kit", "source": source, **entry}],
        },
        f"{place}/{own}": {"name": "kit", **shown, **manifest},
        **{f"{place}/{path}": form for path in files},
    }
    for name, value in written.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / name).write_bytes(dumps(value))
    return root


def hook_paths(market: Marketplace) -> list[str]:
    return [hooks.path for hooks in market.plugins[0].of(Hooks)]


@pytest.mark.parametrize(("target", "path"), DEFAULTS)
def test_a_stored_file_at_a_default_place_rejects(target: str, path: str, tmp_path: Path) -> None:
    refused(target, composed(tmp_path, path), tmp_path, path)


@pytest.mark.parametrize("target", ["amp", "pi"])
@pytest.mark.parametrize("path", [FILE, ROOT_FILE])
def test_a_host_without_hook_files_gets_the_stored_file(
    target: str, path: str, tmp_path: Path
) -> None:
    files = HOSTS[target].project(composed(tmp_path, path), tmp_path).files
    assert any(name.endswith("/" + path) for name in files)


@pytest.mark.parametrize("target", ["claude", "codex"])
def test_a_file_at_the_root_is_no_default_of_another_host(target: str, tmp_path: Path) -> None:
    files = HOSTS[target].project(composed(tmp_path, ROOT_FILE), tmp_path).files
    assert f"{TREES[target][1]}/{ROOT_FILE}" in files


@pytest.mark.parametrize("target", ["codex", "copilot"])
def test_a_file_that_a_claude_entry_hides_rejects(target: str, tmp_path: Path) -> None:
    _ = tree(tmp_path, "claude", {}, {"hooks": event("Stop")}, FILE)
    (tmp_path / "plugins/kit/.claude-plugin/plugin.json").unlink()
    refused(target, HOSTS["claude"].ingest(tmp_path), tmp_path, FILE)


@pytest.mark.parametrize(
    ("target", "listed"), [("codex", [f"./{OWN}"]), ("copilot", f"./{ROOT_FILE}")]
)
def test_the_manifest_replaces_the_default_when_a_component_is_registered(
    target: str, listed: Json, tmp_path: Path
) -> None:
    projection = HOSTS[target].project(composed(tmp_path, FILE, hooks=(OWN,)), tmp_path)
    _, place, manifest = TREES[target]
    assert json.loads(projection.files[f"{place}/{manifest}"].data)["hooks"] == listed
    stored = (tmp_path / "source/stored.json").read_bytes()
    assert projection.files[f"{place}/{FILE}"].data == stored
    read = HOSTS[target].ingest(Memory(projection.files))
    assert hook_paths(read) == [OWN if target == "codex" else ROOT_FILE]


def test_claude_loads_the_default_beside_a_registered_component(tmp_path: Path) -> None:
    refused("claude", composed(tmp_path, FILE, hooks=(OWN,)), tmp_path, FILE)


INLINE: Json = event("Stop")


@pytest.mark.parametrize(
    ("target", "value"),
    [
        ("codex", INLINE),
        ("codex", [INLINE]),
        ("codex", f"./{FILE}"),
        ("copilot", INLINE),
        ("copilot", f"./{FILE}"),
    ],
)
def test_a_documented_value_that_the_ir_has_for_the_target_replaces_the_default(
    target: str, value: Json, tmp_path: Path
) -> None:
    source = composed(tmp_path, FILE, sections={target: {"manifest": {"hooks": value}}})
    files = HOSTS[target].project(source, tmp_path).files
    _, place, manifest = TREES[target]
    assert json.loads(files[f"{place}/{manifest}"].data)["hooks"] == value


UNDOCUMENTED: list[tuple[str, Json]] = [
    ("codex", []),
    ("codex", {}),
    ("codex", None),
    ("copilot", {}),
    ("copilot", [INLINE]),
    ("copilot", None),
]


@pytest.mark.parametrize(("target", "value"), UNDOCUMENTED)
def test_an_undocumented_value_replaces_nothing(target: str, value: Json, tmp_path: Path) -> None:
    source = composed(tmp_path, FILE, sections={target: {"manifest": {"hooks": value}}})
    refused(target, source, tmp_path, FILE)


@pytest.mark.parametrize(("host", "value"), UNDOCUMENTED)
def test_ingest_rejects_a_default_file_beside_an_undocumented_value(
    host: str, value: Json, tmp_path: Path
) -> None:
    """Nobody can say whether the host loads the file."""
    source = tree(tmp_path, host, {"hooks": value}, {}, FILE)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[host].ingest(source)
    assert outcome.value.code == "UNDECIDABLE_HOOKS"
    assert outcome.value.message == (
        f"kit: no page of {host} says whether this 'hooks' value of the manifest replaces {FILE}"
    )


@pytest.mark.parametrize(("host", "value"), [("codex", []), ("copilot", {}), ("copilot", None)])
def test_an_undocumented_value_without_a_default_file_is_read(
    host: str, value: Json, tmp_path: Path
) -> None:
    source = tree(tmp_path, host, {"hooks": value}, {}, OWN)
    assert hook_paths(HOSTS[host].ingest(source)) == []


@pytest.mark.parametrize(("host", "path"), DEFAULTS)
def test_ingest_reads_the_file_that_the_host_loads_by_default(
    host: str, path: str, tmp_path: Path
) -> None:
    source = tree(tmp_path, host, {}, {}, path)
    assert hook_paths(HOSTS[host].ingest(source)) == [path]
    assert hook_paths(check(HOSTS[host], source).market) == [path]


@pytest.mark.parametrize(("host", "path"), [("codex", FILE), ("copilot", FILE)])
@pytest.mark.parametrize("stated", [True, False])
def test_the_same_host_gets_its_manifest_back(
    host: str, path: str, tmp_path: Path, *, stated: bool
) -> None:
    """A manifest that leaves the file to the default gets no `hooks`, and another one keeps it."""
    value: Json = [f"./{path}"] if host == "codex" else f"./{path}"
    source = tree(tmp_path, host, {"hooks": value} if stated else {}, {}, path)
    name = "/".join(TREES[host][1:])
    written = HOSTS[host].project(HOSTS[host].ingest(source), source).files[name].data
    assert json.loads(written) == json.loads((source / name).read_bytes())


@pytest.mark.parametrize("target", ["codex", "copilot"])
def test_a_mark_does_not_hide_a_file_that_is_no_default(target: str, tmp_path: Path) -> None:
    source = composed(tmp_path, FILE, hooks=(OWN,), origin=target)
    (plugin,) = source.plugins
    marked = replace(plugin, extensions={target: {"defaultHooks": True}})
    files = HOSTS[target].project(replace(source, plugins=(marked,)), tmp_path).files
    assert "hooks" in json.loads(files["/".join(TREES[target][1:])].data)


@pytest.mark.parametrize("host", ["codex", "copilot"])
def test_ingest_leaves_the_default_file_that_the_manifest_replaces(
    host: str, tmp_path: Path
) -> None:
    source = tree(tmp_path, host, {"hooks": f"./{OWN}"}, {}, FILE, OWN)
    assert hook_paths(check(HOSTS[host], source).market) == [OWN]


def test_two_default_files_of_copilot_are_both_read(tmp_path: Path) -> None:
    """The page joins them with "or", so xchg cannot say which one to write back."""
    source = tree(tmp_path, "copilot", {}, {}, FILE, ROOT_FILE)
    assert hook_paths(HOSTS["copilot"].ingest(source)) == [ROOT_FILE, FILE]
    with pytest.raises(Rejected) as outcome:
        _ = check(HOSTS["copilot"], source)
    assert outcome.value.code == "INVALID_SHAPE"


def test_a_source_file_whose_hooks_copilot_cannot_hold_rejects(tmp_path: Path) -> None:
    """The findings would say that its hooks are dropped, and Copilot would load them."""
    source = composed(tmp_path, hooks=(FILE,), origin="claude")
    _ = (tmp_path / "source/own.json").write_bytes(dumps({"hooks": event("TaskCompleted")}))
    refused("copilot", source, tmp_path, FILE)
