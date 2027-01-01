"""The skills that an agent preloads, in the `skills` key of its frontmatter.

Claude and Copilot read the key. `read` is the only reader. It accepts two forms, a block list
with one name on each line and a list in brackets on one line, and it decides the key only in
frontmatter that `blockyaml` can decide. Everything else is a named result. `write` states a
list that the IR holds in the block form, so an ingest of the output reads the same list.

An agent file without the key needs no readable frontmatter. So `read` also looks for the key in
text that `blockyaml` refuses: it rejects when a YAML reader could find the key there. Where
another line can hide the key, such as a merge, each place that a whole scalar can have counts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from itertools import takewhile

from xchg import blockyaml, frontmatter
from xchg.frontmatter import DELIMITER, Framed, Unclear, Unframed
from xchg.jsonvalue import Rejected

KEY = "skills"
_NO_TEXT = "the file is not UTF-8"

_PLAIN = re.compile(r"\w(?:[\w ./+-]|:(?=\w))*")
"""A name that YAML reads as it stands, also inside brackets."""
_NO_STRING = re.compile(
    r"(?i:true|false|yes|no|on|off|null|y|n)"
    r"|[0-9][0-9_.: -]*(?i:e[-+]?[0-9]+)?"
    r"|0(?i:[xob][0-9a-f_]+)"
    r"|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:[Tt]| +)[0-9:.]+ *(?:Z|[-+][0-9:]+)?"
)
"""A plain value that some YAML reader gives as a boolean, null, a number, a date, or a time.

`_PLAIN` already excludes each such value that starts with a sign, a dot, `~`, `=`, or `<`.
"""
_COMMENT = r"(?:[ \t]+#.*)?"
_BLANK = re.compile(r"[ \t]*(?:#.*)?")
_ITEM = re.compile(rf"(?P<indent> *)- +(?P<name>[^#]*?)[ \t]*{_COMMENT}")
_FLOW = re.compile(rf"\[(?P<names>[^\[\]#]*)\]{_COMMENT}")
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
_KEY_FIRST = re.compile(rf"[\"']?{KEY}[\"']?[ \t]*:")
_SCALAR = re.compile(
    rf"(?m:(?:^|[\[{{,]|[?-][ \t]|[&!][^\s&!]*[ \t])[ \t]*\??[\"']?{KEY}[\"']?[ \t]*(?:[:,\]}}#]|$))"
)
"""The word where a whole scalar can be.

It starts a line, or follows a bracket, a comma, an indicator, an anchor, or a tag. A `?` can
touch it, because a flow mapping needs no space there. It ends a line, or comes before a colon,
a comma, a bracket, or a comment.
"""
_HIDES_A_KEY = re.compile(r"[{!&*]|<<|\?(?:[ \t]|$)")
"""A top-level line that starts like this can have a key that `_KEY_FIRST` does not see.

The key is inside the line, on a line below it, or in the value that an alias stands for.
"""


class Slot(Enum):
    """Where a host reads the skills that an agent preloads."""

    FRONTMATTER = "FRONTMATTER"
    """The `skills` key of the agent file."""
    NO_SLOT = "NO_SLOT"
    """xchg knows no place."""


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


type Reading = Stated | Absent | Unframed | Opaque | Undecidable


def read(data: bytes) -> Reading:
    try:
        text, readable = data.decode("utf-8"), True
    except UnicodeDecodeError:
        text, readable = data.decode("utf-8", errors="replace"), False
    match frontmatter.split(text):
        case Unframed() as unframed:
            return unframed if readable else Opaque(_NO_TEXT)
        case Unclear(reason):
            return _refused(text, reason)
        case Framed() as framed:
            return _framed(framed, text) if readable else _refused(text, _NO_TEXT)


def _framed(frame: Framed, text: str) -> Reading:
    try:
        entry = blockyaml.only(blockyaml.entries(frame.inner, "frontmatter"), KEY, "frontmatter")
    except Rejected as refusal:
        return _refused(text, refusal.message)
    if entry is None:
        return Absent(frame)
    if _BLANK.fullmatch(entry.value):
        return _block(frame, entry)
    flow = _FLOW.fullmatch(entry.value)
    if flow is None or not all(_BLANK.fullmatch(line) for line in entry.body):
        return Undecidable(f"{KEY!r} must be a list, with one name on each line or in brackets")
    listed = flow["names"].strip(" \t")
    names = tuple(name.strip(" \t") for name in listed.split(",")) if listed else ()
    return _named(names, frame, entry.line, entry.line + 1)


def _block(frame: Framed, entry: blockyaml.Entry) -> Stated | Undecidable:
    items = [(i, line) for i, line in enumerate(entry.body) if not _BLANK.fullmatch(line)]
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
    return _BLANK.fullmatch(blockyaml.bare(line)) is not None and not line.startswith("#")


def _is_plain(name: str) -> bool:
    return (
        _PLAIN.fullmatch(name) is not None
        and not name.endswith(" ")
        and _NO_STRING.fullmatch(name) is None
    )


def _refused(text: str, reason: str) -> Opaque | Undecidable:
    """Whether a YAML reader could find the key in text that xchg does not read as YAML."""
    return Undecidable(reason) if _may_hold_key(text) else Opaque(reason)


def _may_hold_key(text: str) -> bool:
    """Look in the longest frontmatter that a host can cut from the text.

    A host that closes it only at a plain `---` reads past a `--- ` line, but only when a plain
    one follows. So the search ends at the plain one, and without it at the other.
    """
    file = _BEFORE.sub("", text, count=1)
    closing = _CLOSING.search(file) or _LOOSE_CLOSING.search(file)
    spelled = _ESCAPED.sub(_unescaped, file[: closing.start()] if closing else file)
    return any(_shows_key(breaks.split(spelled)) for breaks in _BREAKS)


def _shows_key(document: list[str]) -> bool:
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
        blank = _BLANK.fullmatch(content) is not None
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
    if any(_KEY_FIRST.match(line) for line in top):
        return True
    if not any(_HIDES_A_KEY.match(line) for line in top):
        return False
    whole = "\n".join(lines)
    return any(_SCALAR.search(form) for form in (whole, _FOLD.sub("", whole)))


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
