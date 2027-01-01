"""The digests of an install, from a directory that looks like the one that npm writes."""

from __future__ import annotations

import base64
import hashlib
from typing import TYPE_CHECKING

import pytest

from xchg.jsonvalue import JsonObject, Rejected, dumps
from xchglive.artifact import (
    Algorithm,
    Executable,
    FileDigest,
    Gap,
    Identified,
    Integrity,
    NoIntegrity,
    Package,
    Unidentified,
    read_artifact,
    same_files,
)
from xchglive.hosts import driver_of
from xchglive.install import Pin, Release
from xchglive.observation import LiveHost
from xchglive.version import Version

if TYPE_CHECKING:
    from pathlib import Path

NATIVE = {
    LiveHost.CLAUDE: [],
    LiveHost.CODEX: ["@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/bin/codex"],
    LiveHost.COPILOT: ["@github/copilot-linux-x64/copilot"],
}


def sri(name: str) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(name.encode()).digest()).decode()


def entry(name: str, **more: JsonObject) -> JsonObject:
    return {"version": "1.0.0", "integrity": sri(name), **more}


PACKAGES: JsonObject = {
    "node_modules/host": entry(
        "host", dependencies={"needed": "^1"}, optionalDependencies={"linux": "1", "windows": "1"}
    ),
    "node_modules/linux": entry("linux"),
    "node_modules/needed": entry("needed at the top"),
    "node_modules/host/node_modules/needed": entry("needed"),
    "node_modules/another-host": entry("another"),
}


def release(root: Path, packages: JsonObject, host: LiveHost = LiveHost.CLAUDE) -> Release:
    modules = root / "node_modules"
    launcher = modules / "host/launcher"
    launcher.parent.mkdir(parents=True)
    _ = launcher.write_text("launcher")
    (modules / ".bin").mkdir()
    (modules / ".bin" / host).symlink_to("../host/launcher")
    for path in NATIVE[host]:
        (modules / path).parent.mkdir(parents=True)
        _ = (modules / path).write_text("native")
    _ = (modules / ".package-lock.json").write_bytes(dumps({"packages": packages}))
    return Release(Pin("host", Version("1.0.0")), root)


def test_the_packages_of_one_host_are_the_ones_it_needs_and_has(tmp_path: Path) -> None:
    """Another platform's package is not installed, and another host's is not this host's."""
    found = read_artifact(driver_of(LiveHost.CLAUDE), release(tmp_path, PACKAGES))
    assert isinstance(found, Identified)
    assert found.packages == (
        Package("host", Integrity.parse(sri("host"))),
        Package("host/node_modules/needed", Integrity.parse(sri("needed"))),
        Package("linux", Integrity.parse(sri("linux"))),
    )


@pytest.mark.parametrize("host", LiveHost)
def test_the_launcher_and_the_binary_that_it_starts_are_hashed(
    host: LiveHost, tmp_path: Path
) -> None:
    found = read_artifact(driver_of(host), release(tmp_path, PACKAGES, host))
    assert isinstance(found, Identified)
    content = {"host/launcher": b"launcher"} | dict.fromkeys(NATIVE[host], b"native")
    assert found.executables == tuple(
        Executable(path, FileDigest(hashlib.sha256(data).hexdigest()))
        for path, data in content.items()
    )


@pytest.mark.parametrize("host", [LiveHost.CODEX, LiveHost.COPILOT])
def test_a_launcher_without_its_binary_is_a_named_gap(host: LiveHost, tmp_path: Path) -> None:
    there = release(tmp_path, PACKAGES, host)
    (there.modules / NATIVE[host][0]).unlink()
    assert read_artifact(driver_of(host), there) == Unidentified(Gap.EXECUTABLE_MISSING)


@pytest.mark.parametrize(
    ("packages", "gap"),
    [
        ({}, Gap.PACKAGE_MISSING),
        ({"node_modules/host": entry("host", dependencies={"no": "1"})}, Gap.PACKAGE_MISSING),
        ({"node_modules/host": {"integrity": "sha1-AAAA"}}, Gap.LOCK_UNREADABLE),
        ({"node_modules/host": []}, Gap.LOCK_UNREADABLE),
    ],
)
def test_a_list_of_packages_that_proves_nothing_is_a_named_gap(
    packages: JsonObject, gap: Gap, tmp_path: Path
) -> None:
    there = release(tmp_path, packages)
    assert read_artifact(driver_of(LiveHost.CLAUDE), there) == Unidentified(gap)


def test_an_install_without_npms_list_is_a_named_gap(tmp_path: Path) -> None:
    there = release(tmp_path, PACKAGES)
    (there.modules / ".package-lock.json").unlink()
    found = read_artifact(driver_of(LiveHost.CLAUDE), there)
    assert found == Unidentified(Gap.LOCK_UNREADABLE)


def test_a_package_without_an_integrity_value_says_so(tmp_path: Path) -> None:
    there = release(tmp_path, {"node_modules/host": {"version": "1.0.0"}})
    found = read_artifact(driver_of(LiveHost.CLAUDE), there)
    assert isinstance(found, Identified)
    assert found.packages == (Package("host", NoIntegrity()),)


@pytest.mark.parametrize(
    "value", ["", "sha512-", "sha512-!", "md5-AAAA", "sha256-AAAA", f"{sri('a')} {sri('b')}"]
)
def test_text_that_is_no_integrity_value_rejects(value: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = Integrity.parse(value)
    assert outcome.value.code == "INVALID_DIGEST"


@pytest.mark.parametrize("value", ["a" * 64, "sha256:", "sha256:" + "A" * 64, "sha512:" + "a" * 64])
def test_text_that_is_no_file_digest_rejects(value: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = FileDigest.parse(value)
    assert outcome.value.code == "INVALID_DIGEST"


def files(*content: str, integrity: Integrity | None = None) -> Identified:
    return Identified(
        (Package("host", integrity or Integrity(Algorithm.SHA256, b"1" * 32)),),
        tuple(Executable(c, FileDigest(hashlib.sha256(c.encode()).hexdigest())) for c in content),
    )


def test_the_same_files_are_the_same_digests() -> None:
    assert same_files(files("a", "b"), files("b", "a"))
    assert not same_files(files("a", "b"), files("a"))
    assert not same_files(files("a"), files("a", "b"))
    other = Integrity(Algorithm.SHA256, b"2" * 32)
    assert not same_files(files("a"), files("a", integrity=other))


def test_an_unknown_digest_proves_no_sameness() -> None:
    unknown = Identified((Package("host", NoIntegrity()),), files("a").executables)
    gap = Unidentified(Gap.LOCK_UNREADABLE)
    assert not same_files(unknown, unknown)
    assert not same_files(gap, gap)
    assert not same_files(files("a"), gap)
