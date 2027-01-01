"""A strict reader for the one YAML shape xchg must decide: a block mapping of keys.

It finds the top-level keys and the lines each one owns. It is not a YAML parser. It is
conservative by construction: it decides only when every line stands alone, so that no
line can sit inside a string or a bracket that another line opened. Everything else is
UNDECIDABLE_POLICY, even where YAML allows it. At any nesting level:

- A quote that opens a key or a value closes on its own line.
- A flow collection, a key or a value that starts with `[` or `{`, closes on its own line.
  Only spaces, tabs, or a ` #` comment follow it.
- Inside a flow collection, a quote stands only where YAML surely starts a string: after
  `[`, `{`, `,`, a colon and a space, or the colon of a quoted key. YAML reads any other
  quote as text, or as a string that ends elsewhere, so `[don't]` rejects. A `#` stands
  only after a letter or a digit, where it cannot start a comment.
- A tag (`!`), an anchor (`&`), or an alias (`*`) does not start a key or a value.
- No tab stands in the space before a line. YAML forbids a tab as indentation, and readers
  that accept one disagree on the level of the line.
- A top-level line is a plain `key: value`, a list item, or a comment.

The lines of a block scalar, and the later lines of a plain value, are text. A quote, a
bracket, or a mark there opens nothing. Only a space and a tab are blank. Any other
character that Python calls whitespace, such as a no-break space, is content.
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
_TAB_INDENT = re.compile(r" *\t")
_BLOCK_SCALAR = re.compile(r"[|>][-+0-9]*(?:[ \t]+#.*)?")
_REFERENCES = ("!", "&", "*")
_QUOTES = ('"', "'")
_BLANKS = (" ", "\t")
_CLOSERS = {"[": "]", "{": "}"}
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


def has_other_break(line: str) -> bool:
    """Whether the line has a character that ends a line for some readers only."""
    return _OTHER_BREAK.search(line) is not None


def key_of(line: str) -> str | None:
    """The key of a top-level `key: value` line, or None for any other line."""
    match = _KEY.fullmatch(line)
    return None if match is None else _key(match)


def _key(match: re.Match[str]) -> str:
    return match["double"] or match["single"] or match["plain"]


def entries(lines: list[str], where: str) -> list[Entry]:
    found: list[Entry] = []
    for number, raw in enumerate(lines):
        line = bare(raw)
        if has_other_break(line):
            raise undecidable(where, "the text uses an unusual line break")
        if _TAB_INDENT.match(line):
            raise undecidable(where, f"{line!r} has a tab in its indentation")
        match = _KEY.fullmatch(line)
        if match is not None:
            value = (match["value"] or "").strip(" \t")
            found.append(Entry(_key(match), number, value, ()))
        elif found and (
            _IGNORED.fullmatch(line)
            or line.startswith(" ")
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

    def admit(self, lines: list[str]) -> None:
        for line in lines:
            content, column = line.lstrip(" \t"), len(indent(line))
            if not content or (self.text is not None and self._continues(content, column)):
                continue
            if content.startswith("#"):
                self.text = None
            else:
                self._node(content, column)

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
            self._ends(content, self._quoted(content, 0))
        elif content.startswith(("[", "{")):
            self._flow(content)
        elif _BLOCK_SCALAR.fullmatch(content):
            self.text = _Text(owner, block=True)
        elif content and not content.startswith("#") and not _COMMENT.search(content):
            self.text = _Text(owner, block=False)

    def _flow(self, content: str) -> None:
        """Read a flow collection; `starts` is where YAML surely starts a key or a value."""
        closers: list[str] = []
        at, starts, quoted = 0, True, False
        while at < len(content):
            char, after = content[at], content[at + 1 : at + 2]
            if char in _BLANKS:
                at += 1
                continue
            if char in _QUOTES and starts:
                at, starts, quoted = self._quoted(content, at), False, True
                continue
            if (
                char in _QUOTES
                or (char in _REFERENCES and starts)
                or (char == "#" and not content[at - 1].isalnum())
            ):
                raise undecidable(self.where, f"{content!r} has an unclear {char!r} in its bracket")
            at += 1
            if char in _CLOSERS:
                closers.append(_CLOSERS[char])
            elif char in _CLOSERS.values():
                if char != closers.pop():
                    raise undecidable(self.where, f"{content!r} closes another bracket")
                if not closers:
                    self._ends(content, at)
                    return
            starts = (
                char in "[{,"
                or (char == ":" and (quoted or after in _BLANKS))
                or (starts and char in "-?" and after in _BLANKS)
            )
            quoted = False
        raise undecidable(self.where, f"{content!r} opens a bracket that it does not close")

    def _ends(self, content: str, at: int) -> None:
        """Require that a string or a flow collection that ends at `at` ends the line."""
        if not _AFTER_VALUE.fullmatch(content, at):
            raise undecidable(self.where, f"{content!r} has text after its value")

    def _quoted(self, content: str, start: int) -> int:
        """The position after the quoted string that opens at `start`."""
        match = _QUOTED.match(content, start)
        if match is None:
            raise undecidable(
                self.where, f"{content!r} has a quoted text that does not end on the same line"
            )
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
