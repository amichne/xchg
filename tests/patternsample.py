"""A generated table of patterns and texts, in the form of `conformance/patterns.json`.

Python's `re` decides each answer, so xchg's own search is compared with it, and each other
engine with both. The seed is fixed, so every run and every engine reads the same table.
"""

from __future__ import annotations

import re
from random import Random

from xchg.governs import Pattern
from xchg.jsonvalue import Rejected

METACHARACTERS = ".^$|()*+?{}"
"""What means something outside a class and is a literal inside one."""
LETTERS = "aabbABkKsS01_-. /" * 2 + METACHARACTERS + "!,"
ATOMS = (
    *"abABkKsS1_-/ ",
    *(r"\.", ".", r"\d", r"\D", r"\w", r"\W", r"\s", r"\S", r"\$", r"\n"),
    *("[ab]", "[^ab]", "[a-c]", "[^A-S]", r"[\w-]", r"[^\W]", r"[-\D]", r"[\s\d]", "[&|~]", "[-]"),
    *("[^.]", "[+-.]", "[.-9]", r"[\^]", r"[^\^]", r"[!-\^]", r"[\^-a]"),
    *(f"[{character}]" for character in METACHARACTERS if character != "^"),
    *(f"[^{character}]" for character in "$|()*+?{}"),
    *("[!-$]", "[$-0]", "[b-|]", "[|-~]", "[!-(]", "[(-0]", "[!-)]", "[)-1]", "[!-*]", "[*-0]"),
    *("[!-+]", "[+-0]", "[0-?]", "[?-B]", "[b-{]", "[{-}]", "[}-~]", "[a.$|()*+?{}]"),
)
REPEATS = ("*", "+", "?", "*?", "+?", "??", "{2}", "{1,2}", "{0,3}?", "{2,}", "{0,}?", "{0,999}")
ASSERTIONS = ("^", "$", r"\b")
SYNTAX = r"()[]{}|\^$*+?-,.!029ab:i&~"


def _branch(random: Random, depth: int) -> str:
    return "".join(_piece(random, depth) for _ in range(random.randrange(4)))


def _piece(random: Random, depth: int) -> str:
    kind = random.random()
    if kind < 0.15:
        return random.choice(ASSERTIONS)
    if kind < 0.4 and depth:
        branches = "|".join(_branch(random, depth - 1) for _ in range(random.randint(1, 3)))
        return random.choice(("(", "(?:")) + branches + random.choice((")", ")", ")?", ")??"))
    return random.choice(ATOMS) + (random.choice(REPEATS) if random.random() < 0.4 else "")


def _broken(random: Random, pattern: str) -> str:
    """A pattern with one character changed, which is outside the subset more often than not."""
    at = random.randrange(len(pattern) + 1)
    return pattern[:at] + random.choice(SYNTAX) + pattern[at + random.randrange(2) :]


def _portable(source: str) -> bool:
    try:
        _ = Pattern(source, "sample")
    except Rejected:
        return False
    return True


def sample(size: int) -> dict[str, list[dict[str, str | list[str]]]]:
    random = Random(0)  # noqa: S311 - a repeatable sample, not a secret.
    accepted: list[dict[str, str | list[str]]] = []
    rejected: list[dict[str, str | list[str]]] = []
    while len(accepted) < size:
        branches = "|".join(_branch(random, 2) for _ in range(random.choice((1, 1, 1, 2))))
        source = random.choice(("", "", "(?i)")) + branches
        if random.random() < 0.3:
            source = _broken(random, source)
        if not _portable(source):
            if source:
                rejected.append({"pattern": source, "reason": "generated"})
            continue
        texts = ["".join(random.choices(LETTERS, k=random.randrange(8))) for _ in range(8)]
        oracle = re.compile(source, re.ASCII)
        accepted.append(
            {
                "pattern": source,
                "found": [text for text in texts if oracle.search(text)],
                "absent": [text for text in texts if not oracle.search(text)],
            }
        )
    return {"accepted": accepted, "rejected": rejected}
