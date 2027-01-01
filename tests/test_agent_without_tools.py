"""Claude has no form for an agent without a tool. So Claude may not register one, by any way.

A file that Claude finds without `tools` gives the agent every tool. The projection removes that
file, and no manifest may name it after that.
"""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from typing import TYPE_CHECKING

import pytest

from xchg import ir
from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.ir import (
    Agent,
    Capability,
    Command,
    ComposedSource,
    EveryTool,
    InheritedModel,
    Invocation,
    Kind,
    Marketplace,
    NativeTools,
    NoTool,
    OnlyTools,
    Plugin,
    Skill,
)
from xchg.jsonvalue import Rejected, load
from xchg.paths import Memory

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from xchg.findings import Finding
    from xchg.ir import Component, Tools
    from xchg.jsonvalue import Json, JsonObject

CRITIC = "agents/critic.md"
FILE = "---\nname: critic\ndescription: Look.\n---\nFind it.\n"
AGENT = Agent(
    "critic",
    CRITIC,
    "source/critic.md",
    description="Look.",
    tools=NoTool(),
    model=InheritedModel(),
    skills=(),
)


def market(  # noqa: PLR0913
    root: Path,
    path: str = CRITIC,
    tools: Tools | None = None,
    *,
    beside: tuple[Component, ...] = (),
    manifest: JsonObject | None = None,
    entry: JsonObject | None = None,
) -> Marketplace:
    (root / "source").mkdir(exist_ok=True)
    _ = (root / "source/critic.md").write_text(FILE)
    sections: JsonObject = {}
    if manifest is not None:
        sections["manifest"] = manifest
    if entry is not None:
        sections["entry"] = entry
    agent = replace(AGENT, path=path, tools=tools or NoTool())
    plugin = Plugin(
        "kit",
        ComposedSource(),
        version="1.0.0",
        components=(agent, *beside),
        extensions={"claude": sections} if sections else {},
    )
    return Marketplace("copilot", "tools", (plugin,))


def claude(source: Marketplace, root: Path) -> tuple[dict[str, bytes], tuple[Finding, ...]]:
    """The files of the plugin on Claude by their path in it, and the findings."""
    projection = HOSTS["claude"].project(source, root)
    return {
        path.removeprefix("plugins/kit/"): file.data for path, file in projection.files.items()
    }, projection.findings


def components(source: Marketplace, root: Path) -> set[tuple[Kind, str]]:
    """What Claude gets, by an ingest of the projection."""
    files = HOSTS["claude"].project(source, root).files
    (plugin,) = HOSTS["claude"].ingest(Memory(files)).plugins
    return {(component.kind, component.path) for component in plugin.components}


def manifest_of(files: dict[str, bytes]) -> JsonObject:
    value = load(files[".claude-plugin/plugin.json"], "plugin.json")
    assert isinstance(value, dict)
    return value


LISTS: dict[str, tuple[Json, Json]] = {
    "the one path": ([f"./{CRITIC}"], []),
    "a string": (f"./{CRITIC}", []),
    "another spelling": (["././agents//critic.md"], []),
    "beside another": ([f"./{CRITIC}", "./more/aide.md"], ["./more/aide.md"]),
    "only another": (["./more/aide.md"], ["./more/aide.md"]),
    "none": ([], []),
}


@pytest.mark.parametrize(
    "tools", [NoTool(), NativeTools("copilot", ("github/*",))], ids=["no", "x"]
)
@pytest.mark.parametrize(("value", "kept"), LISTS.values(), ids=LISTS)
def test_no_manifest_names_an_agent_that_is_not_written(
    value: Json, kept: Json, tools: Tools, tmp_path: Path
) -> None:
    """An empty list stays. Without the key, Claude would scan `agents/` again."""
    source = market(tmp_path, tools=tools, manifest={"agents": value})
    files, findings = claude(source, tmp_path)
    assert CRITIC not in files
    assert manifest_of(files)["agents"] == kept
    assert components(source, tmp_path) == set()
    named = [f.detail for f in findings if f.subject == "claude.manifest.agents"]
    assert len(named) == (value != kept)
    assert all("where the projection writes no agent for claude" in detail for detail in named)


def test_no_catalog_entry_names_an_agent_that_is_not_written(tmp_path: Path) -> None:
    source = market(tmp_path, entry={"agents": [f"./{CRITIC}"]})
    files, findings = claude(source, tmp_path)
    catalog = load(files[".claude-plugin/marketplace.json"], "catalog")
    assert isinstance(catalog, dict)
    assert isinstance(catalog["plugins"], list)
    (entry,) = catalog["plugins"]
    assert isinstance(entry, dict)
    assert entry["agents"] == []
    assert any(f.subject == "claude.entry.agents" for f in findings)


@pytest.mark.parametrize(
    "value", ["./agents", ["./agents/"], [1], None, {"a": "b"}, ["agents/critic.md"], ["./../x.md"]]
)
def test_a_list_that_claude_refuses_rejects(value: Json, tmp_path: Path) -> None:
    """The validator of Claude refuses each. xchg cannot say that none names the agent."""
    with pytest.raises(Rejected) as outcome:
        _ = claude(market(tmp_path, manifest={"agents": value}), tmp_path)
    assert outcome.value.code == "UNDECIDABLE_AGENT_LIST"


def test_a_file_that_claude_does_not_register_stays(tmp_path: Path) -> None:
    path = "helpers/critic.md"
    source = market(tmp_path, path)
    files, findings = claude(source, tmp_path)
    assert files[path].decode() == FILE
    assert components(source, tmp_path) == set()
    assert [(f.code, f.detail) for f in findings if f.subject == path] == [
        (
            Code.DROPPED,
            "Agent 'critic' has no tool on claude, and the documentation of claude has no form for "
            "that, so the file keeps its own header",
        ),
        (Code.REFERENCE_ONLY, "Claude does not discover a AGENT at this path"),
    ]


@pytest.mark.parametrize("path", ["helpers/critic.md", "agents/review/critic.md"])
def test_a_file_that_claude_registers_in_another_way_is_not_written(
    path: str, tmp_path: Path
) -> None:
    """The manifest can name any file, and Claude reads `agents/` at every depth."""
    manifest: JsonObject | None = {"agents": [f"./{path}"]} if "helpers" in path else None
    files, findings = claude(market(tmp_path, path, manifest=manifest), tmp_path)
    assert path not in files
    about = [f for f in findings if f.subject == path]
    assert [f.code for f in about] == [Code.DROPPED]
    assert about[0].detail.endswith("so the agent is not written")


def test_a_command_that_shares_the_file_stays(tmp_path: Path) -> None:
    path = "commands/check.md"
    source = market(tmp_path, path, beside=(Command("check", path, "source/critic.md"),))
    assert ir.decode(ir.encode(source)) == source
    files, _ = claude(source, tmp_path)
    assert files[path].decode() == FILE
    assert components(source, tmp_path) == {(Kind.COMMAND, path)}


def test_a_shared_file_leaves_the_list_of_agents_and_stays(tmp_path: Path) -> None:
    path = "commands/check.md"
    source = market(
        tmp_path,
        path,
        beside=(Command("check", path, "source/critic.md"),),
        manifest={"agents": [f"./{path}"]},
    )
    files, _ = claude(source, tmp_path)
    assert manifest_of(files)["agents"] == []
    assert components(source, tmp_path) == {(Kind.COMMAND, path)}


SHARED: dict[str, tuple[tuple[Component, ...], JsonObject | None]] = {
    "a command": ((Command("check", CRITIC, "source/critic.md"),), None),
    "the manifest": ((), {"commands": [f"./{CRITIC}"]}),
}


@pytest.mark.parametrize(("beside", "manifest"), SHARED.values(), ids=SHARED)
def test_a_shared_file_that_claude_would_register_as_the_agent_rejects(
    beside: tuple[Component, ...], manifest: JsonObject | None, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = claude(market(tmp_path, beside=beside, manifest=manifest), tmp_path)
    assert outcome.value.code == "SHARED_AGENT_FILE"


SPELLINGS = (
    "agents/critic.md",
    "./agents/critic.md",
    "././agents//critic.md",
    "./agents/review/../critic.md",
    "${CLAUDE_PLUGIN_ROOT}/agents/critic.md",
    "$CLAUDE_PLUGIN_ROOT/agents/critic.md",
    'cat "${CLAUDE_PLUGIN_ROOT}"/agents/critic.md | head',
    "sh -c 'cat \"${CLAUDE_PLUGIN_ROOT}/agents/critic.md\"'",
    "cd ${CLAUDE_PLUGIN_ROOT}; cat agents/critic.md",
    "agents\\critic.md",
    'cat "$(dirname "$0")/../agents/critic.md"',
    "cat ${CLAUDE_PLUGIN_ROOT}/../kit/agents/critic.md",
    "read(process.env.CLAUDE_PLUGIN_ROOT + '/agents/critic.md')",
    "type %CLAUDE_PLUGIN_ROOT%\\agents\\critic.md",
    "cat ${CLAUDE_PLUGIN_ROOT:-.}/agents/critic.md",
    "./agents/x+y/../critic.md",
    "./agents/a b/../critic.md",
    "cat ${CLAUDE_PLUGIN_ROOT}/agents/critic.md x+y/../z",
    "./Agents/critic.md",
    "**/*.md",
    "*/critic.md",
    "cat {agents,commands}/critic.md",
    "./agents",
    "./agents/",
    "./",
    "${CLAUDE_PLUGIN_ROOT}",
    "${CLAUDE_PLUGIN_ROOT}/agents/",
    "cat agents/*.md",
    "cat ${CLAUDE_PLUGIN_ROOT}/*/critic.md",
)
"""Each form of a string that names the file, or a directory that holds it."""


def shapes(text: str) -> Iterator[Json]:
    """The string at each depth from 1 to 4, below each mix of objects and lists."""
    for depth in range(4):
        for steps in product(("object", "list"), repeat=depth):
            value: Json = text
            for step in steps:
                value = {"source": value, "on": True} if step == "object" else [1, None, value]
            yield value


@pytest.mark.parametrize("part", ["manifest", "entry"])
@pytest.mark.parametrize("text", SPELLINGS)
def test_a_string_at_any_depth_that_names_the_file_rejects(
    text: str, part: str, tmp_path: Path
) -> None:
    for key in ("commands", "custom"):
        for value in shapes(text):
            fields: JsonObject = {"agents": [f"./{CRITIC}"], key: value}
            manifest, entry = (fields, None) if part == "manifest" else (None, fields)
            with pytest.raises(Rejected) as outcome:
                _ = claude(market(tmp_path, manifest=manifest, entry=entry), tmp_path)
            assert outcome.value.code == "SHARED_AGENT_FILE", value


@pytest.mark.parametrize("text", [s.replace("agents", "aides") for s in SPELLINGS[:18]])
def test_a_named_file_outside_the_scan_stays_and_leaves_the_list(text: str, tmp_path: Path) -> None:
    path = "aides/critic.md"
    for value in shapes(text):
        source = market(tmp_path, path, manifest={"agents": [f"./{path}"], "custom": value})
        files, _ = claude(source, tmp_path)
        assert path in files
        assert manifest_of(files)["agents"] == []
        assert manifest_of(files)["custom"] == value


def test_a_command_of_a_hook_that_names_the_file_rejects(tmp_path: Path) -> None:
    command: JsonObject = {"type": "command", "command": f"cat ${{CLAUDE_PLUGIN_ROOT}}/{CRITIC}"}
    with pytest.raises(Rejected) as outcome:
        _ = claude(market(tmp_path, manifest={"hooks": {"Stop": [{"hooks": [command]}]}}), tmp_path)
    assert outcome.value.code == "SHARED_AGENT_FILE"


@pytest.mark.parametrize("value", ["agents", ["agents"]], ids=["a string", "a list"])
def test_one_word_is_a_directory_in_a_field_of_paths(value: Json, tmp_path: Path) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = claude(market(tmp_path, manifest={"commands": value}), tmp_path)
    assert outcome.value.code == "SHARED_AGENT_FILE"


OTHERS: dict[str, Json] = {
    "another file": "./agents/critic.md.txt",
    "another directory": "./subagents/critic.md",
    "a hidden directory": "./.agents/critic.md",
    "a longer name": "./agents/critic.mdx",
    "a word": "agents",
    "a directory beside it": "./agents/critic",
    "a command of Claude": "Use /agents to see them.",
    "another tree": "./other/agents/critic.md",
    "a page": "https://example.com/agents/critic.md",
    "a command in the root": "cd ${CLAUDE_PLUGIN_ROOT} && ./check.sh",
    "a pattern for other files": "**/*.ts",
    "a matcher of a hook": "*",
    "a schedule": "*/5 * * * *",
    "bold text": "Runs **fast** checks.",
    "an ellipsis": "main..topic",
    "no string": [1, 1.5, True, None, {}],
}


@pytest.mark.parametrize("value", OTHERS.values(), ids=OTHERS)
def test_a_string_that_names_another_file_does_not_keep_it(value: Json, tmp_path: Path) -> None:
    files, _ = claude(market(tmp_path, manifest={"custom": value}), tmp_path)
    assert CRITIC not in files


@pytest.mark.parametrize("manifestless", [False, True], ids=["manifest", "entry"])
def test_what_is_written_never_names_a_file_that_is_not(
    *, manifestless: bool, tmp_path: Path
) -> None:
    """The check reads the output, so it also finds a field that no rule looked at before."""
    source = market(tmp_path)
    (plugin,) = source.plugins
    sections: JsonObject = {"claude": {"manifestless": True}} if manifestless else {}
    plugin = (
        replace(plugin, description=f"The prompt is in {CRITIC}.", extensions=sections)
        if manifestless
        else replace(plugin, keywords=(CRITIC,))
    )
    with pytest.raises(Rejected) as outcome:
        _ = claude(replace(source, plugins=(plugin,)), tmp_path)
    assert outcome.value.code == "WITHHELD_FILE_NAMED"


def test_an_agent_with_tools_below_a_subfolder_is_registered(tmp_path: Path) -> None:
    """Claude reads `agents/` at every depth, so no finding may say that it does not."""
    path = "agents/review/critic.md"
    files, findings = claude(market(tmp_path, path, OnlyTools((Capability.READ,))), tmp_path)
    assert path in files
    assert not [f for f in findings if f.code is Code.REFERENCE_ONLY]


def test_an_agent_below_a_subfolder_keeps_its_skills(tmp_path: Path) -> None:
    skill = Skill("look", "skills/look", "source/look", invocation=Invocation.IMPLICIT, governs=())
    (tmp_path / "source/look").mkdir(parents=True)
    _ = (tmp_path / "source/look/SKILL.md").write_text(
        "---\nname: look\ndescription: Look.\n---\nX.\n"
    )
    source = market(tmp_path, "agents/review/critic.md", EveryTool(), beside=(skill,))
    (plugin,) = source.plugins
    agent = replace(plugin.of(Agent)[0], skills=("look",))
    plugin = replace(plugin, components=(agent, skill))
    files, findings = claude(replace(source, plugins=(plugin,)), tmp_path)
    assert b"- look" in files["agents/review/critic.md"]
    assert not [f for f in findings if "preloads" in f.detail]
