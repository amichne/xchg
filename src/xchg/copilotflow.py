"""Whether Copilot reads a list or a map in brackets, on one line or more.

Such a value decides only whether the header is YAML. Runs of Copilot CLI 1.0.129 on 2027-01-01 cover
words such as `--fix` and `<file>`, and a list in a list. `docs/evaluation.md` lists them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from math import inf
from typing import TYPE_CHECKING, assert_never

from xchg import copilotscalar, yamltext
from xchg.copilotscalar import Scalar
from xchg.yamlspan import SPACES, Halves, halves
from xchg.yamltext import Missing, Text, Unread

if TYPE_CHECKING:
    from collections.abc import Sequence

_SPACE = re.compile(rf"(?:\n *#[^\n]*|[{SPACES}])*")
"""The space between two parts of the value, with each line that has only a comment."""
_STRING = re.compile(r"(?s:\"(?:(?!\n#)[^\"\\]|\\(?!\n#).)*\"|'(?:(?!\n#)[^']|'')*')")
"""A string in quotes. A line like a comment is text there. No run has one at the left edge."""
_WORD = re.compile(
    rf"(?:[^{SPACES},\[\]{{}}#&*!|>'\"%@`?:-]|-(?=[^{SPACES},\[\]{{}}#]))"
    rf"(?:[^{SPACES},\[\]{{}}#?:]|[:?](?=[\w/])|[{SPACES}]+(?=[^{SPACES},\[\]{{}}#?:]))*"
)
"""Plain text in brackets, which cannot start with a mark of YAML. A dash starts it before text."""
_COLON = re.compile(rf"[{SPACES}]*:(?=[{SPACES}]|$)")
"""The end of a plain key."""
_COLON_AT_END = re.compile(r":\}")
"""What follows a plain key without a value at the end of its map. Copilot refuses the header."""
_COLON_OF_STRING = re.compile(rf"[{SPACES}]*:")
"""The end of a key in quotes, which needs no space."""
_REFUSED_START = re.compile(r"[@`%]")
NO_ALIAS = re.compile(
    rf"\*(?:[A-Za-z0-9_-]+(?=[^{SPACES}?:,\]}}%@`A-Za-z0-9_-])|(?![A-Za-z0-9_-]))"
)
"""A `*` that starts a value and no name of an alias, such as `**/*.md`. YAML refuses it."""
ALIAS = re.compile(rf"\*[A-Za-z0-9_-]+(?=[{SPACES},\]}}]|$)")
DEEPEST = 32
"""How many lists and maps xchg follows in each other, in brackets and on lines together."""


class Flow(Enum):
    """What the YAML parser of Copilot does with the value."""

    READ = "READ"
    REFUSED = "REFUSED"
    ALIAS = "ALIAS"
    """It has an alias, which Copilot refuses when the header has no anchor."""
    KEY_TWICE = "KEY_TWICE"
    """One map in it states a key twice, which Copilot refuses."""
    UNCLEAR = "UNCLEAR"


@dataclass(frozen=True, slots=True)
class _String:
    value: str


@dataclass(frozen=True, slots=True)
class _Boolean:
    value: bool


@dataclass(frozen=True, slots=True)
class _Number:
    """A finite or infinite number. An integer and a float of one size are equal."""

    value: int | float


class _Other(Enum):
    NULL = "NULL"
    MERGE = "MERGE"
    ANY_NUMBER = "ANY_NUMBER"
    """A number, a date, or a time, of which xchg does not know the value."""


type _Value = _String | _Boolean | _Number | _Other


@dataclass(frozen=True, slots=True)
class Sure:
    """A key that Copilot resolves to this value."""

    value: _Value


class Clash(Enum):
    """Whether two keys of one map are the same key for Copilot, which then refuses the header."""

    NONE = "NONE"
    SAME = "SAME"
    UNSURE = "UNSURE"


@dataclass(frozen=True, slots=True)
class Unsure:
    """A plain key that is one of these values, and no run shows which one."""

    spelled: str
    values: frozenset[_Value]
    again: Clash
    """What a second key with the same letters is. A run has only strings, booleans, and integers."""


type Key = Sure | Unsure

_SURE_INTEGER = re.compile(r"0|-?[1-9][0-9]{0,14}|0x[0-9a-fA-F]{1,13}")
"""An integer in a form that a run has as a key. A float holds each one exactly."""
_INTEGER = re.compile(r"[-+]?(?:0[xob][0-9a-fA-F]+|[0-9]+)")
_INFINITE = re.compile(r"(?P<sign>[-+]?)\.(?i:inf)")
_NOT_A_NUMBER = re.compile(r"\.(?i:nan)")
_LIKE_A_NUMBER = re.compile(
    r"[-+.]*[0-9][-+0-9a-fA-FxXoObB_.:eEtTzZ \t]*|[-+]*\.?(?i:inf|infinity|nan)"
)
"""Text that some reader takes for a number, a date, or a time, such as `012` and `1:30`."""
_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){2,}")
_BOOLEANS = {
    **dict.fromkeys(("y", "yes", "on", "true"), True),
    **dict.fromkeys(("n", "no", "off", "false"), False),
}
"""The words that some reader takes for a boolean, in lower case."""


def key_in_quotes(text: str) -> Key:
    return Sure(_String(text))


def plain_key(text: str) -> Key:
    """What a plain key resolves to. A text that another reader can take for a value is unsure."""
    if _SURE_INTEGER.fullmatch(text):
        return Sure(_Number(int(text, 0)))
    match copilotscalar.resolve(text):
        case Scalar.BOOLEAN:
            return Sure(_Boolean(_BOOLEANS[text.lower()]))
        case Scalar.NULL:
            return _unsure(text, _Other.NULL, Clash.UNSURE)
        case Scalar.NUMBER:
            return _number(text)
        case Scalar.UNMEASURED:
            return _unsure(text, _Other.ANY_NUMBER, Clash.UNSURE)
        case Scalar.TEXT:
            return _word(text)


def _number(text: str) -> Key:
    infinite = _INFINITE.fullmatch(text)
    if _INTEGER.fullmatch(text):
        value = int(text, 0)
        return Unsure(
            text, frozenset({_String(text), _Number(value), _Number(float(value))}), Clash.SAME
        )
    if _NOT_A_NUMBER.fullmatch(text):
        return _unsure(text, _Other.ANY_NUMBER, Clash.UNSURE)
    if infinite is not None:
        value = -inf if infinite["sign"] == "-" else inf
        return _unsure(text, _Number(value), Clash.UNSURE)
    return _unsure(text, _Number(float(text)), Clash.UNSURE)


def _word(text: str) -> Key:
    lower = text.lower()
    if lower in _BOOLEANS:
        return _unsure(text, _Boolean(_BOOLEANS[lower]), Clash.SAME)
    if lower == "null":
        return _unsure(text, _Other.NULL, Clash.UNSURE)
    if text == "<<":
        return _unsure(text, _Other.MERGE, Clash.UNSURE)
    if _LIKE_A_NUMBER.fullmatch(text) and not _VERSION.fullmatch(text):
        return _unsure(text, _Other.ANY_NUMBER, Clash.UNSURE)
    return Sure(_String(text))


def _unsure(text: str, value: _Value, again: Clash) -> Unsure:
    """A key that is this value, or the string with its letters."""
    return Unsure(text, frozenset({_String(text), value}), again)


def clash(keys: Sequence[Key]) -> Clash:
    """Whether a map with these keys has one of them twice. One sure pair is enough."""
    return _worst({_with(key, keys[:at]) for at, key in enumerate(keys)})


def _with(key: Key, others: Sequence[Key]) -> Clash:
    return _worst({_pair(key, other) for other in others})


def _worst(found: set[Clash]) -> Clash:
    return next((each for each in (Clash.SAME, Clash.UNSURE) if each in found), Clash.NONE)


def _pair(one: Key, other: Key) -> Clash:
    match one, other:
        case Sure(value), Sure(second):
            return Clash.SAME if value == second else Clash.NONE
        case Unsure(spelled=spelled, again=again), Unsure(spelled=second) if spelled == second:
            return again
        case Sure(value), Unsure(values=values):
            return _overlap(frozenset({value}), values)
        case Unsure(values=values), Sure(value):
            return _overlap(values, frozenset({value}))
        case Unsure(values=values), Unsure(values=others):
            return _overlap(values, others)
    assert_never((one, other))


def _overlap(one: frozenset[_Value], other: frozenset[_Value]) -> Clash:
    numbers = [any(_is_number(value) for value in values) for values in (one, other)]
    any_number = _Other.ANY_NUMBER in one | other and all(numbers)
    return Clash.UNSURE if any_number or one & other else Clash.NONE


def _is_number(value: _Value) -> bool:
    match value:
        case _Number() | _Other.ANY_NUMBER:
            return True
        case _String() | _Boolean() | _Other.NULL | _Other.MERGE:
            return False


@dataclass(frozen=True, slots=True)
class _Stop:
    """Why the reader does not go on."""

    flow: Flow


def read(text: str, depth: int) -> tuple[Flow, str]:
    """What the value is, and the text after the bracket that ends it. `depth` counts those around.

    The text has each line of the value, also a comment, because a string can go on there.
    """
    end = _node(text, 0, depth)
    return (end.flow, "") if isinstance(end, _Stop) else (Flow.READ, text[end:])


def _node(text: str, at: int, depth: int) -> int | _Stop:
    """The position after the list, the map, the string, or the word that starts here."""
    if text.startswith(("[", "{"), at):
        return _Stop(Flow.UNCLEAR) if depth == DEEPEST else _collection(text, at, depth + 1)
    if NO_ALIAS.match(text, at) or _REFUSED_START.match(text, at):
        return _Stop(Flow.REFUSED)
    if ALIAS.match(text, at):
        return _Stop(Flow.ALIAS)
    scalar = _scalar(text, at)
    return scalar if isinstance(scalar, _Stop) else scalar.end()


def _scalar(text: str, at: int) -> re.Match[str] | _Stop:
    """A string in quotes that YAML reads, or a word."""
    string = _STRING.match(text, at)
    if string is None:
        return _WORD.match(text, at) or _Stop(Flow.UNCLEAR)
    match yamltext.whole(string[0], []), halves(string[0]):
        case Text(), Halves.NONE:
            return string
        case Text(), Halves.PAIRS:
            return _Stop(Flow.REFUSED)
        case (Text(), Halves.OTHER) | (Missing() | Unread(), _):
            return _Stop(Flow.UNCLEAR)


def _collection(text: str, at: int, depth: int) -> int | _Stop:
    is_map, closer = text[at] == "{", {"[": "]", "{": "}"}[text[at]]
    keys: list[Key] = []
    at = _after_space(text, at + 1)
    while not text.startswith(closer, at):
        if is_map:
            value = _value_of_key(text, at, keys)
            if isinstance(value, _Stop):
                return value
            at = value
        end = _node(text, at, depth)
        if isinstance(end, _Stop):
            return end
        at = _after_space(text, end)
        if text.startswith(",", at):
            at = _after_space(text, at + 1)
        elif not text.startswith(closer, at):
            return _Stop(Flow.UNCLEAR)
    return at + 1


def _value_of_key(text: str, at: int, keys: list[Key]) -> int | _Stop:
    """The position of the value of a new key, which goes to `keys`."""
    read = _key(text, at)
    if isinstance(read, _Stop):
        return read
    key, end = read
    found = _with(key, keys)
    keys.append(key)
    match found:
        case Clash.NONE:
            return _after_space(text, end)
        case Clash.SAME:
            return _Stop(Flow.KEY_TWICE)
        case Clash.UNSURE:
            return _Stop(Flow.UNCLEAR)


def _key(text: str, at: int) -> tuple[Key, int] | _Stop:
    """A key, and the position after its colon. YAML needs both on one line."""
    scalar = _scalar(text, at)
    if isinstance(scalar, _Stop):
        return scalar
    quoted = text.startswith(('"', "'"), at)
    colon = (_COLON_OF_STRING if quoted else _COLON).match(text, scalar.end())
    if "\n" in text[at : scalar.end() if colon is None else colon.end()]:
        return _Stop(Flow.UNCLEAR)
    if colon is None:
        empty = _COLON_AT_END.match(text, scalar.end()) is not None
        return _Stop(Flow.REFUSED if empty else Flow.UNCLEAR)
    match yamltext.whole(scalar[0], []):
        case Text(name):
            return key_in_quotes(name) if quoted else plain_key(name), colon.end()
        case Missing() | Unread():
            return _Stop(Flow.UNCLEAR)


def _after_space(text: str, at: int) -> int:
    space = _SPACE.match(text, at)
    return at if space is None else space.end()
