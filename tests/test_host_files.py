"""A support file that the IR gives to one host: that host gets it, and each other host reports it."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from xchg.hosts import HOSTS
from xchg.ir import ComposedSource, FileRef, Instruction, Marketplace, Plugin
from xchg.jsonvalue import Rejected, array, load, obj

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection

LOADER = "hooks/load.mjs"


def projected(target: str, root: Path, *files: FileRef, origin: str = "codex") -> Projection:
    for path, text in (("style.md", "Be brief.\n"), ("load.mjs", "export {};\n")):
        _ = (root / path).write_text(text)
    plugin = Plugin(
        "craft",
        ComposedSource(),
        components=(Instruction("style", "instructions/style.md", "style.md"),),
        files=files,
    )
    return HOSTS[target].project(Marketplace(origin, "tools", (plugin,)), root)


def holding(projection: Projection, path: str) -> list[str]:
    return [key for key in projection.files if key.endswith("/craft/" + path)]


@pytest.mark.parametrize("origin", ["codex", "amp"])
@pytest.mark.parametrize("target", HOSTS)
def test_only_the_named_host_gets_the_file(target: str, origin: str, tmp_path: Path) -> None:
    result = projected(target, tmp_path, FileRef(LOADER, "load.mjs", "amp"), origin=origin)
    notes = [(f.code.value, f.detail) for f in result.findings if f.subject == LOADER]
    if target == "amp":
        assert len(holding(result, LOADER)) == 1
        assert notes == []
    else:
        assert holding(result, LOADER) == []
        assert notes == [("DROPPED", "The IR gives load.mjs at this path only to amp")]


@pytest.mark.parametrize("target", HOSTS)
def test_the_lock_names_a_source_only_for_a_file_that_the_host_gets(
    target: str, tmp_path: Path
) -> None:
    result = projected(target, tmp_path, FileRef(LOADER, "load.mjs", "amp"))
    path = HOSTS[target].convention.layout.lock_path("tools")
    [plugin] = array(obj(load(result.files[path].data, path), path)["plugins"], "plugins")
    sources = obj(obj(plugin, "plugin")["sources"], "sources")
    assert sources.get(LOADER) == ("load.mjs" if target == "amp" else None)


def test_two_hosts_can_have_their_own_file_at_one_path(tmp_path: Path) -> None:
    files = (FileRef(LOADER, "load.mjs", "amp"), FileRef(LOADER, "style.md", "pi"))
    for target, text in (("amp", b"export {};\n"), ("pi", b"Be brief.\n")):
        result = projected(target, tmp_path, *files)
        [path] = holding(result, LOADER)
        assert result.files[path].data == text


def test_a_file_for_every_host_and_one_for_a_host_cannot_share_a_path(tmp_path: Path) -> None:
    files = (FileRef(LOADER, "load.mjs"), FileRef(LOADER, "style.md", "pi"))
    with pytest.raises(Rejected, match="two sources claim") as rejection:
        _ = projected("pi", tmp_path, *files)
    assert rejection.value.code == "OUTPUT_CONFLICT"


def test_a_missing_file_of_another_host_does_not_stop_a_projection(tmp_path: Path) -> None:
    absent = FileRef(LOADER, "absent.mjs", "amp")
    assert holding(projected("codex", tmp_path, absent), LOADER) == []
    with pytest.raises(Rejected) as rejection:
        _ = projected("amp", tmp_path, absent)
    assert rejection.value.code == "MISSING_FILE"


@pytest.mark.parametrize(
    ("origin", "path"), [("amp", "index.js"), ("codex", ".codex-plugin/icon.svg")]
)
@pytest.mark.parametrize("host", [None, "pi"])
def test_a_file_that_the_projection_would_not_copy_rejects(
    origin: str, path: str, host: str | None, tmp_path: Path
) -> None:
    with pytest.raises(Rejected, match="which projection does not copy") as rejection:
        _ = projected("pi", tmp_path, FileRef(path, "load.mjs", host), origin=origin)
    assert rejection.value.code == "INVALID_SHAPE"


def test_a_directory_with_a_file_that_the_projection_would_not_copy_rejects(
    tmp_path: Path,
) -> None:
    (tmp_path / "tools").mkdir()
    for name in ("plugin.json", "notes.md"):
        _ = (tmp_path / "tools" / name).write_text("{}\n")
    with pytest.raises(Rejected, match=r"xchg/plugin\.json is in a path that pi owns") as rejection:
        _ = projected("codex", tmp_path, FileRef("xchg", "tools"), origin="pi")
    assert rejection.value.code == "INVALID_SHAPE"


@pytest.mark.parametrize(
    "scoped",
    [
        FileRef("skills/x/agents/openai.yaml", "openai.yaml", "codex"),
        FileRef("skills", "stored", "codex"),
        FileRef("skills/x/notes.md", "style.md", "claude"),
    ],
    ids=["inside", "around", "of-the-target"],
)
def test_a_file_of_one_host_cannot_be_in_a_skill_that_no_component_states(
    scoped: FileRef, tmp_path: Path
) -> None:
    """The file can hold the policy, and the origin and the target would not see the same one."""
    _ = (tmp_path / "SKILL.md").write_text("---\nname: x\ndescription: X.\n---\n")
    policy = tmp_path / "stored/x/agents/openai.yaml"
    policy.parent.mkdir(parents=True)
    for path in (policy, tmp_path / "openai.yaml"):
        _ = path.write_text("policy:\n  allow_implicit_invocation: false\n")
    with pytest.raises(Rejected, match="no component states") as rejection:
        _ = projected("claude", tmp_path, FileRef("skills/x/SKILL.md", "SKILL.md"), scoped)
    assert rejection.value.code == "INVALID_SHAPE"
