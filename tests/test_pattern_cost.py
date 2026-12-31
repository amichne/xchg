"""What a pattern can cost: its static limits, and the search that never backtracks."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from support import ROOT

from xchg.governs import LONGEST

RUN = "a" * (LONGEST - 1) + "!"
"""The longest example, which ends in the one character that a run of `a` misses."""
STARS, COUNTS = "a*" * 6, "a{0,999}" * 6
GROUPS = "(a|a|a|a)" * 4
COSTLY = {
    "five repeats in a row": ("^a*a*a*a*a*$", "EXAMPLE_MISMATCH"),
    "26 groups with alternatives": (f"^{'(a|a)' * 26}$", "INVALID_PATTERN"),
    "six repeats": (f"^{STARS}$", "EXAMPLE_MISMATCH"),
    "six repeats without an anchor": (f"{STARS}b", "EXAMPLE_MISMATCH"),
    "six lazy repeats": (f"^{'a*?' * 6}$", "EXAMPLE_MISMATCH"),
    "six counts": (f"^{COUNTS}$", "EXAMPLE_MISMATCH"),
    "six repeats and six counts": (f"^{STARS}{COUNTS}$", "EXAMPLE_MISMATCH"),
    "six optional groups": (f"^{'(a*)?' * 6}$", "EXAMPLE_MISMATCH"),
    "four groups with twelve bars": (f"^{GROUPS}{STARS}$", "EXAMPLE_MISMATCH"),
    "every limit at once": (f"^{GROUPS}{STARS}{COUNTS}$", "EXAMPLE_MISMATCH"),
    "every limit at once, found": (f"^{GROUPS}{STARS}{COUNTS}!$", "None"),
    "exact counts, which have no limit": ("a{999}" * 42, "EXAMPLE_MISMATCH"),
}
PROGRAM = """
import sys
from xchg.governs import decode
from xchg.jsonvalue import Rejected
code = None
try:
    decode([{"action": "COMMAND", "pattern": sys.argv[1], "example": sys.argv[2]}], "governs")
except Rejected as rejection:
    code = rejection.code
print(code)
"""


@pytest.mark.parametrize("name", COSTLY)
def test_no_pattern_can_hold_a_decode(name: str) -> None:
    """A backtracking search of most of these takes minutes, so each has its own process."""
    pattern, code = COSTLY[name]
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM, pattern, RUN],
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
    )
    assert result.stdout.strip() == code
