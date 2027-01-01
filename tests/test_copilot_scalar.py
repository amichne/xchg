"""The kind that Copilot gives a plain value of a header. Each run has the basis 2027-01-01."""

import pytest

from xchg.copilotscalar import Scalar, resolve

FORMS = {
    Scalar.NULL: ["", "~", "null", "Null", "NULL"],
    Scalar.BOOLEAN: ["true", "True", "TRUE", "false", "False", "FALSE"],
    Scalar.NUMBER: [
        *("3", "12", "+12", "-12", "1.5", "1.", ".5", "-1.5e+3", "1e3", "1E3", "+.5", "10"),
        *("0", "-0", "+0", "0.5", "0.0", "0.", "0e0", "1e-3", "1.e3", ".5e3", "1e308", "1" * 19),
        *("0x1F", "0x1f", "0o17", "0b11", "-0x1F", "+0x1F", "-0b11", "-0o17", "0x00"),
        *(".inf", ".Inf", ".INF", "+.inf", "-.INF", ".nan", ".NaN", ".NAN", "0x" + "1" * 15),
        *("123456789012345678901.5", "1" * 50 + ".0", "0x7FFFFFFFFFFFFFFF", "9223372036854775807"),
    ],
    Scalar.TEXT: [
        *("yes", "No", "on", "y", "TrUe", "nUll", "Infinity", "NaN", "inf", "nan", "e", "E"),
        *("012", "00", "007", "-012", "+00", "0X1F", "0x", "0o8", "1e", "1E", "1.5e", "1e+"),
        *("1_000", "+1_000", "1__0", "1_0.5", "0x1_0", "_1", "2027-01-01", "2027-1-1", "1:30"),
        *("1:2:3", "1.2.3", "--", "+", ".", "0X", "-0x", "0b", "0o", "0b2", "0B11", "0O17", "0d12"),
        *("1e400", "-1e400", "1e309", "1" * 400 + ".0", "+.nan", "-.NaN", ".iNf", "-inf", "+nan"),
        *("12 items", "+3 things", "-7 degrees", ".5 is", ".inf and more", "true story", "1 000"),
        *("3D", "3-way", "1st", "1,000", "12%", "0.5x", "0xyz", "v1.2", "$5", "true.", "-true"),
        *("~a", "Infrastructure reviewer.", "Information desk.", "Nano tuning.", "\u00e9"),
        *("True\u00a0", "\u00a012", "null\u3000", "\u0661\u0662"),
    ],
    Scalar.UNMEASURED: [
        *(
            "9223372036854775808",
            "-1" + "0" * 19,
            "1" * 5000,
            "0x8000000000000000",
            "0b" + "1" * 64,
        ),
        *("00.5", "012.5", "-01e3", "007.", "+-12", "--1.5", "-+.inf", "++0x1F", "0x-1F", "-0b+1"),
    ],
}


@pytest.mark.parametrize(
    ("value", "kind"), [(value, kind) for kind, values in FORMS.items() for value in values]
)
def test_a_plain_value_has_the_kind_of_the_runs(value: str, kind: Scalar) -> None:
    assert resolve(value) is kind
