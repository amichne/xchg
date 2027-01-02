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


def test_a_value_that_does_not_fit_the_files_names_none_that_was_merged(tmp_path: Path) -> None:
    """No admission covers a plugin with files only, so its value can name a part of them."""
    paths = (DEFAULT, GUARD, OTHER)
    stored: dict[str, Json] = {
        path: json.loads(rendered(HookHost.CLAUDE, stop(f"echo {path}"))) for path in paths
    }
    extensions: JsonObject = {"claude": {"manifest": {"hooks": "./" + GUARD}}}
    components = [Hooks(path, path) for path in paths]
    source = kit(tmp_path, "claude", *components, stored=stored, extensions=extensions)
    projection = project(source, "claude", tmp_path)
    fields = manifest(projection, "claude")
    assert "hooks" not in fields
    assert loaded(HookHost.CLAUDE, files(projection, "claude"), fields) == Counter(
        f"echo {path}" for path in paths
    )
    assert (Code.DROPPED, "claude.manifest.hooks") in {
        (f.code, f.subject) for f in projection.findings
    }
