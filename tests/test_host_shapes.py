"""`xchg` is the author of each shape that it shares with `xchglive`, and never imports it."""

from __future__ import annotations

import ast
from importlib import import_module
from inspect import getmembers, isclass

from support import ROOT

from xchg import hostrecord


def _enums(name: str) -> dict[str, frozenset[str]]:
    """The members of each enum that a module defines itself."""
    return {
        each: frozenset(kind.__members__)
        for each, kind in getmembers(import_module(name), isclass)
        if kind.__module__ == name and hasattr(kind, "__members__")
    }


def test_no_closed_set_of_the_record_is_written_twice() -> None:
    owned = set(_enums(hostrecord.__name__).values())
    assert len(owned) == 6
    for path in (ROOT / "src/xchglive").glob("*.py"):
        for name, members in _enums(f"xchglive.{path.stem}").items():
            assert members not in owned, f"{path.name}: {name}"


def test_xchg_does_not_import_the_code_that_starts_hosts() -> None:
    for path in (ROOT / "src/xchg").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_bytes())):
            match node:
                case ast.Import(names):
                    found = [alias.name for alias in names]
                case ast.ImportFrom(module=str() as module):
                    found = [module]
                case _:
                    continue
            assert not any(name.split(".")[0] == "xchglive" for name in found), path.name
