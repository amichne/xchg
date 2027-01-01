"""Which files Copilot registers as agents, and a manifest that registers those of the IR."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from xchg import ir
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected
from xchg.normal import check
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection
    from xchg.jsonvalue import Json, JsonObject

TREE = ".github/plugin/kit/"
MANIFEST = TREE + "plugin.json"
AGENT_PLUGINS = "https://agent-plugins.org/schemas/{}/plugin.schema.json"
X, Y, Z = "agents/x.agent.md", "agents/y.md", "custom/z.md"
SUB, CUSTOM_SUB = "agents/sub/a.md", "custom/sub/b.md"
C, D, E = (f"com.github.copilot/agents/{name}" for name in ("c.agent.md", "d.md", "sub/e.md"))
W, XM, PACK, TXT = "custom/w.md", "agents/x.md", "pack.md/p.md", "agents/n.txt"
EVERY = (X, Y, Z, W, SUB, CUSTOM_SUB, PACK, TXT, "agents/u.MD", "agents/bare.md")


def write(root: Path, name: str, value: Json) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(value if isinstance(value, str) else json.dumps(value))


def document(path: str) -> str:
    name = path.rpartition("/")[2].split(".")[0]
    if name == "bare":
        return "Notes, and no frontmatter.\n"
    return f"---\nname: {name}\ndescription: Works.\n---\n"


def copilot(root: Path, manifest: JsonObject, *files: str) -> Path:
    """A Copilot marketplace with one plugin that holds these agent files."""
    entry: JsonObject = {"name": "kit", "source": "./.github/plugin/kit"}
    catalog: JsonObject = {"name": "tools", "owner": {"name": "Tools"}, "plugins": [entry]}
    write(root, ".github/plugin/marketplace.json", catalog)
    write(root, MANIFEST, {"name": "kit", **manifest})
    for path in files:
        write(root, TREE + path, document(path))
    return root


def agent(path: str) -> ir.Agent:
    return ir.Agent(
        path.rpartition("/")[2].removesuffix(".md"),
        path,
        description="Works.",
        tools=ir.EveryTool(),
        model=ir.InheritedModel(),
        skills=(),
    )


def kit(
    root: Path,
    agents: tuple[str, ...],
    *stored: str,
    origin: str = "claude",
    manifest: JsonObject | None = None,
    mark: Json = None,
) -> ir.Marketplace:
    """An IR plugin with these agents that also stores other files."""
    for path in (*agents, *stored):
        write(root, f"kit/{path}", document(path))
    extension: JsonObject = {} if manifest is None else {"manifest": manifest}
    if mark is not None:
        extension["agents"] = mark
    plugin = ir.Plugin(
        "kit",
        ir.LocalSource("kit"),
        components=tuple(agent(path) for path in agents),
        extensions={"copilot": extension} if extension else {},
    )
    return ir.Marketplace(origin, "tools", (plugin,))


def agent_paths(market: ir.Marketplace) -> set[str]:
    return {found.path for plugin in market.plugins for found in plugin.of(ir.Agent)}


def stated(projection: Projection) -> Json:
    """The `agents` of the written manifest, or `"absent"`."""
    (path,) = [path for path in projection.files if path.endswith("kit/plugin.json")]
    return json.loads(projection.files[path].data).get("agents", "absent")


def refusal(market: ir.Marketplace, root: Path) -> Rejected:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].project(market, root)
    return outcome.value


MEASURED: dict[str, tuple[JsonObject, set[str]]] = {
    "no value": ({}, {X, Y}),
    "null": ({"agents": None}, {X, Y}),
    "an empty list": ({"agents": []}, set()),
    "a list of one file": ({"agents": [f"./{X}"]}, {X}),
    "a plain file": ({"agents": [f"./{Y}"]}, {Y}),
    "one file as a string": ({"agents": f"./{X}"}, {X}),
    "files in two places": ({"agents": [f"./{X}", f"./{Z}"]}, {X, Z}),
    "a directory": ({"agents": "./custom"}, {Z, W}),
    "a directory and a file": ({"agents": ["./custom", f"./{Y}"]}, {Z, W, Y}),
    "an absent directory": ({"agents": "./absent"}, set()),
    "a list without a dot": ({"agents": [X]}, {X}),
    "a string without a dot": ({"agents": X}, {X}),
    "a directory without a dot": ({"agents": "custom"}, {Z, W}),
    "j1 two directories": ({"agents": ["./custom", "./agents"]}, {Z, W, Y, X}),
    "j2 a file twice": ({"agents": [f"./{Y}", f"./{Y}"]}, {Y}),
    "j3 a file and its directory": ({"agents": ["./custom", f"./{W}"]}, {Z, W}),
    "j5 no Markdown file": ({"agents": [f"./{TXT}"]}, set()),
    "j7 a named file without frontmatter": ({"agents": ["./agents/bare.md", f"./{Y}"]}, {Y}),
    "j8 a directory with the suffix": ({"agents": "./pack.md"}, {PACK}),
    "k1 paths with a directory": ({"agents": {"paths": ["./custom"]}}, {Y, X, Z, W}),
    "k2 paths with a file": ({"agents": {"paths": [f"./{Y}"]}}, {Y, X}),
}
"""The runs of Copilot CLI 1.0.129 with a legacy manifest, and the files that it registered."""


@pytest.mark.parametrize(("manifest", "registers"), MEASURED.values(), ids=MEASURED)
def test_an_ingest_takes_the_agents_that_copilot_registered(
    manifest: JsonObject, registers: set[str], tmp_path: Path
) -> None:
    source = copilot(tmp_path, manifest, *EVERY)
    assert agent_paths(HOSTS["copilot"].ingest(source)) == registers


@pytest.mark.parametrize(("manifest", "registers"), MEASURED.values(), ids=MEASURED)
def test_copilot_gets_the_value_of_its_author_back(
    manifest: JsonObject, registers: set[str], tmp_path: Path
) -> None:
    source = copilot(tmp_path, manifest, *EVERY)
    assert agent_paths(check(HOSTS["copilot"], source).market) == registers
    projection = HOSTS["copilot"].project(HOSTS["copilot"].ingest(source), source)
    assert projection.findings == ()
    assert stated(projection) == manifest.get("agents", "absent")


LOST = {
    "a directory": False,
    "a directory and a file": False,
    "an empty list": False,
    "null": False,
    "an absent directory": True,
    "j5 no Markdown file": True,
    "k1 paths with a directory": False,
}


@pytest.mark.parametrize(("name", "lost"), LOST.items())
def test_another_host_loses_a_value_only_when_no_agent_stands_for_it(
    name: str, *, lost: bool, tmp_path: Path
) -> None:
    source = copilot(tmp_path, MEASURED[name][0], *EVERY)
    projection = HOSTS["claude"].project(HOSTS["copilot"].ingest(source), source)
    subjects = [f.subject for f in projection.findings if f.code.value == "DROPPED"]
    assert ("copilot.manifest.agents" in subjects) is lost


@pytest.mark.parametrize("manifest", [{}, {"agents": []}, {"agents": None}])
def test_a_plugin_without_an_agent_file_keeps_its_manifest(
    manifest: JsonObject, tmp_path: Path
) -> None:
    source = copilot(tmp_path, manifest, SUB, Z)
    market = check(HOSTS["copilot"], source).market
    assert agent_paths(market) == set()
    assert stated(HOSTS["copilot"].project(market, source)) == manifest.get("agents", "absent")


UNMODELED: dict[str, Json] = {
    "a number": 3,
    "a boolean": True,
    "another object": {"x": f"./{X}"},
    "paths and more": {"paths": ["./custom"], "x": 1},
    "paths that are no list": {"paths": "./custom"},
    "paths without a path": {"paths": []},
    "paths with a number": {"paths": [1]},
    "a nested list": [[f"./{X}"]],
    "a list with a number": [f"./{X}", 1],
    "a list with null": [None],
    "a directory above": "../agents",
    "a file above": ["../x.md"],
    "a path above in paths": {"paths": ["../agents"]},
    "an absolute path": "/agents",
    "the plugin itself": "./",
}
"""Values that Copilot refuses, and values that no run covers."""


@pytest.mark.parametrize("value", UNMODELED.values(), ids=UNMODELED)
def test_a_refused_or_untested_value_rejects_and_no_projection_writes_it(
    value: Json, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(copilot(tmp_path, {"agents": value}, X, Y, Z))
    assert outcome.value.code == "UNSUPPORTED_AGENTS"
    (tmp_path / "ir").mkdir()
    source = kit(tmp_path / "ir", (X,), Y, manifest={"agents": value})
    replaced(source, tmp_path / "ir", [f"./{X}"])
    lost = [f.subject for f in HOSTS["codex"].project(source, tmp_path / "ir").findings]
    assert "copilot.manifest.agents" in lost


def replaced(source: ir.Marketplace, root: Path, value: Json) -> None:
    """The projection writes its own value, and a finding names the one of the IR."""
    projection = HOSTS["copilot"].project(source, root)
    assert stated(projection) == value
    dropped = [f.subject for f in projection.findings if f.code.value == "DROPPED"]
    assert dropped == ["copilot.manifest.agents"]


@pytest.mark.parametrize("manifest", [{"agents": ["./agents/absent.md"]}, {"hooks": "./h.json"}])
def test_an_absent_file_rejects_like_an_absent_hook_file(
    manifest: JsonObject, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = check(HOSTS["copilot"], copilot(tmp_path, manifest, X))
    assert outcome.value.code == "MISSING_COMPONENT"


def test_a_projection_lists_exactly_the_agents_of_the_ir(tmp_path: Path) -> None:
    agents = ("agents/a.md", "agents/deep/b.md", "helpers/c.md")
    source = kit(tmp_path, agents, Y, "agents/deep/stored.md", "helpers/stored.md")
    projection = HOSTS["copilot"].project(source, tmp_path)
    assert stated(projection) == [f"./{path}" for path in agents]
    assert agent_paths(HOSTS["copilot"].ingest(Memory(projection.files))) == set(agents)
    assert {TREE + Y, TREE + "agents/deep/stored.md"} <= projection.files.keys()
    assert [f for f in projection.findings if f.plugin] == []


@pytest.mark.parametrize(
    ("stored", "value"),
    [
        (Y, []),
        (SUB, "absent"),
        (Z, "absent"),
        ("agents/notes.txt", "absent"),
        ("agents.md", "absent"),
        (C, "absent"),
    ],
)
@pytest.mark.parametrize("origin", ["claude", "codex", "copilot", "amp", "pi"])
def test_no_agent_in_the_ir_turns_the_default_off_only_for_a_file_there(
    origin: str, stored: str, value: Json, tmp_path: Path
) -> None:
    projection = HOSTS["copilot"].project(kit(tmp_path, (), stored, origin=origin), tmp_path)
    assert stated(projection) == value
    assert any(path.endswith(f"kit/{stored}") for path in projection.files)
    assert agent_paths(HOSTS["copilot"].ingest(Memory(projection.files))) == set()


def test_an_agent_that_is_not_markdown_is_reported_and_not_listed(tmp_path: Path) -> None:
    source = kit(tmp_path, ("agents/a.md", "agents/b.txt"))
    projection = HOSTS["copilot"].project(source, tmp_path)
    assert stated(projection) == ["./agents/a.md"]
    (finding,) = [f for f in projection.findings if f.code.value == "REFERENCE_ONLY"]
    assert finding.subject == "agents/b.txt"


@pytest.mark.parametrize(
    "value",
    ["./agents", [f"./{X}", f"./{Y}"], "./custom", [f"./{Y}"], [f"./{X}", "./absent.md"], [], None],
)
def test_a_value_of_the_ir_for_another_set_is_replaced(value: Json, tmp_path: Path) -> None:
    source = kit(tmp_path, (X,), Y, Z, origin="codex", manifest={"agents": value})
    replaced(source, tmp_path, [f"./{X}"])


def test_a_value_of_the_ir_that_names_its_agents_is_written(tmp_path: Path) -> None:
    source = kit(tmp_path, (X,), Z, manifest={"agents": "agents/"})
    projection = HOSTS["copilot"].project(source, tmp_path)
    assert stated(projection) == "agents/"
    assert [f for f in projection.findings if f.plugin] == []


MARKS: dict[str, tuple[tuple[str, ...], tuple[str, ...], JsonObject | None, Json]] = {
    "a word": ((X,), (), None, "SCAN"),
    "no word": ((X,), (), None, 1),
    "a value too": ((X,), (), {"agents": "./agents"}, "DEFAULT"),
    "the other format": ((C,), (), {"$schema": AGENT_PLUGINS.format("1.1.0")}, "DEFAULT"),
    "an agent elsewhere": ((Z,), (), None, "DEFAULT"),
    "a stored file": ((X,), (Y,), None, "DEFAULT"),
}


@pytest.mark.parametrize(("agents", "stored", "manifest", "mark"), MARKS.values(), ids=MARKS)
def test_a_mark_that_the_rest_of_the_ir_contradicts_rejects(
    agents: tuple[str, ...],
    stored: tuple[str, ...],
    manifest: JsonObject | None,
    mark: Json,
    tmp_path: Path,
) -> None:
    source = kit(tmp_path, agents, *stored, manifest=manifest, mark=mark)
    assert refusal(source, tmp_path).code == "INVALID_EXTENSION"


@pytest.mark.parametrize("entry", [["./custom/z.md"], "./custom"])
def test_the_entry_registers_no_agent(entry: Json, tmp_path: Path) -> None:
    """Runs h6 and h6b: Copilot registered the default files."""
    source = copilot(tmp_path, {}, X, Y, Z)
    path = tmp_path / ".github/plugin/marketplace.json"
    catalog = json.loads(path.read_bytes())
    catalog["plugins"][0]["agents"] = entry
    _ = path.write_text(json.dumps(catalog))
    market = check(HOSTS["copilot"], source).market
    assert agent_paths(market) == {X, Y}
    same = HOSTS["copilot"].project(market, source)
    assert json.loads(same.files[".github/plugin/marketplace.json"].data) == catalog
    findings = HOSTS["claude"].project(market, source).findings
    assert ("DROPPED", "copilot.entry.agents") in [(f.code.value, f.subject) for f in findings]


@pytest.mark.parametrize("target", ["claude", "codex", "amp", "pi"])
def test_the_value_of_the_entry_is_lost_also_beside_the_same_in_the_manifest(
    target: str, tmp_path: Path
) -> None:
    source = copilot(tmp_path, {"agents": "./agents"}, X, Y)
    path = tmp_path / ".github/plugin/marketplace.json"
    catalog = json.loads(path.read_bytes())
    catalog["plugins"][0] |= {"agents": "./agents", "version": "1.0.0"}
    _ = path.write_text(json.dumps(catalog))
    market = HOSTS["copilot"].ingest(source)
    findings = HOSTS[target].project(market, source).findings
    lost = [f.subject for f in findings if f.code.value == "DROPPED" and f.plugin]
    assert "copilot.entry.agents" in lost
    assert "copilot.manifest.agents" not in lost


@pytest.mark.parametrize("version", ["1.0.0", "1.1.0"])
@pytest.mark.parametrize("field", ["absent", ["./custom/z.md"], "./agents", 1])
def test_an_agent_plugin_has_its_agents_in_one_directory(
    field: Json, version: str, tmp_path: Path
) -> None:
    """Runs h7 to h7c, i1 and i2. Copilot ignores the field."""
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format(version)}
    if field != "absent":
        manifest["agents"] = field
    source = copilot(tmp_path, manifest, *EVERY, C, D, E)
    market = check(HOSTS["copilot"], source).market
    assert agent_paths(market) == {C, D}
    projection = HOSTS["copilot"].project(market, source)
    assert (stated(projection), projection.findings) == (field, ())
    findings = HOSTS["claude"].project(market, source).findings
    dropped = [f.subject for f in findings if f.code.value == "DROPPED"]
    assert ("copilot.manifest.agents" in dropped) is (field != "absent")


@pytest.mark.parametrize(
    ("agents", "stored", "wrong"), [((C, X), (), X), ((C,), (D,), D), ((X,), (), X)]
)
def test_an_agent_plugins_manifest_cannot_register_another_set(
    agents: tuple[str, ...], stored: tuple[str, ...], wrong: str, tmp_path: Path
) -> None:
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format("1.1.0")}
    error = refusal(kit(tmp_path, agents, *stored, manifest=manifest), tmp_path)
    assert error.code == "UNSUPPORTED_MANIFEST"
    assert wrong in error.message


def test_an_agent_plugins_manifest_leaves_stored_files_alone(tmp_path: Path) -> None:
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format("1.0.0")}
    source = kit(tmp_path, (C,), X, Z, E, manifest=manifest)
    projection = HOSTS["copilot"].project(source, tmp_path)
    assert stated(projection) == "absent"
    assert agent_paths(HOSTS["copilot"].ingest(Memory(projection.files))) == {C}


def rewrite(root: Path, path: str, text: str) -> None:
    write(root, TREE + path, text)


def ids(market: ir.Marketplace) -> dict[str, str]:
    return {a.name: a.path for plugin in market.plugins for a in plugin.of(ir.Agent)}


@pytest.mark.parametrize(
    ("value", "winner"),
    [
        (None, X),
        ("./agents", X),
        (["./agents", "./agents"], X),
        ([f"./{XM}", f"./{X}"], XM),
        ([f"./{X}", f"./{XM}"], X),
    ],
)
def test_one_file_of_an_id_registers(value: Json, winner: str, tmp_path: Path) -> None:
    """Runs j6 and k3."""
    source = copilot(tmp_path, {"agents": value}, X, XM)
    market = check(HOSTS["copilot"], source).market
    assert ids(market) == {"x": winner}
    findings = HOSTS["claude"].project(market, source).findings
    loser = ({X, XM} - {winner}).pop()
    assert f"AGENT {loser}" in [f.subject for f in findings if f.code.value == "DERIVED"]


@pytest.mark.parametrize(
    "value",
    [
        ["./agents", "./custom"],
        [f"./{X}", "./custom/x.md"],
        {"paths": ["./custom"]},
        [f"./{XM}", "./agents"],
        {"paths": [f"./{XM}"]},
    ],
)
def test_one_id_in_an_order_that_no_run_covers_rejects(value: Json, tmp_path: Path) -> None:
    source = copilot(tmp_path, {"agents": value}, X, XM, "custom/x.md")
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(source)
    assert outcome.value.code == "UNDECIDABLE_AGENTS"


def test_the_name_line_does_not_name_the_agent(tmp_path: Path) -> None:
    """Run k4."""
    source = copilot(tmp_path, {}, "agents/file-a.md")
    rewrite(source, "agents/file-a.md", "---\nname: named-b\ndescription: Works.\n---\n")
    assert ids(HOSTS["copilot"].ingest(source)) == {"file-a": "agents/file-a.md"}


@pytest.mark.parametrize("text", ["---\nname: a\n", " ---\nname: a\n---\n"])
def test_frontmatter_that_no_run_covers_rejects(text: str, tmp_path: Path) -> None:
    source = copilot(tmp_path, {}, Y)
    rewrite(source, Y, text)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(source)
    assert outcome.value.code == "UNDECIDABLE_AGENTS"


@pytest.mark.parametrize("second", [XM, "helpers/x.md"])
def test_a_projection_registers_one_agent_of_an_id_and_reports_the_other(
    second: str, tmp_path: Path
) -> None:
    source = kit(tmp_path, (X, second, Y))
    projection = HOSTS["copilot"].project(source, tmp_path)
    assert stated(projection) == [f"./{X}", f"./{Y}"]
    (finding,) = [f for f in projection.findings if f.plugin]
    assert (finding.code.value, finding.subject) == ("REFERENCE_ONLY", second)
    assert agent_paths(HOSTS["copilot"].ingest(Memory(projection.files))) == {X, Y}


def test_a_stored_file_without_frontmatter_needs_no_list(tmp_path: Path) -> None:
    projection = HOSTS["copilot"].project(kit(tmp_path, (), "agents/bare.md"), tmp_path)
    assert stated(projection) == "absent"


def test_a_stored_file_that_xchg_cannot_judge_gets_the_empty_list(tmp_path: Path) -> None:
    source = kit(tmp_path, (), Y)
    write(tmp_path, f"kit/{Y}", "---\nname: a\n")
    assert stated(HOSTS["copilot"].project(source, tmp_path)) == []


@pytest.mark.parametrize("origin", ["claude", "copilot"])
def test_a_projected_agent_has_frontmatter_or_a_finding(origin: str, tmp_path: Path) -> None:
    """Copilot registers no agent from a file without frontmatter."""
    source = kit(tmp_path, ("agents/bare.md", Y), origin=origin)
    projection = HOSTS["copilot"].project(source, tmp_path)
    after = agent_paths(HOSTS["copilot"].ingest(Memory(projection.files)))
    assert stated(projection) == [f"./{path}" for path in sorted(after)]
    silent = {"agents/bare.md"} - after - {f.subject for f in projection.findings}
    assert silent == set()
