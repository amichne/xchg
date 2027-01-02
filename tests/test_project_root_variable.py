"""A copied hook or MCP file gets the root variable of its target, and it loses no value."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from support import ALL_CASES, REFUSED, declared, market
from test_conformance import stored
from test_project_hooks import (
    PLUGIN,
    document,
    files,
    flat,
    grouped,
    kit,
    with_component,
    with_values,
)

from xchg import ir
from xchg.discovery import CLAUDE_MCP
from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.hosts.base import CONVENTIONS, HookRoute, hook_components, hook_route
from xchg.jsonvalue import Rejected
from xchg.nativehooks import HookHost
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Convention, Projection
    from xchg.jsonvalue import Json, JsonObject

CLAUDE, CODEX, COPILOT = HookHost
HOOK: JsonObject = document(CODEX, "true")
ROOTS = "'$PLUGIN_ROOT' and '${PLUGIN_ROOT}' both become '${CLAUDE_PLUGIN_ROOT}'"
TO_AMP = "'$CLAUDE_PLUGIN_ROOT' and '${CLAUDE_PLUGIN_ROOT}' both become '${PLUGIN_ROOT}'"


def with_mcp(root: Path, data: bytes) -> ir.Marketplace:
    """A Claude plugin whose `servers.json` holds these bytes, and only an MCP component names it.

    Amp reads no MCP file, so it gets a copy with its own root variable. `test_host_servers.py` has the
    rule for a target that starts the servers.
    """
    source = with_component(kit(root, CLAUDE, {}), ir.Mcp("mcp", "servers.json"))
    _ = (root / PLUGIN[CLAUDE].format("kit") / "servers.json").write_bytes(data)
    return source


def mcp_file(root: Path, data: bytes) -> bytes:
    """What Amp gets for these bytes."""
    projection = HOSTS["amp"].project(with_mcp(root, data), root)
    (written,) = (f.data for path, f in projection.files.items() if path.endswith("/servers.json"))
    return written


def refusal(source: ir.Marketplace, target: str, root: Path) -> tuple[str, str]:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(source, root)
    return outcome.value.code, outcome.value.message


def test_a_source_file_beside_a_merged_document_cannot_hold_one_name_twice(tmp_path: Path) -> None:
    """`a.json` is a source of the merged document, and Claude reads it as its MCP file."""
    held: dict[str, Json] = {
        "a.json": {**HOOK, "$PLUGIN_ROOT": 1, "${PLUGIN_ROOT}": 2},
        "b.json": HOOK,
    }
    source = with_values(kit(tmp_path, CODEX, held, *held), CLAUDE, mcpServers="./a.json")
    assert refusal(source, CLAUDE, tmp_path) == (
        "OUTPUT_CONFLICT",
        f"kit: a.json: the names {ROOTS}",
    )


@pytest.mark.parametrize(
    ("value", "names"),
    [
        ({"$CLAUDE_PLUGIN_ROOT": 1, "${CLAUDE_PLUGIN_ROOT}": 2}, TO_AMP),
        (
            {
                "mcpServers": {
                    "s": {"args": [{"$CLAUDE_PLUGIN_ROOT/a": 1, "${CLAUDE_PLUGIN_ROOT}/a": 2}]}
                }
            },
            "'$CLAUDE_PLUGIN_ROOT/a' and '${CLAUDE_PLUGIN_ROOT}/a' both become '${PLUGIN_ROOT}/a'",
        ),
    ],
    ids=["top", "nested"],
)
def test_a_file_that_only_an_mcp_component_names_cannot_hold_one_name_twice(
    value: Json, names: str, tmp_path: Path
) -> None:
    source = with_mcp(tmp_path, json.dumps(value).encode())
    assert refusal(source, "amp", tmp_path) == (
        "OUTPUT_CONFLICT",
        f"kit: servers.json: the names {names}",
    )


def test_an_escaped_name_collides_like_a_plain_one(tmp_path: Path) -> None:
    source = with_mcp(tmp_path, rb'{"\u0024CLAUDE_PLUGIN_ROOT": 1, "${CLAUDE_PLUGIN_ROOT}": 2}')
    assert refusal(source, "amp", tmp_path)[1] == f"kit: servers.json: the names {TO_AMP}"


def test_a_rewrite_changes_only_the_strings_that_name_the_variable(tmp_path: Path) -> None:
    before = rb"""{ "$CLAUDE_PLUGIN_ROOT/a" : 1.0,
    "b":["${CLAUDE_PLUGIN_ROOT}", "$CLAUDE_PLUGIN_ROOT_DIR", "\u00e9\/", 1e2], "s": "\u0024CLAUDE_PLUGIN_ROOT",
      "w": "$CLAUDE_PLUGIN_ROOT\u0061", "q": "\"$CLAUDE_PLUGIN_ROOT/x\"" }"""
    after = rb"""{ "${PLUGIN_ROOT}/a" : 1.0,
    "b":["${PLUGIN_ROOT}", "$CLAUDE_PLUGIN_ROOT_DIR", "\u00e9\/", 1e2], "s": "${PLUGIN_ROOT}",
      "w": "$CLAUDE_PLUGIN_ROOT\u0061", "q": "\"${PLUGIN_ROOT}/x\"" }"""
    assert mcp_file(tmp_path, before) == after


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (
            b'// $CLAUDE_PLUGIN_ROOT\n{"a": "$CLAUDE_PLUGIN_ROOT",}',
            b'// ${PLUGIN_ROOT}\n{"a": "${PLUGIN_ROOT}",}',
        ),
        (b"command = ${CLAUDE_PLUGIN_ROOT}/a", b"command = ${PLUGIN_ROOT}/a"),
        (b"{", b"{"),
    ],
    ids=["comments", "another language", "no variable"],
)
def test_an_mcp_file_that_is_no_json_is_rewritten_as_text(
    before: bytes, after: bytes, tmp_path: Path
) -> None:
    assert mcp_file(tmp_path, before) == after


def test_a_name_that_the_source_holds_twice_fails_the_rewrite(tmp_path: Path) -> None:
    source = with_mcp(tmp_path, b'{"$CLAUDE_PLUGIN_ROOT": 1, "$CLAUDE_PLUGIN_ROOT": 2}')
    assert refusal(source, "amp", tmp_path) == (
        "DUPLICATE_FIELD",
        "kit: servers.json holds the field '$CLAUDE_PLUGIN_ROOT' twice in one object",
    )


DEEP = b"[" * 101 + b"]" * 101


@pytest.mark.parametrize("data", [b'[NaN, "a"]', DEEP, rb'["\ud800"]'], ids=["NaN", "deep", "half"])
def test_a_file_without_the_variable_is_copied_also_when_xchg_does_not_read_it(
    data: bytes, tmp_path: Path
) -> None:
    assert mcp_file(tmp_path, data) == data


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b'[1e999, "$CLAUDE_PLUGIN_ROOT"]', "NON_FINITE_NUMBER"),
        (b'["$CLAUDE_PLUGIN_ROOT", ' + DEEP + b"]", "NESTING_TOO_DEEP"),
        (rb'["$CLAUDE_PLUGIN_ROOT", "\ud800"]', "LONE_SURROGATE"),
    ],
    ids=["infinite", "deep", "half"],
)
def test_a_file_that_xchg_cannot_check_is_not_rewritten(
    data: bytes, code: str, tmp_path: Path
) -> None:
    refused, message = refusal(with_mcp(tmp_path, data), "amp", tmp_path)
    assert refused == code
    assert message.startswith("kit: servers.json ")


def test_a_name_in_a_part_that_the_target_does_not_get_cannot_collide(tmp_path: Path) -> None:
    """The entry is dropped, so the file that Claude gets has neither name."""
    entry: Json = {"type": "prompt", "$PLUGIN_ROOT": 1, "${PLUGIN_ROOT}": 2}
    held: Json = {"version": 1, "hooks": {"Stop": [entry, flat("true")]}, "s": 1}
    source = kit(tmp_path, COPILOT, {"kit.json": held}, "kit.json")
    source = with_component(source, ir.Mcp("mcp", "kit.json"))
    written = files(HOSTS["claude"].project(source, tmp_path), CLAUDE, "kit")
    assert json.loads(written["kit.json"]) == {"hooks": {"Stop": [grouped("true")]}, "s": 1}


def test_a_field_that_the_merged_document_replaces_cannot_collide(tmp_path: Path) -> None:
    held: dict[str, Json] = {
        "a.json": HOOK,
        "hooks/hooks.json": {**document(CODEX, "false"), "$PLUGIN_ROOT": 1, "${PLUGIN_ROOT}": 2},
    }
    projection = HOSTS["claude"].project(kit(tmp_path, CODEX, held, *held), tmp_path)
    merged = json.loads(files(projection, CLAUDE, "kit")["hooks/hooks.json"])
    assert merged == {"hooks": {"Stop": [grouped("true")]}}  # Codex starts no hook of the other one


def respelled(value: Json, origin: Convention, target: Convention) -> Json:
    """The parsed document with the new variable in every name and string."""
    match value:
        case dict():
            pairs = [
                (respelled(name, origin, target), respelled(item, origin, target))
                for name, item in value.items()
            ]
            return {str(name): item for name, item in pairs}
        case list():
            return [respelled(item, origin, target) for item in value]
        case str():
            return origin.root_variable.sub(lambda _: target.root_token, value)
        case None | bool() | int() | float():
            return value


def projected(case: Path, target: str) -> tuple[ir.Marketplace, Projection] | None:
    """The source and its projection, or None for a pair without output."""
    try:
        source = market(case)
        return source, HOSTS[target].project(source, case / "input")
    except Rejected as error:
        if not declared(case, target, error.code):
            assert (case.name, target) in REFUSED
        return None


def copies(case: Path, target: str) -> dict[str, tuple[bytes, bytes, Convention]]:
    """Each hook and MCP file that a projection copies with another root variable.

    For a pair of hosts with a route, a hook file is a copy only beside a merged document, and a
    file with MCP servers never is. An MCP file whose servers the extension of Pi starts is written new
    too, and so is a file with hooks and servers, and one with the servers of a manifest.
    """
    result = projected(case, target)
    if result is None:
        return {}
    source, projection = result
    origin, written = CONVENTIONS[source.origin], CONVENTIONS[target]
    if origin.root_name == written.root_name:
        return {}
    translated = isinstance(hook_route(origin, written), HookRoute)
    read = HOSTS[target].ingest(Memory(projection.files)).plugins
    registered = {plugin.name: {hooks.path for hooks in hook_components(plugin)} for plugin in read}
    started = {
        (plugin.name, mcp.path) for plugin in read if target == "pi" for mcp in plugin.of(ir.Mcp)
    }
    started |= {
        (each.plugin, CLAUDE_MCP)
        for each in projection.findings
        if each.code is Code.REWRITTEN and each.subject.endswith(".manifest.mcpServers")
    }
    return {
        f"{plugin.name}/{component.path}": (authored[component.path].data, file.data, origin)
        for plugin in source.plugins
        for authored in [stored(case / "input", plugin)]
        for both in [{h.path for h in plugin.of(ir.Hooks)} & {m.path for m in plugin.of(ir.Mcp)}]
        for component in (*plugin.of(ir.Hooks), *plugin.of(ir.Mcp))
        if component.path not in both and (plugin.name, component.path) not in started
        if not translated
        or (
            isinstance(component, ir.Hooks)
            and registered[plugin.name]
            and component.path not in registered[plugin.name]
        )
        for path, file in projection.files.items()
        if path.endswith(f"/{plugin.name}/{component.path}")
    }


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("case", ALL_CASES, ids=lambda c: c.name)
def test_the_written_file_parses_to_the_respelled_document(case: Path, target: str) -> None:
    for name, (before, after, origin) in copies(case, target).items():
        expected = respelled(json.loads(before), origin, CONVENTIONS[target])
        assert json.loads(after) == expected, name
        text = origin.root_variable.sub(lambda _: CONVENTIONS[target].root_token, before.decode())
        assert after.decode() == text, name


def test_the_cases_have_a_copied_file_with_the_variable_of_its_source() -> None:
    """Without one, the test above says nothing."""
    changed = {
        (origin.name.value, target)
        for case in ALL_CASES
        for target in HOSTS
        for before, after, origin in copies(case, target).values()
        if before != after
    }
    assert {("claude", "copilot"), ("claude", "amp"), ("pi", "claude")} <= changed
