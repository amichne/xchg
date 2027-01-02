"""The profile of an agent for `pi-subagents`, a package of a third party for Pi.

Pi itself has no agent. The package reads each Markdown file below a directory that `package.json`
names as an agent, so `DIRECTORY` holds only the profiles that xchg writes. The form comes from the
documentation and the source of version 0.91.0. `docs/evaluation.md` says what no run covers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import TYPE_CHECKING

from xchg import agenttools
from xchg.discovery import PI_EXTENSION
from xchg.ir import (
    Agent,
    Capability,
    EveryTool,
    Invocation,
    NativeTools,
    NoTool,
    OnlyTools,
    Skill,
    Tools,
)
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

KEY = "pi-subagents"
"""The key of the package in a `package.json`."""
DIRECTORY = "subagents"


class Guard(Enum):
    """Whether a hook of the plugin runs before the tools of its agents.

    A child in the process of the parent loads only the extensions that its own profile names.
    """

    NONE = "NONE"
    EXTENSION = "EXTENSION"


class NoProfile(Enum):
    """Why an agent with a tool limit gets no profile."""

    NAME = "its name must have 1 to 128 of the characters A-Z, a-z, 0-9, '_', '.', and '-'"
    CHAIN = "pi-subagents does not read a file that ends in '.chain.md' as an agent"
    RESERVED = "pi-subagents reserves its name for an adapter"
    DESCRIPTION = "no form of the header gives its description back"


@dataclass(frozen=True, slots=True)
class ProfileName:
    """The name of an agent that the package reads back from a header, and that it registers.

    The package takes any text of a header line, and it does not look at the name of the file. Its
    only rule for the characters of a name is the one of its capability ceilings. This is that rule
    without the colon, which some systems refuse in the name of a file.
    """

    value: str

    def __post_init__(self) -> None:
        refused = _refused_name(self.value)
        if refused is not None:
            raise Rejected("INVALID_NAME", f"{self.value!r} names no profile: {refused.value}")


def profile_name(name: str) -> ProfileName | NoProfile:
    """The one parse of an agent name for a profile."""
    return _refused_name(name) or ProfileName(name)


def _refused_name(name: str) -> NoProfile | None:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name):
        return NoProfile.NAME
    if name.endswith(".chain"):
        return NoProfile.CHAIN
    return NoProfile.RESERVED if name in _RESERVED else None


_RESERVED = frozenset({"claude-code", "codex-exec", "cursor-agent"})
"""The names of the adapters that only read. The package has a `-writer` of each, and accepts it."""


@dataclass(frozen=True, slots=True)
class SkillName:
    """The name of a skill directory that the package reads back from a list with commas."""

    value: str

    def __post_init__(self) -> None:
        if not _is_listable(self.value):
            raise Rejected("INVALID_NAME", f"a 'skills' line cannot state {self.value!r}")


def _is_listable(name: str) -> bool:
    return (
        _LISTABLE.fullmatch(name) is not None and name.strip(_SPACE) == name and name not in _BLOCKS
    )


class Role(StrEnum):
    """What the package expects of the work of an agent. It grants no tool and takes none."""

    READ_ONLY = "read-only"
    WRITER = "writer"


@dataclass(frozen=True, slots=True)
class Larger:
    """Names of another host that are only a part of the tools of Pi that stand for them."""

    names: tuple[str, ...]
    written: tuple[str, ...]
    more: tuple[str, ...]
    """The tools of the other host that the author did not name, and whose work Pi adds."""


@dataclass(frozen=True, slots=True)
class Limit:
    """The capabilities that a profile states. Without one, the agent has no tool."""

    capabilities: tuple[Capability, ...]
    left_out: tuple[str, ...] = ()
    """The names of another host for which Pi has no tool of its own."""
    larger: tuple[Larger, ...] = ()

    @property
    def tools(self) -> tuple[str, ...]:
        return tuple(tool for capability in self.capabilities for tool in tools_of(capability))

    @property
    def role(self) -> Role:
        writes = any(role_of(capability) is Role.WRITER for capability in self.capabilities)
        return Role.WRITER if writes else Role.READ_ONLY


class NoSkill(Enum):
    """Why a profile does not name a skill of its agent."""

    NO_READ = "the limit has no 'read' tool, which pi-subagents would add for a skill"
    HIDDEN = "pi-subagents shows no agent a skill that only the user may start"
    NO_FORM = "a 'skills' line cannot state the name of its directory"
    ANOTHER = "pi-subagents finds another skill of the plugin by the name of its directory"


@dataclass(frozen=True, slots=True)
class Skills:
    """The skills of an agent that its profile names, and why it does not name the others."""

    stated: tuple[Skill, ...]
    refused: tuple[tuple[Skill, NoSkill], ...]

    @property
    def named(self) -> tuple[SkillName, ...]:
        return tuple(SkillName(skill_name(skill)) for skill in self.stated)


def skill_name(skill: Skill) -> str:
    """The name by which the package finds a skill, which is the one of its directory."""
    return skill.path.rsplit("/", 1)[-1]


def skills(agent: Agent, stated: Limit, registered: Iterable[Skill]) -> Skills:
    """What the profile says of the skills that the agent preloads.

    `registered` has the skills of the plugin in the order of its `package.json`. The package takes
    the first one of a name.
    """
    known = tuple(registered)
    first: dict[str, Skill] = {}
    for skill in known:
        _ = first.setdefault(skill_name(skill), skill)
    of_name = {skill.name: skill for skill in known}
    wanted = [of_name[name] for name in agent.skills]
    reasons = [(skill, _refused(skill, stated, first)) for skill in wanted]
    return Skills(
        tuple(skill for skill, reason in reasons if reason is None),
        tuple((skill, reason) for skill, reason in reasons if reason is not None),
    )


def _refused(skill: Skill, stated: Limit, first: Mapping[str, Skill]) -> NoSkill | None:
    name = skill_name(skill)
    if Capability.READ not in stated.capabilities:
        return NoSkill.NO_READ
    if skill.invocation is Invocation.EXPLICIT_ONLY:
        return NoSkill.HIDDEN
    if not _is_listable(name):
        return NoSkill.NO_FORM
    return None if first[name] is skill else NoSkill.ANOTHER


def tools_of(capability: Capability) -> tuple[str, ...]:
    """The built-in tools of Pi that make the capability."""
    match capability:
        case Capability.READ:
            return ("read",)
        case Capability.SEARCH:
            return ("grep", "find", "ls")
        case Capability.FILE_EDIT:
            return ("edit", "write")
        case Capability.SHELL:
            return ("bash",)


def role_of(capability: Capability) -> Role:
    """The role that an agent with only this capability has."""
    match capability:
        case Capability.READ | Capability.SEARCH:
            return Role.READ_ONLY
        case Capability.FILE_EDIT | Capability.SHELL:
            return Role.WRITER


def limit(tools: Tools) -> Limit | None:
    """What a profile states for the tools, or None for an agent with every tool of its host."""
    match tools:
        case EveryTool():
            return None
        case NoTool():
            return Limit(())
        case OnlyTools(names):
            return Limit(names)
        case NativeTools():
            return _native(tools)


def profile(  # noqa: PLR0913
    name: ProfileName,
    agent: Agent,
    stated: Limit,
    instructions: str,
    skills: tuple[SkillName, ...] = (),
    guard: Guard = Guard.NONE,
) -> bytes | NoProfile:
    """The file of the agent, or why no form of its description reads back.

    Each value of the header is a parsed one, or it comes from a closed table. An empty `tools` value gives the agent no tool. The names of the skills are
    below `systemPromptMode` and `acceptanceRole`, as where the package itself writes them, and the
    extension is below the skills.
    """
    description = _described(agent.description)
    if description is None:
        return NoProfile.DESCRIPTION
    header = (
        f"name: {name.value}",
        f"description: {description}",
        f"tools: {', '.join(stated.tools)}".rstrip(),
        f"acceptanceRole: {stated.role.value}",
        "systemPromptMode: append",
        "allowNestedSubagents: false",
        *((f"skills: {', '.join(skill.value for skill in skills)}",) if skills else ()),
        *_guard_lines(guard),
    )
    return "\n".join(("---", *header, "---", instructions)).encode()


def _guard_lines(guard: Guard) -> tuple[str, ...]:
    """The package resolves the path from the directory of the profile."""
    match guard:
        case Guard.NONE:
            return ()
        case Guard.EXTENSION:
            return (f"subagentOnlyExtensions: ../{PI_EXTENSION}",)


def _described(text: str) -> str | None:
    """The description in the form that the package reads back as this text.

    The reader is no YAML reader. It takes the outer quotes from a line and decodes nothing, so a
    quote or a backslash inside stands as it is. It reads more lines only from a block. There it
    removes the depth of the first line with text from each line, and one empty line at the start.
    """
    if _NO_LINE.search(text):
        return None
    if "\n" not in text:
        return f'"{text}"'
    first = next((line for line in text.split("\n") if line.strip(_SPACE)), None)
    if first is None or first[0] in _SPACE or text.startswith("\n"):
        return None
    return "\n".join(("|-", *(f"  {line}" if line else "" for line in text.split("\n"))))


_NO_LINE = re.compile("[\r\u2028\u2029]")
"""The characters that end a line for a pattern of JavaScript, but not for the reader."""
_SPACE = " \t\v\f\u00a0\u1680\u202f\u205f\u3000\ufeff" + "".join(map(chr, range(0x2000, 0x200B)))
"""The space of JavaScript inside a line."""
_LISTABLE = re.compile(rf"(?![\"']|-[{_SPACE}])[^,\x00-\x1f\x7f-\x9f\u2028\u2029]+")
"""A name that the reader keeps as it is in a list with commas. It reads no brackets."""
_BLOCKS = frozenset({"|", "|-", ">", ">-"})
"""The values that the reader takes for the start of a block."""


def _native(tools: NativeTools) -> Limit:
    """The capabilities nearest to the names, by the equivalents of Copilot and by nothing else.

    A tool of Copilot is a whole capability, or nothing that Pi has. So its names say which one.
    """
    table = next((t for t in (agenttools.CLAUDE, agenttools.COPILOT) if t.host == tools.host), None)
    meant: dict[str, Capability | None] = {}
    for name in tools.names:
        row = None if table is None else agenttools.equivalent(table.names, name)
        meant[name] = None if row is None else _capability(row.copilot)
    added = agenttools.translated(tools, agenttools.COPILOT).added
    return Limit(
        tuple(capability for capability in Capability if capability in meant.values()),
        tuple(name for name, capability in meant.items() if capability is None),
        tuple(
            Larger(one.names, tools_of(capability), one.more)
            for one in added
            for capability in (_capability(one.written),)
            if capability is not None
        ),
    )


def _capability(copilot: str) -> Capability | None:
    return next(
        (
            capability
            for capability in Capability
            if any(copilot in tool for tool in agenttools.COPILOT.of(capability))
        ),
        None,
    )
