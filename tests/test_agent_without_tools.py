"""Claude has no form for an agent without a tool. So Claude may not register one, by any way.

A file that Claude finds without `tools` gives the agent every tool. The projection keeps that file,
and a list in the manifest replaces the scan that would find it.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from xchg import ir
from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.ir import (
    Agent,
    Apps,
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
    apps=Apps.HOST_DEFAULT,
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


COMMANDS: dict[str, JsonObject] = {
    "an object": {"commands": {"check": {"source": f"./{CRITIC}"}}},
    "its directory": {"commands": "./agents/."},
    "a hook command": {
        "hooks": {"Stop": [{"hooks": [{"type": "command", "command": f"cat ../{CRITIC}"}]}]}
    },
    "nothing": {},
}


def findings_about(findings: tuple[Finding, ...], subject: str) -> list[Code]:
    return [finding.code for finding in findings if finding.subject == subject]


@pytest.mark.parametrize(
    "tools", [NoTool(), NativeTools("copilot", ("github/*",))], ids=["no", "x"]
)
@pytest.mark.parametrize("manifest", COMMANDS.values(), ids=COMMANDS)
def test_the_file_stays_and_an_empty_list_replaces_the_scan(
    manifest: JsonObject, tools: Tools, tmp_path: Path
) -> None:
    """No field can name an absent file, in any spelling, because no file goes."""
    source = market(tmp_path, tools=tools, manifest=manifest or None)
    files, findings = claude(source, tmp_path)
    assert files[CRITIC].decode() == FILE
    assert manifest_of(files)["agents"] == []
    assert {key: manifest_of(files)[key] for key in manifest} == manifest
    assert not {kind for kind, _ in components(source, tmp_path)} & {Kind.AGENT}
    assert set(findings_about(findings, CRITIC)) == {Code.DROPPED, Code.REFERENCE_ONLY}
    assert findings_about(findings, "claude.manifest.agents") == [Code.DERIVED]


LISTS: dict[str, tuple[Json, Json]] = {
    "the one path": ([f"./{CRITIC}"], []),
    "a string": (f"./{CRITIC}", []),
    "beside another": ([f"./{CRITIC}", "./more/aide.md"], ["./more/aide.md"]),
    "another spelling of another": (["././more/aide.md"], ["./more/aide.md"]),
    "a name that is close": (
        ["./agents/critic2.md", "./agents/critics/critic.md"],
        ["./agents/critic2.md", "./agents/critics/critic.md"],
    ),
    "only another, as a string": ("./more/aide.md", "./more/aide.md"),
    "another order": (["./z.md", "./a.md"], ["./z.md", "./a.md"]),
    "none": ([], []),
}


@pytest.mark.parametrize(("value", "kept"), LISTS.values(), ids=LISTS)
def test_the_list_of_a_manifest_keeps_what_claude_may_register(
    value: Json, kept: Json, tmp_path: Path
) -> None:
    """A path that is no agent of the IR was registered by its author, so it stays."""
    manifest: JsonObject = {"agents": value, "commands": [f"./{CRITIC}"]}
    files, findings = claude(market(tmp_path, manifest=manifest), tmp_path)
    assert CRITIC in files
    assert manifest_of(files)["agents"] == kept
    assert manifest_of(files)["commands"] == [f"./{CRITIC}"]
    changed = [Code.REWRITTEN] if value != kept else []
    assert findings_about(findings, "claude.manifest.agents") == changed


def beside(path: str) -> Agent:
    """An agent with tools, from the same source file."""
    name = path.rsplit("/", 1)[-1].removesuffix(".md")
    return replace(AGENT, name=name, path=path, tools=OnlyTools((Capability.READ,)))


OTHERS = tuple(
    map(beside, ["helpers/c.md", "agents/b.md", "agents/review/deep/a.md", "agents/review/a b.md"])
)


def test_each_agent_with_tools_that_claude_scans_is_in_the_list(tmp_path: Path) -> None:
    """Each one by its own file, also below a subfolder. Claude did not scan `helpers/`."""
    files, findings = claude(market(tmp_path, beside=OTHERS), tmp_path)
    assert manifest_of(files)["agents"] == [
        "./agents/b.md",
        "./agents/review/a b.md",
        "./agents/review/deep/a.md",
    ]
    assert findings_about(findings, "helpers/c.md") == [Code.REFERENCE_ONLY, Code.REWRITTEN]
    renamed = [f.subject for f in findings if "without its folders" in f.detail]
    assert renamed == ["agents/review/a b.md", "agents/review/deep/a.md"]


def test_an_agent_that_the_list_lacks_is_not_registered(tmp_path: Path) -> None:
    """The key replaces the scan, so a place below `agents/` is not enough, with or without tools."""
    for source in (
        market(tmp_path, beside=OTHERS, manifest={"agents": ["./helpers/c.md"]}),
        market(tmp_path, beside=OTHERS[1:], manifest={"agents": ["./helpers/c.md"]}),
        market(tmp_path, "agents/b.md", EveryTool(), manifest={"agents": ["./helpers/c.md"]}),
    ):
        files, findings = claude(source, tmp_path)
        assert manifest_of(files)["agents"] == ["./helpers/c.md"]
        assert Code.REFERENCE_ONLY in findings_about(findings, "agents/b.md")
        assert Code.REFERENCE_ONLY not in findings_about(findings, "helpers/c.md")
        assert not {kind for kind, _ in components(source, tmp_path)} & {Kind.AGENT}


def test_no_list_is_added_when_each_agent_has_a_form(tmp_path: Path) -> None:
    none: tuple[JsonObject | None, ...] = (None, {})
    for manifest in none:
        files, findings = claude(
            market(tmp_path, tools=EveryTool(), beside=OTHERS, manifest=manifest), tmp_path
        )
        assert "agents" not in manifest_of(files)
        assert findings_about(findings, "claude.manifest.agents") == []


def entry_of(files: dict[str, bytes]) -> JsonObject:
    catalog = load(files[".claude-plugin/marketplace.json"], "catalog")
    assert isinstance(catalog, dict)
    assert isinstance(catalog["plugins"], list)
    (entry,) = catalog["plugins"]
    assert isinstance(entry, dict)
    return entry


def test_the_list_of_an_entry_goes_to_the_manifest(tmp_path: Path) -> None:
    """An entry only adds agents. So its list cannot stop a scan, and the manifest gets one list."""
    entry: JsonObject = {"agents": [f"./{CRITIC}", "./more/aide.md"], "strict": False}
    files, findings = claude(market(tmp_path, beside=OTHERS[1:2], entry=entry), tmp_path)
    assert entry_of(files).keys() == {"name", "source", "strict"}
    assert manifest_of(files)["agents"] == ["./agents/b.md", "./more/aide.md"]
    assert findings_about(findings, "claude.entry.agents") == [Code.REWRITTEN]
    assert findings_about(findings, "claude.entry.strict") == []


SPELLED = {
    "a case of the directory": (CRITIC, "./Agents/critic.md"),
    "a case of the file": (CRITIC, "./agents/CRITIC.md"),
    "a dot": (CRITIC, "./agents/./critic.md"),
    "an empty part": (CRITIC, "./agents//critic.md"),
    "another composition": ("agents/cr\u00edtico.md", "./agents/cri\u0301tico.md"),
}


@pytest.mark.parametrize(("path", "text"), SPELLED.values(), ids=SPELLED)
def test_another_spelling_of_an_agent_without_a_tool_rejects(
    path: str, text: str, tmp_path: Path
) -> None:
    """On a disk that ignores case it is the same file, so a list with it would register it."""
    forms: tuple[Json, ...] = (text, [text], ["./more/aide.md", text])
    for value in forms:
        fields: JsonObject = {"agents": value}
        for manifest, entry in ((fields, None), (None, fields)):
            with pytest.raises(Rejected) as outcome:
                _ = claude(market(tmp_path, path, manifest=manifest, entry=entry), tmp_path)
            assert outcome.value.code == "UNDECIDABLE_AGENT_LIST"
    files, _ = claude(market(tmp_path, path, EveryTool(), manifest={"agents": [text]}), tmp_path)
    assert manifest_of(files)["agents"] == [text]


def test_an_agent_with_tools_gets_its_own_path_in_the_list(tmp_path: Path) -> None:
    source = market(tmp_path, beside=OTHERS[1:2], manifest={"agents": ["./agents/./b.md"]})
    files, _ = claude(source, tmp_path)
    assert manifest_of(files)["agents"] == ["./agents/b.md"]
    source = market(tmp_path, beside=OTHERS[1:2], manifest={"agents": ["./agents/B.md"]})
    with pytest.raises(Rejected) as outcome:
        _ = claude(source, tmp_path)
    assert outcome.value.code == "UNDECIDABLE_AGENT_LIST"


OWN = "Lists the agents for Claude again, "
AGAIN: dict[str, tuple[Json, str]] = {
    "another spelling": (["./agents/./b.md"], "with each path as xchg spells it"),
    "an agent without a tool": (
        ["./agents/b.md", f"./{CRITIC}"],
        "without an agent that has no tool",
    ),
    "both": (
        ["./agents/./b.md", f"./{CRITIC}"],
        "without an agent that has no tool, and with each path as xchg spells it",
    ),
}


@pytest.mark.parametrize(("value", "why"), AGAIN.values(), ids=AGAIN)
def test_the_finding_about_a_list_says_what_changed(value: Json, why: str, tmp_path: Path) -> None:
    source = market(tmp_path, beside=OTHERS[1:2], manifest={"agents": value})
    files, findings = claude(source, tmp_path)
    assert manifest_of(files)["agents"] == ["./agents/b.md"]
    details = [f.detail for f in findings if f.subject == "claude.manifest.agents"]
    assert details == [OWN + why]


def test_the_finding_about_a_list_names_the_agents_of_the_entry(tmp_path: Path) -> None:
    fields: tuple[JsonObject, JsonObject] = ({"agents": []}, {"agents": ["./more/aide.md"]})
    files, findings = claude(market(tmp_path, manifest=fields[0], entry=fields[1]), tmp_path)
    assert manifest_of(files)["agents"] == ["./more/aide.md"]
    details = [f.detail for f in findings if f.subject == "claude.manifest.agents"]
    assert details == [OWN + "with the agents of the entry"]


def test_no_list_has_two_files_that_a_disk_can_take_for_one(tmp_path: Path) -> None:
    """The list has the agent with tools, and there it would name the agent without a tool."""
    with pytest.raises(Rejected) as outcome:
        _ = claude(market(tmp_path, beside=(beside("agents/Critic.md"),)), tmp_path)
    assert outcome.value.code == "UNDECIDABLE_AGENT_LIST"


def test_a_new_manifest_gets_each_field_that_an_entry_cannot_give(tmp_path: Path) -> None:
    """Claude joins `commands` of the entry. In the manifest the key would replace a scan."""
    servers: Json = {"docs": {"command": "docs"}}
    moved: JsonObject = {"mcpServers": servers, "lspServers": {}, "userConfig": {}, "channels": []}
    forms: tuple[tuple[JsonObject, Json], ...] = (({"commands": ["./x.md"]}, None), ({}, False))
    for stays, strict in forms:
        source = market(tmp_path)
        (plugin,) = source.plugins
        entry: JsonObject = {"category": "x", "strict": False, **moved, **stays}
        sections: JsonObject = {"claude": {"entry": entry, "manifestless": True}}
        source = replace(source, plugins=(replace(plugin, extensions=sections),))
        files, findings = claude(source, tmp_path)
        written = manifest_of(files)
        assert {key: written.get(key) for key in moved} == moved
        assert not entry_of(files).keys() & moved.keys()
        assert entry_of(files)["category"] == "x"
        assert entry_of(files).get("commands") == stays.get("commands")
        assert entry_of(files).get("strict") == strict
        assert "commands" not in written
        (note,) = [f for f in findings if f.subject == ".claude-plugin/plugin.json"]
        assert note.code is Code.DERIVED
        assert all(key in note.detail for key in moved)
        dropped = [Code.DROPPED] if strict is None else []
        assert findings_about(findings, "claude.entry.strict") == dropped


DETAILS = "beside a plugin.json 'claude plugin details' of Claude Code 2.1.358 lists "
LISTED = "{0!r}, because " + DETAILS + "an inline server of the entry only if the plugin has no {1}"
DOCUMENTED = (
    "{0!r}, because the documentation of Claude says that it does not apply in an entry beside a "
    "plugin.json"
)
UNNAMED = (
    "{0!r}, because the documentation of Claude does not name it among the fields of an entry that "
    "join a plugin.json"
)
MOVED = {
    "mcpServers": LISTED.format("mcpServers", ".mcp.json"),
    "lspServers": LISTED.format("lspServers", ".lsp.json"),
    **{key: DOCUMENTED.format(key) for key in ("channels", "userConfig")},
    **{
        key: UNNAMED.format(key)
        for key in ("experimental", "monitors", "network", "types", "workflows")
    },
}


def test_the_finding_says_for_each_field_why_it_moved(tmp_path: Path) -> None:
    """A measurement and a page of the vendor are different evidence, and they disagree on a server."""
    entry: JsonObject = {key: {"docs": {"command": "docs"}} for key in MOVED}
    source = market(tmp_path)
    (plugin,) = source.plugins
    sections: JsonObject = {"claude": {"entry": entry, "manifestless": True}}
    source = replace(source, plugins=(replace(plugin, extensions=sections),))
    files, findings = claude(source, tmp_path)
    assert manifest_of(files).keys() >= MOVED.keys()
    (note,) = [f for f in findings if f.subject == ".claude-plugin/plugin.json"]
    assert note.detail == (
        "Written because only this file can keep Claude from an agent without a tool. It gets "
        "these fields of the entry: " + "; ".join(MOVED[key] for key in sorted(MOVED))
    )


INLINE: JsonObject = {"docs": {"command": "docs"}}
ONLY_INLINE = DETAILS + "an inline server of the entry only if the plugin has no {}"
NO_PATH = DETAILS + "no server of a file that the entry names"
REFUSED = "Claude Code 2.1.358 installs no plugin whose entry has this value"
SERVERS: dict[str, tuple[Json, str]] = {
    "inline": (INLINE, ", because " + ONLY_INLINE),
    "a path": ("./servers.json", ", because " + NO_PATH),
    "a list of inline": ([INLINE], ", because " + ONLY_INLINE),
    "a list of paths": (["./a.json", "./b.json"], ", because " + NO_PATH),
    "both": (["./a.json", INLINE], ", because " + ONLY_INLINE + ", and " + NO_PATH),
    "an empty object": ({}, ", which names no server"),
    "an empty list": ([], ", which names no server"),
    "null": (None, ", because " + REFUSED),
    "a truth value": (True, ", because " + REFUSED),
    "a number": (1, ", because " + REFUSED),
    "a list with null": ([INLINE, None], ", because " + REFUSED),
    "a list in a list": ([[INLINE]], ", because " + REFUSED),
}


@pytest.mark.parametrize(
    ("field", "file"), [("mcpServers", ".mcp.json"), ("lspServers", ".lsp.json")]
)
@pytest.mark.parametrize(("value", "why"), SERVERS.values(), ids=SERVERS)
def test_the_finding_about_servers_is_about_the_form_of_the_value(
    value: Json, why: str, field: str, file: str, tmp_path: Path
) -> None:
    """Claude lists the server of a file, or an inline one, under different conditions."""
    source = market(tmp_path)
    (plugin,) = source.plugins
    sections: JsonObject = {"claude": {"entry": {field: value}, "manifestless": True}}
    source = replace(source, plugins=(replace(plugin, extensions=sections),))
    files, findings = claude(source, tmp_path)
    assert manifest_of(files)[field] == value
    (note,) = [f for f in findings if f.subject == ".claude-plugin/plugin.json"]
    assert note.detail.partition("fields of the entry: ")[2] == repr(field) + why.format(file)


@pytest.mark.parametrize("target", HOSTS)
def test_a_file_that_the_list_of_its_author_lacks_is_reported(target: str, tmp_path: Path) -> None:
    """It is no agent of Claude, so an ingest gives a file, and each projection says so."""
    files, _ = claude(market(tmp_path, tools=EveryTool(), beside=OTHERS[1:3]), tmp_path)
    files[".claude-plugin/plugin.json"] = (
        b'{"name": "kit", "version": "1.0.0", "agents": ["./agents/b.md"]}'
    )
    del files[".claude-plugin/xchg-lock.json"]
    for path, data in files.items():
        at = tmp_path / ("" if path.startswith(".claude-plugin/m") else "plugins/kit") / path
        at.parent.mkdir(parents=True, exist_ok=True)
        _ = at.write_bytes(data)
    local = HOSTS["claude"].ingest(tmp_path)
    assert [agent.path for agent in local.plugins[0].of(Agent)] == ["agents/b.md"]
    lacking = [
        (f.subject, f.code)
        for f in HOSTS[target].project(local, tmp_path).findings
        if "does not list this file" in f.detail
    ]
    assert lacking == [
        ("agents/critic.md", Code.REFERENCE_ONLY),
        ("agents/review/deep/a.md", Code.REFERENCE_ONLY),
    ]


def test_an_entry_adds_an_agent_to_the_list_of_the_manifest(tmp_path: Path) -> None:
    source = market(
        tmp_path, tools=EveryTool(), manifest={"agents": []}, entry={"agents": [f"./{CRITIC}"]}
    )
    files, findings = claude(source, tmp_path)
    assert (manifest_of(files)["agents"], entry_of(files)["agents"]) == ([], [f"./{CRITIC}"])
    assert not findings_about(findings, CRITIC)
    assert components(source, tmp_path) == {(Kind.AGENT, CRITIC)}


def test_a_plugin_without_a_manifest_gets_one_for_the_list(tmp_path: Path) -> None:
    """Without a manifest Claude scans `agents/`, whatever the entry says."""
    for tools, written in ((NoTool(), True), (EveryTool(), False)):
        source = market(tmp_path, tools=tools, entry={"category": "x"})
        (plugin,) = source.plugins
        sections: JsonObject = {"claude": {"entry": {"category": "x"}, "manifestless": True}}
        source = replace(source, plugins=(replace(plugin, extensions=sections),))
        files, _ = claude(source, tmp_path)
        assert (".claude-plugin/plugin.json" in files) is written
        if written:
            assert manifest_of(files)["agents"] == []
            assert components(source, tmp_path) == set()


def test_a_claude_plugin_changes_only_in_its_manifest(tmp_path: Path) -> None:
    """Claude also registers a file in a subfolder that is no agent of the IR, so the list has it."""
    files, _ = claude(market(tmp_path, tools=EveryTool(), beside=OTHERS[1:3]), tmp_path)
    for path, data in files.items():
        at = tmp_path / ("" if path.startswith(".claude-plugin/m") else "plugins/kit") / path
        at.parent.mkdir(parents=True, exist_ok=True)
        _ = at.write_bytes(data)
    local = HOSTS["claude"].ingest(tmp_path)
    (plugin,) = local.plugins
    changed = tuple(
        replace(agent, tools=NoTool()) if agent.path == CRITIC else agent
        for agent in plugin.of(Agent)
    )
    after, _ = claude(replace(local, plugins=(replace(plugin, components=changed),)), tmp_path)
    assert manifest_of(after)["agents"] == ["./agents/b.md", "./agents/review/deep/a.md"]
    assert {path for path in files if after.get(path) != files[path]} == {
        ".claude-plugin/plugin.json",
        ".claude-plugin/xchg-lock.json",
    }
    assert after.keys() == files.keys()


@pytest.mark.parametrize("part", ["manifest", "entry"])
@pytest.mark.parametrize(
    "value", ["./agents", ["./agents/"], [1], None, {"a": "b"}, ["agents/critic.md"], ["./../x.md"]]
)
def test_a_list_that_claude_refuses_rejects(value: Json, part: str, tmp_path: Path) -> None:
    """The validator of Claude refuses each. xchg cannot say which agents it registers."""
    fields: JsonObject = {"agents": value}
    manifest, entry = (fields, None) if part == "manifest" else (None, fields)
    with pytest.raises(Rejected) as outcome:
        _ = claude(market(tmp_path, manifest=manifest, entry=entry), tmp_path)
    assert outcome.value.code == "UNDECIDABLE_AGENT_LIST"
    files, _ = claude(market(tmp_path, tools=EveryTool(), manifest=manifest, entry=entry), tmp_path)
    assert (manifest_of(files) if part == "manifest" else entry_of(files))["agents"] == value


def test_a_file_that_claude_does_not_scan_stays(tmp_path: Path) -> None:
    path = "helpers/critic.md"
    source = market(tmp_path, path)
    files, findings = claude(source, tmp_path)
    assert files[path].decode() == FILE
    assert components(source, tmp_path) == set()
    assert [(f.code, f.detail) for f in findings if f.subject == path] == [
        (
            Code.DROPPED,
            "Agent 'critic' has no tool on claude, and the documentation of claude has no form for "
            "that, so claude does not register it",
        ),
        (Code.REFERENCE_ONLY, "Claude does not discover a AGENT at this path"),
    ]


@pytest.mark.parametrize("path", ["commands/check.md", CRITIC])
def test_a_command_can_share_the_file(path: str, tmp_path: Path) -> None:
    source = market(tmp_path, path, beside=(Command("check", path, "source/critic.md"),))
    assert ir.decode(ir.encode(source)) == source
    files, _ = claude(source, tmp_path)
    assert files[path].decode() == FILE
    assert manifest_of(files)["agents"] == []
    assert not {kind for kind, _ in components(source, tmp_path)} & {Kind.AGENT}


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
