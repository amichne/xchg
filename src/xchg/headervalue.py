"""The texts that a frontmatter key of an agent file holds, where each YAML reader gives the same.

A text is plain or quoted and stands on one line. A list of texts has one on each line, or all in
brackets on one line. Anything else, such as a number or a value that wraps, is `None`. `spelled`
writes a text that reads back.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from xchg.headerkey import BLANK
from xchg.jsonvalue import Rejected, load

if TYPE_CHECKING:
    from xchg.blockyaml import Entry

NO_STRING = re.compile(
    r"(?i:true|false|yes|no|on|off|null|y|n)"
    r"|[0-9][0-9_.: -]*(?i:e[-+]?[0-9]+)?"
    r"|0(?i:[xob][0-9a-f_]+)"
    r"|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:[Tt]| +)[0-9:.]+ *(?:Z|[-+][0-9:]+)?"
)
"""A plain value that some YAML reader gives as a boolean, null, a number, a date, or a time.

It is for text that starts with a letter, a digit, or `_`. So it leaves out each such value that
starts with a sign, a dot, `~`, `=`, or `<`.
"""
_COMMENT = re.compile(r"(?<![ \t])[ \t]++#.*")
_AFTER = re.compile(r"(?:[ \t]++#.*|[ \t]*+)")
_PLAIN = re.compile(r"\w(?:[\w ,()*./+@$?|=&%!~<>^\\\[\]-]|:(?=[\w/]))*")
"""Text that YAML reads as it stands, outside brackets."""
_STRING = r"\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'"
_QUOTED = re.compile(_STRING)
_ITEM = re.compile(r"(?P<indent> *)- +(?P<text>.*)")
_FLOW = re.compile(rf"\[(?P<items>(?:{_STRING}|[^\[\]{{}}\"'#])*)\](?:[ \t]++#.*)?")
_IN_FLOW = re.compile(rf"[ \t]*+(?P<text>(?:{_STRING})[ \t]*+|[^,\"']*+)(?:,|$)")


def text(entry: Entry) -> str | None:
    """The one text of a key. An empty one is none."""
    return _text(entry.value) if _only_comments(entry) else None


def texts(entry: Entry) -> tuple[str, ...] | None:
    """The texts of a key that holds a list, which may be empty."""
    flow = _FLOW.fullmatch(entry.value)
    if flow is not None:
        return _in_flow(flow["items"]) if _only_comments(entry) else None
    if not BLANK.fullmatch(entry.value):
        return None
    lines = [line for line in entry.body if not BLANK.fullmatch(line)]
    items = [item for item in map(_ITEM.fullmatch, lines) if item is not None]
    if not items or len(items) < len(lines) or len({item["indent"] for item in items}) > 1:
        return None
    return _all([_text(item["text"]) for item in items])


def spelled(value: str) -> str:
    """The text as it stands where YAML reads it so, or else in double quotes, as in JSON."""
    return value if _is_plain(value) else quoted(value)


def spelled_in_flow(value: str) -> str:
    return quoted(value) if re.search(r"[,\[\]]", value) else spelled(value)


_NOT_RAW = re.compile("[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]")
"""The characters that JSON keeps in a string, and that end a line or are refused in some YAML."""


def quoted(value: str) -> str:
    """A string that JSON and each YAML version read as this text."""
    string = json.dumps(value, ensure_ascii=False)
    return _NOT_RAW.sub(lambda match: f"\\u{ord(match[0]):04x}", string)


def _only_comments(entry: Entry) -> bool:
    return all(BLANK.fullmatch(line) for line in entry.body)


def _all(values: list[str | None]) -> tuple[str, ...] | None:
    found = tuple(value for value in values if value is not None)
    return found if len(found) == len(values) else None


def _in_flow(items: str) -> tuple[str, ...] | None:
    values: list[str | None] = []
    at = 0
    while at < len(items) and items.strip(" \t"):
        item = _IN_FLOW.match(items, at)
        if item is None or (item.end() == len(items) and items.endswith(",")):
            return None
        values.append(_text(item["text"]))
        at = item.end()
    return _all(values)


def _text(value: str) -> str | None:
    string = _QUOTED.match(value)
    if string is not None:
        return _unquoted(string[0]) if _AFTER.fullmatch(value, string.end()) else None
    plain = _COMMENT.sub("", value, count=1).rstrip(" \t")
    return plain if _is_plain(plain) else None


def _unquoted(string: str) -> str | None:
    """The text of a string. YAML has more escapes than JSON, and xchg does not read those."""
    if string.startswith("'"):
        value = string[1:-1].replace("''", "'")
    else:
        try:
            value = str(load(string.encode(), "the string"))
        except Rejected:
            return None
    return value if value and value.isprintable() else None


def _is_plain(value: str) -> bool:
    return (
        _PLAIN.fullmatch(value) is not None
        and not value.endswith(" ")
        and NO_STRING.fullmatch(value) is None
    )
