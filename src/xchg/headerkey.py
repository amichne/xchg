"""One top-level key in the frontmatter of an agent file, or whether a host could find it there.

`find` decides a key only in frontmatter that `blockyaml` can decide. An agent file without the
key needs no readable frontmatter. So `find` also looks for the key in text that `blockyaml`
refuses: the result is `Undecidable` when a YAML reader could find the key there. Where another
line can hide the key, such as a merge, each place that a whole scalar can have counts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache

from xchg import blockyaml, frontmatter
from xchg.frontmatter import Framed, Unclear, Unframed
from xchg.jsonvalue import Rejected

_NO_TEXT = "the file is not UTF-8"
BLANK = re.compile(r"[ \t]*(?:#.*)?")
_BEFORE = re.compile(r"[\ufeff\s]*")
_INDENT = re.compile(r"[ \t\ufeff]*")
"""The space before a line, with each byte order mark.

libyaml skips a mark at the start of any line, and counts it as a column. PyYAML skips only a
mark that starts the text, and a later one is content.
"""
_MARK = re.compile(r"(?:---|\.\.\.)(?:[ \t](?P<content>.*))?")
"""A line that starts or ends a YAML document. What follows the mark is content."""
_CLOSING = re.compile(r"\n---(?=\r?(?:\n|\Z))")
"""The line that closes the frontmatter for `frontmatter.split`."""
_LOOSE_CLOSING = re.compile(r"[\n\r]---[ \t]*(?=[\n\r]|\Z)")
"""A line that closes it only for a host that allows a space, or that ends a line at a return."""
_BREAKS = (re.compile(r"\r\n|[\n\r]"), re.compile(r"\r\n|[\n\r\x85\u2028\u2029]"))
"""What ends a line in YAML 1.2, and in YAML 1.1. Where one reader sees `---`, the other may not."""
_QUOTES = ('"', "'")
_ESCAPED = re.compile(r"\\(?:x([0-9A-Fa-f]{2})|u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8}))")
_FOLD = re.compile(r"\\\n[ \t]*")
"""A line break that a double-quoted string leaves out."""
_HIDES_A_KEY = re.compile(r"[{!&*]|<<|\?(?:[ \t]|$)")
"""A top-level line that starts like this can have a key that `first` does not see.

The key is inside the line, on a line below it, or in the value that an alias stands for.
"""


@dataclass(frozen=True, slots=True)
class Found:
    """The one line that states the key, with the lines below it, in frontmatter that is clear."""

    frame: Framed
    entry: blockyaml.Entry


@dataclass(frozen=True, slots=True)
class Absent:
    """xchg reads the whole frontmatter, and it has no such key."""

    frame: Framed


@dataclass(frozen=True, slots=True)
class Opaque:
    """xchg cannot read the frontmatter, and no YAML reader could find the key in it."""

    reason: str


@dataclass(frozen=True, slots=True)
class Undecidable:
    """The key is there, or may be there, in a form that xchg does not read."""

    reason: str


type Key = Found | Absent | Unframed | Opaque | Undecidable


@dataclass(frozen=True, slots=True)
class _Patterns:
    """Where the word of one key can be the key."""

    first: re.Pattern[str]
    """The key at the start of a top-level line."""
    scalar: re.Pattern[str]
    """The word where a whole scalar can be.

    It starts a line, or follows a bracket, a comma, an indicator, an anchor, or a tag. A `?` can
    touch it, because a flow mapping needs no space there. It ends a line, or comes before a
    colon, a comma, a bracket, or a comment.
    """


@cache
def _patterns(key: str) -> _Patterns:
    return _Patterns(
        re.compile(rf"[\"']?{key}[\"']?[ \t]*:"),
        re.compile(
            rf"(?m:(?:^|[\[{{,]|[?-][ \t]|[&!][^\s&!]*[ \t])[ \t]*\??[\"']?{key}[\"']?[ \t]*(?:[:,\]}}#]|$))"
        ),
    )


def find(data: bytes, key: str) -> Key:
    try:
        text, readable = data.decode("utf-8"), True
    except UnicodeDecodeError:
        text, readable = data.decode("utf-8", errors="replace"), False
    match frontmatter.split(text):
        case Unframed() as unframed:
            return unframed if readable else Opaque(_NO_TEXT)
        case Unclear(reason):
            return _refused(text, key, reason)
        case Framed() as framed:
            return _framed(framed, text, key) if readable else _refused(text, key, _NO_TEXT)


def _framed(frame: Framed, text: str, key: str) -> Found | Absent | Opaque | Undecidable:
    try:
        entry = blockyaml.only(blockyaml.entries(frame.inner, "frontmatter"), key, "frontmatter")
    except Rejected as refusal:
        return _refused(text, key, refusal.message)
    return Absent(frame) if entry is None else Found(frame, entry)


def _refused(text: str, key: str, reason: str) -> Opaque | Undecidable:
    """Whether a YAML reader could find the key in text that xchg does not read as YAML."""
    return Undecidable(reason) if _may_hold_key(text, key) else Opaque(reason)


def _may_hold_key(text: str, key: str) -> bool:
    """Look in the longest frontmatter that a host can cut from the text.

    A host that closes it only at a plain `---` reads past a `--- ` line, but only when a plain
    one follows. So the search ends at the plain one, and without it at the other.
    """
    file = _BEFORE.sub("", text, count=1)
    closing = _CLOSING.search(file) or _LOOSE_CLOSING.search(file)
    spelled = _ESCAPED.sub(_unescaped, file[: closing.start()] if closing else file)
    return any(_shows_key(breaks.split(spelled), _patterns(key)) for breaks in _BREAKS)


def _shows_key(document: list[str], patterns: _Patterns) -> bool:
    """Look at the lines that are no deeper than the first one, where top-level keys are.

    The content of a `---` line is one of them too. A mark and a directive have no depth. Below a
    mark, another document can be deeper, so its first line can raise the depth. Each byte order
    mark before a line is read in both ways: as space with a width or without, and as content.
    """
    top: list[str] = []
    lines: list[str] = []
    quotes: set[str] = set()
    depth, starts = 0, True
    for raw in document:
        line = _INDENT.sub(_unmarked, raw, count=1)
        mark = _MARK.fullmatch(line)
        content = line if mark is None else mark["content"] or ""
        blank = BLANK.fullmatch(content) is not None
        empty = blank and line == raw
        kept = _after_string(content, quotes) if empty else content
        quotes.update(quote for quote in _QUOTES if quote in kept)
        lines.append(kept)
        starts = starts or mark is not None
        if starts and mark is None and not line.startswith("%") and not empty:
            depth, starts = max(depth, _column(raw)), blank
        if blank:
            continue
        if mark is not None or _column(line) <= depth:
            top.append(content.lstrip(" \t"))
    if any(patterns.first.match(line) for line in top):
        return True
    if not any(_HIDES_A_KEY.match(line) for line in top):
        return False
    whole = "\n".join(lines)
    return any(patterns.scalar.search(form) for form in (whole, _FOLD.sub("", whole)))


def _after_string(comment: str, quotes: set[str]) -> str:
    """What a `#` line holds when it is text of a string that wraps: a quote above it ends there."""
    ends = [comment.index(quote) for quote in quotes if quote in comment]
    return comment[min(ends) :] if ends else ""


def _unmarked(space: re.Match[str]) -> str:
    return space[0].replace("\ufeff", "")


def _column(line: str) -> int:
    return len(line) - len(line.lstrip(" \t\ufeff"))


def _unescaped(escape: re.Match[str]) -> str:
    """The letter that a YAML escape stands for. Any other escape cannot spell the key."""
    code = int(escape[1] or escape[2] or escape[3], 16)
    return chr(code) if chr(min(code, 0x7F)).isalpha() else escape[0]
