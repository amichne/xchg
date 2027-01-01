"""The skills that an agent preloads, in the `skills` key of its frontmatter.

Claude and Copilot read the key. `read` is the only reader. It accepts two forms, a block list
with one name on each line and a list in brackets on one line, in frontmatter where `headerkey`
finds the key. Everything else is a named result. `write` states a list that the IR holds in the
block form, so an ingest of the output reads the same list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import takewhile

from xchg import blockyaml, headerkey
from xchg.frontmatter import DELIMITER, Framed, Unframed
from xchg.headerkey import BLANK, Absent, Found, Opaque, Undecidable
from xchg.headervalue import NO_STRING
from xchg.jsonvalue import Rejected

KEY = "skills"

_PLAIN = re.compile(r"\w(?:[\w ./+-]|:(?=\w))*")
"""A name that YAML reads as it stands, also inside brackets."""
_COMMENT = r"(?:[ \t]+#.*)?"
_ITEM = re.compile(rf"(?P<indent> *)- +(?P<name>[^#]*?)[ \t]*{_COMMENT}")
_FLOW = re.compile(rf"\[(?P<names>[^\[\]#]*)\]{_COMMENT}")


@dataclass(frozen=True, slots=True)
class Stated:
    """The key states these names, on the lines from `start` up to `end`.

    Without the key, the blank lines and the indented comments up to `rest` could become text of
    a block scalar above them.
    """

    names: tuple[str, ...]
    lines: list[str]
    start: int
    end: int
    rest: int


type Reading = Stated | Absent | Unframed | Opaque | Undecidable


def read(data: bytes) -> Reading:
    match headerkey.find(data, KEY):
        case Found(frame, entry):
            return _listed_in(frame, entry)
        case Absent() | Unframed() | Opaque() | Undecidable() as other:
            return other


def _listed_in(frame: Framed, entry: blockyaml.Entry) -> Stated | Undecidable:
    if BLANK.fullmatch(entry.value):
        return _block(frame, entry)
    flow = _FLOW.fullmatch(entry.value)
    if flow is None or not all(BLANK.fullmatch(line) for line in entry.body):
        return Undecidable(f"{KEY!r} must be a list, with one name on each line or in brackets")
    listed = flow["names"].strip(" \t")
    names = tuple(name.strip(" \t") for name in listed.split(",")) if listed else ()
    return _named(names, frame, entry.line, entry.line + 1)


def _block(frame: Framed, entry: blockyaml.Entry) -> Stated | Undecidable:
    items = [(i, line) for i, line in enumerate(entry.body) if not BLANK.fullmatch(line)]
    found = [_ITEM.fullmatch(line) for _, line in items]
    marks = [item for item in found if item is not None]
    if not items or len(marks) < len(items) or len({item["indent"] for item in marks}) > 1:
        return Undecidable(f"{KEY!r} must list one name on each line, as '- name'")
    names = tuple(item["name"] for item in marks)
    return _named(names, frame, entry.line, entry.line + items[-1][0] + 2)


def _named(names: tuple[str, ...], frame: Framed, start: int, end: int) -> Stated | Undecidable:
    unclear = next((name for name in names if not _is_plain(name)), None)
    if unclear is not None:
        return Undecidable(f"{KEY!r} holds {unclear!r}, which is not a plain name")
    below = takewhile(_follows, frame.lines[end : frame.end])
    return Stated(names, frame.lines, start, end, end + len(list(below)))


def _follows(line: str) -> bool:
    """Whether a line can be text of the scalar above it. A comment at the left edge ends one."""
    return BLANK.fullmatch(blockyaml.bare(line)) is not None and not line.startswith("#")


def _is_plain(name: str) -> bool:
    return (
        _PLAIN.fullmatch(name) is not None
        and not name.endswith(" ")
        and NO_STRING.fullmatch(name) is None
    )


def names(data: bytes, where: str) -> tuple[str, ...]:
    """The skills that the agent file preloads. A file that cannot hold the key names none."""
    match read(data):
        case Stated(names=stated):
            return stated
        case Absent() | Unframed() | Opaque():
            return ()
        case Undecidable(reason):
            raise _rejected(where, reason)


def write(data: bytes, wanted: tuple[str, ...], where: str) -> bytes:
    """The agent file that states exactly `wanted`. A file that already does keeps its bytes."""
    match read(data):
        case Undecidable(reason):
            raise _rejected(where, reason)
        case Opaque(reason):
            if wanted:
                raise _rejected(where, reason)
            return data
        case Stated(names=stated, lines=lines, start=start, end=end, rest=rest):
            if stated == wanted:
                return data
            listed = _listed(wanted, lines, where)
            return _joined(lines[:start], listed, lines[end if listed else rest :])
        case Absent(Framed(lines, end)):
            return _joined(lines[:end], _listed(wanted, lines, where), lines[end:])
        case Unframed(lines):
            if not wanted:
                return data
            fence = [DELIMITER + blockyaml.ending(lines)]
            return _joined(fence, _listed(wanted, lines, where), fence, lines)


def _listed(wanted: tuple[str, ...], lines: list[str], where: str) -> list[str]:
    """The key and its names in the block form. An empty list needs no key."""
    unclear = next((name for name in wanted if not _is_plain(name)), None)
    if unclear is not None:
        raise _rejected(where, f"{KEY!r} cannot state {unclear!r} as a plain name")
    eol = blockyaml.ending(lines)
    return [f"{KEY}:{eol}", *(f"  - {name}{eol}" for name in wanted)] if wanted else []


def _joined(*parts: list[str]) -> bytes:
    return "".join(line for part in parts for line in part).encode()


def _rejected(where: str, reason: str) -> Rejected:
    return Rejected("UNDECIDABLE_PRELOAD", f"{where}: {reason}")
