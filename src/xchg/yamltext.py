"""The text of one top-level key in YAML frontmatter, exactly as a YAML reader gives it.

`read` decides a plain, quoted, or block scalar, on one line or on more. The lines above the key
matter only when a quote or a bracket is still open below them, which `yamlspan` decides. The
lines below it matter only when one could state the key again.
Where two readers can give different texts, or the end of the value is unclear, the result is
`Unread`.

YAML refuses some values that stand on one line, such as `Use when: files change`. Agent files
have them, and a host that loads one can only take the line as the text. So `read` does too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import takewhile

from xchg import blockyaml, yamlspan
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
_OTHER_BREAK = re.compile("[\r\x85\u2028\u2029]")
_END = re.compile(r"\.\.\.(?:[ \t]|$)")
_SURROGATES = range(0xD800, 0xE000)
_LAST_CODE = 0x10FFFF
_BLOCK = re.compile(
    r"(?P<style>[|>])(?:(?P<depth>[1-9])?(?P<chomp>[-+])?|(?P<chomp2>[-+])(?P<depth2>[1-9]))"
    r"(?:[ \t]+#.*)?"
)
_NO_PLAIN = re.compile(r"[,\[\]{}#&*!|>'\"%@`]|[-?:](?:[ \n]|$)")
"""The start of a value that is no plain scalar."""
_COMMENT = re.compile(r"[ \t]+#.*")
_KEY_MARK = re.compile(r":(?:[ \t]|$)")
_REFUSED = re.compile(
    r"(?P<head>[\"']?(?P<key>\w[\w-]*)[\"']?[ \t]*:[ \t]+)"
    r"(?P<value>(?:'(?:[^']|'')*'(?!')|\[[^\[\]{}\"'#]*\]|\{[^\[\]{}\"'#]*\}|\*[^ \t]*(?=[ \t]))"
    r"[ \t]*[^ \t#].*)"
)
"""A key whose value has text after a string, a bracket, or an alias that ends on the line.

Whatever follows on the lines below, YAML refuses it.
"""
_NO_STRING = re.compile(
    r"(?i:true|false|yes|no|on|off|null|y|n|~|=|<<|[-+]?\.(?:inf|nan))"
    r"|(?=[-+.]*[0-9])[-+]?[0-9_]*(?:\.[0-9_]*)?(?:[eE][-+]?[0-9]+)?"
    r"|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+(?:\.[0-9_]*)?"
    r"|[-+]?0(?i:[xob][0-9a-f_]+)"
    r"|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:(?:[Tt]|[ \t]+)[0-9]{1,2}(?::[0-9]{2}){2}(?:\.[0-9]*)?[ \t]*(?:Z|[-+][0-9:]+)?)?"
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
    lines = _at_the_edge(lines)
    states = re.compile(rf"(?:{key}|\"{key}\"|'{key}')[ \t]*:(?:[ \t].*)?")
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
    return _decided(lines[start:end], key)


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


def _decided(lines: list[str], key: str) -> Text | Missing:
    strange = next((line for line in lines if _NO_YAML.search(line)), None)
    if strange is not None:
        raise _undecided(f"{strange!r} has a character that YAML does not allow in a line")
    alone, wrapped = _unwrapped(lines)
    refused = _refused(alone, key)
    entry = blockyaml.only(blockyaml.entries(alone, _WHERE), key, _WHERE)
    if entry is None:
        return Missing()
    if entry.line in wrapped:
        return Text(_quoted(wrapped[entry.line], list(entry.body)))
    if entry.line in refused and _empty(list(entry.body)):
        return Text(refused[entry.line])
    return _value(entry)


def _value(entry: blockyaml.Entry) -> Text | Missing:
    """The value of a key that `blockyaml` accepts."""
    block = _BLOCK.fullmatch(entry.value)
    if block is not None:
        return Text(_block(block, list(entry.body)))
    value, below = entry.value, list(entry.body)
    if not _IGNORED.fullmatch(value) and not value.startswith(('"', "'")) and _empty(below):
        return Text(_one_line(value))
    while _IGNORED.fullmatch(value) and below:
        value, below = below[0].strip(" \t"), below[1:]
    if _IGNORED.fullmatch(value):
        return Missing()
    return Text(_quoted(value, below) if value.startswith(('"', "'")) else _plain(value, below))


def _refused(lines: list[str], key: str) -> dict[int, str]:
    """Empty each value of the key that `_REFUSED` names, and return its text by its line."""
    refused: dict[int, str] = {}
    for number, line in enumerate(lines):
        match = _REFUSED.fullmatch(line)
        if match is not None and match["key"] == key:
            value = match["value"].strip(" \t")
            inner = value[1:-1].replace("''", "'")
            refused[number] = inner if value[0] == value[-1] == "'" else value
            lines[number] = match["head"] + '""'
    return refused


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


def _one_line(value: str) -> str:
    """A plain value that stands alone. When YAML refuses it, the whole line is the text."""
    if value.startswith(("[", "{")):
        raise _undecided(f"{value!r} is no text")
    text = _COMMENT.sub("", value, count=1)
    if _NO_PLAIN.match(text) or _KEY_MARK.search(text):
        return value
    if _NO_STRING.fullmatch(text):
        raise _undecided(f"{value!r} can be another type than text")
    return text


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
