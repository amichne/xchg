"""The tools and the model of an agent file become typed facts, or the ingest rejects by name.

A `tools` line that xchg lost would give the agent every tool, so no form of it may read as absent.
"""

from __future__ import annotations

import pytest
from hiddenkeys import framed, hidden

from xchg import agentfile, agenttools
from xchg.agenttools import CLAUDE, COPILOT
from xchg.ir import (
    Capability,
    EveryTool,
    InheritedModel,
    Model,
    NativeModel,
    NativeTools,
    OnlyTools,
    Tools,
)
from xchg.jsonvalue import Rejected

WHERE = "kit: agents/critic.md"
READ, SEARCH, EDIT, SHELL = Capability
READ_ONLY = OnlyTools((READ, SEARCH))


def claude(*names: str) -> NativeTools:
    return NativeTools("claude", names)


def copilot(*names: str) -> NativeTools:
    return NativeTools("copilot", names)


CLAUDE_READS: dict[str, tuple[str, Tools]] = {
    "no key": ("model: x\n", EveryTool()),
    "a comma string": ("tools: Read, Grep, Glob\n", READ_ONLY),
    "all four": ("tools: Read, Grep, Glob, Edit, Write, Bash\n", OnlyTools(tuple(Capability))),
    "another order": ("tools: Bash,Glob , Grep\n", OnlyTools((SEARCH, SHELL))),
    "a name twice": ("tools: Read, Read\n", OnlyTools((READ,))),
    "a quoted string": ('tools: "Read, Grep, Glob"  # all\n', READ_ONLY),
    "a flow list": ("tools: [Read, Grep, Glob]\n", READ_ONLY),
    "a flow list of strings": ("tools: [\"Read\", 'Grep' , Glob] # all\n", READ_ONLY),
    "a block list": ("tools:\n  - Read\n  # find\n  - 'Grep'\n  - Glob # files\n", READ_ONLY),
    "a block list at the left edge": ("tools:\n- Read\nmodel: x\n", OnlyTools((READ,))),
    "a half of a search": ("tools: Read, Grep\n", claude("Read", "Grep")),
    "a half of an edit": ("tools: Edit\n", claude("Edit")),
    "a name outside the table": ("tools: Read, WebFetch\n", claude("Read", "WebFetch")),
    "another case": ("tools: read\n", claude("read")),
    "an entry for a part of a tool": ("tools: Bash(git push *)\n", claude("Bash(git push *)")),
    "a comma in parentheses": (
        "tools: Agent(worker, researcher), Read\n",
        claude("Agent(worker, researcher)", "Read"),
    ),
    "a comma in parentheses in a block list": (
        "tools:\n  - Agent(worker, researcher)\n",
        claude("Agent(worker, researcher)"),
    ),
    "a server": ("tools: mcp__github__*\n", claude("mcp__github__*")),
}
COPILOT_READS: dict[str, tuple[str, Tools]] = {
    "the aliases": ("tools: [read, search, edit, execute]\n", OnlyTools(tuple(Capability))),
    "strings": ('tools: ["read", "search"]\n', READ_ONLY),
    "a comma string": ("tools: read, search\n", READ_ONLY),
    "any case": ("tools: [Read, SEARCH]\n", READ_ONLY),
    "the shell by other names": ("tools: [shell, Bash]\n", OnlyTools((SHELL,))),
    "one shell": ("tools: [powershell]\n", copilot("powershell")),
    "another alias": ("tools: [read, web]\n", copilot("read", "web")),
    "every tool by name": ('tools: ["*"]\n', copilot("*")),
    "a tool of a server": ("tools: [github/*, a.b/c]\n", copilot("github/*", "a.b/c")),
}
READS = [
    *((CLAUDE, text, value) for text, value in CLAUDE_READS.values()),
    *((COPILOT, text, value) for text, value in COPILOT_READS.values()),
]


@pytest.mark.parametrize(
    ("table", "text", "value"),
    READS,
    ids=[*(f"claude: {n}" for n in CLAUDE_READS), *(f"copilot: {n}" for n in COPILOT_READS)],
)
def test_a_tools_value_has_one_meaning(
    table: agenttools.ToolTable, text: str, value: Tools
) -> None:
    for data in (framed(text), framed(text).replace(b"\n", b"\r\n")):
        assert agenttools.read(data, table, WHERE) == value


UNDECIDED = {
    "no value": "tools:\n",
    "null": "tools: null\n",
    "a tilde": "tools: ~\n",
    "a boolean": "tools: true\n",
    "a number": "tools: [1]\n",
    "an empty string": 'tools: ""\n',
    "a mapping": "tools:\n  Read: true\n",
    "a flow mapping": "tools: {Read: true}\n",
    "a flow list that wraps": "tools: [Read,\n  Grep]\n",
    "a string that wraps": 'tools: "Read,\n  Grep"\n',
    "plain text that wraps": "tools: Read,\n  Grep\n",
    "an item that wraps": "tools:\n  - Read\n    Grep\n",
    "an empty item": "tools: Read,, Grep\n",
    "a last comma": "tools: Read,\n",
    "a list in a list": "tools: [[Read]]\n",
    "an open parenthesis": "tools: Agent(worker\n",
    "a comma in parentheses in a flow list": "tools: [Agent(worker, researcher)]\n",
    "two names in one item": "tools:\n  - Read, Grep\n",
    "an alias": "tools: *all\n",
    "a star": "tools: [*]\n",
    "an anchor": "tools: &a Read\n",
    "a tag": "tools: !!str Read\n",
    "a block scalar": "tools: |\n  Read\n",
    "an escape that JSON has not": 'tools: "\\x52ead"\n',
    "a line break in a name": 'tools: ["Read\\nGrep"]\n',
    "the key twice": "tools: Read\ntools: Bash\n",
    "items at two depths": "tools:\n  - Read\n    - Grep\n",
    "a list with a line below it": "tools: [Read]\n  - Grep\n",
}


@pytest.mark.parametrize("table", [CLAUDE, COPILOT], ids=["claude", "copilot"])
@pytest.mark.parametrize("text", UNDECIDED.values(), ids=UNDECIDED)
def test_a_tools_value_that_is_unclear_rejects(text: str, table: agenttools.ToolTable) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = agenttools.read(framed(text), table, WHERE)
    assert outcome.value.code == "UNDECIDABLE_TOOLS"
    assert outcome.value.message.startswith(WHERE + ": ")


def test_an_agent_without_a_tool_rejects() -> None:
    """Copilot documents it as an agent without tools. The IR has no such case, and EVERY is false."""
    with pytest.raises(Rejected) as outcome:
        _ = agenttools.read(framed("tools: []\n"), COPILOT, WHERE)
    assert outcome.value.code == "EMPTY_TOOLS"
    assert outcome.value.message.startswith(WHERE + ": ")


MODELS: dict[str, tuple[str, Model]] = {
    "no key": ("tools: Read\n", InheritedModel()),
    "inherit": ("model: inherit # c\n", InheritedModel()),
    "inherit as a string": ("model: 'inherit'\n", InheritedModel()),
    "an alias": ("model: sonnet\n", NativeModel("claude", "sonnet")),
    "a full name": ("model: claude-opus-4-7[1m]\n", NativeModel("claude", "claude-opus-4-7[1m]")),
    "a display name": ("model: GPT-5.4 (copilot)\n", NativeModel("claude", "GPT-5.4 (copilot)")),
    "a string": ('model: "a: b"\n', NativeModel("claude", "a: b")),
}


@pytest.mark.parametrize(("text", "value"), MODELS.values(), ids=MODELS)
def test_a_model_value_has_one_meaning(text: str, value: Model) -> None:
    assert agentfile.model(framed(text), "claude", WHERE) == value


UNDECIDED_MODELS = {
    "no value": "model:\n",
    "null": "model: null\n",
    "a number": "model: 5\n",
    "an empty string": "model: ''\n",
    "a list": "model: [a, b]\n",
    "a list with one name": "model:\n  - a\n",
    "a string that wraps": "model: 'a\n  b'\n",
    "text that wraps": "model: a\n  b\n",
    "an alias of an anchor": "model: *a\n",
    "the key twice": "model: a\nmodel: b\n",
}


@pytest.mark.parametrize("text", UNDECIDED_MODELS.values(), ids=UNDECIDED_MODELS)
def test_a_model_value_that_is_unclear_rejects(text: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = agentfile.model(framed(text), "claude", WHERE)
    assert outcome.value.code == "UNDECIDABLE_MODEL"


@pytest.mark.parametrize("data", hidden("tools").values(), ids=hidden("tools"))
def test_a_tools_key_that_a_host_could_find_is_never_lost(data: bytes) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = agenttools.read(data, CLAUDE, WHERE)
    assert outcome.value.code == "UNDECIDABLE_TOOLS"


@pytest.mark.parametrize("data", hidden("model").values(), ids=hidden("model"))
def test_a_model_key_that_a_host_could_find_is_never_lost(data: bytes) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = agentfile.model(data, "claude", WHERE)
    assert outcome.value.code == "UNDECIDABLE_MODEL"


@pytest.mark.parametrize(
    "data",
    [b"Body.\n", b"---\nname: x\n", b"---\n<<: *base\n---\n", framed('description: "a\n  b"\n')],
)
def test_a_file_without_the_keys_has_every_tool_and_no_model(data: bytes) -> None:
    assert agenttools.read(data, CLAUDE, WHERE) == EveryTool()
    assert agentfile.model(data, "claude", WHERE) == InheritedModel()


LONG = {
    "a name": "tools: Read{}Grep\n",
    "a comment": "tools: Read{}# c\n",
    "a string": "tools: 'Read{}Grep'\n",
    "an item in brackets": "tools: [Read{}Grep, a]\n",
}


@pytest.mark.parametrize("text", LONG.values(), ids=LONG)
def test_a_long_run_of_spaces_is_read_in_linear_time(text: str) -> None:
    """It states no time limit. With a quadratic pattern, the suite does not end in its usual time."""
    run = " " * 200_000
    value = agenttools.read(framed(text.format(run)), CLAUDE, WHERE)
    others = ("a",) if ", a" in text else ()
    assert value == (OnlyTools((READ,)) if "#" in text else claude(f"Read{run}Grep", *others))
