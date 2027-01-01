"""Without `plugin.json`, the hooks of a catalog entry hide `hooks/hooks.json` from Claude.

With a `plugin.json` Claude lists both, whatever its `hooks` key says. So the file that an agent
without a tool needs would uncover hooks. docs/evaluation.md has the measurement.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from xchg.hosts import HOSTS
from xchg.ir import (
    Agent,
    Apps,
    ComposedSource,
    EveryTool,
    FileRef,
    Hooks,
    InheritedModel,
    Marketplace,
    NoTool,
    Plugin,
)
from xchg.jsonvalue import Rejected, dumps
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection
    from xchg.ir import Tools
    from xchg.jsonvalue import Json, JsonObject

FILE = "hooks/hooks.json"
MANIFEST = "plugins/kit/.claude-plugin/plugin.json"
CRITIC = "---\nname: critic\ndescription: Look.\n---\nFind it.\n"


def document(event: str) -> JsonObject:
    return {event: [{"hooks": [{"type": "command", "command": "true"}]}]}


def composed(root: Path, hooks: Json, tools: Tools, *, file: str, registered: bool) -> Marketplace:
    """A plugin whose entry is its manifest, with a hook file as a component or a support file."""
    (root / "source").mkdir(exist_ok=True)
    _ = (root / "source/critic.md").write_text(CRITIC)
    _ = (root / "source/hooks.json").write_bytes(dumps({"hooks": document("SessionStart")}))
    agent = Agent(
        "critic",
        "agents/critic.md",
        "source/critic.md",
        description="Look.",
        tools=tools,
        model=InheritedModel(),
        skills=(),
        apps=Apps.HOST_DEFAULT,
    )
    source = "source/hooks.json"
    plugin = Plugin(
        "kit",
        ComposedSource(),
        components=(agent, Hooks("hooks", file, source)) if registered else (agent,),
        files=() if registered else (FileRef(file, source),),
        extensions={"claude": {"manifestless": True, "entry": {"hooks": hooks}}},
    )
    return Marketplace("claude", "tools", (plugin,))


def claude(source: Marketplace, root: Path) -> Projection:
    return HOSTS["claude"].project(source, root)


@pytest.mark.parametrize("registered", [True, False])
def test_a_new_manifest_does_not_uncover_the_hooks_that_an_entry_hides(
    tmp_path: Path, *, registered: bool
) -> None:
    source = composed(tmp_path, document("Stop"), NoTool(), file=FILE, registered=registered)
    with pytest.raises(Rejected) as outcome:
        _ = claude(source, tmp_path)
    assert outcome.value.code == "HIDDEN_HOOKS"
    assert outcome.value.message == (
        "kit: agent 'agents/critic.md' has no tool, so Claude needs a plugin.json, and with one "
        "'claude plugin details' of Claude Code 2.1.358 also lists the hooks of hooks/hooks.json, "
        "which the hooks of the entry hide"
    )


@pytest.mark.parametrize("hooks", [{}, "./other.json", [document("Stop")]])
def test_an_entry_that_hides_nothing_gets_its_manifest(hooks: Json, tmp_path: Path) -> None:
    """Claude lists the hooks of the file, with and without a `plugin.json`, and no other ones."""
    source = composed(tmp_path, hooks, NoTool(), file=FILE, registered=True)
    assert MANIFEST in claude(source, tmp_path).files


def test_hooks_of_an_entry_without_a_default_file_get_a_manifest(tmp_path: Path) -> None:
    source = composed(
        tmp_path, document("Stop"), NoTool(), file="kept/hooks.json", registered=False
    )
    assert MANIFEST in claude(source, tmp_path).files


def test_no_manifest_is_written_when_each_agent_has_a_form(tmp_path: Path) -> None:
    """The entry stays the manifest, so its hooks still hide the file."""
    source = composed(tmp_path, document("Stop"), EveryTool(), file=FILE, registered=False)
    assert MANIFEST not in claude(source, tmp_path).files


def test_an_ingested_plugin_gets_no_manifest(tmp_path: Path) -> None:
    """Claude gives an agent of its own no tool only by its file, so nothing withholds that agent."""
    source = composed(tmp_path, document("Stop"), EveryTool(), file=FILE, registered=False)
    files = claude(source, tmp_path).files
    path = "plugins/kit/agents/critic.md"
    header = CRITIC.replace("Look.\n", "Look.\ntools: Read\ndisallowedTools: Read\n")
    files[path] = type(files[path])(header.encode(), files[path].mode)
    del files[".claude-plugin/xchg-lock.json"]
    for name, file in files.items():
        (tmp_path / "tree" / name).parent.mkdir(parents=True, exist_ok=True)
        _ = (tmp_path / "tree" / name).write_bytes(file.data)
    local = HOSTS["claude"].ingest(Memory(files))
    assert [agent.tools for agent in local.plugins[0].of(Agent)] == [NoTool()]
    assert MANIFEST not in claude(local, tmp_path / "tree").files
