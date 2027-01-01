"""Which hooks Claude loads for a plugin without a `plugin.json`, whose catalog entry is its manifest.

The inline hooks of such an entry replace `hooks/hooks.json`, and the entry cannot name another hook
file. docs/evaluation.md has the measurement with Claude Code 2.1.358.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.ir import (
    Agent,
    ComposedSource,
    EveryTool,
    FileRef,
    Hooks,
    InheritedModel,
    Marketplace,
    Mcp,
    Plugin,
)
from xchg.jsonvalue import Rejected, dumps
from xchg.normal import check
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.findings import Finding
    from xchg.hosts.base import Projection
    from xchg.jsonvalue import Json, JsonObject

FILE = "hooks/hooks.json"
KEPT = "kept/hooks.json"
MANIFEST = ".claude-plugin/plugin.json"
SCRIPT = "---\nname: critic\ndescription: Look.\n---\nFind it.\n"
PLACES = {
    "claude": "plugins/kit",
    "codex": ".agents/plugins/kit",
    "copilot": ".github/plugin/kit",
    "amp": ".amp/plugins/kit",
    "pi": ".pi/tools/kit",
}
RUN = ["codex", "copilot", "amp", "pi"]


def event(name: str) -> JsonObject:
    return {name: [{"hooks": [{"type": "command", "command": f"echo {name}"}]}]}


def native(root: Path, entry: JsonObject, manifest: JsonObject | None = None) -> Marketplace:
    """A local Claude plugin that has `SessionStart` in `hooks/hooks.json`."""
    fields: JsonObject = {"name": "kit", "source": "./plugins/kit", "description": "Kit.", **entry}
    files: dict[str, Json] = {
        ".claude-plugin/marketplace.json": {
            "name": "tools",
            "owner": {"name": "Tools"},
            "plugins": [fields],
        },
        f"plugins/kit/{FILE}": {"hooks": event("SessionStart")},
    }
    if manifest is not None:
        files[f"plugins/kit/{MANIFEST}"] = manifest
    for name, value in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / name).write_bytes(dumps(value))
    return HOSTS["claude"].ingest(root)


def hook_paths(market: Marketplace) -> list[str]:
    return [hooks.path for hooks in market.plugins[0].of(Hooks)]


def about(findings: tuple[Finding, ...], subject: str) -> list[tuple[Code, str]]:
    return [(f.code, f.detail) for f in findings if f.subject == subject]


@pytest.mark.parametrize(
    ("entry", "manifest", "loaded"),
    [
        ({}, None, [FILE]),
        ({"hooks": {}}, None, [FILE]),
        ({"hooks": "./kept/hooks.json"}, None, [FILE]),
        ({"hooks": [event("Stop")]}, None, [FILE]),
        ({"hooks": event("Stop")}, None, []),
        ({"hooks": {"Stop": []}}, None, []),
        ({"hooks": event("Stop"), "strict": False}, None, []),
        ({"hooks": event("Stop")}, {"name": "kit"}, [FILE]),
    ],
    ids=["none", "empty", "path", "list", "inline", "no matcher", "not strict", "plugin.json"],
)
def test_ingest_takes_the_hook_file_that_claude_loads(
    entry: JsonObject, manifest: JsonObject | None, loaded: list[str], tmp_path: Path
) -> None:
    assert hook_paths(native(tmp_path, entry, manifest)) == loaded


HIDDEN = (
    "The inline hooks of the catalog entry replace this file on Claude, which has no plugin.json for "
    "the plugin, so Claude does not load it, and xchg carries it as a file"
)
ELSEWHERE = {
    "claude": "",
    "codex": (
        "; the documentation of codex says that it loads this file by default when the manifest has "
        "no 'hooks', so codex can run what Claude does not"
    ),
    "copilot": (
        "; the documentation of copilot names this path as a place of hooks, so copilot can run "
        "what Claude does not"
    ),
    "amp": "",
    "pi": "",
}


@pytest.mark.parametrize("target", PLACES)
def test_each_projection_carries_a_hidden_file_and_reports_it(target: str, tmp_path: Path) -> None:
    source = native(tmp_path, {"hooks": event("Stop")})
    projection = HOSTS[target].project(source, tmp_path)
    data = (tmp_path / "plugins/kit" / FILE).read_bytes()
    assert projection.files[f"{PLACES[target]}/{FILE}"].data == data
    assert about(projection.findings, FILE) == [(Code.REFERENCE_ONLY, HIDDEN + ELSEWHERE[target])]
    assert hook_paths(HOSTS[target].ingest(Memory(projection.files))) == []


@pytest.mark.parametrize(
    ("target", "manifest"), [("codex", ".codex-plugin/plugin.json"), ("copilot", "plugin.json")]
)
def test_no_manifest_names_a_hidden_file(target: str, manifest: str, tmp_path: Path) -> None:
    source = native(tmp_path, {"hooks": event("Stop")})
    files = HOSTS[target].project(source, tmp_path).files
    assert "hooks" not in json.loads(files[f"{PLACES[target]}/{manifest}"].data)


def test_check_reports_a_hidden_file(tmp_path: Path) -> None:
    _ = native(tmp_path, {"hooks": event("Stop")})
    findings = check(HOSTS["claude"], tmp_path).findings
    assert about(findings, FILE) == [(Code.REFERENCE_ONLY, HIDDEN)]


@pytest.mark.parametrize("target", PLACES)
def test_a_file_that_claude_loads_is_not_reported_as_hidden(target: str, tmp_path: Path) -> None:
    source = native(tmp_path, {"hooks": event("Stop")}, {"name": "kit"})
    findings = HOSTS[target].project(source, tmp_path).findings
    assert not any("replace this file" in f.detail for f in findings)


@pytest.mark.parametrize("target", RUN)
@pytest.mark.parametrize("manifest", [None, {"name": "kit"}], ids=["alone", "plugin.json"])
def test_the_lost_inline_hooks_are_named(
    manifest: JsonObject | None, target: str, tmp_path: Path
) -> None:
    source = native(tmp_path, {"hooks": {**event("Stop"), **event("PreToolUse")}}, manifest)
    findings = HOSTS[target].project(source, tmp_path).findings
    assert about(findings, "claude.entry.hooks") == [
        (
            Code.DROPPED,
            f"Claude runs these inline hooks, for PreToolUse, Stop, and they do not run on "
            f"{target}: no {target} field holds this claude value",
        )
    ]


@pytest.mark.parametrize("hooks", [{}, "./kept/hooks.json", [event("Stop")]])
def test_a_value_that_runs_nothing_has_the_plain_finding(hooks: Json, tmp_path: Path) -> None:
    source = native(tmp_path, {"hooks": hooks})
    findings = HOSTS["codex"].project(source, tmp_path).findings
    assert about(findings, "claude.entry.hooks") == [
        (Code.DROPPED, "No codex field holds this claude value")
    ]


def composed(
    root: Path, entry: JsonObject, *hooks: str, origin: str = "claude", stored: tuple[str, ...] = ()
) -> Marketplace:
    """A plugin whose entry is its manifest. Each component has the same hook."""
    (root / "source").mkdir(exist_ok=True)
    _ = (root / "source/critic.md").write_text(SCRIPT)
    _ = (root / "source/after.json").write_bytes(dumps({"hooks": event("PostToolUse")}))
    _ = (root / "source/start.json").write_bytes(dumps({"hooks": event("SessionStart")}))
    _ = (root / "source/plugin.json").write_bytes(dumps({"name": "kit"}))
    agent = Agent(
        "critic",
        "agents/critic.md",
        "source/critic.md",
        description="Look.",
        tools=EveryTool(),
        model=InheritedModel(),
        skills=(),
    )
    sources = {FILE: "source/start.json", MANIFEST: "source/plugin.json"}
    plugin = Plugin(
        "kit",
        ComposedSource(),
        components=(agent, *(Hooks(f"h{i}", p, "source/after.json") for i, p in enumerate(hooks))),
        files=tuple(FileRef(path, sources[path]) for path in stored),
        extensions={"claude": {"manifestless": True, "entry": entry}},
    )
    return Marketplace(origin, "tools", (plugin,))


def claude(source: Marketplace, root: Path) -> Projection:
    return HOSTS["claude"].project(source, root)


def entry_of(projection: Projection) -> JsonObject:
    return json.loads(projection.files[".claude-plugin/marketplace.json"].data)["plugins"][0]


REFUSED = (
    f"Claude does not load {KEPT}: the entry of this plugin is its manifest, and Claude Code 2.1.358 "
    "refuses the path of a hook file there"
)
REPLACED = (
    "Claude does not load {0}: the entry of this plugin is its manifest, and its inline hooks "
    "replace every hook file"
)


@pytest.mark.parametrize("stored", [(), (FILE,)])
def test_the_inline_hooks_of_an_entry_stay_and_the_component_is_reported(
    stored: tuple[str, ...], tmp_path: Path
) -> None:
    """A path in the entry would lose `Stop`, and Claude would then load the stored file."""
    projection = claude(composed(tmp_path, {"hooks": event("Stop")}, KEPT, stored=stored), tmp_path)
    assert entry_of(projection)["hooks"] == event("Stop")
    assert about(projection.findings, KEPT) == [(Code.REFERENCE_ONLY, REPLACED.format(KEPT))]
    assert about(projection.findings, f"HOOKS {FILE}") == []
    assert about(projection.findings, FILE) == [(Code.REFERENCE_ONLY, HIDDEN) for _ in stored]
    assert hook_paths(HOSTS["claude"].ingest(Memory(projection.files))) == []


def test_an_entry_without_hooks_does_not_get_a_path(tmp_path: Path) -> None:
    projection = claude(composed(tmp_path, {}, KEPT, stored=(FILE,)), tmp_path)
    assert "hooks" not in entry_of(projection)
    assert about(projection.findings, KEPT) == [(Code.REFERENCE_ONLY, REFUSED)]
    assert [code for code, _ in about(projection.findings, f"HOOKS {FILE}")] == [Code.DERIVED]


def test_a_component_at_the_default_path_is_reported_when_the_entry_hides_it(
    tmp_path: Path,
) -> None:
    projection = claude(composed(tmp_path, {"hooks": event("Stop")}, FILE), tmp_path)
    assert about(projection.findings, FILE) == [(Code.REFERENCE_ONLY, REPLACED.format(FILE))]


def test_each_file_of_a_hidden_merged_document_is_reported(tmp_path: Path) -> None:
    source = composed(tmp_path, {"hooks": event("Stop")}, KEPT, "more/hooks.json")
    projection = claude(source, tmp_path)
    for path in (KEPT, "more/hooks.json"):
        assert about(projection.findings, path) == [(Code.REFERENCE_ONLY, REPLACED.format(FILE))]


def test_the_path_of_a_server_file_still_goes_to_the_entry(tmp_path: Path) -> None:
    """Claude takes that path without a `plugin.json`, unlike the one of a hook file."""
    source = composed(tmp_path, {"hooks": event("Stop")})
    (plugin,) = source.plugins
    _ = (tmp_path / "source/mcp.json").write_bytes(dumps({"mcpServers": {}}))
    servers = Mcp("mcp", "kept/mcp.json", "source/mcp.json")
    source = replace(source, plugins=(replace(plugin, components=(*plugin.components, servers)),))
    entry = entry_of(claude(source, tmp_path))
    assert (entry["hooks"], entry["mcpServers"]) == (event("Stop"), "./kept/mcp.json")


@pytest.mark.parametrize("hooks", [(FILE,), (KEPT, "more/hooks.json")])
def test_a_document_that_claude_loads_is_not_reported(
    hooks: tuple[str, ...], tmp_path: Path
) -> None:
    projection = claude(composed(tmp_path, {}, *hooks), tmp_path)
    assert not any(f.code is Code.REFERENCE_ONLY for f in projection.findings)
    assert hook_paths(HOSTS["claude"].ingest(Memory(projection.files))) == [FILE]


def test_an_entry_says_nothing_between_two_other_hosts(tmp_path: Path) -> None:
    source = composed(tmp_path, {"hooks": event("Stop")}, origin="codex", stored=(FILE,))
    assert about(HOSTS["pi"].project(source, tmp_path).findings, FILE) == []


@pytest.mark.parametrize("entry", [{}, {"hooks": event("Stop")}], ids=["no hooks", "inline"])
def test_a_stored_plugin_json_rejects_when_the_entry_is_the_manifest(
    entry: JsonObject, tmp_path: Path
) -> None:
    """Only the directory of the origin is left out of a projection, so this file got through."""
    source = composed(tmp_path, entry, origin="codex", stored=(FILE, MANIFEST))
    with pytest.raises(Rejected) as outcome:
        _ = claude(source, tmp_path)
    assert outcome.value.code == "OUTPUT_CONFLICT"
    assert outcome.value.message == (
        "kit: the IR says that the catalog entry is the manifest on Claude, but the plugin stores "
        ".claude-plugin/plugin.json, which would change what Claude loads"
    )
