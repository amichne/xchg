"""The Python codec and the Pkl schema accept and reject the same hook bindings."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import pytest
from support import ROOT, pkl_check, pkl_eval

from xchg import hookbinding
from xchg.hookbinding import (
    Command,
    EverySource,
    OnlySources,
    Payload,
    PreTool,
    PromptSubmit,
    Seconds,
    SessionSource,
    SessionStart,
    Status,
    Stop,
    Tool,
)
from xchg.jsonvalue import Rejected, load

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

DOCUMENTS = ROOT / "conformance/hooks/bindings"
VALID = sorted((DOCUMENTS / "valid").glob("*.json"))
INVALID_DIR = DOCUMENTS / "invalid"
EXPECTED: dict[str, str] = json.loads((INVALID_DIR / "expected.json").read_bytes())
SCHEMA_REJECTION = re.compile(r"at xchg\.(Hooks|CheckHooks|Check)\b")


@pytest.mark.parametrize("document", VALID, ids=lambda p: p.name)
def test_python_codec_round_trips_valid_bindings(document: Path) -> None:
    raw = load(document.read_bytes(), document.name)
    assert hookbinding.encode(hookbinding.decode(raw, document.name)) == raw


@pytest.mark.parametrize("document", VALID, ids=lambda p: p.name)
def test_pkl_schema_accepts_valid_bindings_without_changing_them(document: Path) -> None:
    result = pkl_check(document, "CheckHooks.pkl")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == json.loads(document.read_bytes())


def test_every_invalid_document_names_an_expected_code() -> None:
    assert sorted((*EXPECTED, "expected.json")) == sorted(p.name for p in INVALID_DIR.iterdir())


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_python_codec_rejects_invalid_bindings_with_their_code_and_file(name: str) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = hookbinding.decode(load((INVALID_DIR / name).read_bytes(), name), name)
    assert rejection.value.code == EXPECTED[name]
    assert name in rejection.value.message


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_pkl_schema_rejects_invalid_bindings_at_a_schema_location(name: str) -> None:
    result = pkl_check(INVALID_DIR / name, "CheckHooks.pkl")
    assert result.returncode != 0
    assert SCHEMA_REJECTION.search(result.stderr), result.stderr


def test_pkl_and_python_state_the_same_rules(tmp_path: Path) -> None:
    probe = tmp_path / "probe.pkl"
    _ = probe.write_text(PROBE.format(schema=(ROOT / "schema/Hooks.pkl").as_uri()))
    result = pkl_eval(probe, "-f", "json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "root": hookbinding.Part.ROOT.value,
        "rootName": hookbinding.ROOT_NAME,
        "quoting": hookbinding.QUOTING.pattern,
        "rooted": hookbinding.ROOTED.pattern,
        "line": hookbinding.STATUS.pattern,
        "maxSeconds": hookbinding.MAX_SECONDS,
        "sessionSources": list(hookbinding.SessionSource),
    }


COMMAND = Command("true", "test")
SHARED: dict[str, object] = {
    "payload": Payload.SNAKE_CASE,
    "command": COMMAND,
    "timeout": None,
    "status": None,
}
COMPLETE: list[tuple[Callable[..., object], dict[str, object]]] = [
    (SessionStart, {**SHARED, "sources": EverySource()}),
    (PromptSubmit, SHARED),
    (PreTool, {**SHARED, "tool": Tool.SHELL}),
    (Stop, SHARED),
]
ILLEGAL: list[tuple[Callable[..., object], dict[str, object]]] = [
    *(
        (Command, {"text": text, "where": "test"})
        for text in (
            "",
            "$PLUGIN_ROOT/a",
            "${CLAUDE_PLUGIN_ROOT}/a",
            "${XCHG_PLUGIN_ROOT%/}/a",
            "'${XCHG_PLUGIN_ROOT}/a'",
            'XCHG_PLUGIN_ROOT=/opt/x; "${XCHG_PLUGIN_ROOT}/a"',
            'cat <<"EOF"\n${XCHG_PLUGIN_ROOT}\nEOF',
            "${XCHG_PLUGIN_ROOT}/a\n",
            "printenv PLUGIN_ROOT",
            "echo $((XCHG_PLUGIN_ROOT))",
            "${XCHG_PLUGIN_ROOT}/a PLUGIN_ROOT",
            "${XCHG_PLUGIN_ROOT}/PLUGIN_ROOT",
            '"$MY_PLUGIN_ROOT/a"',
            '"$PLUGIN_\\\nROOT/a"',
            '"${XCHG_PLUGIN_\\\nROOT}/a"',
            'printenv PLUGIN_"ROOT"',
            "\ud800",
            b"true",
            None,
        )
    ),
    *(
        (Seconds, {"count": count, "where": "test"})
        for count in (True, False, 0, -1, 1.5, 1.0, 2**31, "1", None)
    ),
    *(
        (Status, {"text": text, "where": "test"})
        for text in ("", "a\nb", "a\u2028b", "\ud800", b"a", None)
    ),
    *(
        (OnlySources, {"members": members, "where": "test"})
        for members in (
            frozenset[SessionSource](),
            {SessionSource.STARTUP},
            [SessionSource.STARTUP],
            frozenset({"STARTUP"}),
            frozenset({SessionSource.STARTUP, "OTHER"}),
            None,
        )
    ),
    *(
        (kind, {**fields, name: value})
        for kind, fields in COMPLETE
        for name, value in (
            ("payload", "SNAKE_CASE"),
            ("payload", None),
            ("command", "true"),
            ("command", None),
            ("timeout", 1),
            ("timeout", COMMAND),
            ("status", "Loading"),
            ("status", COMMAND),
        )
    ),
    *(
        (SessionStart, {**SHARED, "sources": sources})
        for sources in (frozenset({SessionSource.STARTUP}), EverySource, None)
    ),
    *((PreTool, {**SHARED, "tool": tool}) for tool in ("SHELL", SessionSource.STARTUP, None)),
]


@pytest.mark.parametrize(("build", "fields"), ILLEGAL)
def test_no_owned_type_constructs_from_an_illegal_value(
    build: Callable[..., object], fields: dict[str, object]
) -> None:
    with pytest.raises(Rejected) as rejection:
        _ = build(**fields)
    assert rejection.value.code == "INVALID_SHAPE"


@pytest.mark.parametrize(("build", "fields"), COMPLETE)
def test_every_binding_constructs_from_legal_values(
    build: Callable[..., object], fields: dict[str, object]
) -> None:
    legal = {**fields, "timeout": Seconds(1, "test"), "status": Status("Loading", "test")}
    assert build(**legal) != build(**fields)


PROBE = """
import "{schema}"

root = Hooks.root
rootName = Hooks.rootName
quoting = Hooks.quoting.pattern
rooted = Hooks.rooted.pattern
line = Hooks.line.pattern
maxSeconds = Hooks.maxSeconds
sessionSources = Hooks.sessionSources
"""
