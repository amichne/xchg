"""Which hooks Claude loads for a plugin without a `plugin.json`, whose catalog entry is its manifest.

The inline hooks of such an entry replace `hooks/hooks.json`, and the entry cannot name another hook
file. docs/evaluation.md has the measurement with Claude Code 2.1.358.
"""

from __future__ import annotations

import json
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
    Plugin,
)
from xchg.jsonvalue import dumps
from xchg.normal import check
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.findings import Finding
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


def test_an_entry_says_nothing_between_two_other_hosts(tmp_path: Path) -> None:
    source = composed(tmp_path, {"hooks": event("Stop")}, origin="codex", stored=(FILE,))
    assert about(HOSTS["pi"].project(source, tmp_path).findings, FILE) == []
