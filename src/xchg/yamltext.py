"""The text of one top-level key in YAML frontmatter, exactly as a YAML reader gives it.

`read` decides a plain, quoted, or block scalar, on one line or on more. It finds the key with
`blockyaml`, which wants every line to stand alone. So a quoted value that wraps is first
replaced by an empty one on its own line, and everything else stays under the strict rules there.
Where YAML refuses the value, or YAML 1.1 and 1.2 can disagree on it, the result is `Unread`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import takewhile

from xchg import blockyaml
from xchg.jsonvalue import Rejected

_WHERE = "frontmatter"
_OPENS = re.compile(r"(?P<head>\w[\w-]*[ \t]*:[ \t]+)(?P<value>[\"'].*)")
_QUOTED = re.compile(r"(?s:\"(?P<double>(?:[^\"\\]|\\.)*)\"|'(?P<single>(?:[^']|'')*)'(?!'))")
_AFTER = re.compile(r"[ \t]*(?:[ \t]#.*)?")
_BLANK = re.compile(r"[ \t]*")
_IGNORED = re.compile(r"[ \t]*(?:#.*)?")
_INDENTED = re.compile(r" +[^ \t].*")
_BREAK = re.compile(r"[ \t]*\n(?P<blank>(?:[ \t]*\n)*)[ \t]*")
"""One line break in a quoted string, with the blank lines below it."""
_DOUBLE = re.compile(
    rf"\\\n(?P<joined>(?:[ \t]*\n)*)[ \t]*|{_BREAK.pattern}"
    r"|\\x(?P<x>[0-9A-Fa-f]{2})|\\u(?P<u>[0-9A-Fa-f]{4})|\\U(?P<U>[0-9A-Fa-f]{8})"
    r"|\\(?P<escape>(?s:.))"
)
_ESCAPES = {
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "t": "\t",
    "\t": "\t",
    "n": "\n",
    "v": "\v",
    "f": "\f",
    "r": "\r",
    "e": "\x1b",
    " ": " ",
    '"': '"',
    "/": "/",
    "\\": "\\",
    "N": "\x85",
    "_": "\xa0",
    "L": "\u2028",
    "P": "\u2029",
}
_SURROGATES = range(0xD800, 0xE000)
_LAST_CODE = 0x10FFFF
_BLOCK = re.compile(
    r"(?P<style>[|>])(?:(?P<depth>[1-9])?(?P<chomp>[-+])?|(?P<chomp2>[-+])(?P<depth2>[1-9]))"
    r"(?:[ \t]+#.*)?"
)
_NO_PLAIN = re.compile(r"[,\[\]{}#&*!|>'\"%@`]|[-?:](?:[ \n]|$)")
"""The start of a value that is no plain scalar."""
_COMMENT = re.compile(r" #.*")
_KEY_MARK = re.compile(r":(?: |$)")
_NO_STRING = re.compile(
    r"(?i:true|false|yes|no|on|off|null|y|n|~|=|<<|[-+]?\.(?:inf|nan))"
    r"|[-+.]*[0-9][-+.:_ 0-9a-fA-FxXoOtTzZ]*"
)
"""A plain value that some YAML reader gives as another type, such as a boolean or a date."""
_NO_YAML = re.compile("[^\t -~\xa0-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]|[\u2028\u2029]")
"""A character that YAML refuses, or that ends a line in YAML 1.1 only."""


@dataclass(frozen=True, slots=True)
class Text:
    """What each YAML reader gives for the key."""

    value: str


@dataclass(frozen=True, slots=True)
class Missing:
    """The frontmatter does not state the key, or the key has no value."""


@dataclass(frozen=True, slots=True)
class Unread:
    """The key has a value that xchg cannot decide, or it may have one."""

    reason: str


type Reading = Text | Missing | Unread


def read(inner: list[str], key: str) -> Reading:
    try:
        return _read([blockyaml.bare(line) for line in inner], key)
    except Rejected as refusal:
        return Unread(refusal.message)


def _read(lines: list[str], key: str) -> Text | Missing:
    strange = next((line for line in lines if _NO_YAML.search(line)), None)
    if strange is not None:
        raise _undecided(f"{strange!r} has a character that YAML does not allow in a line")
    alone, wrapped = _unwrapped(lines)
    entry = blockyaml.only(blockyaml.entries(alone, _WHERE), key, _WHERE)
    if entry is None:
        return Missing()
    if entry.line in wrapped:
        return Text(_quoted(wrapped[entry.line], list(entry.body)))
    block = _BLOCK.fullmatch(entry.value)
    if block is not None:
        return Text(_block(block, list(entry.body)))
    value, below = entry.value, list(entry.body)
    while _IGNORED.fullmatch(value) and below:
        value, below = below[0].strip(" \t"), below[1:]
    if _IGNORED.fullmatch(value):
        return Missing()
    return Text(_quoted(value, below) if value.startswith(('"', "'")) else _plain(value, below))


def _unwrapped(lines: list[str]) -> tuple[list[str], dict[int, str]]:
    """The lines with each wrapped top-level string emptied, and those strings by their line."""
    alone = list(lines)
    wrapped: dict[int, str] = {}
    for number, line in enumerate(lines):
        opening = _OPENS.fullmatch(line)
        if opening is None or _QUOTED.match(opening["value"]) is not None:
            continue
        below = list(takewhile(_continues, lines[number + 1 :]))
        joined = "\n".join([opening["value"], *below])
        string = _QUOTED.match(joined)
        if string is None:
            raise _undecided(f"{line!r} opens a quote that no indented line below it closes")
        last = joined.find("\n", string.end())
        whole = joined if last < 0 else joined[:last]
        if not _AFTER.fullmatch(whole, string.end()):
            raise _undecided(f"{line!r} starts a string that has text after it")
        alone[number] = opening["head"] + '""'
        end = number + 1 + whole.count("\n")
        alone[number + 1 : end] = [""] * (end - number - 1)
        wrapped[number] = whole
    return alone, wrapped


def _continues(line: str) -> bool:
    return _BLANK.fullmatch(line) is not None or _INDENTED.fullmatch(line) is not None


def _quoted(value: str, below: list[str]) -> str:
    string = _QUOTED.match(value)
    if string is None or not _AFTER.fullmatch(value, string.end()) or not _empty(below):
        raise _undecided(f"{value!r} has text after its quoted string")
    double, single = string["double"], string["single"]
    if double is not None:
        return _DOUBLE.sub(_unescaped, double)
    return _BREAK.sub(_folded, single).replace("''", "'")


def _unescaped(match: re.Match[str]) -> str:
    """The text of one escape or one line break of a double-quoted string."""
    joined, blank, escape = match["joined"], match["blank"], match["escape"]
    if joined is not None:
        return "\n" * joined.count("\n")
    if blank is not None:
        return _folded(match)
    if escape is not None:
        if escape not in _ESCAPES:
            raise _undecided(f"{match[0]!r} is no YAML escape")
        return _ESCAPES[escape]
    code = int(match["x"] or match["u"] or match["U"], 16)
    if code in _SURROGATES or code > _LAST_CODE:
        raise _undecided(f"{match[0]!r} is no character")
    return chr(code)


def _folded(match: re.Match[str]) -> str:
    return "\n" * match["blank"].count("\n") or " "


def _plain(value: str, below: list[str]) -> str:
    """A plain scalar, which ends at a comment. YAML refuses text below that comment."""
    parts: list[str] = []
    rest = [value, *below]
    while rest and not rest[0].lstrip(" ").startswith("#"):
        line, rest = rest[0], rest[1:]
        parts.append(_COMMENT.sub("", line, count=1).strip(" \t"))
        if _COMMENT.search(line):
            break
    text = _BREAK.sub(_folded, "\n".join(parts).rstrip("\n"))
    if (
        not _empty(rest)
        or _NO_PLAIN.match(text)
        or "\t" in text
        or any(_KEY_MARK.search(part) for part in parts)
        or not all(_continues(line) or line.startswith("#") for line in below)
    ):
        raise _undecided(f"{value!r} does not start a plain YAML text")
    if _NO_STRING.fullmatch(text):
        raise _undecided(f"{value!r} can be another type than text")
    return text


def _block(header: re.Match[str], body: list[str]) -> str:
    """A block scalar. Its first line with text sets the depth, when the header does not."""
    first = next((line for line in body if _BLANK.fullmatch(line) is None), "")
    stated = header["depth"] or header["depth2"]
    depth = int(stated) if stated else len(blockyaml.indent(first))
    lines = list(takewhile(lambda line: _blank_to(line, depth) or _reaches(line, depth), body))
    above = takewhile(lambda line: _BLANK.fullmatch(line) is not None, lines)
    if not _reaches(first, depth) or not _empty(body[len(lines) :]):
        raise _undecided("a block scalar has a line that is not as deep as its text")
    if any(len(line) > depth for line in above):
        raise _undecided("a block scalar starts with a blank line that is deeper than its text")
    texts = [line[depth:] for line in lines]
    while not texts[-1]:
        _ = texts.pop()
    text = _fold(texts) if header["style"] == ">" else "\n".join(texts)
    breaks = {"-": 0, "": 1, "+": 1 + len(lines) - len(texts)}
    return text + "\n" * breaks[header["chomp"] or header["chomp2"] or ""]


def _blank_to(line: str, depth: int) -> bool:
    return _BLANK.fullmatch(line) is not None and len(line) <= depth


def _reaches(line: str, depth: int) -> bool:
    return depth > 0 and len(line) > depth and not line[:depth].strip(" ")


def _fold(texts: list[str]) -> str:
    """Join the lines of a `>` scalar. A break beside a deeper line stays a break."""
    folded = ""
    above: str | None = None
    blank = 0
    for line in texts:
        if not line:
            blank += 1
            continue
        kept = above is None or above.startswith(" ") or line.startswith(" ")
        breaks = blank + (1 if kept and above is not None else 0)
        folded += ("\n" * breaks or ("" if above is None else " ")) + line
        above, blank = line, 0
    return folded


def _empty(lines: list[str]) -> bool:
    return all(_IGNORED.fullmatch(line) for line in lines)


def _undecided(reason: str) -> Rejected:
    return blockyaml.undecidable(_WHERE, reason)
