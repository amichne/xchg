"""A projection to the origin registers each hook as often as the origin does."""

from __future__ import annotations

import json
from collections import Counter
from itertools import product
from typing import TYPE_CHECKING

import pytest
from test_project_hook_bindings import (
    GUARD,
    OTHER,
    bound,
    files,
    kit,
    manifest,
    project,
    read,
    refusal,
    rendered,
    stop,
)

from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.ir import HookBindings, Hooks
from xchg.nativehooks import HookHost
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.ir import Component
    from xchg.jsonvalue import Json, JsonObject

DEFAULT = "hooks/hooks.json"
PATHS = [(GUARD,), (DEFAULT,), (DEFAULT, GUARD), (GUARD, OTHER), (DEFAULT, GUARD, OTHER)]
type Shape = tuple[HookHost, tuple[str, ...], tuple[type[Component], ...], JsonObject]


def loaded(host: HookHost, plugin: dict[str, bytes], fields: JsonObject) -> Counter[str]:
    """Each command that the host runs for a hook, once for each time that it loads the file."""
    value = fields.get("hooks", [])
    paths = [
        str(path).removeprefix("./") for path in (value if isinstance(value, list) else [value])
    ]
    match host:
        case HookHost.CLAUDE:
            # Claude loads the default file beside the named ones. Whether a manifest that names it
            # too loads it again is not known, and the same in both trees.
            paths = [DEFAULT, *(path for path in paths if path != DEFAULT)]
        case HookHost.CODEX | HookHost.COPILOT:
            paths = paths or [DEFAULT]
    return Counter(
        binding.command.text
        for path in paths
        if path in plugin
        for binding in read(host, plugin[path])
    )


def kept(host: HookHost, paths: tuple[str, ...]) -> list[JsonObject]:
    """What the IR can keep for the origin when it loads exactly these files."""
    every: list[Json] = [f"./{path}" for path in paths]
    named: list[Json] = [f"./{path}" for path in paths if path != DEFAULT]
    alone: list[JsonObject] = [{"manifest": {"hooks": every[0]}}] if len(paths) == 1 else []
    match host:
        case HookHost.CLAUDE:
            one: list[JsonObject] = [{"manifest": {"hooks": named[0]}}] if len(named) == 1 else []
            lists: list[list[Json]] = [every, named, [*reversed(every)]]
            return [{}, *alone, *one, *({"manifest": {"hooks": value}} for value in lists)]
        case HookHost.CODEX:
            mark: list[JsonObject] = [{"hooks": "DEFAULT"}] if paths == (DEFAULT,) else []
            lists = [every, [*reversed(every)]]
            return [{}, *alone, *mark, *({"manifest": {"hooks": value}} for value in lists)]
        case HookHost.COPILOT:
            mark = [{"hooks": "DEFAULT"}] if paths == (DEFAULT,) else []
            return [{}, *alone, *mark, {"manifest": {"hooks": paths[0]}}]


SHAPES: list[Shape] = [
    (host, paths, kinds, state)
    for host in HookHost
    for paths in PATHS
    if host is not HookHost.COPILOT or len(paths) == 1
    for kinds in product((Hooks, HookBindings), repeat=len(paths))
    for state in kept(host, paths)
]
"""Each mix of files and bindings. Copilot loads the hooks of one component only."""


@pytest.mark.parametrize(("host", "paths", "kinds", "state"), SHAPES)
def test_the_origin_gets_each_hook_as_often_as_it_had_it(
    host: HookHost,
    paths: tuple[str, ...],
    kinds: tuple[type[Component], ...],
    state: JsonObject,
    tmp_path: Path,
) -> None:
    hooks = {path: stop(f"echo {index}") for index, path in enumerate(paths)}
    origin = {path: rendered(host, hook) for path, hook in hooks.items()}
    stored: dict[str, Json] = {
        path: json.loads(origin[path])
        for path, kind in zip(paths, kinds, strict=True)
        if kind is Hooks
    }
    components = [
        Hooks(path, path) if kind is Hooks else bound(path, hooks[path])
        for path, kind in zip(paths, kinds, strict=True)
    ]
    source = kit(tmp_path, host, *components, stored=stored, extensions={host.value: state})
    projection = project(source, host, tmp_path)
    fields = state.get("manifest") or {"hooks": [f"./{path}" for path in paths]}
    assert isinstance(fields, dict)
    had = loaded(host, origin, fields)
    assert had == Counter(f"echo {index}" for index in range(len(paths)))
    assert loaded(host, files(projection, host), manifest(projection, host)) == had


NATIVE = "hooks/native.json"


@pytest.mark.parametrize("state", [{}, {"manifest": {"hooks": "./" + NATIVE}}])
@pytest.mark.parametrize("default", [Hooks, HookBindings])
@pytest.mark.parametrize("second", [Hooks, HookBindings])
def test_claude_gets_a_second_file_back_as_it_was(
    default: type[Component], second: type[Component], state: JsonObject, tmp_path: Path
) -> None:
    hooks = {DEFAULT: (default, stop("echo bound")), NATIVE: (second, stop("echo native"))}
    origin = {path: rendered(HookHost.CLAUDE, hook) for path, (_, hook) in hooks.items()}
    stored = {path: json.loads(origin[path]) for path, (kind, _) in hooks.items() if kind is Hooks}
    components = [
        Hooks(path, path) if kind is Hooks else bound(path, hook)
        for path, (kind, hook) in hooks.items()
    ]
    source = kit(tmp_path, "claude", *components, stored=stored, extensions={"claude": state})
    for path in stored:
        _ = (tmp_path / "plugins/kit" / path).write_bytes(origin[path])
    projection = project(source, "claude", tmp_path)
    written = files(projection, "claude")
    assert {path: written[path] for path in hooks} == origin
    assert manifest(projection, "claude")["hooks"] == "./" + NATIVE
    assert not [f for f in projection.findings if f.subject.startswith(("hooks/", "claude."))]
    again = HOSTS["claude"].ingest(Memory(projection.files))
    assert {hooks.path for hooks in again.plugins[0].of(HookBindings)} == {DEFAULT, NATIVE}
    _ = (tmp_path / "again").mkdir()
    for path, file in projection.files.items():
        place = tmp_path / "again" / path
        place.parent.mkdir(parents=True, exist_ok=True)
        _ = place.write_bytes(file.data)
    assert {
        path: file.data
        for path, file in HOSTS["claude"].project(again, tmp_path / "again").files.items()
    } == {path: file.data for path, file in projection.files.items()}


INLINE: JsonObject = {"Stop": [{"hooks": [{"type": "command", "command": "echo inline"}]}]}
X = "hooks/x.json"
MISFITS: dict[str, tuple[HookHost, tuple[str, ...], Json]] = {
    "claude names a stored file too": (HookHost.CLAUDE, (GUARD,), [f"./{GUARD}", f"./{X}"]),
    "claude names one of three": (HookHost.CLAUDE, (DEFAULT, GUARD, OTHER), f"./{GUARD}"),
    "claude names one of two": (HookHost.CLAUDE, (GUARD, OTHER), f"./{GUARD}"),
    "claude names only a stored file": (HookHost.CLAUDE, (GUARD,), f"./{X}"),
    "claude names no file": (HookHost.CLAUDE, (GUARD,), []),
    "claude has inline hooks": (HookHost.CLAUDE, (GUARD,), INLINE),
    "codex names a stored file too": (HookHost.CODEX, (GUARD,), [f"./{GUARD}", f"./{X}"]),
    "codex names one of two": (HookHost.CODEX, (GUARD, OTHER), [f"./{GUARD}"]),
    "copilot names a stored file": (HookHost.COPILOT, (GUARD,), f"./{X}"),
}
"""The hook files of an IR, and a kept value with which the origin loads other hooks."""


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("why", MISFITS)
def test_a_value_with_which_the_origin_loads_other_files_rejects(
    why: str, target: str, tmp_path: Path
) -> None:
    """Else a hook that the origin runs goes away, or one that it does not run starts."""
    host, paths, value = MISFITS[why]
    stored: dict[str, Json] = {
        path: json.loads(rendered(host, stop(f"echo {path}"))) for path in (*paths, X)
    }
    extensions: JsonObject = {host.value: {"manifest": {"hooks": value}}}
    components = [Hooks(path, path) for path in paths]
    source = kit(tmp_path, host, *components, stored=stored, extensions=extensions)
    assert refusal(source, target, tmp_path).code == "INVALID_EXTENSION"


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("state", [{}, {"manifest": {"hooks": f"./{GUARD}"}}])
def test_a_default_file_of_claude_without_a_component_rejects(
    state: JsonObject, target: str, tmp_path: Path
) -> None:
    """Claude loads it beside each named file, and every other target would leave its hooks out."""
    stored: dict[str, Json] = {
        path: json.loads(rendered(HookHost.CLAUDE, stop(f"echo {path}")))
        for path in (DEFAULT, GUARD)
    }
    extensions: JsonObject = {"claude": state}
    source = kit(tmp_path, "claude", Hooks("g", GUARD), stored=stored, extensions=extensions)
    assert refusal(source, target, tmp_path).code == "STORED_HOOKS"


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("host", HookHost)
def test_a_default_file_beside_no_hook_component_rejects(
    host: HookHost, target: str, tmp_path: Path
) -> None:
    """No manifest names another file then, so the origin loads this one."""
    stored: dict[str, Json] = {DEFAULT: json.loads(rendered(host, stop("echo default")))}
    source = kit(tmp_path, host, stored=stored)
    assert refusal(source, target, tmp_path).code == "STORED_HOOKS"


@pytest.mark.parametrize("target", HOSTS)
def test_a_codex_value_without_a_meaning_rejects_for_every_target(
    target: str, tmp_path: Path
) -> None:
    extensions: JsonObject = {"codex": {"manifest": {"hooks": ["./../own.json"]}}}
    source = kit(tmp_path, "codex", stored={}, extensions=extensions)
    assert refusal(source, target, tmp_path).code == "INVALID_EXTENSION"


REFUSED: list[Json] = [None, [GUARD]]
"""Values with which Claude installs no plugin, so Pi runs no hook of it. Other targets report them."""
LISTS: list[Json] = [
    [f"./{GUARD}"],
    [f"./{DEFAULT}", f"./{GUARD}"],
    [INLINE],
    INLINE,
    [],
    {},
    *REFUSED,
]


@pytest.mark.parametrize("value", LISTS)
@pytest.mark.parametrize("target", HOSTS)
def test_a_value_beside_the_default_file_of_claude_is_kept_or_reported(
    value: Json, target: str, tmp_path: Path
) -> None:
    """An ingest gives this IR, because it does not model a list. No path of xchg replaces it."""
    stored: dict[str, Json] = {
        path: json.loads(rendered(HookHost.CLAUDE, stop(f"echo {path}")))
        for path in (DEFAULT, GUARD)
    }
    extensions: JsonObject = {"claude": {"manifest": {"hooks": value}}}
    source = kit(tmp_path, "claude", Hooks("d", DEFAULT), stored=stored, extensions=extensions)
    if target == "pi" and value in REFUSED:
        assert refusal(source, target, tmp_path).code == "INVALID_EXTENSION"
        return
    projection = project(source, target, tmp_path)
    if target == "claude":
        assert manifest(projection, "claude")["hooks"] == value
    else:
        assert (Code.DROPPED, "claude.manifest.hooks") in {
            (f.code, f.subject) for f in projection.findings
        }


@pytest.mark.parametrize("other", ["hooks", "hooks/hooks.json/notes.json"])
@pytest.mark.parametrize("kind", [Hooks, HookBindings])
def test_the_one_document_cannot_share_a_path_with_a_directory(
    kind: type[Component], other: str, tmp_path: Path
) -> None:
    hooks = {path: stop(f"echo {path}") for path in ("a.json", "b.json")}
    stored: dict[str, Json] = {other: {}}
    if kind is Hooks:
        stored |= {
            path: json.loads(rendered(HookHost.CLAUDE, hook)) for path, hook in hooks.items()
        }
    components = [
        Hooks(path, path) if kind is Hooks else bound(path, hook) for path, hook in hooks.items()
    ]
    source = kit(tmp_path, "claude", *components, stored=stored)
    assert refusal(source, "claude", tmp_path).code == "OUTPUT_CONFLICT"
