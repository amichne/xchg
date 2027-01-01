"""The tools and the model of an agent file become typed facts, or the ingest rejects by name.

A `tools` line that xchg lost would give the agent every tool, so no form of it may read as absent.
"""

from __future__ import annotations

import pytest
from hiddenkeys import framed, hidden

from xchg import agentfile, agenttools
from xchg.agenttools import CLAUDE, COPILOT, EQUIVALENTS, Added
from xchg.ir import (
    Capability,
    EveryTool,
    InheritedModel,
    Model,
    NativeModel,
    NativeTools,
    NoTool,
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
    "every tool by name": ('tools: ["*"]\n', EveryTool()),
    "every tool by name among others": ('tools: ["*", read]\n', copilot("*", "read")),
    "no tool": ("tools: []\n", NoTool()),
    "no tool, with spaces": ("tools: [ ] # none\n", NoTool()),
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


def test_an_empty_list_without_a_documented_meaning_rejects() -> None:
    """Copilot documents it as an agent without tools. The page of Claude does not name it."""
    with pytest.raises(Rejected) as outcome:
        _ = agenttools.read(framed("tools: []\n"), CLAUDE, WHERE)
    assert outcome.value.code == "EMPTY_TOOLS"
    assert outcome.value.message.startswith(WHERE + ": ")


DENIALS: dict[str, tuple[str, str, Tools]] = {
    "one of two": ("Read, Bash", "Bash", OnlyTools((READ,))),
    "a tool that is not listed": ("Read", "Bash", OnlyTools((READ,))),
    "a part of a search": ("Read, Grep, Glob", "[Glob]", claude("Read", "Grep")),
    "a name of the host": ("Read, WebFetch", "WebFetch", OnlyTools((READ,))),
    "a block list": ("Read, Bash", "\n  - Bash", OnlyTools((READ,))),
    "a specifier": ("Read, Bash", "Bash(git push *)", OnlyTools((READ,))),
    "a listed specifier": ("Read, Bash(git log *)", "Bash", OnlyTools((READ,))),
    "the old name of a tool": ("Read, Agent(a, b)", "Task", OnlyTools((READ,))),
    "a server": ("Read, mcp__x__a, mcp__x, mcp__xy", "mcp__x", claude("Read", "mcp__xy")),
    "a server with a star": ("mcp__x__*, mcp__y__*", "mcp__x__*", claude("mcp__y__*")),
    "every server": ("Read, mcp__x__a", "mcp__*", OnlyTools((READ,))),
    "one tool of a listed server": ("mcp__x__*", "mcp__x__a", claude("mcp__x__*")),
    "another case": ("Read, Bash", "bash", OnlyTools((READ, SHELL))),
    "no name": ("Read, Bash", "[]", OnlyTools((READ, SHELL))),
    "each tool": ("Read, Bash", "Bash, Read", NoTool()),
}


@pytest.mark.parametrize(("listed", "denied", "value"), DENIALS.values(), ids=DENIALS)
def test_a_denied_tool_is_not_in_the_list(listed: str, denied: str, value: Tools) -> None:
    for text in (
        f"tools: {listed}\ndisallowedTools: {denied}\n",
        f"disallowedTools: {denied}\ntools: {listed}\n",
    ):
        assert agenttools.read(framed(text), CLAUDE, WHERE) == value


@pytest.mark.parametrize("denied", ["", "null", "{a: b}", "Read,", "[Bash,\n  Read]"])
def test_an_unclear_denial_beside_a_list_rejects(denied: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = agenttools.read(
            framed(f"tools: Read, Bash\ndisallowedTools: {denied}\n"), CLAUDE, WHERE
        )
    assert outcome.value.code == "UNDECIDABLE_TOOLS"


@pytest.mark.parametrize("denied", ["Bash", "", "{a: b}"])
def test_a_denial_without_a_list_leaves_every_tool(denied: str) -> None:
    """The IR has no value for it, and a projection reports the key."""
    data = framed(f"disallowedTools: {denied}\n")
    assert agenttools.read(data, CLAUDE, WHERE) == EveryTool()


def test_copilot_has_no_key_that_denies() -> None:
    data = framed("tools: [read, execute]\ndisallowedTools: execute\n")
    assert agenttools.read(data, COPILOT, WHERE) == OnlyTools((READ, SHELL))


TRANSLATIONS: dict[str, tuple[NativeTools, agenttools.ToolTable, tuple[Tools, tuple[str, ...]]]] = {
    "a half of a search": (claude("Grep"), COPILOT, (OnlyTools((SEARCH,)), ())),
    "the web": (
        claude("Read", "WebFetch", "WebSearch"),
        COPILOT,
        (copilot("read", "web"), ()),
    ),
    "a name without an equivalent": (
        claude("Read", "Skill", "mcp__docs__*", "Skill"),
        COPILOT,
        (OnlyTools((READ,)), ("Skill", "mcp__docs__*")),
    ),
    "a part of a tool": (
        claude("Bash(git log *)", "Edit"),
        COPILOT,
        (OnlyTools((EDIT,)), ("Bash(git log *)",)),
    ),
    "a name in the case of another host": (
        claude("read"),
        COPILOT,
        (NoTool(), ("read",)),
    ),
    "no equivalent": (claude("Skill"), COPILOT, (NoTool(), ("Skill",))),
    "the web and a server": (
        copilot("read", "WEB", "github/*"),
        CLAUDE,
        (claude("Read", "WebSearch", "WebFetch"), ("github/*",)),
    ),
    "a compatible alias": (
        copilot("grep", "powershell"),
        CLAUDE,
        (OnlyTools((SEARCH, SHELL)), ()),
    ),
    "no equivalent in Claude": (copilot("github/*"), CLAUDE, (NoTool(), ("github/*",))),
    "every tool among others": (
        copilot("*", "read"),
        CLAUDE,
        (OnlyTools((READ,)), ("*",)),
    ),
    "a host without names": (
        NativeTools("codex", ("shell",)),
        CLAUDE,
        (NoTool(), ("shell",)),
    ),
}


@pytest.mark.parametrize(("tools", "target", "value"), TRANSLATIONS.values(), ids=TRANSLATIONS)
def test_each_name_of_another_host_is_translated_or_left_out(
    tools: NativeTools, target: agenttools.ToolTable, value: tuple[Tools, tuple[str, ...]]
) -> None:
    result = agenttools.translated(tools, target)
    assert (result.tools, result.left_out) == value


ADDED: dict[str, tuple[tuple[str, ...], tuple[Added, ...]]] = {
    "a half of a search": (("Grep",), (Added(("Grep",), "search", ("Glob",)),)),
    "a half of an edit": (("Read", "Edit"), (Added(("Edit",), "edit", ("Write",)),)),
    "a half of the web": (("WebFetch",), (Added(("WebFetch",), "web", ("WebSearch",)),)),
    "another shell": (("PowerShell",), (Added(("PowerShell",), "execute", ("Bash",)),)),
    "two names of an edit": (
        ("NotebookEdit", "Write"),
        (Added(("NotebookEdit", "Write"), "edit", ("Edit",)),),
    ),
    "two halves": (
        ("Grep", "Edit"),
        (Added(("Grep",), "search", ("Glob",)), Added(("Edit",), "edit", ("Write",))),
    ),
    "each tool of the web": (("WebFetch", "WebSearch", "WebFetch"), ()),
    "one tool with one name": (("Bash", "TodoWrite"), ()),
    "the former name of a tool": (("Task",), ()),
    "no equivalent": (("Skill",), ()),
}


@pytest.mark.parametrize(("names", "added"), ADDED.values(), ids=ADDED)
def test_a_larger_equivalent_is_named(names: tuple[str, ...], added: tuple[Added, ...]) -> None:
    assert agenttools.translated(claude(*names), COPILOT).added == added


@pytest.mark.parametrize("name", ["Grep", "web", "powershell", "edit"])
def test_a_name_of_copilot_is_always_the_whole_tool(name: str) -> None:
    assert agenttools.translated(copilot(name), CLAUDE).added == ()


def test_each_equivalent_goes_both_ways() -> None:
    for row in EQUIVALENTS:
        for name in (*row.claude, *row.claude_also):
            there = agenttools.translated(claude(name), COPILOT)
            assert (there.tools, there.left_out) == (COPILOT.limited((row.copilot,)), ())
        for name in (row.copilot, *row.aliases):
            for spelling in (name, name.upper()):
                back = agenttools.translated(copilot(spelling), CLAUDE)
                assert (back.tools, back.left_out) == (CLAUDE.limited(row.claude), ())


def test_a_capability_is_the_same_by_its_table_and_by_its_names() -> None:
    """Two tables name the tools of a capability. A list must not change with the one that is used."""
    for capability in Capability:
        names = tuple(tool[0] for tool in CLAUDE.of(capability))
        assert agenttools.translated(claude(*names), COPILOT).tools == OnlyTools((capability,))
        for name in (name for tool in COPILOT.of(capability) for name in tool):
            assert agenttools.translated(copilot(name), CLAUDE).tools == OnlyTools((capability,))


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


@pytest.mark.parametrize("quote", ['"', "'"])
def test_a_string_that_wraps_is_named_for_what_it_is(quote: str) -> None:
    """It is good YAML. The message may not say that the quote has no end."""
    data = framed(f"description: {quote}Find\n  it.{quote}\ntools: Read\n")
    with pytest.raises(Rejected) as outcome:
        _ = agenttools.read(data, CLAUDE, WHERE)
    assert outcome.value.code == "UNDECIDABLE_TOOLS"
    assert outcome.value.message.endswith("has a quoted text that does not end on the same line")
