"""A Claude catalog whose bundles are on a branch names each one where xchg puts it."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest
from support import ROOT, market, tree

from xchg import ir
from xchg.bundles import Bundles, catalog
from xchg.cli import main
from xchg.hosts import HOSTS
from xchg.ir import LocalSource, RemoteSource
from xchg.jsonvalue import JsonObject, Rejected, array, dumps, load, obj, text
from xchg.normal import check
from xchg.publish import publish

if TYPE_CHECKING:
    from pathlib import Path

CASE = ROOT / "conformance/cases/composed-basic"
AT = Bundles("https://example.com/workshop.git", "harness/claude")
GOLDEN = sorted((ROOT / "conformance/bundles").iterdir())
CATALOG = ".claude-plugin/marketplace.json"
LOCK = ".claude-plugin/xchg-lock.json"


def entries(data: bytes) -> list[JsonObject]:
    plugins = array(obj(load(data, CATALOG), CATALOG)["plugins"], "plugins")
    return [obj(entry, "entry") for entry in plugins]


@pytest.mark.parametrize(
    ("name", "first"),
    [("composed-basic", "./plugins/craft"), ("ir-hook-bindings-beside-file", "./kit")],
)
def test_each_entry_names_the_directory_that_the_projection_gives_its_bundle(
    name: str, first: str
) -> None:
    case = ROOT / "conformance/cases" / name
    source = market(case)
    local = HOSTS["claude"].project(source, case / "input")
    remote = catalog(source, case / "input", AT)
    assert entries(local.files[CATALOG].data)[0]["source"] == first
    assert set(remote.files) == {CATALOG, LOCK}
    assert remote.findings == local.findings
    for before, after in zip(
        entries(local.files[CATALOG].data), entries(remote.files[CATALOG].data), strict=True
    ):
        place = text(before["source"], "source").removeprefix("./")
        assert f"{place}/.claude-plugin/plugin.json" in local.files
        spec = {"source": "git-subdir", "url": AT.url, "path": place, "ref": AT.ref}
        assert after == before | {"source": spec}


def test_the_catalog_is_in_normal_form_and_holds_only_remote_plugins(tmp_path: Path) -> None:
    publish(catalog(market(CASE), CASE / "input", AT).files, tmp_path / "out")
    checked = check(HOSTS["claude"], tmp_path / "out")
    assert all(isinstance(p.source, RemoteSource) for p in checked.market.plugins)


@pytest.mark.parametrize("case", GOLDEN, ids=lambda case: case.name)
def test_the_catalog_matches_its_golden_tree(case: Path, tmp_path: Path, *, update: bool) -> None:
    spec = obj(load((case / "case.json").read_bytes(), "case.json"), "case.json")
    source = ROOT / "conformance/cases" / text(spec["case"], "case")
    at = Bundles(text(spec["url"], "url"), text(spec["ref"], "ref"))
    projection = catalog(market(source), source / "input", at)
    if update:
        shutil.rmtree(case / "expected", ignore_errors=True)
        publish(projection.files, case / "expected")
    publish(projection.files, tmp_path / "out")
    assert tree(tmp_path / "out") == tree(case / "expected")


def test_a_plugin_that_is_remote_already_keeps_its_source() -> None:
    case = ROOT / "conformance/cases/claude-basic"
    source = market(case)
    kinds = {type(plugin.source) for plugin in source.plugins}
    assert kinds == {LocalSource, RemoteSource}
    remote = entries(catalog(source, case / "input", AT).files[CATALOG].data)
    for plugin, entry in zip(source.plugins, remote, strict=True):
        if isinstance(plugin.source, RemoteSource):
            assert entry["source"] == plugin.source.spec


def arguments(tmp_path: Path, target: str, *options: str) -> list[str]:
    document = tmp_path / "market.ir.json"
    _ = document.write_bytes(dumps(ir.encode(market(CASE))))
    out = str(tmp_path / "out")
    paths = ["--ir", str(document), "--source", str(CASE / "input"), "--out", out]
    return ["project", "--to", target, *paths, *options]


def test_the_command_writes_only_the_catalog(
    tmp_path: Path, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    options = ("--bundles-url", AT.url, "--bundles-ref", AT.ref)
    assert main(arguments(tmp_path, "claude", *options)) == 0
    assert obj(load(capsysbinary.readouterr().out, "out"), "out")["files"] == 2
    written = (tmp_path / "out" / CATALOG).read_bytes()
    assert written == catalog(market(CASE), CASE / "input", AT).files[CATALOG].data


@pytest.mark.parametrize(
    ("target", "options", "code"),
    [
        ("codex", ("--bundles-url", AT.url, "--bundles-ref", AT.ref), "UNSUPPORTED_SOURCE"),
        ("claude", ("--bundles-url", AT.url), "MISSING_OPTION"),
        ("claude", ("--bundles-ref", AT.ref), "MISSING_OPTION"),
        ("claude", ("--bundles-url", "", "--bundles-ref", AT.ref), "INVALID_SHAPE"),
        ("claude", ("--bundles-url", AT.url, "--bundles-ref", "\udcff"), "INVALID_SHAPE"),
    ],
)
def test_the_command_refuses_a_place_that_it_cannot_write(
    target: str,
    options: tuple[str, ...],
    code: str,
    tmp_path: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    assert main(arguments(tmp_path, target, *options)) == 1
    assert obj(load(capsysbinary.readouterr().err, "err"), "err")["code"] == code
    assert not (tmp_path / "out").exists()


def test_a_place_names_a_repository_and_a_ref() -> None:
    for url, ref in (("", "main"), ("https://example.com/kit.git", "")):
        with pytest.raises(Rejected):
            _ = Bundles(url, ref)
