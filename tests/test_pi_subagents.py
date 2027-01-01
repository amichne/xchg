"""An agent with a tool limit gets a profile for `pi-subagents`, and each other agent gets none."""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from typing import TYPE_CHECKING

import pireaders
import pytest
from support import ROOT, market

from xchg import pisubagents
from xchg.findings import Code
from xchg.hosts import HOSTS, pi
from xchg.ir import (
    Agent,
    Apps,
    Capability,
    Command,
    EveryTool,
    InheritedModel,
    Invocation,
    LocalSource,
    Marketplace,
    NativeModel,
    NativeTools,
    NoTool,
    OnlyTools,
    Plugin,
    Skill,
    Tools,
)
from xchg.jsonvalue import Json, JsonObject, Rejected, load, obj
from xchg.paths import Memory
from xchg.pisubagents import Larger, Limit, ProfileName, Role, SkillName

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection

BASE = ".pi/tools"
PROFILE = "subagents/scout.md"
CASE = ROOT / "conformance/cases/pi-subagents-profile"
READER = OnlyTools((Capability.READ, Capability.SEARCH))
WRITER = OnlyTools(tuple(Capability))

MAPPING = {
    Capability.READ: (("read",), Role.READ_ONLY),
    Capability.SEARCH: (("grep", "find", "ls"), Role.READ_ONLY),
    Capability.FILE_EDIT: (("edit", "write"), Role.WRITER),
    Capability.SHELL: (("bash",), Role.WRITER),
}


def scout(tools: Tools, description: str = "Find files.") -> Agent:
    return Agent(
        "scout",
        "agents/scout.md",
        description=description,
        tools=tools,
        model=InheritedModel(),
        skills=(),
        apps=Apps.HOST_DEFAULT,
    )


def projected(  # noqa: PLR0913
    root: Path,
    agent: Agent,
    *,
    document: str = "---\nname: scout\n---\n\n# Scout\n\nDo the work.\n\n",
    files: dict[str, str] | None = None,
    package: JsonObject | None = None,
    aggregate: JsonObject | None = None,
) -> Projection:
    for path, content in {"agents/scout.md": document, **(files or {})}.items():
        (root / "kit" / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / "kit" / path).write_text(content)
    plugin = Plugin(
        "kit",
        LocalSource("kit"),
        version="1.0.0",
        components=(agent,),
        extensions={} if package is None else {"pi": {"package": package}},
    )
    extensions: dict[str, Json] = {} if aggregate is None else {"pi": {"package": aggregate}}
    return HOSTS["pi"].project(
        Marketplace("claude", "tools", (plugin,), extensions=extensions), root
    )


def written(projection: Projection, path: str = PROFILE) -> str:
    return projection.files[f"{BASE}/kit/{path}"].data.decode()


def manifest(projection: Projection, path: str) -> JsonObject:
    return obj(load(projection.files[path].data, path), path)


def found(projection: Projection, path: str = PROFILE) -> list[tuple[Code, str]]:
    return [(f.code, f.detail) for f in projection.findings if f.subject == path]


def converted(tools: str) -> tuple[Code, str]:
    return Code.REWRITTEN, (
        "Converted agents/scout.md to a profile for the pi-subagents package, in which the agent "
        f"has {tools}; Pi without that package has only the prompt"
    )


@pytest.mark.parametrize("capability", Capability)
def test_each_capability_has_its_tools_and_its_role(capability: Capability) -> None:
    tools, role = MAPPING[capability]
    limit = pisubagents.limit(OnlyTools((capability,)))
    assert limit is not None
    assert (limit.tools, limit.role) == (tools, role)


@pytest.mark.parametrize(
    ("tools", "listed", "role"),
    [
        (READER, "read, grep, find, ls", "read-only"),
        (WRITER, "read, grep, find, ls, edit, write, bash", "writer"),
    ],
    ids=["reader", "writer"],
)
def test_a_limit_gives_these_bytes(tools: Tools, listed: str, role: str, tmp_path: Path) -> None:
    projection = projected(tmp_path, scout(tools, "Look: here."))
    assert written(projection) == (
        "---\n"
        "name: scout\n"
        'description: "Look: here."\n'
        f"tools: {listed}\n"
        f"acceptanceRole: {role}\n"
        "systemPromptMode: append\n"
        "allowNestedSubagents: false\n"
        "---\n"
        "# Scout\n\nDo the work.\n"
    )
    assert found(projection) == [converted(f"only {listed}")]


def test_the_prompt_ends_with_the_placeholder(tmp_path: Path) -> None:
    prompt = written(projected(tmp_path, scout(EveryTool())), "prompts/tools-scout.md")
    assert prompt == (
        '---\ndescription: "Find files."\n---\n# Scout\n\nDo the work.\n\n$ARGUMENTS\n'
    )


TOKENS = ("$", "1", "{", "}", "@", "ARGUMENTS", ":", "-", "0", "a", "${1:-")


def test_the_model_gets_the_instructions_as_they_stand() -> None:
    """Pi replaces more than the placeholder, so the body of an agent has an escape for the rest."""
    for length in range(1, 6):  # a part is a whole start too, so five reach each form
        for parts in product(TOKENS, repeat=length):
            text = "".join(parts)
            written_body, _ = pi.literal(text)
            for arguments in ([], ["x", "$1"]):
                assert pireaders.substituted(written_body, arguments) == text


@pytest.mark.parametrize("body", ["A ${1:x}.\n", "A ${1:-x.\n", "A ${@:x}, ${@:}.\n", "${a:-b}\n"])
def test_a_text_that_pi_leaves_alone_has_no_escape(body: str) -> None:
    assert pireaders.substituted(body, ["x"]) == body
    assert pi.literal(body) == (body, ())


def test_an_escaped_token_has_a_finding_and_other_dollars_have_none(tmp_path: Path) -> None:
    body = "Run awk $1, $@, $ARGUMENTS, ${2:-b}, and ${@:2}. Pay $HOME ${HOME} ${1:x} $$ ${3:-.\n"
    projection = projected(
        tmp_path, scout(READER), document=f"---\ndescription: Find files.\n---\n{body}"
    )
    path = "prompts/tools-scout.md"
    prompt = written(projection, path)
    assert prompt.endswith(
        "---\nRun awk ${0:-$}1, ${0:-$}@, ${0:-$}ARGUMENTS, ${0:-$}{2:-b}, and ${0:-$}{@:2}. "
        "Pay $HOME ${HOME} ${1:x} $$ ${0:-$}{3:-.\n\n$ARGUMENTS\n"
    )
    below = prompt.split("---\n", 2)[2]
    assert pireaders.substituted(below, ["my", "task"]) == f"{body}\nmy task\n"
    assert found(projection, path) == [
        (
            Code.REWRITTEN,
            "Converted agents/scout.md to a Pi prompt that keeps only its description",
        ),
        (
            Code.REWRITTEN,
            "Pi replaces $1, $@, $ARGUMENTS, ${2:-, ${@:2} in a prompt, so each of them has an escape",
        ),
    ]
    assert body in written(projection)


@pytest.mark.parametrize("document", ["---\nname: scout\n", "---\nname: scout"])
def test_the_placeholder_has_its_own_line_below_a_file_without_a_last_break(
    document: str, tmp_path: Path
) -> None:
    prompt = written(
        projected(tmp_path, scout(EveryTool()), document=document), "prompts/tools-scout.md"
    )
    assert prompt.endswith("---\nname: scout\n\n$ARGUMENTS\n")


def test_an_agent_with_every_tool_has_no_profile_and_no_key(tmp_path: Path) -> None:
    projection = projected(tmp_path, scout(EveryTool()))
    assert not [path for path in projection.files if "subagents" in path]
    for path in ("package.json", "kit/package.json"):
        assert "pi-subagents" not in manifest(projection, f"{BASE}/{path}")
    assert [f.subject for f in projection.findings if f.plugin] == ["prompts/tools-scout.md"]


def test_no_tool_is_an_empty_list(tmp_path: Path) -> None:
    """The package reads an empty value as no tool, and an absent key as every tool."""
    projection = projected(tmp_path, scout(NoTool()))
    assert "\ntools:\nacceptanceRole: read-only\n" in written(projection)
    assert found(projection) == [converted("no tool")]


NATIVE = {
    "a whole list": (
        NativeTools("claude", ("Read", "Bash")),
        Limit((Capability.READ, Capability.SHELL)),
    ),
    "a part of a capability": (
        NativeTools("claude", ("Grep",)),
        Limit((Capability.SEARCH,), (), (Larger(("Grep",), ("grep", "find", "ls"), ("Glob",)),)),
    ),
    "tools that Pi does not have": (
        NativeTools("claude", ("WebFetch", "Task", "mcp__a__b", "Bash(git diff:*)", "Read")),
        Limit((Capability.READ,), ("WebFetch", "Task", "mcp__a__b", "Bash(git diff:*)")),
    ),
    "names of Copilot": (
        NativeTools("copilot", ("powershell", "web")),
        Limit((Capability.SHELL,), ("web",)),
    ),
    "a host without a table": (NativeTools("other", ("Read",)), Limit((), ("Read",))),
}


@pytest.mark.parametrize(("tools", "limit"), NATIVE.values(), ids=NATIVE)
def test_the_names_of_a_host_give_the_nearest_capabilities(tools: Tools, limit: Limit) -> None:
    assert pisubagents.limit(tools) == limit


def test_each_difference_of_a_native_list_has_a_finding(tmp_path: Path) -> None:
    projection = projected(tmp_path, scout(NativeTools("claude", ("Grep", "WebFetch"))))
    assert found(projection) == [
        (
            Code.DROPPED,
            "Agent 'scout' may use 'WebFetch': xchg knows no Pi tool for it, so the profile does "
            "not have it",
        ),
        converted("only grep, find, ls"),
        (
            Code.UNSUPPORTED,
            "Agent 'scout' may use Grep: the profile has grep, find, ls for it, and so also the "
            "work of Glob",
        ),
    ]


PARTS = (
    "a",
    " ",
    '"',
    "'",
    "\\",
    "#",
    ": ",
    "|",
    ">",
    "-",
    "\n",
    "\t",
    "\r",
    "\u2028",
    "\u00a0",
    "é",
)
"""Each character that the reader of the package treats in its own way, and two that it does not."""
NO_FORM = {
    "a carriage return": "a\rb",
    "a line separator": "a\u2028b",
    "a paragraph separator": "a\u2029b",
    "a break first": "\na",
    "a first line with a depth": "  a\nb",
    "only space and a break": " \n ",
}


SCOUT = ProfileName("scout")


def described(text: str) -> bytes | None:
    data = pisubagents.profile(SCOUT, scout(READER, text), Limit(READER.names), "Work.\n")
    return data if isinstance(data, bytes) else None


def test_the_package_reads_back_each_description_that_has_a_form() -> None:
    """Every text of up to four parts comes back as it is, or has no profile."""
    refused: set[str] = set()
    for length in range(1, 5):
        for parts in product(PARTS, repeat=length):
            text = "".join(parts)
            data = described(text)
            if data is None:
                refused.add(text)
                continue
            header, body = pireaders.profile(data.decode())
            assert (header["description"], body) == (text, "Work.")
            assert header["tools"] == "read, grep, find, ls"
            assert list(header) == [
                "name",
                "description",
                "tools",
                "acceptanceRole",
                "systemPromptMode",
                "allowNestedSubagents",
            ]
    assert all(set(text) & set(pireaders.LINE_ENDS) for text in refused)


FORMS = {
    "plain text": ("Find files.", '"Find files."'),
    "a quote and a backslash": ('Say "a\\b".', '"Say "a\\b"."'),
    "both quotes": ('It\'s "a".', '"It\'s "a"."'),
    "space around it": (" a ", '" a "'),
    "two lines": ("Find\n  files.\n\nNow.", "|-\n  Find\n    files.\n\n  Now."),
    "a last break": ("Find.\n", "|-\n  Find.\n"),
}


@pytest.mark.parametrize(("text", "form"), FORMS.values(), ids=FORMS)
def test_a_description_has_this_form(text: str, form: str) -> None:
    data = described(text)
    assert data is not None
    assert f"\ndescription: {form}\ntools: read" in data.decode()


@pytest.mark.parametrize("text", NO_FORM.values(), ids=NO_FORM)
def test_a_description_without_a_form_gives_a_finding_and_no_profile(
    text: str, tmp_path: Path
) -> None:
    projection = projected(tmp_path, scout(READER, text))
    assert f"{BASE}/kit/{PROFILE}" not in projection.files
    assert "pi-subagents" not in manifest(projection, f"{BASE}/kit/package.json")
    assert found(projection) == []
    assert (
        Code.DROPPED,
        "Agent 'scout' gets no profile for pi-subagents, so on Pi it is only a prompt: no form of "
        "the header gives its description back",
    ) in found(projection, "agents/scout.md")


def test_a_profile_says_why_its_description_is_the_name(tmp_path: Path) -> None:
    agent = scout(READER, "scout")
    assert (Code.DERIVED, "The agent has no description") in found(projected(tmp_path, agent))
    unread = projected(tmp_path, agent, document="---\ndescription: !a Look.\n---\nWork.\n")
    (detail,) = [detail for code, detail in found(unread) if code is Code.DERIVED]
    assert detail.startswith("The profile has the agent's name as its description, because xchg ")


def test_an_agent_without_instructions_has_an_empty_body(tmp_path: Path) -> None:
    projection = projected(tmp_path, scout(READER), document="---\nname: scout\n---\n\n")
    assert written(projection).endswith("allowNestedSubagents: false\n---\n")


def skill(name: str, path: str, policy: Invocation = Invocation.IMPLICIT) -> Skill:
    return Skill(name, path, invocation=policy, governs=())


def with_skills(
    root: Path,
    skills: tuple[Skill, ...],
    tools: Tools = READER,
    *,
    kits: tuple[str, ...] = ("kit",),
) -> Projection:
    """A plugin for each name, with one scout that preloads each of these skills."""
    agent = replace(
        scout(tools),
        skills=tuple(one.name for one in skills),
        model=NativeModel("claude", "opus"),
        apps=Apps.OFF,
    )
    for kit in kits:
        for path in (agent.path, *(f"{one.path}/SKILL.md" for one in skills)):
            (root / kit / path).parent.mkdir(parents=True, exist_ok=True)
            _ = (root / kit / path).write_text(f"---\ndescription: {kit}.\n---\nWork.\n")
    plugins = tuple(Plugin(kit, LocalSource(kit), components=(*skills, agent)) for kit in kits)
    return HOSTS["pi"].project(Marketplace("claude", "tools", plugins), root)


def test_the_profile_states_skills_last_and_no_model(tmp_path: Path) -> None:
    skills = (skill("review", "skills/review"), skill("plan", "skills/a/plan"))
    projection = with_skills(tmp_path, skills)
    header, _ = pireaders.profile(written(projection))
    assert list(header)[-2:] == ["allowNestedSubagents", "skills"]
    assert header["skills"] == "review, plan"
    assert found(projection) == [
        (
            Code.DROPPED,
            "Agent 'scout' runs on the claude model 'opus': a model name of another host can fail "
            "the launch of the agent, so xchg writes no 'model' line",
        ),
        converted("only read, grep, find, ls"),
        (
            Code.UNSUPPORTED,
            "Agent 'scout' preloads review, plan: in pi-subagents the agent starts with the name, "
            "description, and location of each skill, and it must read the text itself",
        ),
    ]
    assert found(projection, "agents/scout.md") == [
        (
            Code.DROPPED,
            "Agent 'scout' has app connectors off: xchg knows no pi field for that, so no file "
            "states it for pi",
        ),
        (
            Code.DROPPED,
            "Agent 'scout' may use only READ, SEARCH: a Pi prompt has no field for the tools, so "
            "the prompt runs with every tool of the session",
        ),
        (
            Code.DROPPED,
            "Agent 'scout' preloads review, plan: a Pi prompt has no field for this list",
        ),
    ]


def test_an_agent_without_a_limit_loses_its_model_in_the_prompt(tmp_path: Path) -> None:
    projection = with_skills(tmp_path, (), EveryTool())
    assert (
        Code.DROPPED,
        "Agent 'scout' runs on the claude model 'opus': a Pi prompt has no field for the model, so "
        "the prompt runs on the model of the session",
    ) in found(projection, "agents/scout.md")


SKILLS = {
    "another directory name": ((skill("review", "skills/critique"),), READER, "critique", None),
    "a hidden skill": (
        (skill("review", "skills/review", Invocation.EXPLICIT_ONLY), skill("plan", "skills/plan")),
        READER,
        "plan",
        "pi-subagents shows no agent a skill that only the user may start",
    ),
    "a comma": (
        (skill("review", "skills/a,b"),),
        READER,
        None,
        "a 'skills' line cannot state the name of its directory",
    ),
    "space around the name": (
        (skill("review", "skills/ a"),),
        READER,
        None,
        "a 'skills' line cannot state the name of its directory",
    ),
    "a quote": (
        (skill("review", "skills/'a'"),),
        READER,
        None,
        "a 'skills' line cannot state the name of its directory",
    ),
    "no read tool": (
        (skill("review", "skills/review"),),
        OnlyTools((Capability.SHELL,)),
        None,
        "the limit has no 'read' tool, which pi-subagents would add for a skill",
    ),
    "no tool": (
        (skill("review", "skills/review"),),
        NoTool(),
        None,
        "the limit has no 'read' tool, which pi-subagents would add for a skill",
    ),
    "one directory name twice": (
        (skill("review", "skills/b/same"), skill("plan", "skills/a/same")),
        READER,
        "same",
        "pi-subagents finds another skill of the plugin by the name of its directory",
    ),
}


@pytest.mark.parametrize(("skills", "tools", "line", "reason"), SKILLS.values(), ids=SKILLS)
def test_a_skill_that_the_child_would_not_get_has_a_finding(
    skills: tuple[Skill, ...], tools: Tools, line: str | None, reason: str | None, tmp_path: Path
) -> None:
    projection = with_skills(tmp_path, skills, tools)
    header, _ = pireaders.profile(written(projection))
    assert header.get("skills") == line
    dropped = [d for code, d in found(projection) if code is Code.DROPPED and "preloads" in d]
    expected = [] if reason is None else [f"Agent 'scout' preloads review: {reason}"]
    assert dropped == [f"{detail}, so the profile does not name it" for detail in expected]


NAMES = (
    *("a", " ", "'", '"', "|", ">", "-", "#", ",", "[", ":"),
    *("\n", "\r", "\v", "\f", "\x85", "\u2028", "\u2029", "\u00a0"),
)


def test_the_package_reads_back_each_skill_name_that_the_line_states() -> None:
    for length in range(1, 4):
        for parts in product(NAMES, repeat=length):
            name = "".join(parts)
            one, two = skill("one", f"skills/{name}"), skill("two", "skills/b")
            for skills in ((one,), (one, two), (two, one)):
                agent = replace(scout(READER), skills=tuple(s.name for s in skills))
                found_skills = pisubagents.skills(agent, Limit(READER.names), skills)
                data = pisubagents.profile(
                    SCOUT, agent, Limit(READER.names), "", found_skills.named
                )
                assert isinstance(data, bytes)
                header, _ = pireaders.profile(data.decode())
                read = pireaders.names(header["skills"]) if "skills" in header else []
                assert read == [one.value for one in found_skills.named]
                assert bool(found_skills.refused) == (name not in read)
                assert list(header) == [*HEADER, *(["skills"] if read else [])]


LETTERS = (
    *("a", "B", "é", "\u0301", "1", "_", ".", "-", " ", ":", "#", "|", ">", '"', "'", ","),
    *("\n", "\r", "\t", "\v", "\f", "\x85", "\u2028", "\u2029", "\u00a0", "\ufeff", "---"),
    *("tools: bash", "extensions: e", ".chain"),
)
HEADER = [
    *("name", "description", "tools", "acceptanceRole", "systemPromptMode"),
    "allowNestedSubagents",
]
INJECTED = 'x"\ndescription: d\n---'
"""With this name, Pi 1.12.0 gave the agent every tool of its session."""


def named(root: Path, name: str) -> Projection:
    return projected(root, replace(scout(READER, "Look."), name=name))


def test_no_name_changes_the_header_or_the_limit(tmp_path: Path) -> None:
    """Each name has a profile that reads back with these keys, or no profile and one finding."""
    for length in range(1, 4):
        for parts in product(LETTERS, repeat=length):
            name = "".join(parts)
            projection = named(tmp_path, name)
            profiles = [file for path, file in projection.files.items() if "/subagents/" in path]
            refused = [f for f in projection.findings if "gets no profile" in f.detail]
            assert len(profiles) + len(refused) == 1
            for file in profiles:
                header, body = pireaders.profile(file.data.decode())
                assert list(header) == HEADER
                assert (header["name"], header["description"]) == (name, "Look.")
                assert header["tools"] == "read, grep, find, ls"
                assert body == "# Scout\n\nDo the work."


NO_NAME = {
    "a header": (INJECTED, "form"),
    "a line break": ("a\nb", "form"),
    "a line separator": ("a\u2028b", "form"),
    "a next line": ("a\x85b", "form"),
    "a space at the end": ("a ", "form"),
    "a space inside": ("a b", "form"),
    "a colon": ("a:b", "form"),
    "another letter": ("é", "form"),
    "129 characters": ("a" * 129, "form"),
    "a chain": ("a.chain", "chain"),
    "only a chain": (".chain", "chain"),
    "codex-exec": ("codex-exec", "reserved"),
    "claude-code": ("claude-code", "reserved"),
    "cursor-agent": ("cursor-agent", "reserved"),
}
WHY = {
    "form": "its name must have 1 to 128 of the characters A-Z, a-z, 0-9, '_', '.', and '-'",
    "chain": "pi-subagents does not read a file that ends in '.chain.md' as an agent",
    "reserved": "pi-subagents reserves its name for an adapter",
}


@pytest.mark.parametrize(("name", "why"), NO_NAME.values(), ids=NO_NAME)
def test_a_refused_name_gives_a_finding_and_no_profile(name: str, why: str, tmp_path: Path) -> None:
    agent = replace(scout(READER), name=name, model=NativeModel("claude", "opus"))
    projection = projected(tmp_path, agent)
    assert not [path for path in projection.files if "/subagents/" in path]
    assert not [f for f in projection.findings if f.subject.startswith("subagents/")]
    assert "pi-subagents" not in manifest(projection, f"{BASE}/kit/package.json")
    dropped = [detail for _, detail in found(projection, "agents/scout.md")]
    assert dropped == [
        f"Agent {name!r} gets no profile for pi-subagents, so on Pi it is only a prompt: "
        f"{WHY[why]}",
        f"Agent {name!r} may use only READ, SEARCH: a Pi prompt has no field for the tools, so "
        "the prompt runs with every tool of the session",
        f"Agent {name!r} runs on the claude model 'opus': a Pi prompt has no field for the model, "
        "so the prompt runs on the model of the session",
    ]


@pytest.mark.parametrize("name", ["codex-exec-writer", "scout", "true", "a.b", "-", "a" * 128])
def test_an_accepted_name_has_a_profile(name: str, tmp_path: Path) -> None:
    profile = written(named(tmp_path, name), f"subagents/{name}.md")
    assert profile.startswith(f"---\nname: {name}\ndescription: ")


def test_a_profile_name_has_no_other_way_in() -> None:
    with pytest.raises(Rejected) as outcome:
        _ = ProfileName(INJECTED)
    assert outcome.value.code == "INVALID_NAME"
    with pytest.raises(Rejected):
        _ = SkillName("a\nb")


@pytest.mark.parametrize("name", ["../../../../out", "a/b", "a\\b", "a\0b"])
def test_an_agent_name_cannot_choose_the_directory_of_its_prompt(name: str, tmp_path: Path) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = named(tmp_path, name)
    assert outcome.value.code == "UNSAFE_PATH"


@pytest.mark.parametrize("end", ["\n", "\r", "\v", "\f", "\x85", "\u2028", "\u2029"])
def test_the_description_of_a_prompt_stays_on_its_line(end: str, tmp_path: Path) -> None:
    text = f"a{end}---{end}b: c"
    prompt = written(projected(tmp_path, scout(READER, text)), "prompts/tools-scout.md")
    first, line, last, *_ = prompt.splitlines()
    assert (first, last) == ("---", "---")
    assert load(line.removeprefix("description: ").encode(), "line") == text


def test_a_second_plugin_with_the_same_names_has_a_finding(tmp_path: Path) -> None:
    """The package keeps the first agent and the first skill of a name."""
    projection = with_skills(
        tmp_path, (skill("review", "skills/review"),), kits=("second", "first")
    )
    assert manifest(projection, f"{BASE}/package.json")["pi-subagents"] == {
        "agents": ["./first/subagents", "./second/subagents"]
    }
    assert [
        (f.plugin, f.subject, f.detail)
        for f in projection.findings
        if f.code is Code.DUPLICATE_NAME
    ] == [
        (
            "first",
            PROFILE,
            "Agent 'scout' preloads skills/review: the aggregate package has the skill of second "
            "under this name, so the agent gets that one there",
        ),
        (
            "second",
            PROFILE,
            "Agent 'scout' is in first too: the aggregate package registers only the profile of "
            "first",
        ),
    ]


@pytest.mark.parametrize("path", ["subagents/other.md", "subagents/scout.md", "subagents/a/b.txt"])
def test_another_file_in_the_directory_rejects(path: str, tmp_path: Path) -> None:
    """The package could load it as an agent that the origin does not have."""
    with pytest.raises(Rejected) as outcome:
        _ = projected(tmp_path, scout(READER), files={path: "---\nname: other\n---\n"})
    assert outcome.value.code == "OUTPUT_CONFLICT"
    assert path in str(outcome.value)


def test_a_file_in_the_directory_stays_without_a_profile(tmp_path: Path) -> None:
    projection = projected(tmp_path, scout(EveryTool()), files={"subagents/other.md": "x\n"})
    assert written(projection, "subagents/other.md") == "x\n"


def test_the_same_profile_of_a_producer_is_accepted(tmp_path: Path) -> None:
    """So a producer that writes the files itself can leave that to xchg in a later change."""
    first = projected(tmp_path, scout(READER))
    again = projected(
        tmp_path,
        scout(READER),
        files={PROFILE: written(first)},
        package={"pi-subagents": {"agents": ["./subagents"]}},
        aggregate={"pi-subagents": {"agents": ["./kit/subagents"]}},
    )
    for path in ("package.json", "kit/package.json", f"kit/{PROFILE}"):
        assert again.files[f"{BASE}/{path}"] == first.files[f"{BASE}/{path}"]


def test_two_agents_with_one_name_and_other_tools_reject(tmp_path: Path) -> None:
    """Their prompts are the same, and their profiles are not."""
    _ = projected(
        tmp_path, scout(READER), files={"more/scout.md": "---\n---\n# Scout\n\nDo the work.\n"}
    )
    other = replace(scout(WRITER), path="more/scout.md")
    plugin = Plugin("kit", LocalSource("kit"), components=(scout(READER), other))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["pi"].project(Marketplace("claude", "tools", (plugin,)), tmp_path)
    assert outcome.value.code == "OUTPUT_CONFLICT"
    assert "two agents claim subagents/scout.md" in str(outcome.value)


@pytest.mark.parametrize("key", ["package", "aggregate"])
def test_another_value_of_the_key_rejects(key: str, tmp_path: Path) -> None:
    other: JsonObject = {"pi-subagents": {"agents": ["./other"]}}
    package = other if key == "package" else None
    aggregate = other if key == "aggregate" else None
    with pytest.raises(Rejected) as outcome:
        _ = projected(tmp_path, scout(READER), package=package, aggregate=aggregate)
    assert outcome.value.code == "OUTPUT_CONFLICT"


def test_each_package_names_the_directories_with_profiles() -> None:
    projection = HOSTS["pi"].project(market(CASE), CASE / "input")
    base = ".pi/example-tools"
    assert {
        path: manifest(projection, f"{base}/{path}").get("pi-subagents")
        for path in (
            "package.json",
            "review-kit/package.json",
            "fix-kit/package.json",
            "talk-kit/package.json",
        )
    } == {
        "package.json": {"agents": ["./fix-kit/subagents", "./review-kit/subagents"]},
        "review-kit/package.json": {"agents": ["./subagents"]},
        "fix-kit/package.json": {"agents": ["./subagents"]},
        "talk-kit/package.json": None,
    }


def test_ingest_gives_the_prompt_as_a_command_and_keeps_the_profile_as_a_file() -> None:
    projection = HOSTS["pi"].project(market(CASE), CASE / "input")
    tree = Memory(projection.files)
    back = HOSTS["pi"].ingest(tree)
    assert [agent for plugin in back.plugins for agent in plugin.of(Agent)] == []
    kit = next(plugin for plugin in back.plugins if plugin.name == "fix-kit")
    assert [command.name for command in kit.of(Command)] == [
        "example-tools-fetcher",
        "example-tools-fixer",
    ]
    assert kit.extensions == {"pi": {"package": {"pi-subagents": {"agents": ["./subagents"]}}}}
