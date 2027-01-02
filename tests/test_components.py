"""A component may name a directory; only a projection that must read its text needs a file."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from xchg.hosts import HOSTS
from xchg.ir import (
    Agent,
    Apps,
    Capability,
    Command,
    Component,
    EveryTool,
    Hooks,
    InheritedModel,
    Instruction,
    LocalSource,
    Marketplace,
    Mcp,
    OnlyTools,
    Plugin,
)
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection
    from xchg.jsonvalue import JsonObject

AGENT = Agent(
    "x",
    "parts/x",
    description="Works.",
    tools=EveryTool(),
    model=InheritedModel(),
    skills=(),
    apps=Apps.HOST_DEFAULT,
)
READER = replace(AGENT, tools=OnlyTools((Capability.READ,)))
NO_HOOKS = '{"hooks": {}}'


def project(
    root: Path,
    origin: str,
    target: str,
    files: dict[str, str],
    *components: Component,
    extensions: JsonObject | None = None,
) -> Projection:
    for name, data in files.items():
        path = root / "kit" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(data)
    plugin = Plugin(
        "kit",
        LocalSource("kit"),
        version="1.0.0",
        components=components,
        extensions=extensions or {},
    )
    return HOSTS[target].project(Marketplace(origin, "tools", (plugin,)), root)


@pytest.mark.parametrize(
    ("component", "host"),
    [
        *((Hooks("x", "parts/x"), host) for host in ("codex", "copilot", "pi")),
        *((Mcp("x", "parts/x"), host) for host in ("claude", "codex", "copilot", "pi")),
    ],
)
def test_a_directory_that_a_projection_only_copies_is_kept(
    component: Component, host: str, tmp_path: Path
) -> None:
    projection = project(tmp_path, host, host, {"parts/x/a.json": NO_HOOKS}, component)
    copies = [file.data for path, file in projection.files.items() if path.endswith("x/a.json")]
    assert copies == [NO_HOOKS.encode()]
    assert not [f for f in projection.findings if f.code.value not in {"DERIVED", "REFERENCE_ONLY"}]


@pytest.mark.parametrize(
    ("origin", "target", "component"),
    [
        ("codex", "amp", Hooks("x", "parts/x")),
        ("codex", "amp", Mcp("x", "parts/x")),
        ("copilot", "amp", Mcp("x", "parts/x")),
        ("codex", "pi", Mcp("x", "parts/x")),
        ("copilot", "pi", Mcp("x", "parts/x")),
    ],
)
def test_a_directory_between_hosts_that_share_a_root_variable_is_kept(
    component: Component, origin: str, target: str, tmp_path: Path
) -> None:
    """Nothing in the files needs a new root variable, so nothing reads them."""
    projection = project(tmp_path, origin, target, {"parts/x/a.json": NO_HOOKS}, component)
    copies = [file.data for path, file in projection.files.items() if path.endswith("x/a.json")]
    assert copies == [NO_HOOKS.encode()]
    assert ("REFERENCE_ONLY", "parts/x") in [(f.code.value, f.subject) for f in projection.findings]


@pytest.mark.parametrize(
    ("origin", "target", "components"),
    [
        ("claude", "claude", (READER,)),
        ("claude", "copilot", (READER,)),
        ("claude", "pi", (AGENT,)),
        ("pi", "pi", (AGENT,)),
        ("claude", "claude", (Hooks("h", "h.json"), Hooks("x", "parts/y.json"))),
        ("codex", "claude", (Hooks("h", "h.json"), Hooks("x", "parts/x"))),
        ("copilot", "codex", (Hooks("x", "parts/x"),)),
        ("codex", "copilot", (Hooks("x", "parts/x"),)),
        ("codex", "pi", (Hooks("x", "parts/x"),)),
        ("copilot", "claude", (Hooks("x", "parts/x"),)),
        ("claude", "codex", (Mcp("x", "parts/x"),)),
        ("pi", "pi", (Instruction("x", "parts/x"),)),
        ("amp", "amp", (Instruction("x", "parts/x"),)),
        ("claude", "pi", (Instruction("x", "parts/x"),)),
    ],
)
def test_a_directory_that_a_projection_must_read_is_rejected(
    origin: str, target: str, components: tuple[Component, ...], tmp_path: Path
) -> None:
    files = {"parts/x/a.json": NO_HOOKS, "parts/y.json/a.json": NO_HOOKS, "h.json": NO_HOOKS}
    with pytest.raises(Rejected) as outcome:
        _ = project(tmp_path, origin, target, files, *components)
    assert outcome.value.code == "INVALID_SHAPE"
    assert outcome.value.message == f"kit: {components[-1].path} is not a file"


@pytest.mark.parametrize(
    ("target", "option"),
    [
        ("claude", None),
        ("codex", None),
        ("copilot", None),
        ("amp", "instructionLoader"),
        ("pi", "runtime"),
    ],
)
def test_an_instruction_directory_that_no_generated_code_reads_is_kept(
    target: str, option: str | None, tmp_path: Path
) -> None:
    """A loader or a runtime reads the instructions itself, so it may accept a directory."""
    extensions: JsonObject = {target: {"entrypoint": {option: "load.js"}}} if option else {}
    files = {"parts/x/a.md": "Read me.", "load.js": ""}
    instruction = Instruction("x", "parts/x")
    projection = project(tmp_path, target, target, files, instruction, extensions=extensions)
    assert [path for path in projection.files if path.endswith("parts/x/a.md")]


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("kind", [Hooks, Command])
def test_a_component_that_projection_would_lose_is_rejected(
    kind: type[Hooks | Command], target: str, tmp_path: Path
) -> None:
    """The payload leaves out the origin's own directory, so the file would vanish."""
    path = ".claude-plugin/h.json"
    with pytest.raises(Rejected) as outcome:
        _ = project(tmp_path, "claude", target, {path: NO_HOOKS}, kind("h", path))
    assert outcome.value.code == "INVALID_SHAPE"
    assert outcome.value.message == (
        f"kit: {path} is in a path that claude owns, which projection does not copy"
    )
