"""xchg writes the header of an agent file from the facts in the IR, and keeps a file that has them."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from xchg import agentheader
from xchg.agentheader import Exactly, Header, Keys, Unchanged, Untold, Written
from xchg.agenttools import CLAUDE, COPILOT
from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.ir import (
    Agent,
    Apps,
    Capability,
    ComposedSource,
    EveryTool,
    InheritedModel,
    LocalSource,
    Marketplace,
    NativeModel,
    NativeTools,
    NoTool,
    OnlyTools,
    Plugin,
)
from xchg.jsonvalue import Rejected
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.agenttools import ToolTable
    from xchg.ir import Model, Tools

WHERE = "kit: agents/critic.md"
BODY = "# Critic\n\nFind it.\n"
READ_ONLY = OnlyTools((Capability.READ, Capability.SEARCH))
ALL_FOUR = OnlyTools(tuple(Capability))


def header(
    tools: Tools | None = None, model: Model | None = None, skills: tuple[str, ...] = ()
) -> Header:
    return Header(
        Exactly("critic"), "Find: a gap.", tools or EveryTool(), model or InheritedModel(), skills
    )


def written(document: str, wanted: Header, table: ToolTable = CLAUDE, keys: Keys = Keys.OWN) -> str:
    match agentheader.write(document.encode(), wanted, table, keys, WHERE):
        case Written(data=data):
            return data.decode()
        case Unchanged() | Untold():
            return document


FORMS = {
    "claude: some tools": (
        CLAUDE,
        header(READ_ONLY, skills=("tdd", "plan")),
        "tools: Read, Grep, Glob\nskills:\n  - tdd\n  - plan\n",
    ),
    "claude: all four": (CLAUDE, header(ALL_FOUR), "tools: Read, Grep, Glob, Edit, Write, Bash\n"),
    "claude: every tool": (CLAUDE, header(), ""),
    "claude: a model": (CLAUDE, header(model=NativeModel("claude", "sonnet")), "model: sonnet\n"),
    "claude: its own names": (
        CLAUDE,
        header(NativeTools("claude", ("Agent(a, b)", "mcp__x__*"))),
        "tools: Agent(a, b), mcp__x__*\n",
    ),
    "claude: names that need quotes": (
        CLAUDE,
        header(NativeTools("claude", ("Bash(echo: #x)",))),
        'tools: "Bash(echo: #x)"\n',
    ),
    "copilot: all four": (COPILOT, header(ALL_FOUR), "tools: [read, search, edit, execute]\n"),
    "copilot: its own names": (
        COPILOT,
        header(NativeTools("copilot", ("*", "github/*", "a, b"))),
        None,
    ),
    "copilot: no tool": (COPILOT, header(NoTool()), "tools: []\n"),
    "copilot: a star": (
        COPILOT,
        header(NativeTools("copilot", ("*", "github/*", "x(a, b)"))),
        'tools: ["*", github/*, "x(a, b)"]\n',
    ),
    "copilot: a model": (
        COPILOT,
        header(model=NativeModel("copilot", "5: x")),
        'model: "5: x"\n',
    ),
}


@pytest.mark.parametrize(("table", "wanted", "text"), FORMS.values(), ids=FORMS)
def test_each_host_has_one_written_form(table: ToolTable, wanted: Header, text: str | None) -> None:
    if text is None:
        with pytest.raises(Rejected) as outcome:
            _ = written(BODY, wanted, table)
        assert outcome.value.code == "UNDECIDABLE_TOOLS"
        return
    expected = f'---\nname: critic\ndescription: "Find: a gap."\n{text}---\n{BODY}'
    for source in (BODY, f"\n\n{BODY}", f"---\nname: critic\ntools: Nothing\n---\n\n{BODY}"):
        assert written(source, wanted, table) == expected
        assert written(source.replace("\n", "\r\n"), wanted, table) == expected.replace(
            "\n", "\r\n"
        )
    assert written(expected, wanted, table) == expected


AGREES = {
    "another style": "description: 'Find: a gap.'\ntools: [Glob, Grep, \"Read\"]\nname: critic\n",
    "a wrapped description and no other fact": None,
    "a key of its own": "name: critic\ndescription: 'Find: a gap.'\ncolor: red\ntools: Read, Grep, Glob\n",
}


@pytest.mark.parametrize("text", AGREES.values(), ids=AGREES)
def test_a_file_that_states_the_facts_keeps_its_bytes(text: str | None) -> None:
    wanted = header() if text is None else header(READ_ONLY)
    inner = "name: critic\ndescription: 'Find:\n  a gap.'\n" if text is None else text
    document = f"---\n{inner}---\n\n\n{BODY}"
    assert written(document, wanted) == document


OTHER_KEYS = (
    "---\n# The critic\nname: critic\ncolor: red  # bright\ndescription: 'Find\n  a gap.'\nhooks:\n"
    "  Stop:\n  - a: [b,\n      c]\nnote: |\n  tools: x\n\n---\n\n" + BODY
)


def test_the_other_keys_stay_on_the_host_that_has_them() -> None:
    assert written(OTHER_KEYS, replace(header(), description="Look.")) == (
        '---\nname: critic\ndescription: "Look."\ncolor: red  # bright\nhooks:\n'
        "  Stop:\n  - a: [b,\n      c]\nnote: |\n  tools: x\n\n---\n" + BODY
    )


def test_another_host_gets_no_other_key_and_hears_of_each_one() -> None:
    wanted = replace(header(), description="Find a gap.")
    match agentheader.write(OTHER_KEYS.encode(), wanted, COPILOT, Keys.OF_ANOTHER_HOST, WHERE):
        case Written(data=data, differs=differs, dropped=dropped):
            assert data.decode() == f'---\nname: critic\ndescription: "Find a gap."\n---\n{BODY}'
            assert differs == ()
            assert dropped == ("color", "hooks", "note")
        case Unchanged() | Untold():
            pytest.fail("the file has keys that the target does not read")


UNCLEAR = {
    "no closing line": "---\nname: critic\n",
    "a key twice": "---\nname: critic\ncolor: red\ncolor: blue\n---\n",
    "a merge": "---\nname: critic\n<<: *base\n---\n",
    "a flow mapping": "---\n{name: critic}\n---\n",
    "an explicit key": "---\n? a\n: b\n---\n",
    "an open bracket": "---\nname: critic\na: [b\n---\n",
    "a document end": "---\nname: critic\n...\n---\n",
    "a second document": "---\nname: critic\n--- # x\na: b\n---\n",
    "a line break of YAML 1.1": "---\nname: critic\na: b\u2028c\n---\n",
    "a byte order mark": "\ufeff---\nname: critic\n---\n",
    "an alias of a fact that goes": "---\ndescription: &d Look.\nsummary: *d\n---\n",
}


@pytest.mark.parametrize("document", UNCLEAR.values(), ids=UNCLEAR)
def test_a_header_whose_keys_are_unclear_is_not_replaced(document: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = written(document, header())
    assert outcome.value.code == "UNDECIDABLE_AGENT_HEADER"


def test_a_name_that_is_unclear_is_not_replaced(tmp_path: Path) -> None:
    document = "---\nname: !n critic\ndescription: Look.\n---\n"
    with pytest.raises(Rejected) as outcome:
        _ = projected(tmp_path, "claude", document, critic(READ_ONLY))
    assert outcome.value.code == "UNDECIDABLE_AGENT_HEADER"


def test_a_file_that_is_not_utf_8_is_not_replaced() -> None:
    with pytest.raises(Rejected) as outcome:
        _ = agentheader.write(b"---\nname: \xff\n---\n", header(), CLAUDE, Keys.OWN, WHERE)
    assert outcome.value.code == "UNDECIDABLE_AGENT_HEADER"


@pytest.mark.parametrize("name", ["true", "a: b", "12"])
def test_a_skill_that_ingest_could_not_read_back_is_not_written(name: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = written(BODY, header(skills=(name,)))
    assert outcome.value.code == "UNDECIDABLE_PRELOAD"


def test_a_model_that_ingest_could_not_read_back_is_not_written() -> None:
    with pytest.raises(Rejected) as outcome:
        _ = written(BODY, header(model=NativeModel("claude", "a\nb")))
    assert outcome.value.code == "UNDECIDABLE_MODEL"


def test_no_header_of_claude_says_that_an_agent_has_no_tool() -> None:
    """The writer refuses it by itself, and does not trust that its caller left the agent out."""
    with pytest.raises(Rejected) as outcome:
        _ = written(BODY, header(NoTool()), CLAUDE)
    assert outcome.value.code == "UNDECIDABLE_TOOLS"
    assert "has no form for an agent without a tool" in outcome.value.message


def test_a_kept_key_that_hides_a_fact_from_ingest_rejects() -> None:
    """The header would ingest as unclear, so the agent could get every tool."""
    with pytest.raises(Rejected) as outcome:
        _ = written("---\nnote: 'a\n  b'\n---\n", header(READ_ONLY))
    assert outcome.value.code == "UNDECIDABLE_TOOLS"


def projected(
    root: Path, target: str, document: str, agent: Agent, *, composed: bool = False
) -> tuple[str, list[tuple[Code, str]]]:
    """The agent file on a target, and the findings about it, for a marketplace of Claude."""
    path = root / ("source/critic.md" if composed else "kit/agents/critic.md")
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(document)
    source = ComposedSource() if composed else LocalSource("kit")
    market = Marketplace("claude", "tools", (Plugin("kit", source, components=(agent,)),))
    projection = HOSTS[target].project(market, root)
    (data,) = [f.data for path, f in projection.files.items() if path.endswith("agents/critic.md")]
    _ = HOSTS[target].ingest(Memory(projection.files))
    return data.decode(), [
        (f.code, f.detail)
        for f in projection.findings
        if f.subject == "agents/critic.md" and f.code is not Code.REFERENCE_ONLY
    ]


def critic(
    tools: Tools, model: Model | None = None, *, composed: bool = False, text: str = "Look."
) -> Agent:
    return Agent(
        "critic",
        "agents/critic.md",
        "source/critic.md" if composed else None,
        description=text,
        tools=tools,
        model=model or InheritedModel(),
        skills=(),
        apps=Apps.HOST_DEFAULT,
    )


CLAUDE_FILE = "---\nname: critic\ndescription: Look.\ntools: Read, Grep, Glob\n---\n\nFind it.\n"


def test_a_list_goes_to_another_host_in_its_names(tmp_path: Path) -> None:
    text, findings = projected(tmp_path, "copilot", CLAUDE_FILE, critic(READ_ONLY))
    assert text == (
        '---\nname: critic\ndescription: "Look."\ntools: [read, search]\n---\nFind it.\n'
    )
    assert findings == [
        (
            Code.REWRITTEN,
            "Wrote the header of the agent from the IR, because the file did not state the same tools",
        )
    ]


NATIVE: dict[str, tuple[tuple[str, ...], str, tuple[str, ...]]] = {
    "a half of a search": (("Grep",), "[search]", ()),
    "the web": (("Read", "WebFetch"), "[read, web]", ()),
    "a name left out": (("Read", "Skill", "mcp__x__*"), "[read]", ("Skill", "mcp__x__*")),
    "each name left out": (("Skill",), "[]", ("Skill",)),
}


def left_out(name: str, origin: str, target: str) -> tuple[Code, str]:
    return (
        Code.DROPPED,
        f"Agent 'critic' may use {name!r} of {origin}: xchg knows no {target} name for it, so the "
        f"agent does not get it on {target}",
    )


@pytest.mark.parametrize(("names", "value", "lost"), NATIVE.values(), ids=NATIVE)
def test_the_tools_of_claude_never_become_more_on_copilot(
    names: tuple[str, ...], value: str, lost: tuple[str, ...], tmp_path: Path
) -> None:
    document = CLAUDE_FILE.replace("Read, Grep, Glob", ", ".join(names))
    text, findings = projected(tmp_path, "copilot", document, critic(NativeTools("claude", names)))
    assert text == f'---\nname: critic\ndescription: "Look."\ntools: {value}\n---\nFind it.\n'
    assert [finding for finding in findings if finding[0] is Code.DROPPED] == [
        left_out(name, "claude", "copilot") for name in lost
    ]


def test_a_larger_tool_on_the_target_is_a_finding(tmp_path: Path) -> None:
    """It goes there and back too: `Grep` returns as `Grep, Glob`, and the first step said so."""
    names = ("Grep", "Edit", "WebFetch", "Write")
    document = CLAUDE_FILE.replace("Read, Grep, Glob", ", ".join(names))
    text, findings = projected(tmp_path, "copilot", document, critic(NativeTools("claude", names)))
    assert "tools: [search, edit, web]\n" in text
    assert [finding for finding in findings if finding[0] is Code.UNSUPPORTED] == [
        (
            Code.UNSUPPORTED,
            f"Agent 'critic' may use {name} of claude: the nearest tool of copilot is {tool!r}, "
            f"which also does the work of {more}",
        )
        for name, tool, more in (("Grep", "search", "Glob"), ("WebFetch", "web", "WebSearch"))
    ]
    _, findings = projected(tmp_path, "claude", document, critic(NativeTools("claude", names)))
    assert findings == []


def test_a_model_of_another_host_is_dropped(tmp_path: Path) -> None:
    agent = critic(EveryTool(), NativeModel("claude", "sonnet"))
    _, findings = projected(tmp_path, "copilot", CLAUDE_FILE, agent)
    assert (
        Code.DROPPED,
        "Agent 'critic' runs on the claude model 'sonnet': the name is good on no other host, so "
        "copilot chooses the model",
    ) in findings


def composed(root: Path, tools: Tools, *, path: str = "agents/critic.md") -> Marketplace:
    """A marketplace of Copilot with one agent, and its source file."""
    (root / "source").mkdir(exist_ok=True)
    _ = (root / "source/critic.md").write_text("Find it.\n")
    agent = replace(critic(tools, composed=True), path=path)
    return Marketplace("copilot", "tools", (Plugin("kit", ComposedSource(), components=(agent,)),))


@pytest.mark.parametrize(
    ("tools", "lost"),
    [(NoTool(), ()), (NativeTools("copilot", ("github/*",)), ("github/*",))],
    ids=["no tool", "no name"],
)
def test_claude_gets_no_agent_without_a_tool(
    tools: Tools, lost: tuple[str, ...], tmp_path: Path
) -> None:
    """Without a documented form for no tool, a written file could give it every tool."""
    projection = HOSTS["claude"].project(composed(tmp_path, tools), tmp_path)
    after = HOSTS["claude"].ingest(Memory(projection.files))
    assert [agent for plugin in after.plugins for agent in plugin.of(Agent)] == []
    assert [(f.code, f.detail) for f in projection.findings if f.subject == "agents/critic.md"] == [
        (
            Code.DROPPED,
            "Agent 'critic' has no tool on claude, and the documentation of claude has no form for "
            "that, so claude does not register it",
        ),
        *(left_out(name, "copilot", "claude") for name in lost),
        (Code.REFERENCE_ONLY, "Claude does not discover a AGENT at this path"),
    ]


def test_a_key_that_denies_tools_is_lost_with_a_warning(tmp_path: Path) -> None:
    document = "---\nname: critic\ndescription: Look.\ndisallowedTools: Bash\ncolor: red\n---\n"
    text, findings = projected(tmp_path, "copilot", document, critic(EveryTool()))
    assert text == '---\nname: critic\ndescription: "Look."\n---\n'
    lost = [detail for code, detail in findings if code is Code.DROPPED]
    assert lost == [
        "Agent 'critic' has every tool except those in 'disallowedTools' of claude, which the IR "
        "cannot hold, so copilot denies none of them",
        "Agent 'critic' has the key 'color' of claude, which xchg does not write for copilot",
    ]
    same, findings = projected(tmp_path, "claude", document, critic(EveryTool()))
    assert (same, findings) == (document, [])


def test_the_ir_replaces_the_header_of_a_composed_source(tmp_path: Path) -> None:
    document = "---\nname: other\ntools: Bash\n---\nFind it.\n"
    text, _ = projected(
        tmp_path, "claude", document, critic(READ_ONLY, composed=True), composed=True
    )
    assert text == (
        '---\nname: critic\ndescription: "Look."\ntools: Read, Grep, Glob\n---\nFind it.\n'
    )


def test_only_the_name_of_a_composed_source_comes_from_the_ir(tmp_path: Path) -> None:
    """Ingest names an agent after its file, so the name in a local file is no fact that it lost."""
    document = "---\nname: 'Critic Pro'\ndescription: Look.\n---\nFind it.\n"
    same, findings = projected(tmp_path, "claude", document, critic(EveryTool()))
    assert (same, findings) == (document, [])
    text, _ = projected(tmp_path, "claude", document, critic(READ_ONLY))
    assert text.startswith("---\nname: Critic Pro\n")
    text, findings = projected(
        tmp_path, "claude", document, critic(EveryTool(), composed=True), composed=True
    )
    assert text.startswith("---\nname: critic\n")
    assert findings[0][1].endswith("did not state the same name")


def test_a_written_header_reports_a_description_that_is_only_the_name(tmp_path: Path) -> None:
    document = "---\nname: critic\ntools: Read, Grep, Glob\n---\nFind it.\n"
    text, findings = projected(tmp_path, "copilot", document, critic(READ_ONLY, text="critic"))
    assert 'description: "critic"\n' in text
    assert (Code.DERIVED, "The agent has no description, so the file states its name") in findings
    same, findings = projected(tmp_path, "claude", document, critic(READ_ONLY, text="critic"))
    assert (same, findings) == (document, [])


def test_the_word_of_claude_for_no_model_does_not_reach_another_host(tmp_path: Path) -> None:
    document = "---\nname: critic\ndescription: Look.\nmodel: inherit\n---\nFind it.\n"
    text, findings = projected(tmp_path, "copilot", document, critic(EveryTool()))
    assert text == '---\nname: critic\ndescription: "Look."\n---\nFind it.\n'
    assert [code for code, _ in findings] == [Code.REWRITTEN]
    same, findings = projected(tmp_path, "claude", document, critic(EveryTool()))
    assert (same, findings) == (document, [])


def test_keys_that_xchg_cannot_tell_are_a_finding(tmp_path: Path) -> None:
    document = "---\n? a\n: b\nname: critic\n---\nFind it.\n"
    text, findings = projected(tmp_path, "copilot", document, critic(EveryTool(), text="critic"))
    assert text == document
    ((code, detail),) = findings
    assert code is Code.DROPPED
    assert detail.startswith(
        "Agent 'critic' can have keys of claude that copilot does not read, and xchg cannot tell"
    )
    same, findings = projected(tmp_path, "claude", document, critic(EveryTool(), text="critic"))
    assert (same, findings) == (document, [])


def test_a_description_that_xchg_cannot_read_is_not_called_absent(tmp_path: Path) -> None:
    document = "---\nname: critic\ndescription: !d Look.\ncolor: red\n---\nFind it.\n"
    text, findings = projected(tmp_path, "copilot", document, critic(EveryTool(), text="critic"))
    assert 'description: "critic"\n' in text
    ((_, detail),) = [finding for finding in findings if finding[0] is Code.DERIVED]
    assert detail.startswith(
        "The file states the agent's name as its description, because xchg cannot read the one in "
        "agents/critic.md: "
    )


@pytest.mark.parametrize("document", ["---\nname: critic\n---\nFind it.\n", "Find it.\n"])
def test_another_host_gets_a_description_where_the_file_has_none(
    document: str, tmp_path: Path
) -> None:
    text, findings = projected(tmp_path, "copilot", document, critic(EveryTool(), text="critic"))
    assert text == '---\nname: critic\ndescription: "critic"\n---\nFind it.\n'
    assert findings == [
        (Code.DERIVED, "The agent has no description, so the file states its name"),
        (
            Code.REWRITTEN,
            "Wrote the header of the agent from the IR, because the file did not state the same "
            "description",
        ),
    ]
    same, findings = projected(tmp_path, "claude", document, critic(EveryTool(), text="critic"))
    assert (same, findings) == (document, [])


def test_a_description_with_an_anchor_stays(tmp_path: Path) -> None:
    """Run u37: Copilot reads the text after the anchor."""
    document = "---\nname: critic\ndescription: &d Look.\n---\nFind it.\n"
    same, findings = projected(tmp_path, "copilot", document, critic(EveryTool()))
    assert (same, findings) == (document, [])


def test_copilot_gets_the_name_for_a_description_that_nobody_can_read(tmp_path: Path) -> None:
    document = "---\nname: critic\ndescription: !x Look.\n---\nFind it.\n"
    text, findings = projected(tmp_path, "copilot", document, critic(EveryTool(), text="critic"))
    assert text == '---\nname: critic\ndescription: "critic"\n---\nFind it.\n'
    assert {code for code, _ in findings} == {Code.REWRITTEN, Code.DERIVED}
    (why,) = [detail for code, detail in findings if code is Code.DERIVED]
    assert "xchg cannot read" in why


def claude_tree(root: Path, document: str) -> Marketplace:
    path = root / "plugins/kit/agents/critic.md"
    path.parent.mkdir(parents=True)
    _ = path.write_text(document)
    catalog = root / ".claude-plugin/marketplace.json"
    catalog.parent.mkdir()
    _ = catalog.write_text(
        '{"name": "tools", "owner": {"name": "a"}, '
        '"plugins": [{"name": "kit", "source": "./plugins/kit"}]}'
    )
    return HOSTS["claude"].ingest(root)


@pytest.mark.parametrize(
    ("listed", "value"), [("Read, Bash", "[read]"), ("Bash", "[]")], ids=["one left", "none left"]
)
def test_a_denied_tool_does_not_reach_another_host(listed: str, value: str, tmp_path: Path) -> None:
    """The list of the IR is already without it, so the lost key is no loss."""
    document = (
        f"---\nname: critic\ndescription: Look.\ntools: {listed}\ndisallowedTools: Bash\n---\nX.\n"
    )
    market = claude_tree(tmp_path, document)
    projection = HOSTS["copilot"].project(market, tmp_path)
    (data,) = [f.data for path, f in projection.files.items() if path.endswith("critic.md")]
    assert f"tools: {value}\n" in data.decode()
    assert not [f for f in projection.findings if "disallowedTools" in f.detail]
    same = HOSTS["claude"].project(market, tmp_path)
    assert same.files["plugins/kit/agents/critic.md"].data.decode() == document
    assert [f for f in same.findings if f.subject == "agents/critic.md"] == []
    for target in ("codex", "amp", "pi"):
        details = [f.detail for f in HOSTS[target].project(market, tmp_path).findings]
        assert any("gets every tool" in detail for detail in details)
        assert not any("disallowedTools" in detail for detail in details)


@pytest.mark.parametrize(
    "tools", [EveryTool(), OnlyTools((Capability.READ, Capability.SHELL))], ids=["every", "a list"]
)
def test_copilot_reads_no_key_that_denies_tools(tools: Tools, tmp_path: Path) -> None:
    """There it is one more unknown key. It takes no tool, and no other host loses a limit."""
    line = "" if tools == EveryTool() else "tools: [read, execute]\n"
    path = tmp_path / "kit/agents/critic.md"
    path.parent.mkdir(parents=True)
    _ = path.write_text(
        f"---\nname: critic\ndescription: Look.\n{line}disallowedTools: execute\n---\nX.\n"
    )
    plugin = Plugin("kit", LocalSource("kit"), version="1.0.0", components=(critic(tools),))
    market = Marketplace("copilot", "tools", (plugin,))
    details = {
        target: [
            f.detail
            for f in HOSTS[target].project(market, tmp_path).findings
            if "disallowedTools" in f.detail
        ]
        for target in HOSTS
    }
    for target in ("claude", "codex"):  # they get no key of the file
        assert details.pop(target) == [
            "The file of agent 'critic' has the key 'disallowedTools', which copilot does not read "
            f"and xchg does not write for {target}"
        ]
    assert set(map(tuple, details.values())) == {()}
