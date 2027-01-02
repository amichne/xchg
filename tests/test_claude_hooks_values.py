"""With which `hooks` Claude installs a plugin, and that xchg neither reads nor writes another one.

Each value was measured with Claude Code 2.1.358. docs/evaluation.md has the tables.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from test_project_hook_bindings import stop

from xchg.hosts import HOSTS
from xchg.hosts.base import hook_components
from xchg.ir import HookBindings, Hooks, LocalSource, Marketplace, Plugin
from xchg.jsonvalue import Rejected
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject

ROOT = "plugins/kit"
INLINE: JsonObject = {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}]}
HOOKS = json.dumps({"hooks": INLINE})
REFUSED: list[Json] = [
    *(None, 5, True, "", "extra.json", "./notes.txt", "./x.JSON", "./x"),
    *(
        [5],
        [None],
        [True],
        [""],
        ["extra.json"],
        ["./notes.txt"],
        ["./extra.json", 5],
        [["./extra.json"]],
    ),
]
"""Refused in `plugin.json` and in the entry."""
OF_THE_ENTRY: list[Json] = [
    *({"Stop": 5}, {"Stop": None}, {"Stop": [5]}, {"Stop": [{}]}, {"Stop": [{"hooks": [{}]}]}),
    *([{"Stop": 5}], ["./extra.json", {"Stop": [{}]}]),
    *({"hooks": INLINE}, {"Later": 5}),
]
"""Refused in the entry only. In `plugin.json` Claude installs a plugin with such hooks."""
READ: list[Json] = [
    *({}, [], [{}], {"Stop": []}, INLINE, [INLINE], "./extra.json", ["./extra.json"]),
]


def tree(root: Path, entry: JsonObject, manifest: JsonObject | None) -> Path:
    catalog: JsonObject = {
        "name": "tools",
        "owner": {"name": "A"},
        "plugins": [{"name": "kit", "source": f"./{ROOT}", **entry}],
    }
    files = {
        ".claude-plugin/marketplace.json": json.dumps(catalog),
        f"{ROOT}/hooks/hooks.json": HOOKS,
        f"{ROOT}/extra.json": HOOKS,
    }
    if manifest is not None:
        fields = {"name": "kit", "version": "1.0.0", **manifest}
        files[f"{ROOT}/.claude-plugin/plugin.json"] = json.dumps(fields)
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / path).write_text(text)
    return root


@pytest.mark.parametrize("manifest", [None, {}], ids=["entry alone", "with plugin.json"])
@pytest.mark.parametrize("value", [*REFUSED, *OF_THE_ENTRY], ids=json.dumps)
def test_an_entry_with_which_claude_refuses_the_plugin_rejects(
    value: Json, manifest: JsonObject | None, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["claude"].ingest(tree(tmp_path, {"hooks": value}, manifest))
    assert outcome.value.code == "UNSUPPORTED_HOOKS"


@pytest.mark.parametrize("manifest", [None, {}], ids=["entry alone", "with plugin.json"])
@pytest.mark.parametrize("value", READ, ids=json.dumps)
def test_an_entry_with_which_claude_installs_the_plugin_is_read(
    value: Json, manifest: JsonObject | None, tmp_path: Path
) -> None:
    (plugin,) = HOSTS["claude"].ingest(tree(tmp_path, {"hooks": value}, manifest)).plugins
    assert plugin.name == "kit"


def stated(root: Path, origin: str, path: str, extensions: JsonObject) -> Marketplace:
    """An IR by hand for a plugin with one hook file at this path."""
    (root / ROOT / path).parent.mkdir(parents=True, exist_ok=True)
    _ = (root / ROOT / path).write_text(HOOKS)
    plugin = Plugin(
        name="kit",
        source=LocalSource(ROOT),
        version="1.0.0",
        components=(Hooks("guard", path),),
        extensions=extensions,
    )
    return Marketplace(origin=origin, name="tools", plugins=(plugin,))


def refusal(market: Marketplace, target: str, root: Path) -> str:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(market, root)
    return outcome.value.code


def test_no_projection_to_claude_names_a_hook_file_that_claude_refuses(tmp_path: Path) -> None:
    market = stated(tmp_path, "codex", "hooks/guard", {})
    assert refusal(market, "claude", tmp_path) == "UNSUPPORTED_HOOKS"


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("path", ["notes.txt", "parts/x"])
def test_no_host_gets_hooks_from_a_path_that_claude_refuses(
    path: str, target: str, tmp_path: Path
) -> None:
    """Claude refuses `./parts` as it refuses each path without `.json`."""
    market = stated(tmp_path, "claude", "parts/x/a.json", {})
    (plugin,) = market.plugins
    hooks = Hooks("x", path)
    if path == "notes.txt":
        market = stated(tmp_path, "claude", path, {})
    named = replace(market, plugins=(replace(plugin, components=(hooks,)),))
    assert refusal(named, target, tmp_path) == "INVALID_EXTENSION"


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("value", REFUSED, ids=json.dumps)
def test_no_host_gets_a_plugin_with_a_kept_value_that_claude_refuses(
    value: Json, target: str, tmp_path: Path
) -> None:
    for part in ("manifest", "entry"):
        extensions: JsonObject = {"claude": {part: {"hooks": value}}}
        market = stated(tmp_path, "claude", "hooks/hooks.json", extensions)
        assert refusal(market, target, tmp_path) == "INVALID_EXTENSION"


@pytest.mark.parametrize("value", [*REFUSED, *OF_THE_ENTRY], ids=json.dumps)
def test_no_entry_that_claude_refuses_is_written_for_a_plugin_of_another_host(
    value: Json, tmp_path: Path
) -> None:
    """A value of paths alone names no file of the plugin, so the projection removes it."""
    extensions: JsonObject = {"claude": {"entry": {"hooks": value}}}
    market = stated(tmp_path, "codex", "hooks/hooks.json", extensions)
    paths = value if isinstance(value, list) else [value]
    if all(isinstance(path, str) for path in paths):
        written = HOSTS["claude"].project(market, tmp_path)
        assert ("DROPPED", "claude.entry.hooks") in {
            (found.code.value, found.subject) for found in written.findings
        }
        _ = HOSTS["claude"].ingest(Memory(written.files))
    else:
        assert refusal(market, "claude", tmp_path) == "UNSUPPORTED_HOOKS"


def test_what_a_projection_to_claude_writes_is_what_an_ingest_reads(tmp_path: Path) -> None:
    market = stated(tmp_path, "codex", "hooks/guard.json", {})
    written = HOSTS["claude"].project(market, tmp_path).files
    (plugin,) = HOSTS["claude"].ingest(Memory(written)).plugins
    assert [each.path for each in hook_components(plugin)] == ["hooks/guard.json"]


@pytest.mark.parametrize("target", HOSTS)
def test_bindings_of_claude_at_a_path_that_it_refuses_reach_no_host(
    target: str, tmp_path: Path
) -> None:
    market = stated(tmp_path, "claude", "rules.md", {})
    (plugin,) = market.plugins
    hooks = HookBindings("guard", "hooks/guard", (stop("true"),))
    bound = replace(market, plugins=(replace(plugin, components=(hooks,)),))
    assert refusal(bound, target, tmp_path) == "INVALID_EXTENSION"


@pytest.mark.parametrize("target", HOSTS)
def test_a_stored_default_file_keeps_its_own_code(target: str, tmp_path: Path) -> None:
    """Claude loads it beside the component, and the plugin does not say so."""
    market = stated(tmp_path, "claude", "notes.txt", {})
    _ = stated(tmp_path, "claude", "hooks/hooks.json", {})
    assert refusal(market, target, tmp_path) == "STORED_HOOKS"
