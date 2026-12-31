"""xchg's search agrees with `re` on patterns that come from the grammar, not from a list.

`patternsample.py` samples the constructs that someone thought of. Here the grammar text in
`governs.py` decides which characters, escapes, class members, and repeats exist. A second
test then reads that text again, and fails for each part of it that no pattern here uses.
"""

from __future__ import annotations

import re
from itertools import product
from typing import TYPE_CHECKING

from xchg.governs import PORTABLE, PRINTABLE, TOKEN, Pattern
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from collections.abc import Iterable

ASCII = [chr(code) for code in range(128)]
CHARACTERS = [character for character in ASCII if PRINTABLE.fullmatch(character)]
SUBJECTS = (
    *ASCII,
    *("", "aa", "aaa", "a" * 25, "ab", "ba", "abab", "a b", " a", "a.", ".a", "..", "a-b"),
    *("AB", "a\n", "\na", "a\n\n", "".join(CHARACTERS)),
)
SPELLINGS = [*CHARACTERS, *("\\" + character for character in CHARACTERS)]


def _is_atom(spelling: str) -> bool:
    token = TOKEN.fullmatch(spelling)
    return token is not None and token[1] == spelling


def _portable(patterns: Iterable[str]) -> list[str]:
    return [pattern for pattern in patterns if PORTABLE.fullmatch(pattern)]


ATOMS = [spelling for spelling in SPELLINGS if _is_atom(spelling)]
MEMBERS = [spelling for spelling in SPELLINGS if _is_atom(f"[{spelling}]")]
"""Everything that a class can hold alone: literals, escapes, and the hyphen."""
ENDS = [spelling for spelling in MEMBERS if _is_atom(f"[{spelling}-{spelling}]")]
"""Every member that can end a range."""
COUNTS = range(20)
REPEATS = [
    repeat + lazy
    for repeat in (
        *("", "*", "+", "?"),
        *(f"{{{count}}}" for count in COUNTS),
        *(f"{{{count},}}" for count in COUNTS),
        *(f"{{0,{count}}}" for count in COUNTS),
        *("{1,2}", "{2,3}", "{3,2}", "{100}", "{0,999}"),
    )
    for lazy in ("", "?")
]
FEW_MEMBERS = ("a", ".", r"\.", "^", r"\^", "$", "&", "|", "~", r"\d", r"\W", "+-.", ".-9", "-")
FEW_TOKENS = ("a", "b*", ".", r"\.", "[.]", "[^.]", r"\w+?", "(a|)", "(?:b|a.)??", "^", "$", r"\b")


def patterns() -> list[str]:
    """Each part of the grammar on its own, then a few of them in every small combination."""
    single = [
        *ATOMS,
        *(f"[{negated}{member}]" for negated in ("", "^") for member in MEMBERS),
        *(f"[{first}-{last}]" for end in ENDS for first, last in ((end, end), (" ", end))),
        *(f"[{end}-~]" for end in ENDS),
    ]
    classes = (
        f"[{negated}{before}{first}{second}{after}]"
        for negated, before, after in product(("", "^"), ("", "-"), ("", "-"))
        for first, second in product(FEW_MEMBERS, repeat=2)
    )
    repeated = (f"^{atom}{repeat}$" for atom in ("a", ".", "[.]") for repeat in REPEATS)
    groups = (
        f"^{opening}{body}{closing}{after}$"
        for opening, closing in product(("(", "(?:"), (")", ")?", ")??"))
        for body in ("", "a", "a|b", "|a", "a|", ".|(b)")
        for after in ("", "b")
    )
    sequences = ("".join(tokens) for tokens in product(FEW_TOKENS, repeat=2))
    alternatives = ("|".join(tokens) for tokens in product(FEW_TOKENS, repeat=2))
    plain = [*single, *classes, *repeated, *groups, *sequences, *alternatives]
    return _portable(dict.fromkeys([*plain, *("(?i)" + pattern for pattern in single)]))


def _xchg(pattern: str) -> list[str] | None:
    """The subjects that xchg finds, or None if it rejects the pattern."""
    try:
        search = Pattern(pattern, "grammar").found_in
    except Rejected:
        return None
    return [subject for subject in SUBJECTS if search(subject)]


def _python(pattern: str) -> list[str] | None:
    try:
        search = re.compile(pattern, re.ASCII).search
    except re.error:
        return None
    return [subject for subject in SUBJECTS if search(subject)]


def test_xchg_answers_like_python_for_every_part_of_the_grammar() -> None:
    answers = {pattern: (_xchg(pattern), _python(pattern)) for pattern in patterns()}
    assert {pattern: pair for pattern, pair in answers.items() if pair[0] != pair[1]} == {}
    found = [python for _, python in answers.values()]
    assert None in found, "no pattern has a reversed range or count"
    assert any(found), "no pattern finds a subject"
    assert [] in found, "no pattern misses every subject"


PART = re.compile(
    r"(?P<leaf>\[(?:\\.|[^\]\\])+\]|\\.|[^\\()|*+?{}\[\]])"
    r"|(?P<open>\((?:\?:)?(?!\?))|\(\?!(?:\\.|[^)\\])*\)|\)|\||[*+?]|\{[0-9,]+\}"
)
"""One part of the grammar text: a leaf, which matches one character, or its structure."""


def unused(grammar: str, sources: Iterable[str]) -> dict[str, set[str]]:
    """Each leaf of the grammar, with the characters that it admits and no source has there."""
    leaves: list[str] = []

    def captured(part: re.Match[str]) -> str:
        if part["leaf"] is None:
            return "(?:" if part["open"] else part[0]
        leaves.append(part[0])
        return f"({part[0]})"

    assert "".join(part[0] for part in PART.finditer(grammar)) == grammar
    reader = re.compile(PART.sub(captured, grammar))
    seen: list[set[str]] = [set() for _ in leaves]
    for source in sources:
        match = reader.fullmatch(source)
        assert match is not None, source
        for characters, character in zip(seen, match.groups(), strict=True):
            if character is not None:
                characters.add(character)
    return {
        f"{index}: {leaf}": missing
        for index, (leaf, characters) in enumerate(zip(leaves, seen, strict=True))
        if (missing := {c for c in CHARACTERS if re.fullmatch(leaf, c)} - characters)
    }


def test_the_patterns_use_every_part_of_the_grammar() -> None:
    """A new part of the grammar fails here until `patterns` has an instance of it."""
    accepted = [pattern for pattern in patterns() if _xchg(pattern) is not None]
    assert unused(PORTABLE.pattern, accepted) == {}


def test_a_part_of_the_grammar_without_a_pattern_is_reported() -> None:
    accepted = [pattern for pattern in patterns() if _xchg(pattern) is not None]
    extended = PORTABLE.pattern + r"(?:\\[AZ])?"
    assert [part.partition(": ")[2] for part in unused(extended, accepted)] == [r"\\", "[AZ]"]
