"""The kind that Copilot gives a plain value of a header. Each run has the basis 2027-01-01."""

import pytest

from xchg.copilotscalar import Scalar, resolve

FORMS = {
    Scalar.NULL: ["", "~", "null", "Null", "NULL"],
    Scalar.BOOLEAN: ["true", "True", "TRUE", "false", "False", "FALSE"],
    Scalar.NUMBER: [
        *("3", "12", "+12", "-12", "1.5", "1.", ".5", "-1.5e+3", "1e3", "1E3", "+.5", "10"),
        *("0x1F", "0o17", "0b11", ".inf", ".Inf", ".INF", "+.inf", "-.INF", ".nan", ".NaN", ".NAN"),
    ],
    Scalar.TEXT: [
        *("yes", "No", "on", "y", "TrUe", "nUll", "Infinity", "NaN", "inf", "e", "E"),
        *("012", "0X1F", "0x", "0o8", "1e", "1_000", "2027-01-01", "1:30"),
        *("12 items", "+3 things", "-7 degrees", ".5 is", ".inf and more", "true story", "1 000"),
        *("3D", "3-way", "1st", "1,000", "12%", "0.5x", "0xyz", "v1.2", "$5", "true.", "-true"),
        *("~a", "Infrastructure reviewer.", "Information desk.", "Nano tuning.", "\u00e9"),
    ],
    Scalar.UNMEASURED: [
        *("0", "00", "+0", "0.5", "-012", "007", "0.", "1e-3", "1e400", "1" * 19, "1.5e", "1E"),
        *(
            "-0x1F",
            "0x1f",
            "0X",
            "0X1f",
            "0b",
            "0b2",
            "0o",
            "0B11",
            "0O17",
            "0x1_0",
            "0x" + "F" * 16,
        ),
        *("+.nan", "-.NaN", ".iNf", "+inf", "-Infinity", "-nan"),
        *("1_0.5", "+1_000", "_1", "1__", "1.2.3", "1:2:3", "2027-1-1", "--", "+", "."),
        *("True\u00a0", "\u00a012", "null\u3000", "0\u00a0"),
    ],
}


@pytest.mark.parametrize(
    ("value", "kind"), [(value, kind) for kind, values in FORMS.items() for value in values]
)
def test_a_plain_value_has_the_kind_of_the_runs(value: str, kind: Scalar) -> None:
    assert resolve(value) is kind
