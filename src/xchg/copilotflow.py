"""Whether Copilot reads a list or a map in brackets, on one line.

Such a value decides only whether the header is YAML. Runs of Copilot CLI 1.0.129 on 2027-01-01 cover
words such as `--fix` and `<file>`, and a list in a list. `docs/evaluation.md` lists them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from xchg import yamltext
from xchg.yamltext import Missing, Text, Unread

_SPACE = re.compile(r"[ \t]*")
_STRING = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'")
_WORD = re.compile(
    r"(?:[^ \t,\[\]{}#&*!|>'\"%@`?:-]|-(?=[^ \t,\[\]{}#]))"
    r"(?:[^ \t,\[\]{}#?:]|[:?](?=[\w/])|[ \t]+(?=[^ \t,\[\]{}#?:]))*"
)
"""Plain text in brackets, which cannot start with a mark of YAML. A dash starts it before text.

Only a space and a tab are blank. A no-break space is a character like a letter.
"""
_COLON = re.compile(r"[ \t]*:(?=[ \t,}]|$)")
_COLON_OF_STRING = re.compile(r"[ \t]*:")
"""The end of a key in quotes, which needs no space."""
_REFUSED_START = re.compile(r"[@`%]")
NO_ALIAS = re.compile(r"\*(?:[A-Za-z0-9_-]+(?=[^\s?:,\]}%@`A-Za-z0-9_-])|(?![A-Za-z0-9_-]))")
"""A `*` that starts a value and no name of an alias, such as `**/*.md`. YAML refuses it."""
ALIAS = re.compile(r"\*[A-Za-z0-9_-]+(?=[\s,\]}]|$)")
_DEEPEST = 32


class Flow(Enum):
    """What the YAML parser of Copilot does with the value."""

    READ = "READ"
    REFUSED = "REFUSED"
    ALIAS = "ALIAS"
    """It has an alias, which Copilot refuses when the header has no anchor."""
    UNCLEAR = "UNCLEAR"


@dataclass(frozen=True, slots=True)
class _Stop:
    """Why the reader does not go on."""

    flow: Flow


def read(text: str) -> tuple[Flow, str]:
    """What the value is, and the text after the bracket that ends it."""
    end = _node(text, 0, 0)
    return (end.flow, "") if isinstance(end, _Stop) else (Flow.READ, text[end:])


def _node(text: str, at: int, depth: int) -> int | _Stop:
    """The position after the list, the map, the string, or the word that starts here."""
    if text.startswith(("[", "{"), at):
        return _Stop(Flow.UNCLEAR) if depth == _DEEPEST else _collection(text, at, depth + 1)
    if NO_ALIAS.match(text, at) or _REFUSED_START.match(text, at):
        return _Stop(Flow.REFUSED)
    if ALIAS.match(text, at):
        return _Stop(Flow.ALIAS)
    scalar = _scalar(text, at)
    return _Stop(Flow.UNCLEAR) if scalar is None else scalar.end()


def _scalar(text: str, at: int) -> re.Match[str] | None:
    """A string in quotes that YAML reads, or a word."""
    string = _STRING.match(text, at)
    if string is None:
        return _WORD.match(text, at)
    return string if isinstance(yamltext.whole(string[0], []), Text) else None


def _collection(text: str, at: int, depth: int) -> int | _Stop:
    is_map, closer = text[at] == "{", {"[": "]", "{": "}"}[text[at]]
    keys: set[str] = set()
    at = _after_space(text, at + 1)
    while not text.startswith(closer, at):
        if is_map:
            value = _value_of_key(text, at, keys)
            if value is None:
                return _Stop(Flow.UNCLEAR)
            at = value
        end = at if is_map and text.startswith((",", "}"), at) else _node(text, at, depth)
        if isinstance(end, _Stop):
            return end
        at = _after_space(text, end)
        if text.startswith(",", at):
            at = _after_space(text, at + 1)
        elif not text.startswith(closer, at):
            return _Stop(Flow.UNCLEAR)
    return at + 1


def _value_of_key(text: str, at: int, keys: set[str]) -> int | None:
    """The position of the value, or None for a key that is unclear or already in `keys`."""
    key = _scalar(text, at)
    mark = _COLON_OF_STRING if text.startswith(('"', "'"), at) else _COLON
    colon = None if key is None else mark.match(text, key.end())
    if key is None or colon is None:
        return None
    match yamltext.whole(key[0], []):
        case Text(name):
            new = name not in keys
            keys.add(name)
            return _after_space(text, colon.end()) if new else None
        case Missing() | Unread():
            return None


def _after_space(text: str, at: int) -> int:
    space = _SPACE.match(text, at)
    return at if space is None else space.end()
