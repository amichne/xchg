"""The table of tool names in the documentation is the one that the code uses."""

from __future__ import annotations

import re

from support import ROOT

from xchg.agenttools import CLAUDE, COPILOT, ToolTable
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
