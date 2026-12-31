"""A strict reader for the one YAML shape xchg must decide: a block mapping of keys.

It finds the top-level keys and the lines each one owns. It is not a YAML parser. It
rejects a document with UNDECIDABLE_POLICY when a string or a reference could decide what
a key says. That is any of these, at any nesting level:

- a quote that opens a key or a value and does not close on its own line, even where YAML
  lets the string continue
- a tag (`!`), an anchor (`&`), or an alias (`*`) at the start of a key or a value
- a flow collection that is still open at the margin or at the end
- a top-level line that is not a plain `key: value`, a list item, or a comment

The lines of a block scalar, and the later lines of a plain value, are text. A quote or a
mark there opens nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from xchg.jsonvalue import Rejected

_KEY = re.compile(
    r"(?:\"(?P<double>[^\"\\]+)\"|'(?P<single>[^']+)'|(?P<plain>\w(?:[^:#]*[^:#\s])?))"
    r"[ \t]*:(?:[ \t]+(?P<value>.*))?"
)
_IGNORED = re.compile(r"[ \t]*(?:#.*)?")
_ITEM = re.compile(r"-(?:[ \t].*)?")
_FLAG = re.compile(r"(?P<value>true|false)(?:[ \t]+#.*)?")
_FLAG_IN_LINE = re.compile(r"(:[ \t]+)(?:true|false)")
_QUOTED = re.compile(r""""(?:[^"\\]|\\.)*"|'(?:[^']|'')*'""")
_AFTER_VALUE = re.compile(r"[ \t]*(?:[ \t]#.*)?")
_INDICATOR = re.compile(r"[-?:](?:[ \t]+|$)")
_KEY_END = re.compile(r"[ \t]*:(?:[ \t]+|$)")
_COMMENT = re.compile(r"[ \t]#")
_BLOCK_SCALAR = re.compile(r"[|>][-+0-9]*(?:[ \t]+#.*)?")
_REFERENCES = ("!", "&", "*")
_QUOTES = ('"', "'")
_FLOW_BREAKS = ("", *" \t,[]{}")
_OTHER_BREAK = re.compile("\r(?!\n)|[\x85\u2028\u2029]")


@dataclass(frozen=True, slots=True)
class Entry:
    """One top-level key: its line, the text after its colon, and the lines below it."""

    key: str
    line: int
    value: str
    body: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Flag:
    """A boolean key and the line that states it."""

    line: int
    value: bool


def undecidable(where: str, reason: str) -> Rejected:
    return Rejected("UNDECIDABLE_POLICY", f"{where}: {reason}")


def decode(data: bytes, where: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise undecidable(where, "the file is not UTF-8") from error


def split(text: str) -> list[str]:
    """Split into lines that keep their ending."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def bare(line: str) -> str:
    return line.removesuffix("\n").removesuffix("\r")


def ending(lines: list[str]) -> str:
    return "\r\n" if lines and lines[0].endswith("\r\n") else "\n"


def entries(lines: list[str], where: str) -> list[Entry]:
    found: list[Entry] = []
    for number, raw in enumerate(lines):
        line = bare(raw)
        if _OTHER_BREAK.search(line):
            raise undecidable(where, "the text uses an unusual line break")
        match = _KEY.fullmatch(line)
        if match is not None:
            key = match["double"] or match["single"] or match["plain"]
            found.append(Entry(key, number, (match["value"] or "").strip(), ()))
        elif found and (
            _IGNORED.fullmatch(line)
            or line.startswith((" ", "\t"))
            or (_ITEM.fullmatch(line) and _IGNORED.fullmatch(found[-1].value))
        ):
            last = found[-1]
            found[-1] = Entry(last.key, last.line, last.value, (*last.body, line))
        elif not _IGNORED.fullmatch(line):
            raise undecidable(where, f"{line!r} is not a plain 'key: value' line")
    _Values(where).admit([bare(raw) for raw in lines])
    return found


@dataclass(frozen=True, slots=True)
class _Text:
    """A scalar whose later lines, those indented past `column`, are its text."""

    column: int
    block: bool


@dataclass(slots=True)
class _Values:
    """Rejects a document whose keys and values do not all start and end in plain sight."""

    where: str
    text: _Text | None = None
    depth: int = 0
    """How many flow collections are open."""

    def admit(self, lines: list[str]) -> None:
        for line in lines:
            content, column = line.lstrip(" \t"), len(indent(line))
            if not content or (self.text is not None and self._continues(content, column)):
                continue
            if content.startswith("#"):
                self.text = None
            elif self.depth:
                if not column:
                    raise undecidable(self.where, f"{line!r} is inside an open bracket")
                self._flow(content)
            else:
                self._node(content, column)
        if self.depth:
            raise undecidable(self.where, "a bracket has no clear end")

    def _continues(self, content: str, column: int) -> bool:
        """Whether a line is text of the scalar above it. No plain scalar holds a key."""
        text = self.text
        if text is None or column <= text.column:
            return False
        return text.block or not (content.startswith("#") or _key_end(content))

    def _node(self, content: str, column: int) -> None:
        """Read a line that starts a list item, a key, or a value."""
        owner = column
        while (mark := _INDICATOR.match(content)) is not None:
            owner = column
            column += mark.end()
            content = content[mark.end() :]
        self._no_reference(content)
        end = _key_end(content)
        if end:
            owner = column
            content = content[end:]
        self._value(content, owner)

    def _value(self, content: str, owner: int) -> None:
        self.text = None
        self._no_reference(content)
        if content.startswith(_QUOTES):
            if not _AFTER_VALUE.fullmatch(content, self._quoted(content, 0)):
                raise undecidable(self.where, f"{content!r} has text after its closing quote")
        elif content.startswith(("[", "{")):
            self._flow(content)
        elif _BLOCK_SCALAR.fullmatch(content):
            self.text = _Text(owner, block=True)
        elif content and not content.startswith("#") and not _COMMENT.search(content):
            self.text = _Text(owner, block=False)

    def _flow(self, content: str) -> None:
        """Read one line of a flow collection; `starts` is where a key or a value may start."""
        at, starts, quoted = 0, True, False
        while at < len(content):
            char, after = content[at], content[at + 1 : at + 2]
            if char in " \t":
                at += 1
                continue
            if char == "#" and (at == 0 or content[at - 1] in " \t"):
                return
            was_quoted, quoted = quoted, False
            if starts:
                self._no_reference(content[at:])
                if char in _QUOTES:
                    at, starts, quoted = self._quoted(content, at), False, True
                    continue
            at += 1
            self.depth += (char in "[{") - (char in "]}")
            if not self.depth:
                if not _AFTER_VALUE.fullmatch(content, at):
                    raise undecidable(self.where, f"{content!r} has text after its bracket")
                return
            starts = (
                char in "[{,"
                or (char == ":" and (was_quoted or after in _FLOW_BREAKS))
                or (starts and char in "-?" and after in _FLOW_BREAKS)
            )

    def _quoted(self, content: str, start: int) -> int:
        """The position after the quoted string that opens at `start`."""
        match = _QUOTED.match(content, start)
        if match is None:
            raise undecidable(self.where, f"{content!r} opens a quote that it does not close")
        return match.end()

    def _no_reference(self, content: str) -> None:
        if content.startswith(_REFERENCES):
            raise undecidable(self.where, f"{content!r} starts with a tag, an anchor, or an alias")


def _key_end(content: str) -> int:
    """The position of the value on a line that starts with a key, or 0 without a key."""
    if content.startswith(_QUOTES):
        quoted = _QUOTED.match(content)
        match = None if quoted is None else _KEY_END.match(content, quoted.end())
    elif content.startswith(("[", "{")):
        match = None
    else:
        comment = _COMMENT.search(content)
        match = _KEY_END.search(content, 0, len(content) if comment is None else comment.start())
    return 0 if match is None else match.end()


def only(found: list[Entry], key: str, where: str) -> Entry | None:
    matches = [entry for entry in found if entry.key == key]
    if len(matches) > 1:
        raise undecidable(where, f"{key!r} appears twice")
    return matches[0] if matches else None


def flag(found: list[Entry], key: str, where: str) -> Flag | None:
    entry = only(found, key, where)
    if entry is None:
        return None
    match = _FLAG.fullmatch(entry.value)
    if match is None or not all(_IGNORED.fullmatch(line) for line in entry.body):
        raise undecidable(where, f"{key!r} must be exactly true or false")
    return Flag(entry.line, match["value"] == "true")


def children(entry: Entry, where: str) -> list[str]:
    """The lines of a nested block mapping without their shared indent."""
    content = [line for line in entry.body if not _IGNORED.fullmatch(line)]
    if not _IGNORED.fullmatch(entry.value) or not content:
        raise undecidable(where, f"{entry.key!r} must be a block of indented keys")
    prefix = indent(content[0])
    if not prefix or not all(line.startswith(prefix) for line in content):
        raise undecidable(where, f"{entry.key!r} must indent its keys with the same spaces")
    return ["" if _IGNORED.fullmatch(line) else line[len(prefix) :] for line in entry.body]


def indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" "))]


def replaced(line: str, *, value: bool) -> str:
    """Change the boolean on a flag's line and keep its comment and ending."""
    return _FLAG_IN_LINE.sub(lambda m: m[1] + literal(value=value), line, count=1)


def literal(*, value: bool) -> str:
    return "true" if value else "false"
