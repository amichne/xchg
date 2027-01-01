"""What an agent may do is one typed value, and each illegal value rejects with its own code."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from xchg import ir
from xchg.ir import (
    Capability,
    EveryTool,
    InheritedModel,
    NativeModel,
    NativeTools,
    NoTool,
    OnlyTools,
)
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from xchg.ir import Model, Tools
    from xchg.jsonvalue import JsonObject

READ_ONLY = (Capability.READ, Capability.SEARCH)
TOOLS: dict[str, tuple[JsonObject, Tools]] = {
    "every tool": ({"type": "EVERY"}, EveryTool()),
    "no tool": ({"type": "NONE"}, NoTool()),
    "only some": ({"type": "ONLY", "names": ["READ", "SEARCH"]}, OnlyTools(READ_ONLY)),
    "all four": (
        {"type": "ONLY", "names": ["READ", "SEARCH", "FILE_EDIT", "SHELL"]},
        OnlyTools(tuple(Capability)),
    ),
    "names of a host": (
        {"type": "NATIVE", "host": "claude", "names": ["WebFetch", "Bash(git push *)", "WebFetch"]},
        NativeTools("claude", ("WebFetch", "Bash(git push *)", "WebFetch")),
    ),
}
MODELS: dict[str, tuple[JsonObject, Model]] = {
    "inherited": ({"type": "INHERIT"}, InheritedModel()),
    "of a host": (
        {"type": "NATIVE", "host": "claude", "name": "sonnet"},
        NativeModel("claude", "sonnet"),
    ),
}


@pytest.mark.parametrize(("document", "value"), TOOLS.values(), ids=TOOLS)
def test_tools_decode_and_encode(document: JsonObject, value: Tools) -> None:
    assert ir.tools(document, "tools") == value
    assert ir.tools_json(value) == document


@pytest.mark.parametrize(("document", "value"), MODELS.values(), ids=MODELS)
def test_a_model_decodes_and_encodes(document: JsonObject, value: Model) -> None:
    assert ir.model(document, "model") == value
    assert ir.model_json(value) == document


ILLEGAL_TOOLS: dict[str, tuple[JsonObject, str]] = {
    "no name": ({"type": "ONLY", "names": []}, "EMPTY_TOOLS"),
    "no name of a host": ({"type": "NATIVE", "host": "claude", "names": []}, "EMPTY_TOOLS"),
    "a name twice": ({"type": "ONLY", "names": ["READ", "READ"]}, "DUPLICATE_TOOL"),
    "another order": ({"type": "ONLY", "names": ["SEARCH", "READ"]}, "UNORDERED_TOOLS"),
    "a name outside the set": ({"type": "ONLY", "names": ["WEB"]}, "UNKNOWN_CAPABILITY"),
    "a name that is no string": ({"type": "ONLY", "names": [1]}, "INVALID_SHAPE"),
    "an empty name of a host": (
        {"type": "NATIVE", "host": "claude", "names": [""]},
        "INVALID_SHAPE",
    ),
    "no list": ({"type": "ONLY"}, "INVALID_SHAPE"),
    "a host that is no name": ({"type": "NATIVE", "host": "a b", "names": ["x"]}, "INVALID_NAME"),
    "names beside no tool": ({"type": "NONE", "names": []}, "UNKNOWN_FIELD"),
    "names beside every tool": ({"type": "EVERY", "names": ["READ"]}, "UNKNOWN_FIELD"),
    "a host beside only some": (
        {"type": "ONLY", "host": "claude", "names": ["READ"]},
        "UNKNOWN_FIELD",
    ),
    "another case": ({"type": "SOME"}, "INVALID_SHAPE"),
    "no case": ({}, "INVALID_SHAPE"),
}


@pytest.mark.parametrize(("document", "code"), ILLEGAL_TOOLS.values(), ids=ILLEGAL_TOOLS)
def test_illegal_tools_reject_by_name(document: JsonObject, code: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = ir.tools(document, "tools")
    assert outcome.value.code == code


ILLEGAL_MODELS: dict[str, tuple[JsonObject, str]] = {
    "no name": ({"type": "NATIVE", "host": "claude"}, "INVALID_SHAPE"),
    "an empty name": ({"type": "NATIVE", "host": "claude", "name": ""}, "INVALID_SHAPE"),
    "a name beside an inherited one": ({"type": "INHERIT", "name": "x"}, "UNKNOWN_FIELD"),
    "another case": ({"type": "DEFAULT"}, "INVALID_SHAPE"),
}


@pytest.mark.parametrize(("document", "code"), ILLEGAL_MODELS.values(), ids=ILLEGAL_MODELS)
def test_an_illegal_model_rejects_by_name(document: JsonObject, code: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = ir.model(document, "model")
    assert outcome.value.code == code


@pytest.mark.parametrize(
    ("names", "code"),
    [((), "EMPTY_TOOLS"), ((Capability.SHELL, Capability.READ), "UNORDERED_TOOLS")],
)
def test_no_caller_can_build_an_illegal_list(names: tuple[Capability, ...], code: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = OnlyTools(names)
    assert outcome.value.code == code
