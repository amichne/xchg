"""The skills that an agent preloads, in the `skills` key of its frontmatter.

Claude and Copilot read the key. `read` is the only reader. It accepts two forms, a block list
with one name on each line and a list in brackets on one line, in frontmatter where `headerkey`
finds the key. Everything else is a named result. `listed` states a list that the IR holds in the
block form, so an ingest of the output reads the same list.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from xchg import headerkey
from xchg.frontmatter import Unframed
from xchg.headerkey import BLANK, Absent, Found, Opaque, Undecidable
from xchg.headervalue import NO_STRING
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from xchg import blockyaml

KEY = "skills"

_PLAIN = re.compile(r"\w(?:[\w ./+-]|:(?=\w))*")
"""A name that YAML reads as it stands, also inside brackets."""
_COMMENT = r"(?:[ \t]+#.*)?"
_ITEM = re.compile(rf"(?P<indent> *)- +(?P<name>[^#]*?)[ \t]*{_COMMENT}")
_FLOW = re.compile(rf"\[(?P<names>[^\[\]#]*)\]{_COMMENT}")


def names(data: bytes, where: str) -> tuple[str, ...]:
    """The skills that the agent file preloads. A file that cannot hold the key names none."""
    match headerkey.find(data, KEY):
        case Found(entry=entry):
            return _named(_listed(entry, where), where)
        case Absent() | Unframed() | Opaque():
            return ()
        case Undecidable(reason):
            raise _rejected(where, reason)


def listed(wanted: tuple[str, ...], where: str) -> list[str]:
    """The lines that state the names, in the block form. An empty list needs no key."""
    unclear = next((name for name in wanted if not _is_plain(name)), None)
    if unclear is not None:
        raise _rejected(where, f"{KEY!r} cannot state {unclear!r} as a plain name")
    return [f"{KEY}:", *(f"  - {name}" for name in wanted)] if wanted else []


def _listed(entry: blockyaml.Entry, where: str) -> tuple[str, ...]:
    if BLANK.fullmatch(entry.value):
        return _block(entry, where)
    flow = _FLOW.fullmatch(entry.value)
    if flow is None or not all(BLANK.fullmatch(line) for line in entry.body):
        raise _rejected(where, f"{KEY!r} must be a list, with one name on each line or in brackets")
    inside = flow["names"].strip(" \t")
    return tuple(name.strip(" \t") for name in inside.split(",")) if inside else ()


def _block(entry: blockyaml.Entry, where: str) -> tuple[str, ...]:
    lines = [line for line in entry.body if not BLANK.fullmatch(line)]
    items = [item for item in map(_ITEM.fullmatch, lines) if item is not None]
    if not items or len(items) < len(lines) or len({item["indent"] for item in items}) > 1:
        raise _rejected(where, f"{KEY!r} must list one name on each line, as '- name'")
    return tuple(item["name"] for item in items)


def _named(names: tuple[str, ...], where: str) -> tuple[str, ...]:
    unclear = next((name for name in names if not _is_plain(name)), None)
    if unclear is not None:
        raise _rejected(where, f"{KEY!r} holds {unclear!r}, which is not a plain name")
    return names


def _is_plain(name: str) -> bool:
    return (
        _PLAIN.fullmatch(name) is not None
        and not name.endswith(" ")
        and NO_STRING.fullmatch(name) is None
    )


def _rejected(where: str, reason: str) -> Rejected:
    return Rejected("UNDECIDABLE_PRELOAD", f"{where}: {reason}")
