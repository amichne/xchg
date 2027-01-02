"""Two components can name one file, and a projection writes the facts of one of them into it.

The writer knows only its own facts, so the other component could read fewer limits afterwards. A
projection that must change such a file rejects, and one that only copies it does not.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, assert_never

import pytest

from xchg import hookbinding, ir
from xchg.hookbinding import Payload, Stop
from xchg.hosts import HOSTS
from xchg.ir import (
    Agent,
    Apps,
    Capability,
    Command,
    ComposedSource,
    EveryTool,
    HookBindings,
    Hooks,
    InheritedModel,
    Instruction,
    Invocation,
    Kind,
    Marketplace,
    Mcp,
    OnlyTools,
    Plugin,
    Skill,
)
from xchg.jsonvalue import Rejected
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.ir import Component

FILE = "skills/review/SKILL.md"
TEXT = "---\nname: review\ndescription: Look.\n---\nFind it.\n"
EXPLICIT = TEXT.replace("Look.\n", "Look.\ndisable-model-invocation: true\n")
SKILL = Skill("review", "skills/review", "source", invocation=Invocation.EXPLICIT_ONLY, governs=())
AGENT = Agent(
    "review",
    FILE,
    "source/SKILL.md",
    description="Look.",
    tools=EveryTool(),
    model=InheritedModel(),
    skills=(),
    apps=Apps.HOST_DEFAULT,
)
READER = replace(AGENT, tools=OnlyTools((Capability.READ,)))


def market(root: Path, text: str, *components: Component, origin: str = "claude") -> Marketplace:
    (root / "source").mkdir(exist_ok=True)
    _ = (root / "source/SKILL.md").write_text(text)
    plugin = Plugin("kit", ComposedSource(), version="1.0.0", components=components)
    source = Marketplace(origin, "tools", (plugin,))
    assert ir.decode(ir.encode(source)) == source
    return source


def refusal(source: Marketplace, target: str, root: Path) -> Rejected:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(source, root)
    return outcome.value


PLACED = [kind for kind in Kind if kind is not Kind.HOOK_BINDINGS]
"""The kinds whose bytes the source holds. `HOOK_BINDINGS` shares its path with nothing."""


def sharing(kind: Kind) -> Component:  # noqa: PLR0911 - one return for each kind.
    """A component of this kind that reads or gets `FILE`."""
    match kind:
        case Kind.SKILL:
            return SKILL
        case Kind.AGENT:
            return AGENT
        case Kind.COMMAND:
            return Command("review", FILE, "source/SKILL.md")
        case Kind.HOOKS:
            return Hooks("review", FILE, "source/SKILL.md")
        case Kind.HOOK_BINDINGS:
            stop = Stop(
                payload=Payload.SNAKE_CASE,
                command=hookbinding.Command("true", "test"),
                timeout=None,
                status=None,
            )
            return HookBindings("review", FILE, (stop,))
        case Kind.MCP:
            return Mcp("review", FILE, "source/SKILL.md")
        case Kind.INSTRUCTION:
            return Instruction("review", FILE, "source/SKILL.md")
    assert_never(kind)


def test_an_agent_does_not_take_the_policy_from_a_skill_in_its_file(tmp_path: Path) -> None:
    """The keys of the policy state no fact of an agent, so its header would be without them."""
    refused = refusal(market(tmp_path, EXPLICIT, SKILL, AGENT), "copilot", tmp_path)
    assert refused.code == "OUTPUT_CONFLICT"
    assert refused.message == (
        "kit: xchg must change 'skills/review/SKILL.md' for AGENT 'skills/review/SKILL.md', but "
        "SKILL 'skills/review' also has its facts in it"
    )


def test_an_agent_does_not_take_the_policy_from_a_skill_that_the_target_finds(
    tmp_path: Path,
) -> None:
    """The IR has no such skill, and Claude registers it because of its place."""
    source = market(tmp_path, EXPLICIT, AGENT, origin="copilot")
    assert refusal(source, "claude", tmp_path).code == "OUTPUT_CONFLICT"


@pytest.mark.parametrize("kind", [kind for kind in PLACED if kind is not Kind.AGENT])
@pytest.mark.parametrize("target", ["claude", "copilot"])
def test_no_header_of_an_agent_goes_into_the_file_of_another_component(
    kind: Kind, target: str, tmp_path: Path
) -> None:
    text = '{"hooks": {}}' if kind is Kind.HOOKS else TEXT
    other = sharing(kind)
    if isinstance(other, Skill):
        other = replace(other, invocation=Invocation.IMPLICIT)
    origin = "copilot" if kind is Kind.HOOKS else "claude"  # Claude takes no hook file here.
    source = market(tmp_path, text, READER, other, origin=origin)
    assert refusal(source, target, tmp_path).code == "OUTPUT_CONFLICT"


@pytest.mark.parametrize("kind", [kind for kind in PLACED if kind is not Kind.SKILL])
@pytest.mark.parametrize("target", HOSTS)
def test_no_policy_of_a_skill_goes_into_the_file_of_another_component(
    kind: Kind, target: str, tmp_path: Path
) -> None:
    """Codex reads the policy from a file of its own, so there nothing changes the shared one."""
    text = '{"hooks": {}}' if kind is Kind.HOOKS else TEXT
    source = market(tmp_path, text, SKILL, sharing(kind), origin=target)
    if target == "codex":
        _ = HOSTS[target].project(source, tmp_path)
    else:
        refused_first = target == "claude" and kind is Kind.HOOKS  # Its path does not end in .json.
        code = "INVALID_EXTENSION" if refused_first else "OUTPUT_CONFLICT"
        assert refusal(source, target, tmp_path).code == code


@pytest.mark.parametrize("kind", [kind for kind in Kind if kind is not Kind.SKILL])
def test_hooks_without_a_file_share_their_path_with_no_component(
    kind: Kind, tmp_path: Path
) -> None:
    """The path of a skill is a directory, so it is never the one of a hook file."""
    with pytest.raises(Rejected) as outcome:
        _ = market(tmp_path, TEXT, sharing(kind), sharing(Kind.HOOK_BINDINGS))
    assert outcome.value.code == "DUPLICATE_HOOKS"


def test_the_hooks_of_a_file_do_not_replace_the_tools_of_its_agent(tmp_path: Path) -> None:
    """The translated hooks are the whole file, so the agent would get every tool."""
    hooks = '{"version": 1, "hooks": {"agentStop": [{"type": "command", "bash": "true"}]}}'
    path = "agents/review.md"
    source = market(
        tmp_path,
        hooks,
        replace(READER, path=path),
        Hooks("review", path, "source/SKILL.md"),
        origin="copilot",
    )
    assert refusal(source, "claude", tmp_path).code == "OUTPUT_CONFLICT"


def test_a_directory_shares_each_file_in_it(tmp_path: Path) -> None:
    source = market(tmp_path, TEXT, READER, Command("review", "skills/review", "source"))
    assert refusal(source, "copilot", tmp_path).code == "OUTPUT_CONFLICT"


def test_a_shared_file_that_states_all_facts_is_copied(tmp_path: Path) -> None:
    source = market(tmp_path, EXPLICIT, SKILL, AGENT)
    files = HOSTS["claude"].project(source, tmp_path).files
    assert files[f"plugins/kit/{FILE}"].data.decode() == EXPLICIT
    (plugin,) = HOSTS["claude"].ingest(Memory(files)).plugins
    assert [skill.invocation for skill in plugin.of(Skill)] == [Invocation.EXPLICIT_ONLY]


def test_an_agent_in_another_file_of_a_skill_gets_its_header(tmp_path: Path) -> None:
    """A skill states its facts in three files, and the others are its author's."""
    path = "skills/review/agents/critic.md"
    source = market(tmp_path, EXPLICIT, SKILL, replace(READER, path=path))
    files = HOSTS["copilot"].project(source, tmp_path).files
    tree = ".github/plugin/kit/"
    assert b"tools: [read]" in files[tree + path].data
    assert files[tree + FILE].data.decode() == EXPLICIT


@pytest.mark.parametrize("name", ["skill.json", "agents/openai.yaml"])
def test_the_other_files_of_a_skill_are_shared_too(name: str, tmp_path: Path) -> None:
    texts = {
        "skill.json": '{"type": "SKILL_FACTS", "schemaVersion": 1, "invocation": "EXPLICIT_ONLY", "governs": []}',
        "agents/openai.yaml": "policy:\n  allow_implicit_invocation: false\n",
    }
    source = market(
        tmp_path,
        EXPLICIT,
        SKILL,
        replace(READER, path=f"skills/review/{name}", source=f"source/{name}"),
    )
    (tmp_path / "source/agents").mkdir()
    _ = (tmp_path / "source" / name).write_text(texts[name])
    assert refusal(source, "copilot", tmp_path).code == "OUTPUT_CONFLICT"
