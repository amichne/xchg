"""Whether Copilot registers an agent from a file with this header.

Copilot CLI 1.0.129 needs frontmatter that ends, that its YAML parser takes, and that has a
`description`. That and a `name` must be texts, which `copilotscalar` decides. `judge` follows each key and each value, in the forms of block YAML that it knows,
and lists and maps in brackets. It gives `Registers` only when it knows each form, and `PassedOver`
only for a reason that a run of Copilot showed. Any other header is `Doubtful`, also one that is
surely no YAML. `docs/evaluation.md` lists the runs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from enum import Enum

from xchg import agentfile, blockyaml, copilotflow, copilotscalar, frontmatter, yamlspan, yamltext
from xchg.copilotflow import DEEPEST, Clash, Flow, Key, Limit
from xchg.copilotscalar import Scalar
from xchg.frontmatter import Edge, Framed, Unclear, Unframed
from xchg.yamlspan import Halves
from xchg.yamltext import Missing, Text, Unread

_DESCRIPTION = "description"
_NAME = "name"
_BLANK = re.compile(r" *(?:#.*)?")
_REFUSED = re.compile(
    "[^\\t\\x20-\\x7e\\xa0-\\u2027\\u202a-\\ud7ff\\ue000-\\ufefe\\uff00-\\ufffd\\U00010000-\\U0010ffff]"
)
"""A character that YAML refuses, or that readers take for a space, a line end, or nothing."""
_TAB_FIRST = re.compile(r" *\t")
"""A tab before the content of a line. YAML refuses it where a key, an item, or a value starts."""
_TAB_IN_DOUBT = re.compile(r" *(?:-[- ]*\t.*|\t[ \t]*(?:#.*)?)")
"""A tab between a dash and its item, or on a line without content, which no run has."""
_BYTE_ORDER_MARK = b"\xef\xbb\xbf"
_ITEM = re.compile(r"-(?: +(?P<content>.*))?")
_STRINGS = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'")
_AFTER = re.compile(r"(?:[ \t]+#.*)?[ \t]*")
_NO_START = re.compile(r"[-?](?:[ \t].*)?|[@`%].*")
"""A value that YAML refuses on the line of its key."""
_AFTER_LIST_TAG = re.compile(r"!!seq[ \t]+(?=\[)")
_ANCHOR = re.compile(r"(?P<name>&[A-Za-z0-9_-]+)[ \t]+(?=[^ \t#&!*])")
_STRING_TAG = re.compile(r"!!str[ \t]+(?=[^ \t#&!*\[{])")
_CLOSER = re.compile(r"[\]}](?:[ \t]+#.*)?[ \t]*")
"""A line with only the bracket that ends a list or a map, which can stand below its key."""
_MERGE = "<<"
_MERGE_LINE = re.compile(r"<<:(?:[ \t].*)?")
_GIVES_A_FACT = re.compile(r"name|description|\\")
"""What a merged map has when it can state a fact: the word, or an escape that can spell it."""
_NO_PLAIN_START = ("'", '"', "|", ">")
"""What a text in quotes or in a block starts with."""
_COLON_AFTER = re.compile(r"[ \t]*:(?:[ \t].*)?")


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

_PAST = Doubtful("an integer or a key is so long that xchg does not know whether Copilot takes it")
_ALIASED = Doubtful("an alias can stand for any value of the header")
"""The doubt for an alias. Without an anchor in the header, Copilot refuses it."""


@dataclass(frozen=True, slots=True)
class _Part:
    """A key or an item: the text on its line, and the lines below that belong to it."""

    key: str
    resolved: Key
    """What Copilot compares with the other keys of the map."""
    line: str
    value: str
    below: list[str]


def unmarked(data: bytes) -> bytes:
    """The file as Copilot reads it, without the one byte order mark that can start it.

    Each reader of an agent file of Copilot gets these bytes, so all see the same header.
    """
    return data.removeprefix(_BYTE_ORDER_MARK)


def judge(path: str, data: bytes) -> Verdict:
    if not path.endswith(".md"):
        return PassedOver(Reason.NO_MARKDOWN)
    try:
        document = unmarked(data).decode("utf-8")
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
            return _readable(framed, _header([blockyaml.bare(line) for line in framed.inner]))
        case Framed():
            return Doubtful("the line that ends the frontmatter has a space after it")


def _readable(frame: Framed, verdict: Verdict) -> Verdict:
    """The verdict, or a doubt when xchg cannot read the description of an agent that registers.

    So an ingest never takes the name of the agent for a description that it did not read.
    """
    match verdict:
        case PassedOver() | Doubtful():
            return verdict
        case Registers():
            match yamltext.read(frame.inner, _DESCRIPTION):
                case Unread(reason):
                    return Doubtful(reason)
                case Text() | Missing():
                    return verdict


def _header(lines: list[str]) -> Verdict:
    odd = next(
        (line for line in lines if _REFUSED.search(line) or _TAB_IN_DOUBT.fullmatch(line)), None
    )
    if odd is not None:
        return Doubtful(f"{odd!r} has an unusual character, or a tab where no run has one")
    block = _dedented(lines)
    parts = block if isinstance(block, Doubtful) else _keys(block)
    if isinstance(parts, Doubtful | PassedOver):
        return parts
    values = [
        (part.key, PassedOver(Reason.NO_YAML) if _stays_open(parts[at:]) else _entry(part, lines))
        for at, part in enumerate(parts)
    ]
    if not any("&" in line for line in lines):
        unknown = PassedOver(Reason.NO_YAML)
        values = [(key, unknown if value == _ALIASED else value) for key, value in values]
    refused = _first_refused([value for _, value in values])
    if refused is not None:
        return refused
    read = {key: value for key, value in values if isinstance(value, Scalar | _NoScalar)}
    match copilotflow.clash([part.resolved for part in parts]):
        case Clash.NONE:
            return _facts(read.get(_DESCRIPTION), read.get(_NAME))
        case Clash.SAME:
            return PassedOver(Reason.KEY_TWICE)
        case Clash.UNSURE:
            return Doubtful("two of its keys can be the same one")


def _entry(part: _Part, lines: list[str]) -> _Read:
    """The value of a top-level key, or the verdict for a limit of Copilot that the entry passes."""
    limit = _limited(copilotflow.limit_of_key(_before_colon(part.line)))
    if limit is not None:
        return limit
    if part.key != _NAME:
        return _top(part, lines)
    match _size(part.value, part.below):
        case Limit.WITHIN:
            return _top(part, lines)
        case Limit.PAST:
            return PassedOver(Reason.NAME_NO_TEXT)
        case Limit.UNMEASURED:
            return replace(_PAST, subject=Subject.NAME)


def _limited(limit: Limit) -> PassedOver | Doubtful | None:
    match limit:
        case Limit.WITHIN:
            return None
        case Limit.PAST:
            return PassedOver(Reason.NO_YAML)
        case Limit.UNMEASURED:
            return _PAST


def _size(value: str, below: list[str]) -> Limit:
    """The size of a value when it is a plain integer."""
    match yamltext.whole(value, below):
        case Text(text) if not value.startswith(_NO_PLAIN_START):
            return copilotflow.size_of_value(text)
        case Text() | Missing() | Unread():
            return Limit.WITHIN


def _stays_open(parts: list[_Part]) -> bool:
    """Whether the value of the first key starts a string that no line of the header closes."""
    first, *others = parts
    marked = _ANCHOR.match(first.value) or _STRING_TAG.match(first.value)
    value = first.value if marked is None else first.value[marked.end() :]
    if not value.startswith(("'", '"')):
        return False
    below = [*first.below, *(text for part in others for text in (part.line, *part.below))]
    return yamlspan.QUOTED.match("\n".join([value, *below])) is None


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
        case Scalar.TEXT | _NoScalar.EMPTY:
            return Registers()
        case Scalar.NULL | Scalar.BOOLEAN | Scalar.NUMBER | _NoScalar.COLLECTION:
            return PassedOver(Reason.DESCRIPTION_NO_TEXT)
        case Scalar.UNMEASURED:
            return Doubtful("no run covers a 'description' of this form")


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


def _keys(lines: list[str]) -> list[_Part] | Doubtful | PassedOver:
    """Each key of a block map with the lines below it, which are deeper, or items at its depth."""
    parts: list[_Part] = []
    for line in lines:
        if _BLANK.fullmatch(line) or _belongs_to_key(line):
            if parts:
                parts[-1].below.append(line)
            elif _TAB_FIRST.match(line):
                return PassedOver(Reason.NO_YAML)
            elif not _BLANK.fullmatch(line):
                return Doubtful(f"{line!r} stands below no key")
            continue
        key = _MERGE if _MERGE_LINE.fullmatch(line) else blockyaml.key_of(line)
        if key is None:
            return Doubtful(f"{line!r} is not a plain 'key: value' line")
        quoted = line.startswith(('"', "'"))
        resolved = copilotflow.key_in_quotes(key) if quoted else copilotflow.plain_key(key)
        parts.append(_Part(key, resolved, line, _after_key(line), []))
    return parts


def _belongs_to_key(line: str) -> bool:
    """Whether a line is a part of the value of the key above it."""
    return line.startswith((" ", "\t")) or any(
        form.fullmatch(line) is not None for form in (_ITEM, _CLOSER)
    )


def _after_key(line: str) -> str:
    """The value on a line for which `blockyaml.key_of` has a key."""
    return line[len(_before_colon(line)) + 1 :].strip(" \t")


def _before_colon(line: str) -> str:
    """The key of such a line as it stands there, with the quotes and the space before its colon."""
    quoted = _STRINGS.match(line)
    return line[: line.index(":", 0 if quoted is None else quoted.end())]


def _items(lines: list[str], depth: int) -> _Read:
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
    return _first_refused([_node(item, depth) for item in items]) or _NoScalar.COLLECTION


def _top(part: _Part, lines: list[str]) -> _Read:
    """The value of a top-level key, which can have an anchor or the tag of its kind before it."""
    anchor, tag = _ANCHOR.match(part.value), _STRING_TAG.match(part.value)
    of_list = _AFTER_LIST_TAG.match(part.value)
    if anchor is not None:
        if sum(line.count(anchor["name"]) for line in lines) > 1:
            return Doubtful(f"{anchor['name']!r} can stand there twice")
        return _value(replace(part, value=part.value[anchor.end() :]), 0)
    if tag is not None:
        text = part.value[tag.end() :]
        if _size(text, part.below) is not Limit.WITHIN:
            return _PAST
        value = _value(replace(part, value=text), 0)
        return Scalar.TEXT if isinstance(value, Scalar) else value
    return _value(part if of_list is None else replace(part, value=part.value[of_list.end() :]), 0)


def _value(part: _Part, depth: int) -> _Read:
    """The value of a key, on its line or on the lines below."""
    if part.key == _MERGE and not _is_idle_merge(part):
        return Doubtful(f"{part.line!r} can merge more than a map that states no fact")
    if _BLANK.fullmatch(part.value):
        return _node(part.below, depth)
    if _has_colon_after(part.value, depth):
        return PassedOver(Reason.NO_YAML)
    if yamltext.has_key_mark(part.value) or _NO_START.fullmatch(part.value):
        return PassedOver(Reason.NO_YAML)
    return _scalar(part.value, part.below, depth)


def _is_idle_merge(part: _Part) -> bool:
    """Whether a merge has one map in braces, and no key there can be a fact of the agent."""
    text = "\n".join([part.value, *part.below])
    return text.startswith("{") and _GIVES_A_FACT.search(text) is None


def _has_colon_after(value: str, depth: int) -> bool:
    """Whether a string or brackets end on the line of their key, with the mark of a key after them."""
    if value.startswith(("[", "{")):
        flow, rest = copilotflow.read(value, depth)
        return flow is Flow.READ and _COLON_AFTER.fullmatch(rest) is not None
    string = yamlspan.QUOTED.match(value)
    return string is not None and _COLON_AFTER.fullmatch(value, string.end()) is not None


def _node(lines: list[str], depth: int) -> _Read:
    """A list, a map, or a text on lines of its own, or nothing. `depth` counts those around it."""
    block = _dedented(lines)
    if isinstance(block, Doubtful):
        return block
    start = next((at for at, line in enumerate(block) if not _BLANK.fullmatch(line)), None)
    if start is None:
        return Scalar.NULL
    if _TAB_FIRST.match(block[start]):
        return PassedOver(Reason.NO_YAML)
    return _content(block, start, depth)


def _content(block: list[str], start: int, depth: int) -> _Read:
    """The value whose first line with content is at `start`."""
    is_list = _ITEM.fullmatch(block[start]) is not None
    if not is_list and blockyaml.key_of(block[start]) is None:
        return _scalar(block[start], [_deeper(line) for line in block[start + 1 :]], depth)
    if depth == DEEPEST:
        return Doubtful(f"its frontmatter has more than {DEEPEST} lists and maps in each other")
    return _items(block, depth + 1) if is_list else _map(block, depth + 1)


def _deeper(line: str) -> str:
    """A line below the first one of a value. A comment at its depth stays at the left edge."""
    return line if line.startswith("#") else " " + line


def _map(block: list[str], depth: int) -> _Read:
    """A map below a key or in a list. One that states a key twice is a doubt (run 11-s15)."""
    parts = _keys(block)
    if isinstance(parts, Doubtful | PassedOver):
        return parts
    if copilotflow.clash([part.resolved for part in parts]) is not Clash.NONE:
        return Doubtful("a map inside its frontmatter can state a key twice")
    limits = [_limited(copilotflow.limit_of_inner_key(_before_colon(part.line))) for part in parts]
    values = [_value(part, depth) for part in parts]
    return (
        _first_refused([*(limit for limit in limits if limit is not None), *values])
        or _NoScalar.COLLECTION
    )


def _scalar(value: str, below: list[str], depth: int) -> _Read:
    """A text that starts on this line, or a list, a map, or an alias."""
    tabbed = next((line for line in below if _TAB_FIRST.match(line)), None)
    if tabbed is not None:
        return Doubtful(f"{tabbed!r} has a tab first, and goes on with a value")
    if value.startswith(("[", "{")):
        return _flow(value, below, depth)
    return _alias(value) if value.startswith("*") else _text(value, below)


def _text(value: str, below: list[str]) -> _Read:
    plain = not value.startswith(_NO_PLAIN_START)
    match yamltext.whole(value, below):
        case Unread(reason):
            return Doubtful(reason)
        case Missing():
            return Scalar.NULL
        case Text("") if not plain:
            return _NoScalar.EMPTY
        case Text(text) if plain:
            return _limited(copilotflow.size_of_value(text)) or copilotscalar.resolve(text)
        case Text():
            return _quoted("\n".join([value, *below]))


def _quoted(lines: str) -> _Read:
    """The kind of a text in quotes or in a block, where an escape can state half a character."""
    string = yamlspan.QUOTED.match(lines)
    match Halves.NONE if string is None else yamlspan.halves(string[0]):
        case Halves.NONE:
            return Scalar.TEXT
        case Halves.PAIRS:
            return PassedOver(Reason.NO_YAML)
        case Halves.OTHER:
            return Doubtful("an escape of a string states half a character")


def _alias(value: str) -> PassedOver | Doubtful:
    if copilotflow.NO_ALIAS.match(value):
        return PassedOver(Reason.NO_YAML)
    if copilotflow.ALIAS.match(value):
        return _ALIASED
    return Doubtful(f"{value!r} starts like an alias")


def _flow(value: str, below: list[str], depth: int) -> _Read:
    """A list or a map in brackets. Each line below its first one is deeper, or only ends it."""
    flow, rest = copilotflow.read("\n".join([value, *below]), depth)
    match flow:
        case Flow.REFUSED:
            return PassedOver(Reason.NO_YAML)
        case Flow.KEY_TWICE:
            return PassedOver(Reason.KEY_TWICE)
        case Flow.ALIAS:
            return _ALIASED
        case Flow.READ if _ends(rest, below):
            return _NoScalar.COLLECTION
        case Flow.READ | Flow.UNCLEAR:
            return Doubtful(f"{value!r} starts a list or a map that xchg does not read")


def _ends(rest: str, below: list[str]) -> bool:
    """Whether only comments follow the value, and each line is deep enough."""
    after, *others = rest.split("\n")
    content = [line for line in below if not _BLANK.fullmatch(line)]
    return (
        _AFTER.fullmatch(after) is not None
        and all(_BLANK.fullmatch(line) for line in others)
        and all(line.startswith(" ") for line in content[:-1])
        and all(line.startswith((" ", "]", "}")) for line in content[-1:])
    )
