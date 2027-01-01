"""No target runs a hook that the origin, with the manifest of the same IR, would not load."""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from typing import TYPE_CHECKING

import pytest
from support import ALL_CASES, market
from test_project_hook_bindings import (
    GUARD,
    INLINE,
    OTHER,
    bound,
    files,
    kit,
    project,
    refusal,
    registered,
    sampled,
    stop,
)

from xchg.hosts import HOSTS
from xchg.ir import Agent, Apps, EveryTool, HookBindings, InheritedModel, Skill
from xchg.ir import Invocation as Policy
from xchg.jsonvalue import Rejected
from xchg.nativehooks import HookHost

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.ir import Marketplace
    from xchg.jsonvalue import Json, JsonObject

CASE = next(case for case in ALL_CASES if case.name == "ir-hook-bindings-camel-case")
SCHEMA = "https://agent-plugins.org/schemas/{}/plugin.schema.json"
FIXED = "com.github.copilot/hooks/hooks.json"
DEFAULT_MARK: JsonObject = {"hooks": "DEFAULT"}


def with_schema(version: str) -> JsonObject:
    return {"manifest": {"$schema": SCHEMA.format(version)}}


@pytest.mark.parametrize("target", HOSTS)
def test_an_agent_plugins_manifest_of_copilot_cannot_name_the_hooks(target: str) -> None:
    source = market(CASE)
    (plugin,) = source.plugins
    fixed = replace(plugin, extensions={"copilot": with_schema("1.0.0")})
    refused = refusal(replace(source, plugins=(fixed,)), target, CASE / "input")
    assert refused.code == "UNSUPPORTED_MANIFEST"
    assert "cannot name hooks/turns.json" in refused.message


REFUSED: list[tuple[HookHost, str, JsonObject, str]] = [
    (HookHost.CODEX, GUARD, DEFAULT_MARK, "INVALID_EXTENSION"),
    (HookHost.CODEX, GUARD, {"manifest": {"hooks": {"hooks": {}}}}, "INVALID_EXTENSION"),
    (HookHost.COPILOT, GUARD, DEFAULT_MARK, "INVALID_EXTENSION"),
    (HookHost.COPILOT, FIXED, with_schema("9.0.0"), "UNSUPPORTED_MANIFEST"),
    (
        HookHost.COPILOT,
        "hooks.json",
        {**DEFAULT_MARK, "entry": {"hooks": "./x.json"}},
        "UNDECIDABLE_HOOKS",
    ),
    (HookHost.CLAUDE, GUARD, {"manifestless": True}, "INVALID_EXTENSION"),
    (HookHost.CLAUDE, GUARD, {"manifestless": True, "entry": INLINE}, "INVALID_EXTENSION"),
]


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize(("origin", "path", "extension", "code"), REFUSED)
def test_bindings_that_the_origin_would_not_load_reject_for_every_target(  # noqa: PLR0913
    origin: HookHost, path: str, extension: JsonObject, code: str, target: str, tmp_path: Path
) -> None:
    source = kit(tmp_path, origin, bound(path, stop("a")), extensions={origin.value: extension})
    assert refusal(source, target, tmp_path).code == code


@pytest.mark.parametrize("target", HOSTS)
def test_copilot_loads_the_hooks_of_one_component(target: str, tmp_path: Path) -> None:
    source = kit(tmp_path, "copilot", bound(GUARD, stop("a")), bound(OTHER, stop("b")))
    assert refusal(source, target, tmp_path).code == "INVALID_SHAPE"


STORED: list[tuple[str, str, JsonObject, str]] = [
    (GUARD, ".plugin/plugin.json", {}, "UNSUPPORTED_MANIFEST"),
    (FIXED, "hooks.json", with_schema("1.1.0"), "UNSUPPORTED_HOOKS"),
]


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize(("path", "file", "extension", "code"), STORED)
def test_a_stored_file_can_keep_copilot_from_the_manifest_of_the_ir(  # noqa: PLR0913
    path: str, file: str, extension: JsonObject, code: str, target: str, tmp_path: Path
) -> None:
    stored: dict[str, Json] = {file: {}}
    extensions: JsonObject = {"copilot": extension}
    source = kit(tmp_path, "copilot", bound(path, stop("a")), stored=stored, extensions=extensions)
    assert refusal(source, target, tmp_path).code == code


@pytest.mark.parametrize("target", HOSTS)
def test_copilot_would_read_the_bindings_in_place_of_its_manifest(
    target: str, tmp_path: Path
) -> None:
    source = kit(tmp_path, "copilot", bound(".plugin/plugin.json", stop("a")))
    assert refusal(source, target, tmp_path).code == "UNSUPPORTED_MANIFEST"


KEPT: list[tuple[HookHost, Json]] = [
    (HookHost.COPILOT, {"Stop": []}),
    (HookHost.COPILOT, "./hooks/other.json"),
    (HookHost.COPILOT, "../turns.json"),
    (HookHost.COPILOT, ["./" + GUARD]),
    (HookHost.COPILOT, ""),
    (HookHost.CODEX, "./hooks/other.json"),
    (HookHost.CODEX, ["./" + GUARD, "./hooks/other.json"]),
    (HookHost.CODEX, []),
    (HookHost.CLAUDE, {"Stop": []}),
    (HookHost.CLAUDE, "./hooks/other.json"),
    (HookHost.CLAUDE, "./hooks/hooks.json"),
    (HookHost.CLAUDE, ["./" + GUARD, "./hooks/hooks.json"]),
    (HookHost.CLAUDE, ["./" + GUARD, {"Stop": []}]),
    (HookHost.CLAUDE, []),
    (HookHost.CLAUDE, None),
    (HookHost.CLAUDE, GUARD),
    (HookHost.CLAUDE, [GUARD]),
    (HookHost.CODEX, GUARD),
]


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize(("origin", "value"), KEPT)
def test_a_kept_value_that_loads_other_hooks_rejects_for_every_target(
    origin: HookHost, value: Json, target: str, tmp_path: Path
) -> None:
    extensions: JsonObject = {origin.value: {"manifest": {"hooks": value}}}
    source = kit(tmp_path, origin, bound(GUARD, stop("a")), extensions=extensions)
    refused = refusal(source, target, tmp_path)
    assert refused.code == "INVALID_EXTENSION"
    assert f"extensions.{origin.value}.manifest.hooks" in refused.message


@pytest.mark.parametrize("other", [GUARD, "hooks/hooks.json"])
@pytest.mark.parametrize("target", HOSTS)
def test_claude_without_a_manifest_loads_no_second_file(
    target: str, other: str, tmp_path: Path
) -> None:
    hooks = (bound(other, stop("a")), bound(OTHER, stop("b")))
    extensions: JsonObject = {"claude": {"manifestless": True}}
    source = kit(tmp_path, "claude", *hooks, extensions=extensions)
    refused = refusal(source, target, tmp_path)
    assert refused.code == "INVALID_EXTENSION"
    assert f"from {sorted({other, OTHER} - {'hooks/hooks.json'})[0]}" in refused.message


READ_BY_ITSELF = [
    (".claude-plugin/plugin.json", "claude"),
    (".codex-plugin/plugin.json", "codex"),
    ("plugin.json", "copilot"),
    (".plugin/plugin.json", "copilot"),
    (".github/plugin/plugin.json", "copilot"),
    ("package.json", "amp, pi"),
    ("index.js", "amp"),
    ("native.ts", "pi"),
    (".claude-plugin/marketplace.json", "claude"),
    (".agents/plugins/marketplace.json", "codex"),
    (".github/plugin/marketplace.json", "copilot"),
    (".amp/plugins/marketplace.json", "amp"),
    (".pi/tools/marketplace.json", "pi"),
    (".mcp.json", "claude"),
    (".lsp.json", "claude"),
    ("mcp.json", "copilot"),
]


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("origin", ["claude", "codex", "copilot", "pi"])
@pytest.mark.parametrize(("path", "readers"), READ_BY_ITSELF)
def test_no_bindings_are_where_a_host_reads_another_file(
    path: str, readers: str, origin: str, target: str, tmp_path: Path
) -> None:
    refused = refusal(kit(tmp_path, origin, bound(path, stop("a"))), target, tmp_path)
    if (path, origin) == (".plugin/plugin.json", "copilot"):
        assert refused.code == "UNSUPPORTED_MANIFEST"
        return
    assert refused.code == "MISPLACED_HOOKS"
    assert readers in refused.message


STORED_DEFAULT: list[tuple[HookHost, str, str, JsonObject]] = [
    (HookHost.CLAUDE, GUARD, "hooks/hooks.json", {}),
    (HookHost.CLAUDE, GUARD, "hooks/hooks.json", {"manifest": {"hooks": "./" + GUARD}}),
    (HookHost.COPILOT, "hooks.json", "hooks/hooks.json", DEFAULT_MARK),
]


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize(("origin", "path", "file", "extension"), STORED_DEFAULT)
def test_a_stored_file_that_the_origin_loads_by_itself_needs_a_component(  # noqa: PLR0913
    origin: HookHost, path: str, file: str, extension: JsonObject, target: str, tmp_path: Path
) -> None:
    stored: dict[str, Json] = {file: {"version": 1, "hooks": {}}}
    extensions: JsonObject = {origin.value: extension}
    source = kit(tmp_path, origin, bound(path, stop("a")), stored=stored, extensions=extensions)
    refused = refusal(source, target, tmp_path)
    assert refused.code == "STORED_HOOKS"
    assert f"{origin.value} loads hooks from {file} by default" in refused.message


@pytest.mark.parametrize("origin", [HookHost.CODEX, HookHost.COPILOT])
def test_a_manifest_that_names_the_bindings_replaces_the_default_file(
    origin: HookHost, tmp_path: Path
) -> None:
    stored: dict[str, Json] = {"hooks/hooks.json": {"version": 1, "hooks": {}}}
    source = kit(tmp_path, origin, bound(GUARD, stop("a")), stored=stored)
    assert registered(project(source, origin, tmp_path), origin).keys() == {GUARD}


DEFAULT = "hooks/hooks.json"
ACCEPTED: list[tuple[HookHost, tuple[str, ...], JsonObject, str]] = [
    (HookHost.CODEX, (GUARD,), {"manifest": {"hooks": "./" + GUARD}}, GUARD),
    (HookHost.CODEX, (GUARD,), {"manifest": {"hooks": ["./" + GUARD]}}, GUARD),
    (HookHost.COPILOT, (GUARD,), {"manifest": {"hooks": "./" + GUARD}}, GUARD),
    (HookHost.COPILOT, (GUARD,), {"manifest": {"hooks": GUARD}}, GUARD),
    (HookHost.CLAUDE, (GUARD,), {"manifest": {"hooks": "./" + GUARD}}, GUARD),
    (HookHost.CLAUDE, (DEFAULT, GUARD), {"manifest": {"hooks": "./" + GUARD}}, DEFAULT),
    (HookHost.CLAUDE, (DEFAULT,), {}, DEFAULT),
    (HookHost.CODEX, (DEFAULT,), {}, DEFAULT),
    (HookHost.CODEX, (DEFAULT,), DEFAULT_MARK, DEFAULT),
    (HookHost.COPILOT, (DEFAULT,), {}, DEFAULT),
    (HookHost.COPILOT, (DEFAULT,), DEFAULT_MARK, DEFAULT),
]


@pytest.mark.parametrize(("origin", "paths", "extension", "file"), ACCEPTED)
def test_the_origin_gets_the_file_of_bindings_that_it_loads(
    origin: HookHost, paths: tuple[str, ...], extension: JsonObject, file: str, tmp_path: Path
) -> None:
    hooks = [bound(path, stop(f"echo {index}")) for index, path in enumerate(paths)]
    source = kit(tmp_path, origin, *hooks, extensions={origin.value: extension})
    assert {target: outcome(source, target, tmp_path) for target in HOSTS} == dict.fromkeys(
        HOSTS, "written"
    )
    projection = project(source, origin, tmp_path)
    assert registered(projection, origin).keys() == {file}
    for index in range(len(paths)):
        assert f"echo {index}".encode() in files(projection, origin)[file]


STATES: dict[HookHost, list[JsonObject]] = {
    HookHost.CLAUDE: [{}, {"manifestless": True}, {"manifestless": True, "entry": INLINE}],
    HookHost.CODEX: [{}, DEFAULT_MARK],
    HookHost.COPILOT: [
        {},
        DEFAULT_MARK,
        {**DEFAULT_MARK, "entry": {"hooks": "./x.json"}},
        *(with_schema(version) for version in ("1.0.0", "1.1.0", "9.0.0")),
    ],
}
ORIGINS = ["claude", "codex", "copilot", "pi"]
SAMPLED = {
    "claude": HookHost.CLAUDE,
    "codex": HookHost.CODEX,
    "copilot": HookHost.COPILOT,
    "pi": HookHost.CLAUDE,
}
"""The host whose bindings a sample has. A hook of Claude is one that Pi can state too."""
PLACES = [
    "hooks/part-0.hooks.json",
    "hooks/hooks.json",
    "hooks.json",
    FIXED,
    *(path for path, _ in READ_BY_ITSELF),
]


def kept_values(paths: list[str]) -> list[Json]:
    """One `hooks` value of each form, for bindings at these paths."""
    exact: list[Json] = [f"./{path}" for path in paths]
    return [
        {},
        {"Stop": []},
        None,
        [],
        exact[0],
        paths[0],
        "./hooks/other.json",
        "../outside.json",
        exact,
        [*exact, "./hooks/other.json"],
        [*exact, {"Stop": []}],
    ]


def states(origin: str, paths: list[str]) -> list[JsonObject]:
    """What the IR can keep for the origin: a state of its plugin, or a `hooks` value."""
    if origin == "pi":
        return [{}, {"package": {"private": True}}]
    kept: list[JsonObject] = [{"manifest": {"hooks": value}} for value in kept_values(paths)]
    return [*STATES[SAMPLED[origin]], *kept]


IRS = [
    (origin, size, place, state)
    for origin in ORIGINS
    for size, place in product((1, 2, 3), PLACES)
    if size == 1 or place not in dict(READ_BY_ITSELF)
    for state in range(len(states(origin, [place])))
]


def outcome(source: Marketplace, target: str, root: Path) -> str:
    """The code of the rejection, or `written`."""
    try:
        _ = project(source, target, root)
    except Rejected as rejected:
        return rejected.code
    return "written"


@pytest.mark.parametrize(("origin", "size", "place", "state"), IRS)
def test_what_a_target_accepts_the_origin_registers(
    origin: str, size: int, place: str, state: int, tmp_path: Path
) -> None:
    first, *others = sampled(SAMPLED[origin], size)
    components = (replace(first, path=place), *others)
    paths = [hooks.path for hooks in components]
    extensions: JsonObject = {origin: states(origin, paths)[state]}
    source = kit(tmp_path, origin, *components, extensions=extensions)
    outcomes = {target: outcome(source, target, tmp_path) for target in HOSTS}
    assert set(outcomes.values()) == {outcomes[origin]}
    if outcomes[origin] != "written":
        assert (size, state) != (1, 0) or place in dict(READ_BY_ITSELF)
        return
    assert place not in dict(READ_BY_ITSELF)
    if origin == "pi":
        return
    found = registered(project(source, origin, tmp_path), origin).keys()
    merged = origin == "claude" and size > 1
    assert found == ({"hooks/hooks.json"} if merged else set(paths))


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("origin", ["claude", "pi"])
def test_only_codex_and_copilot_have_a_mark_for_the_default_place(
    origin: str, target: str, tmp_path: Path
) -> None:
    extensions: JsonObject = {origin: {"hooks": {"note": "mine"}}}
    source = kit(tmp_path, origin, bound(GUARD, stop("a")), extensions=extensions)
    assert outcome(source, target, tmp_path) == "written"


@pytest.mark.parametrize("target", HOSTS)
def test_pi_has_no_manifest_that_could_keep_it_from_bindings(target: str, tmp_path: Path) -> None:
    """It has no hook file, so its own rule is `SourceBindings`, and no place can be wrong."""
    extensions: JsonObject = {"pi": {"package": {"private": True}}}
    source = kit(tmp_path, "pi", bound(GUARD, stop("a")), extensions=extensions)
    _ = project(source, target, tmp_path)


PLACES_OF_OTHERS = [
    ("claude", "skills/x/SKILL.md", "SKILL"),
    ("claude", "commands/run.md", "COMMAND"),
    ("claude", "agents/a.md", "AGENT"),
    ("claude", "agents/more/a.md", "AGENT"),
]


@pytest.mark.parametrize("other", ["codex", "amp", "pi", "claude"])
@pytest.mark.parametrize(("host", "path", "kind"), PLACES_OF_OTHERS)
def test_no_bindings_have_the_place_of_another_kind(
    host: str, path: str, kind: str, other: str, tmp_path: Path
) -> None:
    for origin, target in ((host, other), (other, host)):
        if origin == "amp":
            continue
        source = kit(tmp_path, origin, bound(path, stop("a")))
        refused = refusal(source, target, tmp_path)
        assert refused.code == "MISPLACED_HOOKS"
        assert f"{host} finds {kind} components there" in refused.message


@pytest.mark.parametrize(("origin", "target"), [("codex", "copilot"), ("copilot", "codex")])
def test_no_bindings_are_in_the_skills_directory_of_a_manifest(
    origin: str, target: str, tmp_path: Path
) -> None:
    skill = Skill("x", "style/x", invocation=Policy.IMPLICIT, governs=())
    stored: dict[str, Json] = {"style/x/SKILL.md": "x"}
    hooks = bound("style/y/SKILL.md", stop("a"))
    source = kit(tmp_path, origin, skill, hooks, stored=stored)
    assert refusal(source, target, tmp_path).code == "MISPLACED_HOOKS"


def test_no_bindings_replace_a_file_that_codex_gets_for_an_agent(tmp_path: Path) -> None:
    agent = Agent(
        "a",
        "agents/a.md",
        description="Look.",
        tools=EveryTool(),
        model=InheritedModel(),
        skills=(),
        apps=Apps.HOST_DEFAULT,
    )
    source = kit(tmp_path, "codex", agent, bound("agents/a.toml", stop("a")))
    (plugin,) = source.plugins
    file = tmp_path / ".agents/plugins/kit/agents/a.md"
    file.parent.mkdir()
    _ = file.write_text("---\nname: a\ndescription: Look.\n---\nFind it.\n")
    assert plugin.of(HookBindings)
    refused = refusal(source, "codex", tmp_path)
    assert refused.code == "OUTPUT_CONFLICT"
    assert refused.message == "kit: two outputs claim 'agents/a.toml'"
