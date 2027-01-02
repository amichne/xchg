"""Where a plugin directory may be, and where a projection puts it."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from support import CASES, ROOT, case_spec, market, pkl_eval, tree

from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.hosts.base import Place, decide_place, hook_components
from xchg.ir import (
    ComposedSource,
    FileRef,
    HookBindings,
    Hooks,
    Instruction,
    LocalSource,
    Marketplace,
    Plugin,
    RemoteSource,
)
from xchg.jsonvalue import Rejected, dumps
from xchg.layout import LAYOUTS
from xchg.normal import check
from xchg.paths import Memory, read_tree
from xchg.publish import publish

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import JsonObject

CONVENTIONAL = {
    "claude": "plugins/kit",
    "codex": ".agents/plugins/kit",
    "copilot": ".github/plugin/kit",
    "amp": ".amp/plugins/kit",
    "pi": ".pi/tools/kit",
}
AUTHORED = {
    "claude": "packages/deep/kit",
    "codex": "packages/deep/kit",
    "copilot": "packages/deep/kit",
    "amp": ".amp/plugins/deep/set",
    "pi": ".pi/tools/deep/set",
}
"""For each host, a directory that its catalog can name and that projection would not choose."""


def claude_market(root: Path, path: str) -> Path:
    """A tree whose one plugin, without a manifest, is at `path`."""
    entry = {"name": "kit", "source": "./" + path}
    catalog = {"name": "tools", "owner": {"name": "Tools"}, "plugins": [entry]}
    for name, text in (
        (".claude-plugin/marketplace.json", json.dumps(catalog)),
        (path + "/skills/deploy/SKILL.md", "Deploy the change.\n"),
    ):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        _ = file.write_text(text)
    return root


def test_ingest_rejects_a_plugin_that_git_does_not_store(tmp_path: Path) -> None:
    """A native case cannot show this, because the repository cannot hold a `.git` directory."""
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["claude"].ingest(claude_market(tmp_path, "vendor/.git/kit"))
    assert outcome.value.code == "UNSAFE_PATH"
    assert "kit" in outcome.value.message


IN_GIT = {
    "component": Plugin(
        "kit", ComposedSource(), components=(Instruction("notes", ".git/notes.md", "notes.md"),)
    ),
    "file": Plugin("kit", ComposedSource(), files=(FileRef(".git/hooks/post-checkout", "n.sh"),)),
    "directory": Plugin("kit", ComposedSource(), files=(FileRef("lib/.git", "lib"),)),
}


@pytest.mark.parametrize("plugin", IN_GIT.values(), ids=IN_GIT)
def test_no_part_of_a_plugin_goes_into_a_git_directory(plugin: Plugin) -> None:
    """Git commits nothing there, and it reads its settings and hooks from there."""
    with pytest.raises(Rejected) as outcome:
        _ = Marketplace("codex", "tools", (plugin,))
    assert outcome.value.code == "UNSAFE_PATH"
    assert ".git" in outcome.value.message


def test_an_ingest_rejects_a_manifest_path_in_a_git_directory(tmp_path: Path) -> None:
    plugin = tmp_path / ".agents/plugins/kit"
    (plugin / ".codex-plugin").mkdir(parents=True)
    manifest: JsonObject = {"name": "kit", "mcpServers": "./.git/mcp.json"}
    _ = (plugin / ".codex-plugin/plugin.json").write_bytes(dumps(manifest))
    entry: JsonObject = {
        "name": "kit",
        "source": {"source": "local", "path": "./.agents/plugins/kit"},
    }
    catalog: JsonObject = {"name": "tools", "plugins": [entry]}
    _ = (tmp_path / ".agents/plugins/marketplace.json").write_bytes(dumps(catalog))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["codex"].ingest(tmp_path)
    assert outcome.value.code == "UNSAFE_PATH"


def test_a_tree_read_leaves_out_git_as_a_file_too(tmp_path: Path) -> None:
    """A submodule has a `.git` file, which names the directory of its repository."""
    (tmp_path / "kit/lib").mkdir(parents=True)
    for name in (".git", "lib/.git", "lib/.gitignore"):
        _ = (tmp_path / "kit" / name).write_text("gitdir: ../.git/modules/kit\n")
    assert read_tree(tmp_path, "kit").keys() == {"lib/.gitignore"}


def test_ingest_accepts_the_nearest_name(tmp_path: Path) -> None:
    market = HOSTS["claude"].ingest(claude_market(tmp_path, "vendor/.github/kit"))
    assert [plugin.name for plugin in market.plugins] == ["kit"]


@pytest.mark.parametrize("host", HOSTS)
def test_pkl_and_python_name_the_same_files_of_each_host(host: str) -> None:
    result = pkl_eval(ROOT / "schema/Ir.pkl", "-x", f'hostFiles("{host}", "tools").join(" ")')
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == list(LAYOUTS[host].files("tools"))


def local(root: Path, origin: str, path: str, extensions: JsonObject | None = None) -> Marketplace:
    """A marketplace whose one `LOCAL` plugin holds one instruction file at `path`."""
    file = root / path / "notes.md"
    file.parent.mkdir(parents=True, exist_ok=True)
    _ = file.write_text("Read me.\n")
    plugin = Plugin(
        "kit",
        LocalSource(path),
        version="1.0.0",
        description="Notes for the team.",
        components=(Instruction("notes", "notes.md"),),
    )
    return Marketplace(origin, "tools", (plugin,), extensions=extensions or {})


def test_only_the_deciding_function_makes_a_place() -> None:
    """The type checker rejects a string as a place, but not a `Place` made from one."""
    makers = [
        f"{path.name}: {line.strip()}"
        for path in sorted((ROOT / "src").glob("**/*.py"))
        for line in path.read_text().splitlines()
        if re.search(r"(?<!class )\bPlace\(", line)
    ]
    assert makers == [
        "base.py: return Place(plugin.source.path)",
        'base.py: return Place(tree + "/" + plugin.name)',
    ]


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("origin", HOSTS)
def test_only_the_origin_host_keeps_the_authored_directory(
    origin: str, target: str, tmp_path: Path
) -> None:
    source = local(tmp_path, origin, AUTHORED[origin])
    place = AUTHORED[origin] if origin == target else CONVENTIONAL[target]
    assert decide_place(HOSTS[target].convention, source, source.plugins[0]) == Place(place)
    files = HOSTS[target].project(source, tmp_path).files
    host_files = LAYOUTS[target].files("tools")
    assert {path for path in files if not path.startswith(place + "/")} <= set(host_files)
    assert place + "/notes.md" in files
    [locked] = json.loads(files[LAYOUTS[target].lock_path("tools")].data)["plugins"]
    assert locked["path"] == place


@pytest.mark.parametrize("host", HOSTS)
def test_a_native_tree_with_an_authored_directory_is_in_normal_form(
    host: str, tmp_path: Path
) -> None:
    projection = HOSTS[host].project(local(tmp_path / "ir", host, AUTHORED[host]), tmp_path / "ir")
    publish(projection.files, tmp_path / "native")
    checked = check(HOSTS[host], tmp_path / "native")
    assert [plugin.source for plugin in checked.market.plugins] == [LocalSource(AUTHORED[host])]
    assert not [f for f in checked.findings if f.code is not Code.REFERENCE_ONLY]


@pytest.mark.parametrize("host", ["amp", "pi"])
def test_a_catalog_that_cannot_name_the_directory_gets_the_conventional_one(
    host: str, tmp_path: Path
) -> None:
    """Only an IR file can hold such a path: ingest puts every path below the host's tree."""
    projection = HOSTS[host].project(local(tmp_path, host, "packages/kit"), tmp_path)
    assert CONVENTIONAL[host] + "/notes.md" in projection.files
    tree = CONVENTIONAL[host].rpartition("/")[0]
    assert [(f.plugin, f.code, f.detail) for f in projection.findings if "path" in f.subject] == [
        (
            "kit",
            Code.DERIVED,
            f"The catalog names only directories below {tree}, so the plugin moved from "
            f"packages/kit to {CONVENTIONAL[host]}",
        )
    ]


@pytest.mark.parametrize("path", ["plugins/solo", "plugins/solo/kit", "plugins"])
def test_an_authored_directory_that_a_conventional_one_needs_is_rejected(
    path: str, tmp_path: Path
) -> None:
    """A composed plugin has no authored directory, so it goes to `plugins/solo`."""
    composed = Plugin(
        "solo",
        ComposedSource(),
        components=(Instruction("notes", "notes.md", path + "/notes.md"),),
    )
    source = local(tmp_path, "claude", path)
    both = Marketplace("claude", "tools", (*source.plugins, composed))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["claude"].project(both, tmp_path)
    assert outcome.value.code == "OUTPUT_CONFLICT"
    assert "plugins/solo" in outcome.value.message
    files = HOSTS["codex"].project(both, tmp_path).files
    assert {".agents/plugins/kit/notes.md", ".agents/plugins/solo/notes.md"} <= files.keys()


@pytest.mark.parametrize(
    ("plugin_root", "path", "source"),
    [
        (None, "packages/kit", "./packages/kit"),
        (None, ".github/plugin/kit", "./.github/plugin/kit"),
        ("./packages/", "packages/deep/kit", "deep/kit"),
        ("packages", "packages-old/kit", "./packages-old/kit"),
        (".", "packages/kit", "./packages/kit"),
    ],
)
def test_copilot_keeps_the_plugin_root_that_the_author_chose(
    plugin_root: str | None, path: str, source: str, tmp_path: Path
) -> None:
    metadata: JsonObject = {} if plugin_root is None else {"pluginRoot": plugin_root}
    extras: JsonObject = {"metadata": metadata} if metadata else {"version": 2}
    copilot = HOSTS["copilot"]
    market = local(tmp_path, "copilot", path, {"copilot": {"marketplace": extras}})
    files = copilot.project(market, tmp_path).files
    catalog = json.loads(files[LAYOUTS["copilot"].catalog].data)
    assert catalog.get("metadata", {}) == metadata
    assert catalog["plugins"][0]["source"] == source
    publish(files, tmp_path / "native")
    assert check(copilot, tmp_path / "native").market.plugins[0].source == LocalSource(path)


@pytest.mark.parametrize(
    ("case", "target"),
    [(case, target) for case in CASES for target in case_spec(case)[1]],
    ids=lambda value: value if isinstance(value, str) else value.name,
)
def test_every_projected_file_is_a_host_file_or_in_a_decided_place(case: Path, target: str) -> None:
    source = market(case)
    places = [
        decide_place(HOSTS[target].convention, source, plugin).path + "/"
        for plugin in source.plugins
        if not isinstance(plugin.source, RemoteSource)
    ]
    files = HOSTS[target].project(source, case / "input").files
    outside = {path for path in files if not path.startswith(tuple(places))}
    assert outside <= set(LAYOUTS[target].files(source.name))


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_a_tree_with_an_authored_directory_comes_back_byte_for_byte(
    host: str, tmp_path: Path
) -> None:
    """The manifests of these cases have the format that xchg writes, so all bytes compare."""
    root = ROOT / f"conformance/cases/{host}-authored-directory/input"
    assert not check(HOSTS[host], root).findings
    source = HOSTS[host].ingest(root)
    publish(HOSTS[host].project(source, root).files, tmp_path / "out")
    output = tree(tmp_path / "out")
    del output[LAYOUTS[host].lock_path(source.name)]
    assert output == tree(root)


@pytest.mark.parametrize("target", ["claude", "copilot"])
def test_another_host_gets_the_same_plugin_in_its_conventional_directory(
    target: str, tmp_path: Path
) -> None:
    """The authored directory reaches nothing in the output, and the IR differs only in it.

    Copilot has no display name, so there the IR differs in that too.
    """
    root = ROOT / "conformance/cases/codex-authored-directory/input"
    authored = HOSTS["codex"].ingest(root)
    [plugin] = authored.plugins
    projection = HOSTS[target].project(authored, root)
    directory = LAYOUTS[target].tree(authored.name) + "/compass"

    [again] = HOSTS[target].ingest(Memory(projection.files)).plugins
    assert again.source == LocalSource(directory)
    # Copilot merges hook files into one document, so that component moves inside the plugin.
    kinds = () if target == "claude" else (Hooks, HookBindings)
    bare = [
        replace(
            each,
            source=plugin.source,
            extensions={},
            components=tuple(c for c in each.components if not isinstance(c, kinds)),
        )
        for each in (plugin, again)
    ]
    look = bare[0].presentation
    assert look is not None
    held = look if target == "claude" else replace(look, display_name=None)
    assert replace(bare[0], presentation=held) == bare[1]
    assert len(hook_components(again)) == 1

    _ = shutil.copytree(root / "agent-tools", tmp_path / ".agents/plugins/compass")
    moved = replace(plugin, source=LocalSource(".agents/plugins/compass"))
    conventional = replace(authored, plugins=(moved,))
    assert HOSTS[target].project(conventional, tmp_path) == projection
