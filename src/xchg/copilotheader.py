"""Whether Copilot registers an agent from a file with this header.

Copilot CLI 1.0.129 needs frontmatter that ends, that its YAML parser takes, and that has a
`description`. That and a `name` must be texts, which `copilotscalar` decides. `judge` follows each key and each value, in the forms of block YAML that it knows,
and lists and maps in brackets. It gives `Registers` only when it knows each form, and `PassedOver`
only for a reason that a run of Copilot showed. Any other header is `Doubtful`, also one that is
surely no YAML. `docs/evaluation.md` lists the runs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from xchg import agentfile, blockyaml, copilotscalar, frontmatter, yamltext
from xchg.copilotscalar import Scalar
from xchg.frontmatter import Edge, Framed, Unclear, Unframed
from xchg.yamltext import Missing, Text, Unread

_DESCRIPTION = "description"
_NAME = "name"
_BLANK = re.compile(r" *(?:#.*)?")
_REFUSED = re.compile(
    "[^\\x20-\\x7e\\xa0-\\u2027\\u202a-\\ud7ff\\ue000-\\ufefe\\uff00-\\ufffd\\U00010000-\\U0010ffff]"
)
"""A character that YAML refuses, or that readers take for a space, a line end, or nothing."""
_ITEM = re.compile(r"-(?: +(?P<content>.*))?")
_STRING = r"\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'"
_WORD = r"(?:[\w./$(+<]|-(?=[\w.]))(?:[\w ./$()+<>=@~*&!%|;'\"^\\-]|[:?](?=[\w/]))*"
_FLOW_LIST = re.compile(
    rf"\[\s*(?:(?:{_STRING}|{_WORD})\s*(?:,\s*(?:{_STRING}|{_WORD})\s*)*(?:,\s*)?)?\](?: +(?P<comment>#.*))? *"
)
_STRINGS = re.compile(_STRING)
_PAIR = rf"(?:{_STRING}|{_WORD}) *: +(?:{_STRING}|{_WORD})\s*"
_FLOW_MAP = re.compile(rf"\{{\s*(?:{_PAIR}(?:,\s*{_PAIR})*)?\}}(?: +(?P<comment>#.*))? *")
_FLOW_KEY = re.compile(rf"[{{,]\s*(?P<key>{_STRING}|{_WORD}) *: ")
_NO_START = re.compile(r"[-?](?: .*)?|[@`%].*")
"""A value that YAML refuses on the line of its key."""
_ALIAS = re.compile(r"\*[A-Za-z0-9_-]+(?: +#.*)?")
_ANCHOR = re.compile(r"(?P<name>&[A-Za-z0-9_-]+) +(?=[^ #&!*])")
_STRING_TAG = re.compile(r"!!str +(?=[^ #&!*\[{])")


class Reason(Enum):
    """Why Copilot registers nothing from a file."""

    NO_MARKDOWN = "it is no '.md' file"
    NO_FRONTMATTER = "it has no frontmatter"
    NOT_CLOSED = "its frontmatter does not end"
    NO_YAML = "YAML refuses a value in its frontmatter, such as a plain one with ': '"
    KEY_TWICE = "its frontmatter states a key twice"
    NO_DESCRIPTION = "its frontmatter has no 'description'"
    DESCRIPTION_NO_TEXT = "its 'description' is null, a boolean, a number, a list, or a map"
    NAME_NO_TEXT = "its 'name' is null, a boolean, a number, a list, or a map"


@dataclass(frozen=True, slots=True)
class Registers:
    """Copilot gets an agent from the file."""


@dataclass(frozen=True, slots=True)
class PassedOver:
    """Copilot gets none from it, and goes on with the other files."""

    reason: Reason


class Subject(Enum):
    """What of a header is in doubt."""

    HEADER = "HEADER"
    NAME = "NAME"


@dataclass(frozen=True, slots=True)
class Doubtful:
    """xchg cannot say what Copilot does with the header."""

    reason: str
    subject: Subject = Subject.HEADER


type Verdict = Registers | PassedOver | Doubtful


class _NoScalar(Enum):
    """A value of which xchg knows that Copilot can read it, and that is no plain or full text."""

    EMPTY = "EMPTY"
    """A quoted or block text without a character."""
    COLLECTION = "COLLECTION"
    """A list or a map."""


type _Value = Scalar | _NoScalar
type _Read = _Value | PassedOver | Doubtful


@dataclass(frozen=True, slots=True)
class _Part:
    """A key or an item: the text on its line, and the lines below that belong to it."""

    key: str
    value: str
    below: list[str]


def judge(path: str, data: bytes) -> Verdict:
    if not path.endswith(".md"):
        return PassedOver(Reason.NO_MARKDOWN)
    try:
        document = data.decode("utf-8")
    except UnicodeDecodeError:
        return Doubtful("the file is not UTF-8")
    return _document(document)


def _document(document: str) -> Verdict:
    match agentfile.frame(document):
        case Unframed():
            return PassedOver(Reason.NO_FRONTMATTER)
        case Unclear(edge=Edge.NO_END):
            return PassedOver(Reason.NOT_CLOSED)
        case Unclear(reason=reason):
            return Doubtful(reason)
        case Framed() as framed if framed == frontmatter.split(document):
            return _header([blockyaml.bare(line) for line in framed.inner])
        case Framed():
            return Doubtful("the line that ends the frontmatter has a space after it")


def _header(lines: list[str]) -> Verdict:
    odd = next((line for line in lines if _REFUSED.search(line)), None)
    if odd is not None:
        return Doubtful(f"{odd!r} has a tab or an unusual character")
    block = _dedented(lines)
    parts = block if isinstance(block, Doubtful) else _keys(block)
    if isinstance(parts, Doubtful):
        return parts
    values = [(part.key, _top(part, lines)) for part in parts]
    refused = _first_refused([value for _, value in values])
    if refused is not None:
        return refused
    if len(dict(values)) < len(parts):
        return PassedOver(Reason.KEY_TWICE)
    read = {key: value for key, value in values if isinstance(value, Scalar | _NoScalar)}
    return _facts(read.get(_DESCRIPTION), read.get(_NAME))


def _facts(description: _Value | None, name: _Value | None) -> Verdict:
    """The verdict for a header that Copilot reads. What one key refuses, no other one mends."""
    verdicts = [_described(description), _named(name)]
    refused = next((verdict for verdict in verdicts if isinstance(verdict, PassedOver)), None)
    doubt = next((verdict for verdict in verdicts if isinstance(verdict, Doubtful)), None)
    return refused or doubt or Registers()


def _described(value: _Value | None) -> Verdict:
    match value:
        case None:
            return PassedOver(Reason.NO_DESCRIPTION)
        case Scalar.TEXT:
            return Registers()
        case Scalar.NULL | Scalar.BOOLEAN | Scalar.NUMBER | _NoScalar.COLLECTION:
            return PassedOver(Reason.DESCRIPTION_NO_TEXT)
        case Scalar.UNMEASURED:
            return Doubtful("no run covers a 'description' of this form")
        case _NoScalar.EMPTY:
            return Doubtful(
                "its 'description' is empty: copilot registers the agent without one, and an agent "
                "of xchg must have one"
            )


def _named(value: _Value | None) -> Verdict:
    """The verdict for the `name`. Copilot does not need one, and takes an empty text in quotes."""
    match value:
        case None | Scalar.TEXT | _NoScalar.EMPTY:
            return Registers()
        case Scalar.NULL | Scalar.BOOLEAN | Scalar.NUMBER | _NoScalar.COLLECTION:
            return PassedOver(Reason.NAME_NO_TEXT)
        case Scalar.UNMEASURED:
            return Doubtful("no run covers a 'name' of this form", Subject.NAME)


def _first_refused(values: list[_Read]) -> PassedOver | Doubtful | None:
    """The verdict for values of which one decides alone. A doubt comes before each other one."""
    doubt = next((value for value in values if isinstance(value, Doubtful)), None)
    return doubt or next((value for value in values if isinstance(value, PassedOver)), None)


def _dedented(lines: list[str]) -> list[str] | Doubtful:
    """The lines without the indent of the first one that has content, which no other one lacks."""
    content = [line for line in lines if not _BLANK.fullmatch(line)]
    depth = len(blockyaml.indent(content[0])) if content else 0
    above = next((line for line in content if len(blockyaml.indent(line)) < depth), None)
    if above is not None:
        return Doubtful(f"{above!r} is less deep than the first line of its block")
    return [line[min(depth, len(blockyaml.indent(line))) :] for line in lines]


def _keys(lines: list[str]) -> list[_Part] | Doubtful:
    """Each key of a block map with the lines below it, which are deeper, or items at its depth."""
    parts: list[_Part] = []
    for line in lines:
        if _BLANK.fullmatch(line) or line.startswith(" ") or _ITEM.fullmatch(line):
            if parts:
                parts[-1].below.append(line)
            elif not _BLANK.fullmatch(line):
                return Doubtful(f"{line!r} stands below no key")
            continue
        key = blockyaml.key_of(line)
        if key is None:
            return Doubtful(f"{line!r} is not a plain 'key: value' line")
        parts.append(_Part(key, _after_key(line), []))
    return parts


def _after_key(line: str) -> str:
    """The value on a line for which `blockyaml.key_of` has a key."""
    quoted = _STRINGS.match(line)
    _, _, value = line[0 if quoted is None else quoted.end() :].partition(":")
    return value.strip(" \t")


def _items(lines: list[str]) -> _Read:
    """A block list. An item can start a map, whose other keys stand below its first one."""
    items: list[list[str]] = []
    for line in lines:
        item = _ITEM.fullmatch(line)
        if item is not None:
            items.append([" " + line[1:]])
        elif items and (_BLANK.fullmatch(line) or line.startswith(" ")):
            items[-1].append(line)
        elif not _BLANK.fullmatch(line):
            return Doubtful(f"{line!r} stands in a list and is no item")
    return _first_refused([_node(item) for item in items]) or _NoScalar.COLLECTION


def _top(part: _Part, lines: list[str]) -> _Read:
    """The value of a top-level key, which can have an anchor or the tag of a text before it."""
    if _ALIAS.fullmatch(part.value) and not any("&" in line for line in lines):
        return PassedOver(Reason.NO_YAML)
    anchor, tag = _ANCHOR.match(part.value), _STRING_TAG.match(part.value)
    if anchor is not None:
        if sum(line.count(anchor["name"]) for line in lines) > 1:
            return Doubtful(f"{anchor['name']!r} can stand there twice")
        return _value(_Part(part.key, part.value[anchor.end() :], part.below))
    if tag is not None:
        value = _value(_Part(part.key, part.value[tag.end() :], part.below))
        return Scalar.TEXT if isinstance(value, Scalar) else value
    return _value(part)


def _value(part: _Part) -> _Read:
    """The value of a key, on its line or on the lines below."""
    if _BLANK.fullmatch(part.value):
        return _node(part.below)
    if yamltext.has_key_mark(part.value) or _NO_START.fullmatch(part.value):
        return PassedOver(Reason.NO_YAML)
    return _scalar(part.value, part.below)


def _node(lines: list[str]) -> _Read:
    """A list, a map, or a text on lines of its own, or nothing."""
    block = _dedented(lines)
    if isinstance(block, Doubtful):
        return block
    start = next((at for at, line in enumerate(block) if not _BLANK.fullmatch(line)), None)
    if start is None:
        return Scalar.NULL
    if _ITEM.fullmatch(block[start]):
        return _items(block)
    if blockyaml.key_of(block[start]) is None:
        return _scalar(block[start], [" " + line for line in block[start + 1 :]])
    return _map(block)


def _map(block: list[str]) -> _Read:
    """A map below a key or in a list. No run covers one that states a key twice."""
    parts = _keys(block)
    if isinstance(parts, Doubtful):
        return parts
    if len({part.key for part in parts}) < len(parts):
        return Doubtful("a map inside its frontmatter states a key twice")
    return _first_refused([_value(part) for part in parts]) or _NoScalar.COLLECTION


def _scalar(value: str, below: list[str]) -> _Read:
    """A text that starts on this line, or a list or a map in brackets."""
    if value.startswith(("[", "{")):
        return _flow(value, below)
    plain = not value.startswith(("'", '"', "|", ">"))
    match yamltext.whole(value, below):
        case Unread(reason):
            return Doubtful(reason)
        case Missing():
            return Scalar.NULL
        case Text("") if not plain:
            return _NoScalar.EMPTY
        case Text(text):
            return copilotscalar.resolve(text) if plain else Scalar.TEXT


def _flow(value: str, below: list[str]) -> _Read:
    """A list or a map of words and strings. Each line below its first one is deeper."""
    lines = [line for line in below if not _BLANK.fullmatch(line)]
    whole = " ".join([value, *(line.strip(" ") for line in lines)])
    strings = _STRINGS.findall(whole)
    readable = all(isinstance(yamltext.whole(string, []), Text) for string in strings)
    deeper = all(line.startswith(" ") for line in lines)
    match = _FLOW_LIST.fullmatch(whole) or _FLOW_MAP.fullmatch(whole)
    ends = match is not None and [value, *lines][-1].endswith(match["comment"] or "")
    keys = [] if value.startswith("[") else [key.strip(" '\"") for key in _FLOW_KEY.findall(whole)]
    if ends and readable and deeper and len(set(keys)) == len(keys):
        return _NoScalar.COLLECTION
    return Doubtful(f"{value!r} starts a list or a map that has more than plain words and strings")
