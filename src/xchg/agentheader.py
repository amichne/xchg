"""The header of an agent file, written from the facts of the agent in the IR.

`write` keeps a file that a host already reads as these facts. Every other file gets one form of
header: each fact in a fixed order, then the other keys of the file if they belong to the host, and
then the body without the blank lines above it. What it writes reads back as the same facts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import TYPE_CHECKING

from xchg import (
    agentfile,
    agenttools,
    blockyaml,
    copilotheader,
    headervalue,
    preload,
    yamlspan,
    yamltext,
)
from xchg.agenttools import Unspelled
from xchg.copilotheader import Doubtful, PassedOver, Reason, Registers, Subject
from xchg.discovery import HostName
from xchg.frontmatter import DELIMITER, Framed, Unclear, Unframed
from xchg.ir import EveryTool, InheritedModel, NativeModel
from xchg.jsonvalue import Rejected
from xchg.yamltext import Missing, Text, Unread

if TYPE_CHECKING:
    from collections.abc import Callable

    from xchg.agenttools import ToolTable
    from xchg.ir import Model, Tools

_ANCHOR = re.compile(r"(?<![^\s\[{,:])&([^\s,\[\]{}]+)")


class Fact(StrEnum):
    """The keys that state a fact, in the order in which they are written."""

    NAME = "name"
    DESCRIPTION = "description"
    TOOLS = "tools"
    MODEL = "model"
    SKILLS = "skills"


@dataclass(frozen=True, slots=True)
class Exactly:
    """The name that the file must state."""

    name: str


@dataclass(frozen=True, slots=True)
class IfAbsent:
    """The name for a written header when the file states none. The name that it states stays."""

    name: str


@dataclass(frozen=True, slots=True)
class Header:
    """What the file must state. `tools` and `model` are as the host itself would read them."""

    name: Exactly | IfAbsent
    description: str
    tools: Tools
    model: Model
    skills: tuple[str, ...]


def states_nothing(header: Header) -> bool:
    """Whether an agent has only facts that it also has without an agent file to state them."""
    return header.tools == EveryTool() and header.model == InheritedModel() and not header.skills


class Keys(Enum):
    """Who reads the keys of the file that state no fact."""

    OWN = "OWN"
    """The host that gets the file."""
    OF_ANOTHER_HOST = "OF_ANOTHER_HOST"


@dataclass(frozen=True, slots=True)
class Unchanged:
    """The host reads these facts in the file, and no key of another host is in it."""


@dataclass(frozen=True, slots=True)
class Untold:
    """The file can have keys of another host, and xchg cannot tell them."""

    reason: str


@dataclass(frozen=True, slots=True)
class Written:
    data: bytes
    differs: tuple[Fact, ...]
    """The facts that the file did not state."""
    dropped: tuple[str, ...]
    """The keys of another host that the file had."""


@dataclass(frozen=True, slots=True)
class _Key:
    name: str
    lines: list[str]


@dataclass(frozen=True, slots=True)
class _Parts:
    """A file as its keys and its body. A file without frontmatter has no key."""

    keys: list[_Key]
    body: list[str]
    ending: str


def write(
    data: bytes, wanted: Header, table: ToolTable, keys: Keys, where: str
) -> Unchanged | Untold | Written:
    differs = tuple(
        fact for fact, same in _compared(data, wanted, table, where) if same is not True
    )
    try:
        parts = _parts(data)
        others = [key for key in parts.keys if key.name not in set(Fact)]
    except Rejected as refusal:
        if differs:
            raise _irreplaceable(where, refusal.message) from refusal
        return Unchanged() if keys is Keys.OWN else Untold(refusal.message)
    match keys:
        case Keys.OWN:
            kept, dropped = others, ()
        case Keys.OF_ANOTHER_HOST:
            kept, dropped = [], tuple(dict.fromkeys(key.name for key in others))
            unread = _unread(data, table)
            unstated = {
                Fact.NAME: unread is Fact.NAME,
                Fact.MODEL: _has_idle_model(parts.keys, wanted.model),
                Fact.DESCRIPTION: agentfile.described(data) == Missing()
                or unread is Fact.DESCRIPTION,
            }
            differs = tuple(fact for fact in Fact if fact in differs or unstated.get(fact, False))
    if not differs and not dropped:
        return Unchanged()
    name = _name(wanted.name, parts.keys, where)
    _keep_no_alias(parts.keys, kept, where)
    header = [
        DELIMITER + "\n",
        *_stated(name, wanted, table, where),
        *(line for key in kept for line in key.lines),
        DELIMITER + "\n",
    ]
    lines = [blockyaml.bare(line) + parts.ending for line in header]
    written = "".join([*lines, *parts.body]).encode()
    for fact, same in _compared(written, wanted, table, where):
        if isinstance(same, Rejected):
            raise same
        if not same:
            raise Rejected(
                _code(fact), f"{where}: no header states exactly this for {fact.value!r}"
            )
    return Written(written, differs, dropped)


def _unread(data: bytes, table: ToolTable) -> Fact | None:
    """The fact for which the host may not take a file with this header. Only Copilot has a rule.

    For a reason that is about no one fact, it is the description, which the host needs.
    """
    if table.host != HostName.COPILOT:
        return None
    match copilotheader.judge("agent.md", data):
        case Registers():
            return None
        case PassedOver(reason=Reason.NAME_NO_TEXT) | Doubtful(subject=Subject.NAME):
            return Fact.NAME
        case PassedOver() | Doubtful():
            return Fact.DESCRIPTION


def other_keys(data: bytes) -> tuple[str, ...] | Untold:
    """The keys of a file that state no fact, for a host that gets none of its header."""
    try:
        keys = _parts(data).keys
    except Rejected as refusal:
        return Untold(refusal.message)
    return tuple(dict.fromkeys(key.name for key in keys if key.name not in set(Fact)))


def _has_idle_model(keys: list[_Key], wanted: Model) -> bool:
    """Whether the file says `inherit`, a word for which only Claude has documentation."""
    return wanted == InheritedModel() and any(key.name == Fact.MODEL for key in keys)


def _compared(
    data: bytes, wanted: Header, table: ToolTable, where: str
) -> list[tuple[Fact, bool | Rejected]]:
    """Whether an ingest of the file by the host gives each fact, or why it gives none."""

    def outcome(same: Callable[[], bool]) -> bool | Rejected:
        try:
            return same()
        except Rejected as refusal:
            return refusal

    return [
        (Fact.NAME, _names(data, wanted.name)),
        (
            Fact.DESCRIPTION,
            agentfile.description(data, wanted.name.name) == wanted.description,
        ),
        (Fact.TOOLS, outcome(lambda: agenttools.read(data, table, where) == wanted.tools)),
        (Fact.MODEL, outcome(lambda: agentfile.model(data, table.host, where) == wanted.model)),
        (Fact.SKILLS, outcome(lambda: preload.names(data, where) == wanted.skills)),
    ]


def _names(data: bytes, wanted: Exactly | IfAbsent) -> bool:
    match wanted:
        case IfAbsent():
            return True
        case Exactly(name):
            return agentfile.stated(data, Fact.NAME.value) == Text(name)


def _code(fact: Fact) -> str:
    match fact:
        case Fact.NAME | Fact.DESCRIPTION:
            return "UNDECIDABLE_AGENT_HEADER"
        case Fact.TOOLS:
            return "UNDECIDABLE_TOOLS"
        case Fact.MODEL:
            return "UNDECIDABLE_MODEL"
        case Fact.SKILLS:
            return "UNDECIDABLE_PRELOAD"


def _name(wanted: Exactly | IfAbsent, keys: list[_Key], where: str) -> str:
    match wanted:
        case Exactly(name):
            return name
        case IfAbsent(name):
            lines = [blockyaml.bare(line) for key in keys for line in key.lines]
            match yamltext.read(lines, Fact.NAME.value):
                case Text(stated):
                    return stated or name
                case Missing():
                    return name
                case Unread(reason):
                    raise _irreplaceable(where, reason)


def _stated(name: str, wanted: Header, table: ToolTable, where: str) -> list[str]:
    """The lines that state the facts. A fact that the host has without a key gets none."""
    lines = [
        f"{Fact.NAME}: {headervalue.spelled(name)}",
        f"{Fact.DESCRIPTION}: {headervalue.quoted(wanted.description)}",
    ]
    match agenttools.spelled(wanted.tools, table):
        case str() as tools:
            lines.append(f"{Fact.TOOLS}: {tools}")
        case Unspelled.NO_KEY_NEEDED:
            pass
        case Unspelled.NO_FORM:
            raise Rejected(
                _code(Fact.TOOLS),
                f"{where}: the documentation of {table.host} has no form for an agent without a "
                "tool",
            )
    match wanted.model:
        case InheritedModel():
            pass
        case NativeModel(name=model):
            lines.append(f"{Fact.MODEL}: {headervalue.spelled(model)}")
    return [*lines, *preload.listed(wanted.skills, where)]


def _keep_no_alias(keys: list[_Key], kept: list[_Key], where: str) -> None:
    """Reject a header in which a key that stays could use the anchor of one that goes."""
    gone = "".join(line for key in keys if key not in kept for line in key.lines)
    text = "".join(line for key in kept for line in key.lines)
    alias = next((name for name in _ANCHOR.findall(gone) if f"*{name}" in text), None)
    if alias is not None:
        raise _irreplaceable(where, f"a key that stays can use the anchor {alias!r}")


def _parts(data: bytes) -> _Parts:
    """Take the file apart, or reject one in which a line could hold a key that xchg does not see."""
    match agentfile.frame(blockyaml.decode(data, "the header")):
        case Unframed(lines):
            return _Parts([], _without_blanks(lines), blockyaml.ending(lines))
        case Unclear(reason):
            raise _unclear(reason)
        case Framed(lines, end):
            return _Parts(
                _keys(lines[1:end]), _without_blanks(lines[end + 1 :]), blockyaml.ending(lines)
            )


def _keys(lines: list[str]) -> list[_Key]:
    """Each top-level key with its lines. Blank lines and comments belong to the key above them."""
    found: list[_Key] = []
    for raw in lines:
        line = blockyaml.bare(raw)
        if blockyaml.has_other_break(line):
            raise _unclear(f"{line!r} has an unusual line break")
        if found and (not line or line[0] in " \t#-" or _is_open(found[-1])):
            if line.startswith("-") and not line.startswith("- ") and line != "-":
                raise _unclear(f"{line!r} is not a plain 'key: value' line")
            found[-1].lines.append(raw)
            continue
        key = blockyaml.key_of(line)
        if key is not None:
            if any(other.name == key for other in found):
                raise _unclear(
                    f"it states {key!r} twice, and hosts can differ in the one they read"
                )
            found.append(_Key(key, [raw]))
        elif line.strip(" \t") and not line.startswith("#"):
            raise _unclear(f"{line!r} is not a plain 'key: value' line")
    if found and _is_open(found[-1]):
        raise _unclear(f"the value of {found[-1].name!r} does not end")
    return found


def _is_open(key: _Key) -> bool:
    """Whether the key has a quote or a bracket that no line closes yet."""
    return yamlspan.opened([blockyaml.bare(line) for line in key.lines]) is not None


def _without_blanks(body: list[str]) -> list[str]:
    start = next((i for i, line in enumerate(body) if line.strip(" \t\r\n")), len(body))
    return body[start:]


def _unclear(reason: str) -> Rejected:
    return Rejected("UNDECIDABLE_AGENT_HEADER", reason)


def _irreplaceable(where: str, reason: str) -> Rejected:
    return Rejected("UNDECIDABLE_AGENT_HEADER", f"{where}: xchg cannot replace it: {reason}")
