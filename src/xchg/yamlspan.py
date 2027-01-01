"""Whether a quote or a bracket that some YAML lines open is still open below them.

A line below an open one is part of that string or collection, so a key there is no key. `opened`
follows each value over its lines and looks only for its end. It does not check that the lines
are valid: where they are not, no YAML reader gives a value for the lines below either.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

SPACES = " \t\n"
"""Each character that YAML takes for a space, or that ends a line of a header.

Every reader of a header uses it for what ends a word and what can stand before a string. Any other
character, such as a no-break space, is a part of a word, although Python calls some of them space.
"""
QUOTED = re.compile(r"(?s:\"(?P<double>(?:[^\"\\]|\\.)*)\"|'(?P<single>(?:[^']|'')*)'(?!'))")
"""A quoted string on one line or more."""
_QUOTES = ('"', "'")
_OPENERS = ("[", "{")
_INDICATOR = re.compile(r"[-?:](?:[ \t]+|$)")
_PROPERTIES = re.compile(rf"(?:[&!][^{SPACES},\[\]{{}}]*[ \t]+)*")
_KEY_MARK = re.compile(r":(?:[ \t]+|$)")
_KEY_END = re.compile(r"[ \t]*:(?:[ \t]+|(?=\n)|\Z)")
_COMMENT = re.compile(r"(?:^|(?<=[ \t]))#")
_BLOCK_SCALAR = re.compile(r"[|>][-+0-9]*[ \t]*(?:(?<=[ \t])#.*)?")
_NAME = re.compile(rf"[&!*][^{SPACES},\[\]{{}}]*")


_ESCAPE = re.compile(
    r"(?s:\\(?:u(?:(?P<pair>[Dd][89ABab][0-9A-Fa-f]{2}\\u[Dd][C-Fc-f][0-9A-Fa-f]{2})"
    r"|(?P<half>[Dd][89A-Fa-f][0-9A-Fa-f]{2}))|U0000(?P<long>[Dd][89A-Fa-f][0-9A-Fa-f]{2})|.))"
)
"""One escape, which can state a half of a character in UTF-16: a surrogate from D800 to DFFF."""


class Halves(Enum):
    """Whether the escapes of a string state halves of a character."""

    NONE = "NONE"
    PAIRS = "PAIRS"
    """Each half is beside its other one, both with `\\u`."""
    OTHER = "OTHER"
    """A half stands alone, or has eight digits."""


def halves(string: str) -> Halves:
    """What the escapes of this one quoted string state. Single quotes have none."""
    if not string.startswith('"'):
        return Halves.NONE
    kinds = {escape.lastgroup for escape in _ESCAPE.finditer(string)}
    if kinds & {"half", "long"}:
        return Halves.OTHER
    return Halves.PAIRS if "pair" in kinds else Halves.NONE


@dataclass(frozen=True, slots=True)
class _Scalar:
    """Text that goes on over the lines that are deeper than `column`."""

    column: int
    block: bool


def opened(lines: list[str]) -> str | None:
    """The first line with a quote or a bracket that no line below it closes."""
    text = "\n".join(lines)
    scalar: _Scalar | None = None
    at = 0
    while at < len(text):
        stop = _line_end(text, at)
        line = text[at:stop]
        content = line.lstrip(" \t")
        column = len(line) - len(content)
        if content and not _goes_on(scalar, content, column):
            end, scalar = _node(text, at + column, column)
            if end is None:
                return line
            stop = _line_end(text, end)
        at = stop + 1
    return None


def _line_end(text: str, at: int) -> int:
    end = text.find("\n", at)
    return len(text) if end < 0 else end


def _goes_on(scalar: _Scalar | None, content: str, column: int) -> bool:
    if scalar is None or column <= scalar.column:
        return False
    return scalar.block or not (content.startswith("#") or _plain_key(content))


def _plain_key(content: str) -> int:
    """The position of the value on a line with a plain key, or 0 without one."""
    comment = _COMMENT.search(content)
    mark = _KEY_MARK.search(content, 0, len(content) if comment is None else comment.start())
    return 0 if mark is None else mark.end()


def _node(text: str, at: int, column: int) -> tuple[int | None, _Scalar | None]:
    """Read the item, the key, and the value that start on one line.

    It returns the position where they end, or None when they do not, and the text that can go
    on below.
    """
    owner = column
    while (mark := _INDICATOR.match(text, at, _line_end(text, at))) is not None:
        owner = column
        column += mark.end() - at
        at = mark.end()
    at = _after_properties(text, at)
    if text.startswith((*_QUOTES, *_OPENERS), at):
        end = _span(text, at)
        key = None if end is None else _KEY_END.match(text, end)
        if key is None:
            return end, None
        return _value(text, key.end(), column)
    key_end = _plain_key(text[at : _line_end(text, at)])
    return _value(text, at + key_end, column if key_end else owner)


def _value(text: str, at: int, owner: int) -> tuple[int | None, _Scalar | None]:
    at = _after_properties(text, at)
    if text.startswith((*_QUOTES, *_OPENERS), at):
        return _span(text, at), None
    stop = _line_end(text, at)
    content = text[at:stop]
    if _BLOCK_SCALAR.fullmatch(content):
        return stop, _Scalar(owner, block=True)
    return stop, None if not content or _COMMENT.search(content) else _Scalar(owner, block=False)


def _after_properties(text: str, at: int) -> int:
    """The position after the tags and the anchors that come before a node."""
    match = _PROPERTIES.match(text, at, _line_end(text, at))
    return at if match is None else match.end()


def _span(text: str, at: int) -> int | None:
    """The position after the string or the collection that opens here, or None without an end."""
    if text[at] in _OPENERS:
        return _flow(text, at)
    match = QUOTED.match(text, at)
    return None if match is None else match.end()


def _flow(text: str, at: int) -> int | None:
    """Follow the brackets. A quote opens a string only where an item, a key, or a value starts."""
    depth, starts, joined, plain = 0, True, False, False
    while at < len(text):
        char, after = text[at], text[at + 1 : at + 2]
        if char in SPACES:
            at, plain = at + 1, False
        elif char == "#" and not plain:
            at = _line_end(text, at)
        elif char in _QUOTES and starts:
            end = _span(text, at)
            if end is None:
                return None
            at, starts, joined = end, False, True
        elif starts and (name := _NAME.match(text, at)) is not None:
            at, starts = name.end(), char != "*"
        else:
            at += 1
            depth += (char in _OPENERS) - (char in "]}")
            if depth == 0:
                return at
            ends_key = char == ":" and (joined or not after.strip(" \t\n,[]{}"))
            starts = char in "[{," or ends_key or (starts and char in "-?:")
            joined = char in "]}"
            plain = not starts and not joined
    return None
