"""The pages for users say what a conversion does."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.findings import Code
from xchg.hosts import HOSTS

if TYPE_CHECKING:
    from pathlib import Path

README = (ROOT / "README.md").read_text(encoding="utf-8")
CONVERSION = (ROOT / "docs/conversion.md").read_text(encoding="utf-8")
COMPONENTS = {
    "Agents": ("agents/critic.md", "---\nname: critic\ndescription: Find gaps.\n---\nLook.\n"),
    "Hooks": (
        "hooks/hooks.json",
        json.dumps(
            {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}]}}, indent=2
        )
        + "\n",
    ),
    "MCP servers": (".mcp.json", json.dumps({"mcpServers": {"notes": {"command": "notes"}}})),
    "Commands": ("commands/ship.md", "---\ndescription: Ship it.\n---\nShip.\n"),
}


def section(page: str, heading: str) -> str:
    """The text below a heading, up to the next one of its level."""
    _, found, rest = page.partition(f"\n## {heading}\n")
    assert found, f"no heading {heading!r}"
    return rest.partition("\n## ")[0]


def rows(text: str) -> list[list[str]]:
    lines = [line for line in text.splitlines() if line.startswith("| ")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]


def write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")


def test_the_page_has_an_action_for_each_finding_code() -> None:
    _, _, *table = rows(section(CONVERSION, "Decide what to do with a finding"))
    assert sorted(row[0] for row in table) == sorted(f"`{code.value}`" for code in Code)


def test_each_documented_rejection_is_a_code_of_xchg() -> None:
    source = "\n".join(path.read_text("utf-8") for path in (ROOT / "src/xchg").rglob("*.py"))
    named = re.findall(r"`([A-Z_0-9]+)`", section(CONVERSION, "Fix a refused marketplace"))
    assert named
    assert [code for code in named if f'"{code}"' not in source] == []


@pytest.mark.parametrize("target", ["claude", "codex", "copilot", "amp", "pi"])
def test_files_only_in_the_readme_is_what_a_conversion_reports(tmp_path: Path, target: str) -> None:
    header, _, *table = rows(section(README, "What the new host gets"))
    column = [cell.lower() for cell in header].index(target)
    stated = {row[0]: row[column].startswith("Files") for row in table if row[0] in COMPONENTS}
    assert sorted(stated) == sorted(COMPONENTS)

    plugin = {"name": "kit", "version": "1.0.0", "description": "Tools."}
    entry = {"name": "kit", "source": "./plugins/kit", "description": "Tools."}
    catalog = {"name": "workshop", "owner": {"name": "Team"}, "plugins": [entry]}
    write(tmp_path, ".claude-plugin/marketplace.json", json.dumps(catalog))
    write(tmp_path, "plugins/kit/.claude-plugin/plugin.json", json.dumps(plugin))
    for path, text in COMPONENTS.values():
        write(tmp_path, f"plugins/kit/{path}", text)

    projected = HOSTS[target].project(HOSTS["claude"].ingest(tmp_path), tmp_path)
    unregistered = {f.subject for f in projected.findings if f.code is Code.REFERENCE_ONLY}
    assert {name: path in unregistered for name, (path, _) in COMPONENTS.items()} == stated
    lost = {f.subject for f in projected.findings if f.code is Code.DROPPED}
    absent = {row[0]: row[column] == "No" for row in table if row[0] in COMPONENTS}
    assert {name: path in lost for name, (path, _) in COMPONENTS.items()} == absent
