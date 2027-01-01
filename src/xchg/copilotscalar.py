"""What Copilot CLI 1.0.129 reads in a plain value of a header: a text, or another kind.

The forms come from runs on 2027-01-01, which `docs/evaluation.md` lists. They are those of no one
version of YAML: `0b11` is a number there, and `012`, `0X1F`, and `1_000` are texts. A decimal
integer has no zero before another digit, and a float is finite. A few values look like a number, and
no run covers their form or a close one: they are `UNMEASURED`. Every other value is a text.
"""

from __future__ import annotations

import re
from enum import Enum
from math import isfinite


class Scalar(Enum):
    TEXT = "TEXT"
    NULL = "NULL"
    BOOLEAN = "BOOLEAN"
    NUMBER = "NUMBER"
    UNMEASURED = "UNMEASURED"
    """It looks like one of the other kinds, and no run covers its form."""


_NULL = re.compile(r"(?:~|null|Null|NULL)?")
_BOOLEAN = re.compile(r"true|True|TRUE|false|False|FALSE")
_INTEGER = re.compile(r"[-+]?(?P<digits>0|[1-9][0-9]*)")
_RADIX = re.compile(r"[-+]?0(?:x(?P<x>[0-9a-fA-F]+)|o(?P<o>[0-7]+)|b(?P<b>[01]+))")
_SPECIAL = re.compile(r"[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)")
_FLOAT = re.compile(r"[-+]?(?:(?:0|[1-9][0-9]*)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?")
_BASES = {"x": 16, "o": 8, "b": 2}
_TOO_LARGE = 2**63
"""From here on the runs show no rule: Copilot takes 2^64 - 1 and refuses 2^64 + 1."""
_UNMEASURED = re.compile(
    r"[-+]?0[0-9]+(?:\.[0-9]*(?:[eE][-+]?[0-9]+)?|[eE][-+]?[0-9]+)"
    r"|[-+]{2,}(?:\.?[0-9][-+.0-9a-fA-FxoeE]*|\.(?i:inf|nan))"
    r"|[-+]?0[xob][-+][0-9a-fA-F]+"
)
"""A zero before another digit of a float, two signs, or a sign after the prefix."""


def resolve(value: str) -> Scalar:
    """The kind of a plain value, without the plain spaces and the comment after it.

    As the neighbours of runs: `+0x1F`, `-0b11`, and `-0o17` are numbers like `-0x1F`. `1e309` is a
    text like `1e400`, because no finite number is so large. `-0x` and `-0b2` are texts like `0b2`.
    """
    if _NULL.fullmatch(value):
        return Scalar.NULL
    if _BOOLEAN.fullmatch(value):
        return Scalar.BOOLEAN
    return _number(value) or (Scalar.UNMEASURED if _UNMEASURED.fullmatch(value) else Scalar.TEXT)


def _number(value: str) -> Scalar | None:
    """What a value in the form of a number is, or None for another form."""
    integer, radix = _INTEGER.fullmatch(value), _RADIX.fullmatch(value)
    if integer is not None:
        digits = integer["digits"]
        small = (len(digits), digits) < (len(str(_TOO_LARGE)), str(_TOO_LARGE))
        return Scalar.NUMBER if small else Scalar.UNMEASURED
    if radix is not None:
        large = any(int(radix[name] or "0", base) >= _TOO_LARGE for name, base in _BASES.items())
        return Scalar.UNMEASURED if large else Scalar.NUMBER
    if _SPECIAL.fullmatch(value):
        return Scalar.NUMBER
    if _FLOAT.fullmatch(value):
        return Scalar.NUMBER if isfinite(float(value)) else Scalar.TEXT
    return None
