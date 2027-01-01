"""The table of tool names in the documentation is the one that the code uses."""

from __future__ import annotations

import re

from support import ROOT

from xchg.agenttools import CLAUDE, COPILOT, EQUIVALENTS, ToolTable
from xchg.ir import Capability

ROW = re.compile(r"^\| `([A-Z_]+)` \| (`[^|]+`) \| (`[^|]+`) \|$", re.MULTILINE)


def cell(table: ToolTable, capability: Capability) -> str:
    """Each tool of the capability, or each name of its one tool."""
    tools = [[f"`{name}`" for name in tool] for tool in table.of(capability)]
    if len(tools) > 1:
        return " and ".join(name for (name,) in tools)
    *names, last = tools[0]
    return f"{', '.join(names)}, or {last}" if names else last


def test_the_documentation_has_the_tables_of_the_code() -> None:
    document = (ROOT / "docs/evaluation.md").read_text()
    (_, section) = document.split("**Names of tools.**")
    rows = ROW.findall(section.split("**Ingest.**")[0])
    assert rows == [(c.value, cell(CLAUDE, c), cell(COPILOT, c)) for c in Capability]


NAMES = re.compile(r"^\| `([a-z]+)` \| (`[^|]+`) \| (`[^|]+`) \| (`[^|]+`|none) \|$", re.MULTILINE)


def listed(names: tuple[str, ...]) -> str:
    return ", ".join(f"`{name}`" for name in names) or "none"


def test_the_documentation_has_the_equivalent_names_of_the_code() -> None:
    document = (ROOT / "docs/evaluation.md").read_text()
    (_, section) = document.split("**Equivalent names.**")
    rows = NAMES.findall(section.split("**Ingest.**")[0])
    assert rows == [
        (row.copilot, listed(row.aliases), listed(row.claude), listed(row.claude_also))
        for row in EQUIVALENTS
    ]
