"""The `interface` of `agents/openai.yaml`: how Codex shows a skill.

`read` gives the values that the IR can hold, as Codex shows them, and names the others. Codex
ignores a file that is no YAML, so a value that xchg cannot read as one text makes the whole
`interface` unclear. `write` changes the lines of the values that differ, and no other line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from xchg import blockyaml, yamltext
from xchg.headervalue import quoted
from xchg.jsonvalue import Rejected
from xchg.skillpresentation import MOST, SkillPresentation, encode, is_shown, shown
from xchg.yamltext import Missing, Text, Unread

INTERFACE = "interface"
KEYS = {
    "displayName": "display_name",
    "shortDescription": "short_description",
    "defaultPrompt": "default_prompt",
}
"""The key in the file for each field of the IR."""
_IGNORED = re.compile(r"[ \t]*(?:#.*)?")
_BLOCK_TEXT = re.compile(r"[|>][-+]?(?P<depth>[1-9])?.*")
_MARKED = ("'", '"', "|", ">")
"""The marks that make a text of a value that is a number without them."""
_MAYBE_NUMBER = re.compile(r"[-+.\d]")
"""The start of each plain number and date. Codex prints a number in its own way."""
_HALF_OF_A_PAIR = re.compile(r"(?<!\\)(?:\\\\)*\\(?:u|U0000)[dD][89a-fA-F]")
"""Codex ignores a file with this escape in a string. Two backslashes are the text of one."""


@dataclass(frozen=True, slots=True)
class Interface:
    """What a file states about the looks of a skill."""

    presentation: SkillPresentation | None
    others: tuple[str, ...]
    """Each key whose value stays only in the file, or `interface` when its form is not clear."""


class _NoBlock(Enum):
    ABSENT = "ABSENT"
    """The file has no `interface`."""
    UNREAD = "UNREAD"
    """The file has no `interface`, and Codex can ignore the file."""
    UNCLEAR = "UNCLEAR"
    """The `interface` is no block of different keys with texts, or Codex can ignore the file."""


@dataclass(frozen=True, slots=True)
class _Block:
    entry: blockyaml.Entry
    indent: str
    keys: dict[str, blockyaml.Entry]


def keys(value: SkillPresentation | None) -> list[str]:
    """The key of each stated value."""
    return [] if value is None else [KEYS[field] for field in encode(value)]


def read(data: bytes, where: str) -> Interface:
    """What Codex shows of the file. It shows no empty value, and none that is too long."""
    match _block(blockyaml.split(blockyaml.decode(data, where)), where):
        case _NoBlock.ABSENT | _NoBlock.UNREAD:
            return Interface(None, ())
        case _NoBlock.UNCLEAR:
            return Interface(None, (INTERFACE,))
        case _Block(keys=keys):
            pass
    stated: dict[str, str] = {}
    others = [key for key in keys if key not in KEYS.values()]
    for field, key in KEYS.items():
        match _shown(field, keys.get(key)):
            case Text(value):
                stated[field] = value
            case Unread():
                others.append(key)
            case Missing():
                pass
    return Interface(_presentation(stated), tuple(others))


def _presentation(stated: dict[str, str]) -> SkillPresentation | None:
    if not stated:
        return None
    return SkillPresentation(
        display_name=stated.get("displayName"),
        short_description=stated.get("shortDescription"),
        default_prompt=stated.get("defaultPrompt"),
    )


def write(data: bytes | None, wanted: SkillPresentation, where: str) -> bytes:
    """The file in which Codex reads each value of `wanted`. A file that agrees is unchanged."""
    lines = blockyaml.split(blockyaml.decode(data or b"", where))
    eol = blockyaml.ending(lines)
    stated = [(field, KEYS[field], value) for field, value in encode(wanted).items()]
    match _block(lines, where):
        case _NoBlock.UNREAD | _NoBlock.UNCLEAR:
            raise blockyaml.undecidable(
                where,
                f"the IR states how the skill looks, but {INTERFACE!r} is no block of keys, or "
                "Codex can ignore the file",
            )
        case _NoBlock.ABSENT:
            new = [f"  {key}: {quoted(value)}{eol}" for _, key, value in stated]
            return "".join([f"{INTERFACE}:{eol}", *new, *lines]).encode()
        case _Block(entry, indent, keys):
            pass
    added: list[str] = []
    for field, key, value in stated:
        found = keys.get(key)
        if _shown(field, found) == Text(value):
            continue
        new_line = f"{indent}{key}: {quoted(value)}{eol}"
        if found is None:
            added.append(new_line)
        else:
            at = entry.line + 1 + found.line
            lines[at : at + 1 + _length(found)] = [new_line, *[""] * _length(found)]
    if added and not lines[entry.line].endswith("\n"):
        lines[entry.line] += eol
    return "".join([*lines[: entry.line + 1], *added, *lines[entry.line + 1 :]]).encode()


def _length(entry: blockyaml.Entry) -> int:
    """The lines below a key that are part of its value. A comment after them is not."""
    block = _BLOCK_TEXT.fullmatch(entry.value)
    if block is None:
        held = [not _IGNORED.fullmatch(line) for line in entry.body]
    else:
        first = next((line for line in entry.body if line.strip(" ")), "")
        depth = int(block["depth"] or max(1, len(blockyaml.indent(first))))
        held = [len(blockyaml.indent(line)) >= depth and line != "" for line in entry.body]
    return max((number for number, is_held in enumerate(held, 1) if is_held), default=0)


def _block(lines: list[str], where: str) -> _Block | _NoBlock:
    top = blockyaml.entries(lines, where)
    entry = next((entry for entry in top if entry.key == INTERFACE), None)
    sure = not _repeats(top) and not any(_unclear_line(each) for each in top if each is not entry)
    if entry is None:
        return _NoBlock.ABSENT if sure else _NoBlock.UNREAD
    if not sure:
        return _NoBlock.UNCLEAR
    content = [line for line in entry.body if not _IGNORED.fullmatch(line)]
    if not content:
        return _Block(entry, "  ", {}) if _IGNORED.fullmatch(entry.value) else _NoBlock.UNCLEAR
    indent = blockyaml.indent(content[0])
    try:
        _ = blockyaml.children(entry, where)
        inner = blockyaml.entries([_dedented(line, indent) for line in entry.body], where)
    except Rejected:
        return _NoBlock.UNCLEAR
    if _repeats(inner) or any(_unclear(each) for each in inner):
        return _NoBlock.UNCLEAR
    return _Block(entry, indent, {each.key: each for each in inner})


def _dedented(line: str, indent: str) -> str:
    """The line in the block. A `#` line stays, because it is text in a block scalar."""
    return line.removeprefix(indent) if line.startswith(indent) else line.lstrip(" ")


def _repeats(found: list[blockyaml.Entry]) -> bool:
    return len({each.key for each in found}) != len(found)


def _unclear_line(entry: blockyaml.Entry) -> bool:
    """Whether a value on the line of its key is unclear. xchg reads no block and no bracket here."""
    empty = _IGNORED.fullmatch(entry.value) is not None
    return not empty and not entry.value.startswith(("[", "{")) and _unclear(entry)


def _unclear(entry: blockyaml.Entry) -> bool:
    """Whether the value is no text that each YAML reader surely accepts."""
    return isinstance(_text(entry), Unread)


def _text(entry: blockyaml.Entry) -> yamltext.Reading:
    """The text of a value, which can start on a line below its key."""
    value, below = _start(entry)
    if _IGNORED.fullmatch(value):
        return Missing()
    if value.startswith('"') and _HALF_OF_A_PAIR.search("\n".join([value, *below])):
        return Unread("the string has half of a surrogate pair")
    return yamltext.whole(value, below)


def _start(entry: blockyaml.Entry) -> tuple[str, list[str]]:
    """The line on which the value starts, without its indent, and the lines below it."""
    value, below = entry.value, list(entry.body)
    while _IGNORED.fullmatch(value) and below:
        value, below = below[0].lstrip(" "), below[1:]
    return value, below


def _shown(field: str, entry: blockyaml.Entry | None) -> yamltext.Reading:
    """The value as Codex shows it, with one space for each run of white space."""
    if entry is None:
        return Missing()
    match _text(entry):
        case Text(value):
            text = shown(value)
            if not text or len(text) > MOST[field]:
                return Missing()
            if _MAYBE_NUMBER.match(value) and not _start(entry)[0].startswith(_MARKED):
                return Unread("the value can be a number")
            return Text(text) if is_shown(field, text) else Unread("the text has a mark in it")
        case Missing() | Unread() as other:
            return other
