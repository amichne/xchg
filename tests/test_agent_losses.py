"""A host without an agent file that xchg knows says which facts of an agent it loses."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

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

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.ir import Model, Tools

HOSTS_WITHOUT_A_FILE = ("codex", "amp", "pi")
EVERY_TOOL = {
    "codex": "xchg knows no codex field for the tools, so the agent gets every tool on codex",
    "amp": "xchg knows no amp field for the tools, so the agent gets every tool on amp",
    "pi": "a Pi prompt has no field for the tools, so the prompt runs with every tool of the session",
}
OTHER_MODEL = {
    "codex": "xchg knows no codex field for the model, so codex chooses it",
    "amp": "xchg knows no amp field for the model, so amp chooses it",
    "pi": "a Pi prompt has no field for the model, so the prompt runs on the model of the session",
}
SOME = OnlyTools((Capability.READ, Capability.SHELL))


def losses(  # noqa: PLR0913
    root: Path,
    target: str,
    tools: Tools,
    model: Model,
    *,
    text: str = "Look.",
    document: str = "---\nname: critic\ndescription: Look.\n---\n\nFind it.\n",
) -> tuple[dict[str, str], list[tuple[Code, str]]]:
    """The files with the agent, and each finding about it, for a composed plugin.

    `test_pi_subagents.py` has the profile that Pi also gets for an agent with a tool limit.
    """
    _ = (root / "critic.md").write_text(document)
    agent = Agent(
        "critic",
        "agents/critic.md",
        "critic.md",
        description=text,
        tools=tools,
        model=model,
        skills=(),
        apps=Apps.HOST_DEFAULT,
    )
    plugin = Plugin("kit", ComposedSource(), version="1.0.0", components=(agent,))
    projection = HOSTS[target].project(Marketplace("claude", "tools", (plugin,)), root)
    return (
        {path: f.data.decode() for path, f in projection.files.items() if _names(path)},
        [(f.code, f.detail) for f in projection.findings if _names(f.subject)],
    )


def _names(path: str) -> bool:
    return "critic" in path and "subagents/" not in path


@pytest.mark.parametrize("target", HOSTS_WITHOUT_A_FILE)
@pytest.mark.parametrize(
    ("tools", "said"),
    [
        (NoTool(), "no tool"),
        (SOME, "only READ, SHELL"),
        (NativeTools("claude", ("Read", "WebFetch")), "only Read, WebFetch of claude"),
    ],
    ids=["none", "capabilities", "names"],
)
def test_lost_tools_are_dropped_and_mean_every_tool(
    target: str, tools: Tools, said: str, tmp_path: Path
) -> None:
    files, findings = losses(tmp_path, target, tools, InheritedModel())
    plain, others = losses(tmp_path, target, EveryTool(), InheritedModel())
    assert files == plain
    assert [finding for finding in findings if finding not in others] == [
        (
            Code.DROPPED,
            f"Agent 'critic' may use {said}: {EVERY_TOOL[target]}",
        )
    ]


@pytest.mark.parametrize("target", HOSTS_WITHOUT_A_FILE)
def test_a_lost_model_is_dropped(target: str, tmp_path: Path) -> None:
    files, findings = losses(tmp_path, target, EveryTool(), NativeModel("claude", "opus"))
    plain, others = losses(tmp_path, target, EveryTool(), InheritedModel())
    assert files == plain
    assert [finding for finding in findings if finding not in others] == [
        (
            Code.DROPPED,
            f"Agent 'critic' runs on the claude model 'opus': {OTHER_MODEL[target]}",
        )
    ]


@pytest.mark.parametrize("target", HOSTS_WITHOUT_A_FILE)
def test_an_agent_with_no_limit_loses_nothing(target: str, tmp_path: Path) -> None:
    _, findings = losses(tmp_path, target, EveryTool(), InheritedModel())
    assert all(code is not Code.DROPPED for code, _ in findings)


@pytest.mark.parametrize(
    "document", ["Find it.\n", "---\ndescription: Another.\n---\nFind it.\n"], ids=["none", "other"]
)
def test_the_description_of_a_pi_prompt_is_the_one_in_the_ir(document: str, tmp_path: Path) -> None:
    files, findings = losses(
        tmp_path, "pi", EveryTool(), InheritedModel(), text="Find: a gap.", document=document
    )
    prompts = [text for path, text in files.items() if "/prompts/" in path]
    assert prompts == ['---\ndescription: "Find: a gap."\n---\nFind it.\n\n$ARGUMENTS\n']
    assert all(code is not Code.DERIVED for code, _ in findings)


def test_a_name_that_is_the_stated_description_is_not_derived(tmp_path: Path) -> None:
    """`description: critic` is what the author wrote, so the prompt has it without a finding."""
    for document, derived in (("---\ndescription: critic\n---\n", 0), ("Find it.\n", 1)):
        _, findings = losses(
            tmp_path, "pi", EveryTool(), InheritedModel(), text="critic", document=document
        )
        assert [code for code, _ in findings].count(Code.DERIVED) == derived


def test_the_source_host_of_a_local_agent_makes_no_difference(tmp_path: Path) -> None:
    path = tmp_path / "kit/agents/critic.md"
    path.parent.mkdir(parents=True)
    _ = path.write_text("---\nname: critic\ndescription: Look.\ntools: Read, Bash\n---\nFind it.\n")
    agent = Agent(
        "critic",
        "agents/critic.md",
        description="Look.",
        tools=SOME,
        model=InheritedModel(),
        skills=(),
        apps=Apps.HOST_DEFAULT,
    )
    plugin = Plugin("kit", LocalSource("kit"), version="1.0.0", components=(agent,))
    for target in HOSTS_WITHOUT_A_FILE:
        projection = HOSTS[target].project(Marketplace("claude", "tools", (plugin,)), tmp_path)
        assert [f.detail for f in projection.findings if "every tool" in f.detail] == [
            f"Agent 'critic' may use only READ, SHELL: {EVERY_TOOL[target]}"
        ]


@pytest.mark.parametrize("target", HOSTS_WITHOUT_A_FILE)
@pytest.mark.parametrize("line", ["disallowedTools: Bash", "disallowedTools:\n  - Bash"])
def test_a_lost_key_that_denies_tools_is_dropped(target: str, line: str, tmp_path: Path) -> None:
    document = f"---\nname: critic\ndescription: Look.\n{line}\n---\n\nFind it.\n"
    _, findings = losses(tmp_path, target, EveryTool(), InheritedModel(), document=document)
    assert [finding for finding in findings if finding[0] is Code.DROPPED] == [
        (
            Code.DROPPED,
            "Agent 'critic' has every tool except those in 'disallowedTools' of claude, which the "
            f"IR cannot hold, so {target} denies none of them",
        )
    ]


@pytest.mark.parametrize("target", HOSTS_WITHOUT_A_FILE)
def test_a_key_that_may_deny_tools_is_dropped(target: str, tmp_path: Path) -> None:
    document = "---\ndescription: 'Look\n  here.'\ndisallowedTools: Bash\n---\nFind it.\n"
    _, findings = losses(tmp_path, target, EveryTool(), InheritedModel(), document=document)
    ((_, detail),) = [finding for finding in findings if finding[0] is Code.DROPPED]
    assert detail.startswith(
        "Agent 'critic' can have the key 'disallowedTools' of claude, which xchg cannot read, "
    )
