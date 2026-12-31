"""The actions a skill governs, each with a pattern and an example that proves it.

A pattern is searched by Python, JavaScript, Go, and Pkl, so it may use only the syntax
that means the same in all of them. `PORTABLE` is that subset; `schema/Ir.pkl` holds the
same text, and a test compares the two. Both types here reject at construction, so code
that holds a `GovernedAction` never checks it again.
"""

from __future__ import annotations

import re
from dataclasses import InitVar, dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

from xchg.jsonvalue import Rejected, array, exact, member, obj, string, text

if TYPE_CHECKING:
    from xchg.jsonvalue import Json, JsonObject

_COUNT = r"(?:0|[1-9][0-9]{0,2})"
_CHAR = r"[ -#%-',\-/->@-Z_-z~]"
_ESCAPE = r"\\[\\^$.|?*+()\[\]{}/nrtdDwWsS]"
_MEMBER = r"(?:[ -%'-,.-Z_-{}]|&(?!&)|\|(?!\|)|~(?!~)|\\[\\^$.|?*+()\[\]{}/nrt-])"
_CLASS = rf"\[\^?(?:-?(?:\\[dDwWsS]|{_MEMBER}(?:-{_MEMBER})?)+-?|-)\]"
_REPEAT = rf"(?:[*+?]\??|\{{{_COUNT}(?:,{_COUNT}?)?\}}\??)?"
_UNIT = rf"(?:{_CHAR}|{_ESCAPE}|\.|{_CLASS}){_REPEAT}"
PORTABLE = re.compile(rf"(?:\(\?i\))?(?:{_UNIT}|\((?:\?:)?|\)(?:\?\??)?|[|^$]|\\b)*")
"""The tokens of the portable subset. Compiling proves the rest: that groups close, and
that no range or count is reversed. A group takes no unbounded repeat, because a repeat
inside another one, such as `(a+)+$`, makes a backtracking engine try every split."""
LONGEST = 256
"""The most characters that a pattern or an example may have."""
PRINTABLE = re.compile("[ -~]*")
"""One line of printable ASCII, the text on which every engine gives the same answer."""


class Action(StrEnum):
    """What an agent is about to do, and the text that a pattern is searched against."""

    EDIT = "EDIT"
    """Change a file; the text is its path."""
    COMMAND = "COMMAND"
    """Run a shell command; the text is the command."""


@dataclass(frozen=True, slots=True)
class Pattern:
    """A regular expression in the portable subset. `where` names its origin in a rejection."""

    source: str
    where: InitVar[str]
    _compiled: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self, where: str) -> None:
        _ = text(self.source, where)
        if len(self.source) > LONGEST:
            raise Rejected("INVALID_PATTERN", f"{where} is longer than {LONGEST} characters")
        if not PORTABLE.fullmatch(self.source):
            raise Rejected(
                "INVALID_PATTERN", f"{where} is {self.source!r}, not in the portable subset"
            )
        try:
            compiled = re.compile(self.source, re.ASCII)
        except (re.error, RecursionError) as error:
            raise Rejected(
                "INVALID_PATTERN", f"{where} is {self.source!r}, which does not compile"
            ) from error
        object.__setattr__(self, "_compiled", compiled)

    def found_in(self, subject: str) -> bool:
        """Search anywhere in the text; `\\d`, `\\w`, `\\s`, `\\b`, and case cover ASCII only.

        The answer is proven equal in the other engines only for one line of printable
        ASCII, `PRINTABLE`. `docs/evaluation.md` states what a hook does with other text.
        """
        return self._compiled.search(subject) is not None


@dataclass(frozen=True, slots=True)
class GovernedAction:
    """An action that a skill governs, with one line of text that its pattern finds."""

    action: Action
    pattern: Pattern
    example: str
    where: InitVar[str]

    def __post_init__(self, where: str) -> None:
        _ = text(self.example, where + ".example")
        if len(self.example) > LONGEST:
            raise Rejected(
                "EXAMPLE_MISMATCH", f"{where}.example is longer than {LONGEST} characters"
            )
        if not PRINTABLE.fullmatch(self.example):
            raise Rejected(
                "EXAMPLE_MISMATCH", f"{where}.example is not one line of printable ASCII"
            )
        if not self.pattern.found_in(self.example):
            raise Rejected(
                "EXAMPLE_MISMATCH",
                f"{where}: {self.pattern.source!r} is not found in {self.example!r}",
            )


def decode(value: Json, where: str) -> tuple[GovernedAction, ...]:
    return tuple(_governed(item, f"{where}[{i}]") for i, item in enumerate(array(value, where)))


def _governed(value: Json, where: str) -> GovernedAction:
    raw = exact(obj(value, where), {"action", "pattern", "example"}, where)
    return GovernedAction(
        member(Action, raw.get("action"), where + ".action"),
        Pattern(string(raw.get("pattern"), where + ".pattern"), where + ".pattern"),
        string(raw.get("example"), where + ".example"),
        where,
    )


def encode(governs: tuple[GovernedAction, ...]) -> list[Json]:
    return [_governed_json(item) for item in governs]


def _governed_json(item: GovernedAction) -> JsonObject:
    return {"action": item.action.value, "pattern": item.pattern.source, "example": item.example}
