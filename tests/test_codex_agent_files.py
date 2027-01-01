"""Codex gets each agent as the TOML file that it documents, which no plugin registers."""

from __future__ import annotations

import json
import tomllib
from dataclasses import replace
from random import Random
from typing import TYPE_CHECKING

import pytest
from support import ALL_CASES, ROOT, market

from xchg import agentfile, agenttoml
from xchg.agentfile import Instructions, NoInstructions
from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.ir import (
    Agent,
    Apps,
    Capability,
    Command,
    ComposedSource,
    EveryTool,
    FileRef,
    InheritedModel,
    Invocation,
    Kind,
    LocalSource,
    Marketplace,
    NativeModel,
    OnlyTools,
    Plugin,
    Skill,
)
from xchg.jsonvalue import Rejected
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.findings import Finding
    from xchg.ir import Component
    from xchg.paths import File

PLACE = ".agents/plugins/kit/"
DOCUMENT = '---\nname: critic\ndescription: Look.\n---\n\n# Critic\n\nFind "it" in C:\\tmp.\n'
CRITIC = Agent(
    "critic",
    "agents/critic.md",
    description="Look.",
    tools=EveryTool(),
    model=InheritedModel(),
    skills=(),
    apps=Apps.HOST_DEFAULT,
)
REGISTERS = (
    "Codex registers no agent from a plugin. {path!r} is the agent file that Codex reads, and "
    "Codex registers it from $CODEX_HOME/agents/ or from .codex/agents/ of a trusted project"
)


def project(
    root: Path, stored: dict[str, str], *components: Component
) -> tuple[dict[str, File], list[Finding]]:
    """The files of a local Claude plugin on Codex, and the findings about its paths."""
    for path, text in stored.items():
        (root / "kit" / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / "kit" / path).write_bytes(text.encode())
    plugin = Plugin("kit", LocalSource("kit"), version="1.0.0", components=components)
    projection = HOSTS["codex"].project(Marketplace("claude", "tools", (plugin,)), root)
    files = {
        path.removeprefix(PLACE): file
        for path, file in projection.files.items()
        if path.startswith(PLACE)
    }
    return files, [f for f in projection.findings if "/" in f.subject]


def refusal(root: Path, stored: dict[str, str], *components: Component) -> Rejected:
    with pytest.raises(Rejected) as outcome:
        _ = project(root, stored, *components)
    return outcome.value


def read(file: File) -> dict[str, object]:
    return tomllib.loads(file.data.decode())


def test_the_file_has_the_three_keys_and_replaces_the_markdown(tmp_path: Path) -> None:
    files, findings = project(tmp_path, {"agents/critic.md": DOCUMENT}, CRITIC)
    assert "agents/critic.md" not in files
    instructions = '# Critic\n\nFind "it" in C:\\tmp.\n'
    values = ("critic", "Look.", instructions)
    keys = ("name", "description", "developer_instructions")
    form = "".join(f"{key} = {json.dumps(v)}\n" for key, v in zip(keys, values, strict=True))
    assert files["agents/critic.toml"].data.decode() == form
    assert files["agents/critic.toml"].mode == 0o644
    assert [(f.code, f.subject, f.detail) for f in findings] == [
        (Code.REFERENCE_ONLY, "agents/critic.md", REGISTERS.format(path="agents/critic.toml"))
    ]


def test_only_the_last_suffix_of_the_path_changes(tmp_path: Path) -> None:
    path = "agents/deep/critic.agent.md"
    files, _ = project(tmp_path, {path: DOCUMENT}, replace(CRITIC, path=path))
    assert [path for path in files if path.startswith("agents/")] == [
        "agents/deep/critic.agent.toml"
    ]


def test_every_character_comes_back() -> None:
    """A JSON string is no TOML string for U+007F, and TOML has no surrogate pair."""
    points = [chr(c) for c in range(0x110000) if not 0xD800 <= c <= 0xDFFF]
    size = 0x8000
    for start in range(0, len(points), size):
        text = "".join(points[start : start + size])
        assert tomllib.loads(f"text = {agenttoml.string(text)}\n") == {"text": text}


@pytest.mark.parametrize("seed", range(200))
def test_any_three_texts_come_back(seed: int) -> None:
    random = Random(seed)  # noqa: S311 - a fixed seed gives every run the same texts.
    alphabet = [*map(chr, range(0x21)), *"\"\\#=[]'un0", "\x7f", "\x80", "\u2028", "\ufeff", "😀"]

    def text() -> str:
        return "".join(random.choice(alphabet) for _ in range(random.randrange(30)))

    name, description, instructions = (f"x{text()}" for _ in range(3))
    written = agenttoml.document(name, description, Instructions(instructions), Apps.HOST_DEFAULT)
    assert tomllib.loads(written.decode()) == {
        "name": name,
        "description": description,
        "developer_instructions": instructions,
    }


def test_a_text_without_u007f_is_written_like_json() -> None:
    text = "".join(map(chr, [*range(0x7F), 0x80, 0x2028, 0x1F600]))
    assert agenttoml.string(text) == json.dumps(text, ensure_ascii=False)
    assert agenttoml.string("\x7f") == '"\\u007f"'


@pytest.mark.parametrize(
    ("body", "instructions"),
    [
        ("\n\nFind it.\n\n\n", "Find it.\n"),
        ("One.\r\nTwo.\r\n", "One.\r\nTwo.\n"),
        ("One.\n---\nTwo.\n", "One.\n---\nTwo.\n"),
    ],
    ids=["blank lines around", "carriage returns", "rule"],
)
def test_the_instructions_are_the_text_below_the_header(
    body: str, instructions: str, tmp_path: Path
) -> None:
    document = f"---\nname: critic\ndescription: Look.\n---\n{body}"
    files, _ = project(tmp_path, {"agents/critic.md": document}, CRITIC)
    assert read(files["agents/critic.toml"])["developer_instructions"] == instructions
    assert agentfile.instructions(document) == Instructions(instructions)


BLANK = ["", "\n", " ", "\n \t\r\n", "\u00a0\n"]


@pytest.mark.parametrize("body", BLANK)
def test_an_agent_without_instructions_gets_no_codex_file(body: str, tmp_path: Path) -> None:
    """Codex 0.180.0 answers `unknown agent_type` for a file with blank instructions."""
    document = f"---\nname: critic\ndescription: Look.\ncolor: red\n---\n{body}"
    files, findings = project(tmp_path, {"agents/critic.md": document}, CRITIC)
    assert agentfile.instructions(document) is NoInstructions.NO_INSTRUCTIONS
    assert "agents/critic.toml" not in files
    assert files["agents/critic.md"].data == document.encode()
    assert [(f.code, f.subject, f.detail) for f in findings] == [
        (
            Code.REFERENCE_ONLY,
            "agents/critic.md",
            "Codex registers no agent without instructions, and agent 'critic' has none. So xchg "
            "writes no agent file of Codex for it, and the Markdown file stays as it is",
        )
    ]


def test_no_finding_says_what_an_unregistered_agent_can_do(tmp_path: Path) -> None:
    limit = OnlyTools((Capability.READ,))
    agent = replace(CRITIC, tools=limit, model=NativeModel("claude", "opus"))
    document = "---\nname: critic\ndescription: Look.\ntools: Read\nmodel: opus\n---\n"
    _, findings = project(tmp_path, {"agents/critic.md": document}, agent)
    assert sorted(f.detail for f in findings if f.code is Code.DROPPED) == [
        "Agent 'critic' may use only READ: codex registers no such agent",
        "Agent 'critic' runs on the claude model 'opus': codex registers no such agent",
    ]


@pytest.mark.parametrize("text", BLANK)
def test_no_blank_text_is_an_instruction(text: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = Instructions(text)
    assert outcome.value.code == "INVALID_SHAPE"


@pytest.mark.parametrize("description", [text for text in BLANK if text])
def test_a_blank_description_becomes_the_name(description: str, tmp_path: Path) -> None:
    """Codex registers no agent with an empty one, which the IR refuses. It admits these."""
    agent = replace(CRITIC, description=description)
    files, findings = project(tmp_path, {"agents/critic.md": DOCUMENT}, agent)
    assert read(files["agents/critic.toml"])["description"] == "critic"
    assert [f.detail for f in findings if f.code is Code.DERIVED] == [
        "The description of the agent is only white space, so the file states its name"
    ]


def test_a_blank_stated_name_is_not_written(tmp_path: Path) -> None:
    document = DOCUMENT.replace("name: critic", 'name: " "')
    files, findings = project(tmp_path, {"agents/critic.md": document}, CRITIC)
    assert read(files["agents/critic.toml"])["name"] == "critic"
    assert [f.detail for f in findings if f.code is Code.DERIVED] == [
        "The file states the name that the agent has in the IR, because the one in "
        "agents/critic.md is only white space"
    ]


@pytest.mark.parametrize(("name", "description"), [(" ", "Look."), ("critic", "")])
def test_the_writer_refuses_a_blank_value(name: str, description: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = agenttoml.document(name, description, Instructions("Find it.\n"), Apps.OFF)
    assert outcome.value.code == "INVALID_SHAPE"


def test_each_codex_file_of_each_case_has_only_keys_that_codex_reads() -> None:
    """Codex refuses a file with another key, and one with a blank value registers no agent."""
    kept = 0
    written: list[Apps] = []
    for case in ALL_CASES:
        try:
            source = market(case)
            projection = HOSTS["codex"].project(source, case / "input")
        except Rejected:
            continue
        tree = HOSTS["codex"].convention.layout.tree(source.name)
        for plugin in source.plugins:
            for agent in plugin.of(Agent):
                path = agenttoml.path(agent.path, plugin.name)
                file = projection.files.get(f"{tree}/{plugin.name}/{path}")
                if file is None:
                    details = [f.detail for f in projection.findings if f.subject == agent.path]
                    assert any("without instructions" in detail for detail in details)
                    kept += 1
                    continue
                document = read(file)
                features = document.pop("features", {})
                assert features == ({"apps": False} if agent.apps is Apps.OFF else {})
                assert list(document) == ["name", "description", "developer_instructions"]
                assert all(isinstance(v, str) and v.strip() for v in document.values())
                written.append(agent.apps)
    assert kept
    assert set(written) == set(Apps)


@pytest.mark.parametrize(
    "source", [LocalSource("kit"), ComposedSource()], ids=["local", "composed"]
)
def test_a_local_agent_keeps_the_name_that_its_file_states(
    source: LocalSource | ComposedSource, tmp_path: Path
) -> None:
    """Ingest names a local agent after its file. A producer states the name of a composed one."""
    (tmp_path / "kit/agents").mkdir(parents=True)
    document = DOCUMENT.replace("name: critic", "name: deep-critic")
    _ = (tmp_path / "kit/agents/critic.md").write_text(document)
    composed = isinstance(source, ComposedSource)
    agent = replace(CRITIC, source="kit/agents/critic.md") if composed else CRITIC
    plugin = Plugin("kit", source, version="1.0.0", components=(agent,))
    files = HOSTS["codex"].project(Marketplace("claude", "tools", (plugin,)), tmp_path).files
    name = "critic" if composed else "deep-critic"
    assert read(files[PLACE + "agents/critic.toml"])["name"] == name


def test_a_name_that_xchg_cannot_read_is_derived(tmp_path: Path) -> None:
    document = DOCUMENT.replace("name: critic", "name: !n critic")
    files, findings = project(tmp_path, {"agents/critic.md": document}, CRITIC)
    assert read(files["agents/critic.toml"])["name"] == "critic"
    (detail,) = [f.detail for f in findings if f.code is Code.DERIVED]
    assert detail.startswith(
        "The file states the name that the agent has in the IR, because xchg cannot read the one "
        "in agents/critic.md: "
    )


def test_a_description_that_is_only_the_name_is_derived(tmp_path: Path) -> None:
    agent = replace(CRITIC, description="critic")
    files, findings = project(tmp_path, {"agents/critic.md": "Find it.\n"}, agent)
    assert read(files["agents/critic.toml"]) == {
        "name": "critic",
        "description": "critic",
        "developer_instructions": "Find it.\n",
    }
    assert [f.detail for f in findings if f.code is Code.DERIVED] == [
        "The agent has no description, so the file states its name"
    ]


def test_each_key_that_goes_with_the_markdown_is_a_finding(tmp_path: Path) -> None:
    header = (
        "color: red\ntools: Read\nmodel: opus\ndisallowedTools: Bash\nskills: [review]\n---\n\n"
    )
    document = DOCUMENT.replace("---\n\n", header)
    review = Skill("review", "skills/review", invocation=Invocation.IMPLICIT, governs=())
    agent = replace(
        CRITIC,
        tools=OnlyTools((Capability.READ,)),
        model=NativeModel("claude", "opus"),
        skills=("review",),
    )
    stored = {"agents/critic.md": document, "skills/review/SKILL.md": "Look.\n"}
    files, findings = project(tmp_path, stored, agent, review)
    assert set(read(files["agents/critic.toml"])) == {
        "name",
        "description",
        "developer_instructions",
    }
    assert sorted(f.detail for f in findings if f.code is Code.DROPPED) == [
        "Agent 'critic' has the key 'color' of claude, which xchg does not write for codex",
        "Agent 'critic' may use only READ: xchg knows no codex field for the tools, so the agent "
        "gets every tool on codex",
        "Agent 'critic' preloads review: xchg knows no codex field for this list",
        "Agent 'critic' runs on the claude model 'opus': xchg knows no codex field for the model, "
        "so codex chooses it",
    ]


def test_keys_that_xchg_cannot_tell_are_one_finding(tmp_path: Path) -> None:
    document = DOCUMENT.replace("---\n\n", "<<: *base\n---\n\n")
    _, findings = project(tmp_path, {"agents/critic.md": document}, CRITIC)
    (detail,) = [
        f.detail for f in findings if f.code is Code.DROPPED and "can have keys" in f.detail
    ]
    assert detail.startswith(
        "Agent 'critic' can have keys of claude that codex does not read, and xchg cannot tell them"
    )


@pytest.mark.parametrize("path", ["agents/critic.txt", "agents/critic", "agents/critic.MD"])
def test_an_agent_that_is_no_markdown_file_rejects(path: str, tmp_path: Path) -> None:
    refused = refusal(tmp_path, {path: DOCUMENT}, replace(CRITIC, path=path))
    assert refused.code == "INVALID_SHAPE"
    assert refused.message == f"kit: the path {path!r} of an agent does not end with '.md'"


@pytest.mark.parametrize("taken", ["agents/critic.toml", "agents/critic.toml/other"])
def test_a_stored_file_at_the_path_rejects(taken: str, tmp_path: Path) -> None:
    refused = refusal(tmp_path, {"agents/critic.md": DOCUMENT, taken: "name = 'x'\n"}, CRITIC)
    assert refused.code == "OUTPUT_CONFLICT"


def test_a_stored_file_with_the_same_bytes_is_the_file(tmp_path: Path) -> None:
    files, _ = project(tmp_path, {"agents/critic.md": DOCUMENT}, CRITIC)
    written = files["agents/critic.toml"].data
    both = {"agents/critic.md": DOCUMENT, "agents/critic.toml": written.decode()}
    again, _ = project(tmp_path, both, CRITIC)
    assert again["agents/critic.toml"].data == written


@pytest.mark.parametrize(
    ("path", "other"),
    [
        ("agents/critic.md", Command("critic", "agents/critic.md")),
        (
            "skills/review/agents/critic.md",
            Skill("review", "skills/review", invocation=Invocation.IMPLICIT, governs=()),
        ),
    ],
    ids=["same file", "in a skill"],
)
def test_the_markdown_stays_for_another_component(
    path: str, other: Component, tmp_path: Path
) -> None:
    stored = {path: DOCUMENT, "skills/review/SKILL.md": "Look.\n"}
    files, _ = project(tmp_path, stored, replace(CRITIC, path=path), other)
    assert files[path].data.decode() == DOCUMENT
    assert path.removesuffix(".md") + ".toml" in files


def test_the_markdown_stays_in_a_skill_that_only_codex_registers(tmp_path: Path) -> None:
    """The IR has one skill, and Codex registers each skill of the directory."""
    path = "skills/stored/agents/critic.md"
    review = Skill("review", "skills/review", invocation=Invocation.IMPLICIT, governs=())
    stored = {
        path: DOCUMENT,
        "skills/review/SKILL.md": "Look.\n",
        "skills/stored/SKILL.md": "Look.\n",
    }
    files, _ = project(tmp_path, stored, replace(CRITIC, path=path), review)
    assert files[path].data.decode() == DOCUMENT


def test_a_support_file_of_a_composed_plugin_conflicts_too(tmp_path: Path) -> None:
    _ = (tmp_path / "critic.md").write_text(DOCUMENT)
    _ = (tmp_path / "other").write_text("other")
    plugin = Plugin(
        "kit",
        ComposedSource(),
        version="1.0.0",
        components=(replace(CRITIC, source="critic.md"),),
        files=(FileRef("agents/critic.toml", "other"),),
    )
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["codex"].project(Marketplace("claude", "tools", (plugin,)), tmp_path)
    assert outcome.value.code == "OUTPUT_CONFLICT"


@pytest.mark.parametrize("name", ["critic", "reader"])
def test_a_stored_toml_file_of_codex_is_no_agent_on_any_host(name: str) -> None:
    """Codex does not load it from a plugin, so nothing turns it on, and its bytes stay.

    `reader` turns the app connectors off, and the key stays with the other bytes.
    """
    case = ROOT / "conformance/cases/codex-stored-agent-file"
    source, path = market(case), f"agents/{name}.toml"
    data = (case / "input/.agents/plugins/review-kit" / path).read_bytes()
    assert [c.kind for plugin in source.plugins for c in plugin.components] == [Kind.SKILL]
    for host in HOSTS.values():
        projection = host.project(source, case / "input")
        assert [f.data for key, f in projection.files.items() if key.endswith(path)] == [data]
        assert [f for f in projection.findings if path in f.subject] == []
        for plugin in host.ingest(Memory(projection.files)).plugins:
            assert plugin.of(Agent) == ()
