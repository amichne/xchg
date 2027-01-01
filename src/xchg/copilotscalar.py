"""What Copilot CLI 1.0.129 reads in a plain value of a header: a text, or another kind.

The forms come from runs on 2027-01-01, which `docs/evaluation.md` lists. They are those of no one
version of YAML: `0b11` is a number there, and `012`, `0X1F`, and `1_000` are texts. A form of a
run stands for the same form with other digits. A value that looks like one of these kinds and has
a form without a run is `UNMEASURED`. Every other value is a text, such as each one with a space
between two words.
"""

from __future__ import annotations

import re
from enum import Enum


class Scalar(Enum):
    TEXT = "TEXT"
    NULL = "NULL"
    BOOLEAN = "BOOLEAN"
    NUMBER = "NUMBER"
    UNMEASURED = "UNMEASURED"
    """It looks like one of the other kinds, and no run covers its form."""


_NULL = re.compile(r"(?:~|null|Null|NULL)?")
_BOOLEAN = re.compile(r"true|True|TRUE|false|False|FALSE")
_NUMBER = re.compile(
    r"[-+]?(?:[1-9][0-9]{0,17}(?:\.[0-9]{0,17})?|\.[0-9]{1,18})(?:[eE]\+?[0-9]{1,2})?"
    r"|0x[0-9A-F]{1,15}|0o[0-7]{1,18}|0b[01]{1,60}"
    r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)"
)
"""The lengths keep out a number that can be too large for its kind, which no run covers."""
_TEXT = re.compile(
    r"0[1-9][0-9]*|[1-9][0-9]*(?:_[0-9]+)+|[1-9][0-9]*e"
    r"|0x|0X[0-9A-F]+|0o[0-7]*[89][0-9]*"
    r"|[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}:[0-9]{2}"
)
"""The texts of the runs that look like a number, a date, or a time."""
_ALIKE = re.compile(
    r"[-+.:_]*[0-9][-+.:_0-9eE]*|[-+.:_]+"
    r"|[-+]?0[xX][0-9a-fA-F_]*|[-+]?0[oObB][0-9_]*"
    r"|[-+]?\.(?i:inf|nan)|[-+](?i:inf|infinity|nan)"
)
"""What can be a number for some reader."""


def resolve(value: str) -> Scalar:
    """The kind of a plain value, without the spaces and the comment after it."""
    bare = value.strip()
    if bare != value:  # only white space that YAML takes as content is left here
        return Scalar.TEXT if resolve(bare) is Scalar.TEXT else Scalar.UNMEASURED
    forms = (
        (_NULL, Scalar.NULL),
        (_BOOLEAN, Scalar.BOOLEAN),
        (_NUMBER, Scalar.NUMBER),
        (_TEXT, Scalar.TEXT),
        (_ALIKE, Scalar.UNMEASURED),
    )
    return next((kind for form, kind in forms if form.fullmatch(value)), Scalar.TEXT)
