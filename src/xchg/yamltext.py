"""The text of one top-level key in YAML frontmatter, exactly as a YAML reader gives it.

`read` decides a plain, quoted, or block scalar, on one line or on more. The lines above the key
matter only when a quote or a bracket is still open below them, which `yamlspan` decides. The
lines below it matter only when one could state the key again.
A value on one line that YAML refuses, such as `Use when: files change`, or that it reads as a
number or a list, has no other text than the line. So `read` gives the line. Where two readers
can give different texts, or the end of the value is unclear, the result is `Unread`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import takewhile

from xchg import blockyaml, yamlspan
from xchg.jsonvalue import Rejected

_WHERE = "frontmatter"
_AFTER = re.compile(r"[ \t]*(?:#.*)?")
_BLANK = re.compile(r"[ \t]*")
_IGNORED = re.compile(r"[ \t]*(?:#.*)?")
_INDENTED = re.compile(r" +[^ \t].*")
_BREAK = re.compile(r"[ \t]*+\n(?P<blank>(?:[ \t]*+\n)*+)[ \t]*+|(?P<run>[ \t]++)")
"""One line break in a quoted string, with the blank lines below it, or spaces inside a line.

The second form takes a whole run of spaces, so the search looks at each space only once.
"""
_DOUBLE = re.compile(
    rf"\\\n(?P<joined>(?:[ \t]*+\n)*+)[ \t]*+|{_BREAK.pattern}"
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
_OTHER_BREAK = re.compile("[\r\x85\u2028\u2029]")
_END = re.compile(r"\.\.\.(?:[ \t]|$)")
_BLANKS = (" ", "\t")
_QUOTES = ('"', "'")
_LAST_CODE = 0x10FFFF
_BLOCK = re.compile(
    r"(?P<style>[|>])(?:(?P<depth>[1-9])?(?P<chomp>[-+])?|(?P<chomp2>[-+])(?P<depth2>[1-9]))"
    r"(?:[ \t]+#.*|[ \t]*)"
)
_NO_PLAIN = re.compile(r"[,\[\]{}#&*!|>'\"%@`]|[-?:](?:[ \n]|$)")
"""The start of a value that is no plain scalar."""
_COMMENT = re.compile(r"(?<![ \t])[ \t]++#.*")
_KEY_MARK = re.compile(r":(?:[ \t]|$)")
_ALIAS = re.compile(r"\*(?P<name>\S+)(?:[ \t]+#.*)?")
_PROPERTY = re.compile(r"(?:&[A-Za-z0-9_-]+|(?P<tag>!!str))[ \t]+(?=[^ \t#&!*])")
"""One anchor, or the tag of a text, before a value. Neither is in the text of a reader."""
_NULL = re.compile(r"~|null|Null|NULL")
_OTHER_TEXT = re.compile(r"!|&[^ \t]")
"""The start of a value with a tag or an anchor, which is not in the text of a reader."""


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


def whole(value: str, below: list[str]) -> Reading:
    """The text of a value that YAML surely reads as one text, on its line and on those below.

    Unlike `read`, it has no text for a line that YAML refuses or reads as a list.
    """
    strange = next((line for line in (value, *below) if _OTHER_BREAK.search(line)), None)
    if strange is not None:
        return Unread(f"{strange!r} has a character that ends a line in YAML 1.1 only")
    block = _BLOCK.fullmatch(value)
    try:
        if block is not None:
            return Text(_block(block, below))
        return Text(_wrapped(value, below)) if value.startswith(_QUOTES) else _plain(value, below)
    except Rejected as refusal:
        return Unread(refusal.message)


def has_key_mark(value: str) -> bool:
    """Whether a line starts a plain text and has the mark of a key in it, which YAML refuses."""
    text = _COMMENT.sub("", value, count=1)
    return _NO_PLAIN.match(text) is None and _KEY_MARK.search(text) is not None


def _read(lines: list[str], key: str) -> Text | Missing:
    lines = _at_the_edge(lines)
    states = re.compile(rf"(?:{key}|\"{key}\"|'{key}')[ \t]*:.*")
    stated = [number for number, line in enumerate(lines) if states.fullmatch(line)]
    if not stated:
        hides = re.compile(rf"{_any_key(key)}|\{{|[\"']?<<")
        hidden = next((line for line in lines if hides.match(line)), None)
        if hidden is not None:
            raise _undecided(f"{hidden!r} can hold another key")
        _closed(lines)
        return Missing()
    start = stated[-1]  # a reader that accepts a key twice takes the last one
    _closed(lines[:start])
    inside = takewhile(
        lambda line: _IGNORED.fullmatch(line) or line[0] in " \t-", lines[start + 1 :]
    )
    end = start + 1 + len(list(inside))
    restates = re.compile(_any_key(key))
    again = next((line for line in lines[end:] if restates.match(line)), None)
    if again is not None:
        raise _undecided(f"{again!r} can state {key!r} again")
    _, _, value = lines[start].partition(":")
    return _decided(
        value.lstrip(" \t"), lines[start + 1 : end], _Around(lines[:start], lines[end:])
    )


@dataclass(frozen=True, slots=True)
class _Around:
    """The lines above a key and its value, and the lines below them."""

    above: list[str]
    below: list[str]


def _any_key(key: str) -> str:
    """The pattern of a top-level line whose key can be `key` in another spelling.

    An explicit key, an alias, and a string with an escape can be any word. So can a key below
    its tag or anchor.
    """
    mark = r"[&!][^ \t]*(?:[ \t]+|$)"
    return rf"(?:{mark})*(?:[?*]|\"[^\"]*\\)|(?:{mark})+(?:{key}|[\"']|$)"


def _at_the_edge(lines: list[str]) -> list[str]:
    """The lines without the indent that a whole mapping can have."""
    content = [line for line in lines if not _IGNORED.fullmatch(line)]
    depth = len(blockyaml.indent(content[0])) if content else 0
    if any(len(blockyaml.indent(line)) < depth for line in content):
        return lines
    return [line[min(depth, len(blockyaml.indent(line))) :] for line in lines]


def _closed(lines: list[str]) -> None:
    """Require that a key at the left edge below these lines is a key of the same document."""
    strange = next((line for line in lines if _OTHER_BREAK.search(line) or _END.match(line)), None)
    if strange is not None:
        raise _undecided(f"{strange!r} can end a line or the document above the key")
    still_open = yamlspan.opened(lines)
    if still_open is not None:
        raise _undecided(f"{still_open!r} opens a quote or a bracket that is open below it")


def _decided(value: str, below: list[str], around: _Around) -> Text | Missing:
    strange = next((line for line in (value, *below) if _OTHER_BREAK.search(line)), None)
    if strange is not None:
        raise _undecided(f"{strange!r} has a character that ends a line in YAML 1.1 only")
    marked = _PROPERTY.match(value)
    if marked is not None:
        return _after_property(marked, below)
    if not _IGNORED.fullmatch(value) and not _BLOCK.fullmatch(value) and _empty(below):
        return _one_line(value.rstrip(" \t"), _Around(around.above, [*below, *around.below]))
    while _IGNORED.fullmatch(value) and below:
        value, below = below[0].lstrip(" \t"), below[1:]
    if _IGNORED.fullmatch(value):
        return Missing()
    block = _BLOCK.fullmatch(value)
    if block is not None:
        return Text(_block(block, below))
    return Text(_wrapped(value, below)) if value.startswith(('"', "'")) else _plain(value, below)


def _after_property(marked: re.Match[str], below: list[str]) -> Text | Missing:
    """The text after an anchor or `!!str`. That tag makes a text of a null too."""
    value = marked.string[marked.end() :]
    match whole(value, below):
        case Missing() if marked["tag"] is not None:
            return Text(_COMMENT.sub("", value, count=1).rstrip(" \t"))
        case Text() | Missing() as found:
            return found
        case Unread(reason):
            raise Rejected("UNDECIDABLE_POLICY", reason)


def _one_line(value: str, around: _Around) -> Text | Missing:
    """A value that stands alone.

    YAML refuses some of these lines, or reads a list, a number, or a boolean. No reader has
    another text for them, so the line is the text.
    """
    if value.startswith(('"', "'")):
        return Text(_one_line_string(value, around.below))
    if _OTHER_TEXT.match(value):
        raise _undecided(f"{value!r} starts with a tag or an anchor")
    alias = _ALIAS.fullmatch(value)
    if alias is not None and any("&" + alias["name"] in line for line in around.above):
        raise _undecided(f"{value!r} is an alias")
    text = _COMMENT.sub("", value, count=1)
    if _NO_PLAIN.match(text) or _KEY_MARK.search(text):
        return Text(value)
    return Missing() if _NULL.fullmatch(text) else Text(text)


def _one_line_string(value: str, below: list[str]) -> str:
    string = yamlspan.QUOTED.match(value)
    if string is None:
        longer = "\n".join([value, *below])
        string = yamlspan.QUOTED.match(longer)
        if string is not None and _AFTER.fullmatch(longer[string.end() :].split("\n")[0]):
            raise _undecided(f"{value!r} opens a quote that a line at the left edge closes")
    elif _AFTER.fullmatch(value, string.end()):
        text = _string(string)
        if text is not None:
            return text
    return value[1:-1].replace("''", "'") if value[0] == value[-1] == "'" else value


def _wrapped(value: str, below: list[str]) -> str:
    """A quoted string on more lines, or with a comment or a blank line below it."""
    text = "\n".join([value, *takewhile(_continues, below)])
    string = yamlspan.QUOTED.match(text)
    if string is None:
        raise _undecided(f"{value!r} opens a quote that no indented line below it closes")
    last, *others = text[string.end() :].split("\n")
    rest = below[text.count("\n") :]
    if not _AFTER.fullmatch(last) or not _empty(others) or not _empty(rest):
        raise _undecided(f"{value!r} starts a string that has text after it")
    found = _string(string)
    if found is None:
        raise _undecided(f"{value!r} starts a string with an escape that YAML does not have")
    return found


def _continues(line: str) -> bool:
    return _BLANK.fullmatch(line) is not None or _INDENTED.fullmatch(line) is not None


def _string(string: re.Match[str]) -> str | None:
    """The text of a quoted string, or None when it has an escape that YAML refuses."""
    double = string["double"]
    if double is None:
        return _BREAK.sub(_folded, string["single"]).replace("''", "'")
    if any(_is_refused(match) for match in _DOUBLE.finditer(double)):
        return None
    try:  # two escapes can state the halves of one character
        return _DOUBLE.sub(_unescaped, double).encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeDecodeError as error:
        raise _undecided(f"{string[0]!r} has half a character") from error


def _is_refused(match: re.Match[str]) -> bool:
    escape = match["escape"]
    return int(match["U"] or "0", 16) > _LAST_CODE or (
        escape is not None and escape not in _ESCAPES
    )


def _unescaped(match: re.Match[str]) -> str:
    """The text of one escape or one line break of a double-quoted string."""
    joined, escape = match["joined"], match["escape"]
    if joined is not None:
        return "\n" * joined.count("\n")
    if match["blank"] is not None or match["run"] is not None:
        return _folded(match)
    return _ESCAPES[escape] if escape is not None else chr(_code(match))


def _code(match: re.Match[str]) -> int:
    return int(match["x"] or match["u"] or match["U"], 16)


def _folded(match: re.Match[str]) -> str:
    """The text of one match of `_BREAK`. Spaces inside a line stay."""
    return match["run"] or "\n" * match["blank"].count("\n") or " "


def _plain(value: str, below: list[str]) -> Text | Missing:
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
        or any(_KEY_MARK.search(part) for part in parts)
        or not all(_continues(line) or line.startswith("#") for line in below)
    ):
        raise _undecided(f"{value!r} does not start a plain YAML text")
    return Missing() if _NULL.fullmatch(text) else Text(text)


def _block(header: re.Match[str], body: list[str]) -> str:
    """A block scalar. Its first line with text sets the depth, when the header does not."""
    chomp = header["chomp"] or header["chomp2"] or ""
    stated = header["depth"] or header["depth2"]
    above = list(takewhile(lambda line: not line.strip(" "), body))
    first = next(iter(body[len(above) :]), "#")
    if first.startswith("#"):
        if not _empty(body[len(above) :]) or (stated and any(len(x) > int(stated) for x in above)):
            raise _undecided("a block scalar has a line that is not as deep as its text")
        return "\n" * len(above) if chomp == "+" else ""
    depth = int(stated) if stated else len(blockyaml.indent(first))
    lines = list(takewhile(lambda line: _blank_to(line, depth) or _reaches(line, depth), body))
    if not _reaches(first, depth) or not _empty(body[len(lines) :]):
        raise _undecided("a block scalar has a line that is not as deep as its text")
    if not stated and any(len(line) > depth for line in above):
        raise _undecided("a block scalar starts with a blank line that is deeper than its text")
    texts = [line[depth:] for line in lines]
    while not texts[-1]:
        _ = texts.pop()
    text = _fold(texts) if header["style"] == ">" else "\n".join(texts)
    breaks = {"-": 0, "": 1, "+": 1 + len(lines) - len(texts)}
    return text + "\n" * breaks[chomp]


def _blank_to(line: str, depth: int) -> bool:
    return not line.strip(" ") and len(line) <= depth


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
        kept = above is None or above.startswith(_BLANKS) or line.startswith(_BLANKS)
        breaks = blank + (1 if kept and above is not None else 0)
        folded += ("\n" * breaks or ("" if above is None else " ")) + line
        above, blank = line, 0
    return folded


def _empty(lines: list[str]) -> bool:
    return all(_IGNORED.fullmatch(line) for line in lines)


def _undecided(reason: str) -> Rejected:
    return blockyaml.undecidable(_WHERE, reason)
