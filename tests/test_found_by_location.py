"""A host may register a stored file only because of where the file is in the plugin.

Each pair below is a target host and a component kind that its ingest finds by location. The
origin stores the file and does not register it; the target registers it after a projection.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from xchg import ir
from xchg.hosts import HOSTS
from xchg.paths import Memory

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from xchg.hosts.base import Projection
    from xchg.jsonvalue import Json

type Origin = Callable[[Path, str], ir.Marketplace]
"""Builds the smallest marketplace whose plugin `kit` stores one file and does not register it."""

SKILL = "---\nname: stored\ndescription: Stored.\n---\n"
SILENT = pytest.mark.xfail(strict=True, reason="projection does not report this activation yet")


def write(root: Path, name: str, value: Json) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(value if isinstance(value, str) else json.dumps(value))


def codex(root: Path, stored: str) -> ir.Marketplace:
    """A Codex plugin that registers nothing."""
    source: Json = {"source": "local", "path": "./.agents/plugins/kit"}
    write(
        root,
        ".agents/plugins/marketplace.json",
        {"name": "tools", "plugins": [{"name": "kit", "source": source}]},
    )
    write(root, ".agents/plugins/kit/.codex-plugin/plugin.json", {"name": "kit"})
    write(root, f".agents/plugins/kit/{stored}", SKILL)
    return HOSTS["codex"].ingest(root)


def pi(root: Path, stored: str) -> ir.Marketplace:
    """A Pi plugin that registers one skill by its path, so a target scans that directory."""
    write(
        root,
        ".pi/tools/marketplace.json",
        {"name": "tools", "plugins": [{"name": "kit", "path": "kit"}]},
    )
    write(root, ".pi/tools/package.json", {"name": "tools-pi"})
    resources: Json = {"skills": ["./skills/used"], "prompts": [], "extensions": []}
    write(
        root,
        ".pi/tools/kit/package.json",
        {"name": "tools-pi-kit", "version": "1.0.0", "pi": resources},
    )
    write(root, ".pi/tools/kit/skills/used/SKILL.md", SKILL)
    write(root, f".pi/tools/kit/{stored}", SKILL)
    return HOSTS["pi"].ingest(root)


def claude(root: Path, stored: str) -> ir.Marketplace:
    """A Claude plugin with one more agent, so that Copilot registers an agents directory."""
    write(
        root,
        ".claude-plugin/marketplace.json",
        {
            "name": "tools",
            "owner": {"name": "Tools"},
            "plugins": [{"name": "kit", "source": "./plugins/kit"}],
        },
    )
    write(root, "plugins/kit/.claude-plugin/plugin.json", {"name": "kit"})
    write(root, "plugins/kit/agents/used.md", SKILL)
    write(root, f"plugins/kit/{stored}", SKILL)
    return HOSTS["claude"].ingest(root)


def composed(root: Path, stored: str) -> ir.Marketplace:
    """A composed plugin that registers one agent and stores a file beside it."""
    write(root, "source/agent.md", SKILL)
    plugin = ir.Plugin(
        "kit",
        ir.ComposedSource(),
        components=(ir.Agent("used", "agents/used.md", "source/agent.md"),),
        files=(ir.FileRef(stored, "source/agent.md"),),
    )
    return ir.Marketplace("claude", "tools", (plugin,))


def activated(target: str, market: ir.Marketplace, projection: Projection) -> set[tuple[str, str]]:
    """The kind and path of each component that only the target's own ingest registers."""
    known = {(c.kind, c.path) for plugin in market.plugins for c in plugin.components}
    return {
        (component.kind.value, component.path)
        for plugin in HOSTS[target].ingest(Memory(projection.files)).plugins
        for component in plugin.components
        if (component.kind, component.path) not in known
    }


PAIRS: list[tuple[str, Origin, str, str, str]] = [
    ("claude", codex, "skills/stored/SKILL.md", "SKILL", "skills/stored"),
    ("claude", codex, "agents/stored.md", "AGENT", "agents/stored.md"),
    ("claude", codex, "commands/deep/stored.md", "COMMAND", "commands/deep/stored.md"),
    ("claude", codex, "hooks/hooks.json", "HOOKS", "hooks/hooks.json"),
    ("claude", codex, ".mcp.json", "MCP", ".mcp.json"),
    ("codex", pi, "skills/stored/SKILL.md", "SKILL", "skills/stored"),
    ("copilot", pi, "skills/stored/SKILL.md", "SKILL", "skills/stored"),
    ("copilot", composed, "agents/stored.md", "AGENT", "agents/stored.md"),
]


def _ids(value: object) -> str:
    return value if isinstance(value, str) else getattr(value, "__name__", str(value))


@pytest.mark.parametrize(("target", "origin", "stored", "kind", "path"), PAIRS, ids=_ids)
def test_the_target_registers_a_file_that_the_origin_only_stores(  # noqa: PLR0913
    target: str, origin: Origin, stored: str, kind: str, path: str, tmp_path: Path
) -> None:
    market = origin(tmp_path, stored)
    projection = HOSTS[target].project(market, tmp_path)
    assert activated(target, market, projection) == {(kind, path)}


@pytest.mark.parametrize(
    ("target", "origin", "stored", "kind", "path"),
    [pytest.param(*pair, marks=() if pair[3] == "SKILL" else SILENT) for pair in PAIRS],
    ids=_ids,
)
def test_a_finding_names_the_file_that_only_the_target_registers(  # noqa: PLR0913
    target: str, origin: Origin, stored: str, kind: str, path: str, tmp_path: Path
) -> None:
    findings = HOSTS[target].project(origin(tmp_path, stored), tmp_path).findings
    subject = path if kind == "SKILL" else f"{kind} {path}"
    assert [(f.plugin, f.code.value) for f in findings if f.subject == subject] == [
        ("kit", "DERIVED")
    ]


def test_a_claude_tree_leaves_no_agent_for_copilot_to_find(tmp_path: Path) -> None:
    """Claude registers every agent that Copilot could find, so only an IR file reaches that."""
    market = claude(tmp_path, "agents/stored.md")
    assert activated("copilot", market, HOSTS["copilot"].project(market, tmp_path)) == set()


@pytest.mark.parametrize("target", ["codex", "copilot", "amp", "pi"])
@pytest.mark.parametrize(
    "stored", ["agents/stored.md", "commands/stored.md", "hooks/hooks.json", ".mcp.json"]
)
def test_other_targets_leave_a_stored_file_unregistered(
    stored: str, target: str, tmp_path: Path
) -> None:
    market = pi(tmp_path, stored)
    assert activated(target, market, HOSTS[target].project(market, tmp_path)) == set()
