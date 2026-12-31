"""A strict reader for the one YAML shape xchg must decide: a block mapping of keys.

It finds the top-level keys and the lines each one owns. It is not a YAML parser. A
line that it cannot place, such as a flow mapping, an anchor, or an unclosed quote,
rejects the document with UNDECIDABLE_POLICY, because the skipped text could set a key.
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
_DOUBLE = re.compile(r'"(?:[^"\\]|\\.)*"', re.DOTALL)
_SINGLE = re.compile(r"'(?:[^']|'')*'")
_AFTER_VALUE = re.compile(r"\s*(?:\s#.*)?", re.DOTALL)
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
    for entry in found:
        if not _closed("\n".join((entry.value, *entry.body))):
            raise undecidable(where, f"the value of {entry.key!r} has no clear end")
    return found


def _closed(value: str) -> bool:
    """Whether a quoted or bracketed value ends inside the lines its key owns."""
    quoted = {'"': _DOUBLE, "'": _SINGLE}.get(value[:1])
    if quoted is not None:
        match = quoted.match(value)
        return match is not None and _AFTER_VALUE.fullmatch(value, match.end()) is not None
    if value[:1] in {"[", "{"}:
        rest = _DOUBLE.sub("", value)
        return (
            '"' not in rest
            and rest.count("[") == rest.count("]")
            and rest.count("{") == rest.count("}")
        )
    return True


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
