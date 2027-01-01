"""Pkl accepts every lock a projection writes. Pkl and Python reject the same malformed ones."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import pytest
from support import ROOT, pkl_check, without_empty

from xchg import lock
from xchg.ir import LocalSource, Marketplace, Plugin, Provenance, provenance_json
from xchg.jsonvalue import Rejected
from xchg.paths import File, Memory

if TYPE_CHECKING:
    from pathlib import Path

GOLDEN_LOCKS = sorted((ROOT / "conformance/cases").glob("*/expected/*/**/xchg-lock.json"))
VALID = sorted((ROOT / "conformance/lock/valid").glob("*.json"))
INVALID_DIR = ROOT / "conformance/lock/invalid"
EXPECTED: dict[str, str] = json.loads((INVALID_DIR / "expected.json").read_bytes())
LOCK = ".agents/plugins/xchg-lock.json"
SCHEMA_REJECTION = re.compile(r"at xchg\.(Lock|CheckLock|Check|Ir)\b")


def _id(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def test_every_case_projection_has_a_lock() -> None:
    assert len(GOLDEN_LOCKS) == len(list((ROOT / "conformance/cases").glob("*/expected/*/")))


def verify(data: bytes) -> Provenance | None:
    """Verify a lock against the tree of empty files, and the catalog, that the lock itself names."""
    document = json.loads(data)
    tree = {LOCK: File(data, 0o644)}
    for plugin in document["plugins"]:
        for file in plugin["files"]:
            mode = 0o755 if file in plugin["executables"] else 0o644
            tree[f"{plugin['path']}/{file}"] = File(b"", mode)
    plugins = tuple(Plugin(p["name"], LocalSource(p["path"])) for p in document["plugins"])
    market = Marketplace(document["host"], document["marketplace"], plugins)
    return lock.verify(Memory(tree), LOCK, document["host"], market)


@pytest.mark.parametrize("document", VALID, ids=_id)
def test_python_accepts_a_valid_lock(document: Path) -> None:
    data = document.read_bytes()
    stated = verify(data)
    assert (None if stated is None else provenance_json(stated)) == json.loads(data).get(
        "provenance"
    )


@pytest.mark.parametrize("document", [*VALID, *GOLDEN_LOCKS], ids=_id)
def test_pkl_schema_accepts_a_valid_lock_without_changing_it(document: Path) -> None:
    result = pkl_check(document, "CheckLock.pkl")
    assert result.returncode == 0, result.stderr
    assert without_empty(json.loads(result.stdout)) == without_empty(
        json.loads(document.read_bytes())
    )


def test_every_invalid_lock_names_an_expected_code() -> None:
    assert sorted(EXPECTED) == sorted(
        p.name for p in INVALID_DIR.glob("*.json") if p.name != "expected.json"
    )


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_pkl_schema_rejects_invalid_locks(name: str) -> None:
    result = pkl_check(INVALID_DIR / name, "CheckLock.pkl")
    assert result.returncode != 0
    assert SCHEMA_REJECTION.search(result.stderr), result.stderr


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_python_rejects_invalid_locks_with_their_code(name: str) -> None:
    """The tree holds what the catalog names, so only the lock can be at fault."""
    names = ("solo", "twin") if name == "shared-path.json" else ("solo",)
    directories = {plugin: f".agents/plugins/{plugin}" for plugin in names}
    tree = {
        f"{directory}/{file}": File(b"", 0o755)
        for directory in directories.values()
        for file in ("SKILL.md", "a.sh", "b.sh")
    }
    tree[LOCK] = File((INVALID_DIR / name).read_bytes(), 0o644)
    plugins = tuple(Plugin(plugin, LocalSource(path)) for plugin, path in directories.items())
    market = Marketplace("codex", "invalid", plugins)
    with pytest.raises(Rejected) as rejection:
        _ = lock.verify(Memory(tree), LOCK, "codex", market)
    assert rejection.value.code == EXPECTED[name]
