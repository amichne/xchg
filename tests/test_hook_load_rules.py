"""No target gets or silently loses a hook for which the IR says other things than its origin does."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from test_project_hooks import document, kit

from xchg import ir
from xchg.hosts import HOSTS
from xchg.hosts.base import hook_paths
from xchg.jsonvalue import Rejected
from xchg.nativehooks import HookHost

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject

CLAUDE, CODEX, COPILOT = HookHost
DEFAULT = "hooks/hooks.json"
AGENT_PLUGINS = "https://agent-plugins.org/schemas/{}/plugin.schema.json"


def plugin(
    root: Path, origin: HookHost, path: str, extension: JsonObject, *components: str
) -> ir.Marketplace:
    """An IR by hand of a plugin with a hook file, and with components that may contradict it."""
    source = kit(root, origin, {path: document(origin, "x")})
    hooks = tuple(ir.Hooks(f"h{at}", each) for at, each in enumerate(components))
    (each,) = source.plugins
    each = replace(each, components=hooks, extensions={origin.value: extension})
    return ir.decode(ir.encode(replace(source, plugins=(each,))))


def refused(source: ir.Marketplace, target: str, root: Path) -> str:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(source, root)
    return outcome.value.code


@pytest.mark.parametrize("target", ["codex", "copilot", "amp", "pi"])
def test_a_file_that_a_claude_entry_cannot_name_rejects(target: str, tmp_path: Path) -> None:
    """Without a `plugin.json`, Claude loads a hook file only from the default place."""
    source = plugin(tmp_path, CLAUDE, "h.json", {"manifestless": True}, "h.json")
    assert refused(source, target, tmp_path) == "INVALID_EXTENSION"


@pytest.mark.parametrize("target", ["codex", "copilot", "amp", "pi"])
def test_a_file_that_the_inline_hooks_of_an_entry_replace_rejects(
    target: str, tmp_path: Path
) -> None:
    extension: JsonObject = {
        "manifestless": True,
        "entry": {"hooks": document(CLAUDE, "inline")["hooks"]},
    }
    source = plugin(tmp_path, CLAUDE, DEFAULT, extension, DEFAULT)
    assert refused(source, target, tmp_path) == "INVALID_EXTENSION"


@pytest.mark.parametrize("target", ["claude", "codex", "amp", "pi"])
def test_a_default_file_of_copilot_beside_the_name_of_an_absent_one_rejects(
    target: str, tmp_path: Path
) -> None:
    """Copilot runs the hooks of the default file, and no component says so."""
    source = plugin(tmp_path, COPILOT, "hooks.json", {"manifest": {"hooks": "./absent.json"}})
    assert refused(source, target, tmp_path) == "INVALID_EXTENSION"


@pytest.mark.parametrize("target", ["claude", "codex", "amp", "pi"])
def test_a_portable_hook_file_of_copilot_rejects(target: str, tmp_path: Path) -> None:
    """Copilot loads it in a form that xchg does not model."""
    extension: JsonObject = {"manifest": {"$schema": AGENT_PLUGINS.format("1.1.0")}}
    source = plugin(tmp_path, COPILOT, "hooks.json", extension)
    assert refused(source, target, tmp_path) == "UNSUPPORTED_HOOKS"


@pytest.mark.parametrize("target", ["claude", "codex", "amp", "pi"])
def test_a_second_hook_component_of_copilot_rejects(target: str, tmp_path: Path) -> None:
    source = kit(tmp_path, COPILOT, dict.fromkeys(("a.json", "b.json"), document(COPILOT, "x")))
    hooks = tuple(ir.Hooks(path, path) for path in ("a.json", "b.json"))
    source = replace(source, plugins=(replace(source.plugins[0], components=hooks),))
    assert refused(source, target, tmp_path) == "INVALID_SHAPE"


@pytest.mark.parametrize("target", ["claude", "codex", "amp", "pi"])
def test_a_file_that_an_agent_plugin_of_copilot_cannot_name_rejects(
    target: str, tmp_path: Path
) -> None:
    extension: JsonObject = {"manifest": {"$schema": AGENT_PLUGINS.format("1.0.0")}}
    source = plugin(tmp_path, COPILOT, "h.json", extension, "h.json")
    assert refused(source, target, tmp_path) == "UNSUPPORTED_MANIFEST"


NAMED = [(CLAUDE, "./h.json"), (COPILOT, "./h.json"), (CODEX, "./h.json"), (CODEX, ["./h.json"])]


@pytest.mark.parametrize(
    ("origin", "value", "target"),
    [(*named, target) for named in NAMED for target in HOSTS if target != named[0]],
)
def test_a_named_file_without_a_component_rejects(
    origin: HookHost, value: Json, target: str, tmp_path: Path
) -> None:
    """The origin runs its hooks. An ingest makes a component of each such path."""
    source = plugin(tmp_path, origin, "h.json", {"manifest": {"hooks": value}})
    assert refused(source, target, tmp_path) == "INVALID_EXTENSION"


@pytest.mark.parametrize("target", ["codex", "copilot", "amp", "pi"])
def test_a_second_file_that_claude_loads_rejects_without_a_component(
    target: str, tmp_path: Path
) -> None:
    extension: JsonObject = {"manifest": {"hooks": "./h.json"}}
    source = plugin(tmp_path, CLAUDE, "h.json", extension, DEFAULT)
    (each,) = source.plugins
    assert isinstance(each.source, ir.LocalSource)
    default = tmp_path / each.source.path / DEFAULT
    default.parent.mkdir(exist_ok=True)
    _ = default.write_text(json.dumps(document(CLAUDE, "x")))
    assert refused(source, target, tmp_path) == "INVALID_EXTENSION"


@pytest.mark.parametrize("target", ["claude", "codex", "amp", "pi"])
def test_a_default_file_of_copilot_beside_an_unsafe_path_rejects(
    target: str, tmp_path: Path
) -> None:
    """No run shows that the value replaces the default file."""
    source = plugin(tmp_path, COPILOT, "hooks.json", {"manifest": {"hooks": "../x.json"}})
    assert refused(source, target, tmp_path) == "UNSAFE_PATH"


@pytest.mark.parametrize("target", ["claude", "codex", "amp", "pi"])
def test_a_manifest_that_copilot_reads_first_rejects(target: str, tmp_path: Path) -> None:
    source = plugin(tmp_path, COPILOT, "h.json", {})
    (each,) = source.plugins
    assert isinstance(each.source, ir.LocalSource)
    first = tmp_path / each.source.path / ".plugin" / "plugin.json"
    first.parent.mkdir()
    _ = first.write_text('{"name": "kit", "hooks": "./h.json"}')
    assert refused(source, target, tmp_path) == "UNSUPPORTED_MANIFEST"


@pytest.mark.parametrize("value", ["../x.json", {"Stop": []}])
def test_a_value_of_copilot_that_names_no_file_is_only_lost(value: Json, tmp_path: Path) -> None:
    source = plugin(tmp_path, COPILOT, "h.json", {"manifest": {"hooks": value}})
    found = HOSTS["codex"].project(source, tmp_path)
    assert "copilot.manifest.hooks" in {each.subject for each in found.findings}


@pytest.mark.parametrize("origin", HookHost)
@pytest.mark.parametrize("target", ["claude", "codex", "copilot", "amp", "pi"])
@pytest.mark.parametrize("path", [DEFAULT, "h.json"])
def test_a_file_that_the_origin_loads_goes_to_each_host(
    origin: HookHost, target: str, path: str, tmp_path: Path
) -> None:
    source = kit(tmp_path, origin, {path: document(origin, "x")}, path)
    assert hook_paths(source.plugins[0]) == {path}
    assert HOSTS[target].project(source, tmp_path).files
