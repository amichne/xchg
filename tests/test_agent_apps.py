"""An agent without app connectors: Codex gets the key, and each other host gets a finding."""

from __future__ import annotations

import json
import tomllib
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from support import CASES, IR_CASES, case_spec, market

from xchg import agenttoml, ir
from xchg.agentfile import Instructions
from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.ir import Agent, Apps, Marketplace
from xchg.jsonvalue import Rejected
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection

TABLE = b"\n[features]\napps = false\n"
"""What Codex gets after the three keys."""
WITH_AGENTS = [case for case in CASES if any(p.of(Agent) for p in market(case).plugins)]
PAIRS = [(case, target) for case in WITH_AGENTS for target in HOSTS]
NO_FIELD = "xchg knows no {} field for that, so no file states it for {}"


def with_apps(source: Marketplace, apps: Apps) -> Marketplace:
    """The marketplace in which each agent has this value."""
    return replace(
        source,
        plugins=tuple(
            replace(
                plugin,
                components=tuple(
                    replace(component, apps=apps) if isinstance(component, Agent) else component
                    for component in plugin.components
                ),
            )
            for plugin in source.plugins
        ),
    )


def outcome(source: Marketplace, target: str, case: Path) -> Projection | str:
    """The projection, or the code of its rejection."""
    try:
        return HOSTS[target].project(source, case / "input")
    except Rejected as error:
        return error.code


def _ids(value: object) -> str:
    return value if isinstance(value, str) else getattr(value, "name", str(value))


@pytest.mark.parametrize(("case", "target"), PAIRS, ids=_ids)
def test_each_agent_has_the_key_or_exactly_one_finding(case: Path, target: str) -> None:
    """Nothing else changes, so no host gets a file with a key that it does not read."""
    source = market(case)
    unstated = outcome(with_apps(source, Apps.HOST_DEFAULT), target, case)
    off = outcome(with_apps(source, Apps.OFF), target, case)
    if isinstance(unstated, str) or isinstance(off, str):
        assert off == unstated
        return
    layout = HOSTS[target].convention.layout
    assert off.files.keys() == unstated.files.keys()
    changed = {
        path
        for path, file in off.files.items()
        if file != unstated.files[path] and path != layout.lock_path(source.name)
    }
    for path in changed:
        assert off.files[path].data == unstated.files[path].data + TABLE
    lost = [f for f in off.findings if f not in unstated.findings]
    assert [f for f in unstated.findings if f not in off.findings] == []
    assert all(f.code is Code.DROPPED and "app connectors off" in f.detail for f in lost)
    stated = {
        (plugin.name, agent.path)
        for plugin in source.plugins
        for agent in plugin.of(Agent)
        if target == "codex"
        and f"{layout.tree(source.name)}/{plugin.name}/{agenttoml.path(agent.path, plugin.name)}"
        in changed
    }
    assert len(stated) == len(changed)
    agents = [(p.name, agent.path) for p in source.plugins for agent in p.of(Agent)]
    assert sorted([*((f.plugin, f.subject) for f in lost), *stated]) == sorted(agents)


def test_codex_gets_the_table_only_in_the_files_of_agents_with_off() -> None:
    """A case with no instructions has a finding there, and every other one has the key."""
    case = next(case for case in IR_CASES if case.name == "composed-agent-apps")
    projection = HOSTS["codex"].project(market(case), case / "input")
    states = {
        path.rpartition("/")[2]: tomllib.loads(file.data.decode()).get("features")
        for path, file in projection.files.items()
        if path.endswith(".toml")
    }
    off = {"apps": False}
    assert states == {
        "closed.toml": off,
        "limited.toml": off,
        "open.toml": None,
        "toolless.toml": off,
    }
    assert [f.detail for f in projection.findings if "app connectors" in f.detail] == [
        "Agent 'silent' has app connectors off: codex registers no such agent"
    ]


@pytest.mark.parametrize("target", [name for name in HOSTS if name != "codex"])
def test_a_host_without_the_key_says_why(target: str) -> None:
    case = next(case for case in IR_CASES if case.name == "composed-agent-apps")
    projection = HOSTS[target].project(market(case), case / "input")
    reasons = {
        f.subject: f.detail.partition("has app connectors off: ")[2]
        for f in projection.findings
        if "app connectors off" in f.detail
    }
    plain = NO_FIELD.format(target, target)
    expected = {f"agents/{name}.md": plain for name in ("closed", "limited", "silent", "toolless")}
    if target == "claude":
        expected["agents/toolless.md"] = "claude gets no such agent"
    assert reasons == expected


def test_an_agent_at_a_path_that_the_target_does_not_register_loses_the_value() -> None:
    case = next(case for case in WITH_AGENTS if case.name == "composed-preload-in-part")
    source = with_apps(market(case), Apps.OFF)
    projection = HOSTS["claude"].project(source, case / "input")
    (detail,) = [
        f.detail
        for f in projection.findings
        if f.subject == "helpers/scout.md" and "connectors" in f.detail
    ]
    assert detail.endswith("has app connectors off: claude registers no agent at this path")


def test_the_writer_adds_only_the_table() -> None:
    plain, closed = (
        agenttoml.document("critic", "Look.", Instructions("Find it.\n"), apps)
        for apps in (Apps.HOST_DEFAULT, Apps.OFF)
    )
    assert b"features" not in plain
    assert closed == plain + TABLE
    assert tomllib.loads(closed.decode())["features"] == {"apps": False}


@pytest.mark.parametrize(("case", "target"), PAIRS, ids=_ids)
def test_no_ingest_gives_an_agent_that_states_its_apps(case: Path, target: str) -> None:
    """The files of these hosts have no key for it, and Codex gives no agent at all."""
    projection = outcome(with_apps(market(case), Apps.OFF), target, case)
    if isinstance(projection, str):
        return
    agents = [
        agent
        for plugin in HOSTS[target].ingest(Memory(projection.files)).plugins
        for agent in plugin.of(Agent)
    ]
    assert {agent.apps for agent in agents} <= {Apps.HOST_DEFAULT}
    assert not (target == "codex" and agents)


@pytest.mark.parametrize("apps", Apps)
def test_the_document_keeps_the_value(apps: Apps) -> None:
    for case in WITH_AGENTS:
        source = with_apps(market(case), apps)
        assert ir.decode(ir.encode(source)) == source


@pytest.mark.parametrize("value", ["ON", "off", "", None, False, {"features": {"apps": False}}])
def test_another_value_rejects_by_its_name(value: object) -> None:
    case = next(case for case in WITH_AGENTS if case_spec(case)[0] == "claude")
    document = json.loads(json.dumps(ir.encode(market(case))))
    agents = [
        component
        for plugin in document["plugins"]
        for component in plugin.get("components", [])
        if component["kind"] == "AGENT"
    ]
    agents[0]["apps"] = value
    with pytest.raises(Rejected) as rejection:
        _ = ir.decode(document)
    assert rejection.value.code == "INVALID_SHAPE"
    assert ".apps" in rejection.value.message
    if value == "ON":
        assert rejection.value.message.endswith("is 'ON', not one of HOST_DEFAULT, OFF")


def test_a_local_agent_of_claude_keeps_its_file_and_loses_the_value() -> None:
    """A projection to the origin host is no exception."""
    case = next(case for case in WITH_AGENTS if case.name == "claude-basic")
    source = with_apps(market(case), Apps.OFF)
    projection = HOSTS["claude"].project(source, case / "input")
    unstated = HOSTS["claude"].project(market(case), case / "input")
    assert projection.files == unstated.files
    agents = [agent for plugin in source.plugins for agent in plugin.of(Agent)]
    assert agents
    lost = [f.subject for f in projection.findings if f.code is Code.DROPPED]
    assert lost == [agent.path for agent in agents]
