"""Every JSON document enters through one parser that names what it refuses."""

from __future__ import annotations

import json
import re
import shutil
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected, load
from xchg.normal import check

if TYPE_CHECKING:
    from pathlib import Path

NON_FINITE = ("NaN", "Infinity", "-Infinity", "1e999", "-1e999")
ORIGINS = ("claude", "codex", "copilot", "amp", "pi")
SOURCES = sorted((ROOT / "src/xchg").rglob("*.py"))


@pytest.mark.parametrize("number", NON_FINITE)
def test_a_number_that_is_not_finite_is_rejected_with_its_file(number: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = load(f'{{"a": [{number}]}}'.encode(), "kit/plugin.json")
    assert outcome.value.code == "NON_FINITE_NUMBER"
    assert "kit/plugin.json" in outcome.value.message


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
