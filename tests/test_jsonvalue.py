"""Every JSON document enters through one parser that names what it refuses."""

from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.hosts import HOSTS
from xchg.jsonvalue import MAX_DEPTH, Json, Rejected, load
from xchg.normal import check

if TYPE_CHECKING:
    from pathlib import Path
    from types import FrameType

    from _typeshed import TraceFunction

NON_FINITE = ("NaN", "Infinity", "-Infinity", "1e999", "-1e999")
ORIGINS = ("claude", "codex", "copilot", "amp", "pi")
SOURCES = sorted((ROOT / "src/xchg").rglob("*.py"))

CRAFTED_BYTES = 256 << 10
CRAFTED_SECONDS = 10
"""Each row took at most 0.07 seconds, with the start of Python. The two rows that reproduce the
quadratic defect took 13 and 14 seconds at a quarter of this size, so they fail here."""

TIMED_LOAD = """
import sys
from xchg.jsonvalue import Rejected, load
try:
    _ = load(sys.stdin.buffer.read(), "a.json")
except Rejected as rejection:
    print(rejection.code)
else:
    print("loaded")
"""

PIECES = (
    *'"\\[]{}:,\n\x00 1-.eé😀',
    '\\"',
    "\\\\",
    "\\u005b",
    "\\ud800",
    "true",
    "NaN",
    '"a":',
    "[[",
    "]]",
)
"""What a string or a document is made of: each mark of JSON, and text that looks like one."""


def filled(piece: bytes) -> bytes:
    return piece * (CRAFTED_BYTES // len(piece))


def depth_of(value: Json) -> int:
    """How many objects and arrays hold each other, from the value and without its text."""
    if isinstance(value, dict):
        return 1 + max(map(depth_of, value.values()), default=0)
    if isinstance(value, list):
        return 1 + max(map(depth_of, value), default=0)
    return 0


def some_text(source: random.Random, pieces: int) -> str:
    return "".join(source.choices(PIECES, k=source.randint(0, pieces)))


def some_value(source: random.Random, levels: int) -> Json:
    shape = source.randrange(4) if levels else 3
    items = range(source.randint(0, 3))
    if shape == 0:
        return {some_text(source, 6): some_value(source, levels - 1) for _ in items}
    if shape == 1:
        return [some_value(source, levels - 1) for _ in items]
    if shape == 2:
        return [some_value(source, levels - 1)]
    return source.choice((None, True, 7, -0.5, some_text(source, 6)))


@pytest.mark.parametrize("number", NON_FINITE)
def test_a_number_that_is_not_finite_is_rejected_with_its_file(number: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = load(f'{{"a": [{number}]}}'.encode(), "kit/plugin.json")
    assert outcome.value.code == "NON_FINITE_NUMBER"
    assert "kit/plugin.json" in outcome.value.message


def test_a_rejection_shows_the_start_and_the_length_of_a_long_number() -> None:
    with pytest.raises(Rejected) as outcome:
        _ = load(b"1e" + b"9" * 100_000, "a.json")
    assert (outcome.value.code, outcome.value.message) == (
        "NON_FINITE_NUMBER",
        f"a.json holds 1e{'9' * 38}... (100002 characters), which is not a finite number",
    )


def test_a_rejection_shows_the_start_and_the_length_of_a_long_field_name() -> None:
    name = "a" * 100_000
    with pytest.raises(Rejected) as outcome:
        _ = load(f'{{"{name}": 1, "{name}": 2}}'.encode(), "a.json")
    assert (outcome.value.code, outcome.value.message) == (
        "DUPLICATE_FIELD",
        f"a.json holds the field '{'a' * 40}'... (100000 characters) twice in one object",
    )


@pytest.mark.parametrize("length", [40, 41])
def test_a_rejection_shows_a_number_of_up_to_forty_characters_whole(length: int) -> None:
    number = "1e" + "9" * (length - 2)
    with pytest.raises(Rejected) as outcome:
        _ = load(number.encode(), "a.json")
    assert (f"holds {number}, which" in outcome.value.message) == (length == 40)


def test_an_integer_too_long_to_read_is_rejected_by_name() -> None:
    with pytest.raises(Rejected) as outcome:
        _ = load(b"1" * 5000, "a.json")
    assert outcome.value.code == "INVALID_JSON"


@pytest.mark.parametrize(
    "document",
    [b'{"a": 1, "b": 0, "a": 2}', b'[{"b": {"a": 1, "a": 1}}]', rb'{"a": 1, "\u0061": 2}'],
    ids=["top", "nested and equal", "escaped"],
)
def test_an_object_that_holds_one_name_twice_is_rejected_with_its_file(document: bytes) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = load(document, "kit/plugin.json")
    assert (outcome.value.code, outcome.value.message) == (
        "DUPLICATE_FIELD",
        "kit/plugin.json holds the field 'a' twice in one object",
    )


def test_two_objects_can_hold_the_same_name() -> None:
    assert load(b'[{"a": {"a": 1}}, {"a": 2, "A": 3}]', "a.json") == [
        {"a": {"a": 1}},
        {"a": 2, "A": 3},
    ]


def test_the_nearest_legal_documents_load() -> None:
    assert load(b'{"a": [1e308, -0.5, 7, "NaN"]}', "a.json") == {"a": [1e308, -0.5, 7, "NaN"]}


@pytest.mark.parametrize(
    ("document", "outcome"),
    [
        # These two rows took quadratic time when a string had to have its closing quote. The
        # other rows were linear then too, and keep the reader so.
        (b'"' + filled(rb"\""), "INVALID_JSON"),
        (filled(b'"\\'), "INVALID_JSON"),
        (filled(b'"\\\n'), "INVALID_JSON"),
        (b'"' + filled(b"a"), "INVALID_JSON"),
        (filled(b"["), "NESTING_TOO_DEEP"),
        (b'"' + filled(rb"\"[") + b'"', "loaded"),
        (b"[" + filled(b'"a",') + b"1]", "loaded"),
        (b"[" + filled(b"[],") + b"1]", "loaded"),
        (filled(b"1"), "INVALID_JSON"),
        (b"9007199254740993." + filled(b"0") + b"1", "loaded"),
    ],
    ids=[
        "unterminated string of escaped quotes",
        "quote and backslash pairs",
        "escaped line feeds",
        "unterminated plain string",
        "open arrays",
        "long string",
        "many strings",
        "many arrays",
        "long integer",
        "long fraction",
    ],
)
def test_a_large_crafted_document_gets_its_outcome_in_seconds(
    document: bytes, outcome: str
) -> None:
    """The reader is a process of its own. At the limit `run` kills it and the test fails."""
    result = subprocess.run(
        [sys.executable, "-c", TIMED_LOAD],
        cwd=ROOT / "src",
        input=document,
        capture_output=True,
        check=True,
        timeout=CRAFTED_SECONDS,
    )
    assert result.stdout.decode().strip() == outcome


def lines_run(document: bytes) -> int:
    """How many lines of Python run until the reader refuses a document for its depth."""
    count = 0

    def trace(_frame: FrameType, event: str, _argument: object) -> TraceFunction:
        nonlocal count
        count += event == "line"
        return trace

    previous = sys.gettrace()
    sys.settrace(trace)
    try:
        _ = load(document, "a.json")
    except Rejected as rejection:
        code = rejection.code
    else:
        code = "loaded"
    finally:
        sys.settrace(previous)
    assert code == "NESTING_TOO_DEEP"
    return count


@pytest.mark.parametrize("tail", [b"[", b"[]", b'"a"', b'"\\'])
def test_the_depth_check_stops_at_the_first_level_past_the_limit(tail: bytes) -> None:
    past = b"[" * (MAX_DEPTH + 1)
    assert lines_run(past + tail * 10_000) == lines_run(past)


@pytest.mark.parametrize("limit", [MAX_DEPTH, MAX_DEPTH + 5])
def test_a_document_loads_at_the_depth_limit_and_rejects_one_level_past_it(limit: int) -> None:
    for start, end in (("[", "]"), ('{"[": ', "}")):
        at = (start * limit + "0" + end * limit).encode()
        past = (start * (limit + 1) + "0" + end * (limit + 1)).encode()
        assert depth_of(load(at, "a.json", limit)) == limit
        with pytest.raises(Rejected) as outcome:
            _ = load(past, "a.json", limit)
        assert outcome.value.code == "NESTING_TOO_DEEP"


@pytest.mark.parametrize("text", ['"["', r'"\"[["', r'["\\"]', r'["\\\"[", "{"]', r'["\u005b["]'])
def test_only_a_bracket_outside_a_string_is_a_level(text: str) -> None:
    depth = int(text.startswith("["))
    assert load(text.encode(), "a.json", depth) == json.loads(text)


def test_the_counted_depth_is_the_depth_of_the_value() -> None:
    """Each generated document loads at the depth of its value and rejects at one level less."""
    source = random.Random(20270101)  # noqa: S311 - a repeatable sample, no secret.
    depths: set[int] = set()
    for _ in range(3000):
        value = some_value(source, 6)
        depth = depth_of(value)
        depths.add(depth)
        for ascii_only in (True, False):
            document = json.dumps(value, ensure_ascii=ascii_only).encode()
            assert load(document, "a.json", depth) == value
            if depth:
                with pytest.raises(Rejected) as outcome:
                    _ = load(document, "a.json", depth - 1)
                assert outcome.value.code == "NESTING_TOO_DEEP", document
    assert depths == set(range(7))


def test_any_text_loads_or_rejects_by_name() -> None:
    """Another exception fails the test. Half of the texts are valid documents with one change."""
    source = random.Random(20270101)  # noqa: S311 - a repeatable sample, no secret.
    outcomes: set[str] = set()
    for number in range(20_000):
        if number % 2:
            text = some_text(source, 12)
        else:
            text = json.dumps(some_value(source, 3))
            cut = source.randint(0, len(text))
            text = text[:cut] + source.choice(PIECES) + text[cut + source.randint(0, 1) :]
        try:
            _ = load(text.encode(), "a.json", 4)
            outcomes.add("loaded")
        except Rejected as rejection:
            outcomes.add(rejection.code)
    assert {"loaded", "INVALID_JSON", "NESTING_TOO_DEEP", "LONE_SURROGATE"} <= outcomes


@pytest.mark.parametrize("origin", ORIGINS)
def test_every_host_document_rejects_a_number_that_is_not_finite(
    origin: str, tmp_path: Path
) -> None:
    """Each JSON file that the check reads, one at a time, with a NaN beside its first key."""
    clean = ROOT / f"conformance/cases/{origin}-basic/input"
    documents = [p.relative_to(clean) for p in sorted(clean.rglob("*.json"))]
    rejections: dict[str, Rejected] = {}
    for i, document in enumerate(documents):
        tree = tmp_path / str(i)
        _ = shutil.copytree(clean, tree)
        path = tree / document
        value = json.loads(path.read_bytes())
        if document.name != "xchg-lock.json":
            for stale in tree.rglob("xchg-lock.json"):
                stale.unlink()
        _ = path.write_text(json.dumps({**value, "limit": float("nan")}))
        try:
            _ = check(HOSTS[origin], tree)
        except Rejected as rejection:
            rejections[document.name] = rejection
    assert {"marketplace.json"} <= rejections.keys()
    for name, rejection in rejections.items():
        assert rejection.code == "NON_FINITE_NUMBER", name
        assert name in rejection.message


def test_only_one_function_parses_json() -> None:
    calls = [p.name for p in SOURCES for _ in re.finditer(r"json\.loads?\(", p.read_text())]
    assert calls == ["jsonvalue.py"]
