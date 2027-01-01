"""The version text of `bin/live --host`, parsed once."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from xchg.jsonvalue import Rejected
from xchglive.cli import main
from xchglive.observation import LiveHost
from xchglive.version import EveryPin, Named, Version, parse_hosts

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "text",
    ["0.180.0", "0.181.0-alpha.9", "0.180.0-alpha.5.1", "1.0.130-23", "1.0.122-1.unstable.r4.gb9"],
)
def test_the_released_forms_of_the_three_packages_are_exact(text: str) -> None:
    assert str(Version(text)) == text


@pytest.mark.parametrize(
    "text",
    [
        *("latest", "^1.0.0", "~1.0.0", ">=1.0.0", "1.x", "1.0", "1", "*", "", "1.0.0 || 2.0.0"),
        *("v1.0.0", "01.0.0", "1.0.0-", "1.0.0-01", "1.0.0-a..b", "1.0.0\n", "1.0.0/../x", "1.0.٣"),
        *("0.180.0-linux-x64", "1.0.0+build"),
    ],
)
def test_a_range_a_tag_or_a_platform_build_is_no_version(text: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = Version(text)
    assert outcome.value.code == "VERSION_NOT_EXACT"


def test_each_named_host_has_its_version() -> None:
    versions = {LiveHost.CODEX: Version("0.181.0"), LiveHost.COPILOT: Version("1.0.130-23")}
    assert parse_hosts(["codex=0.181.0", "copilot=1.0.130-23"]) == Named(versions)
    assert parse_hosts([]) == EveryPin()


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        (["codex=latest"], "VERSION_NOT_EXACT"),
        (["codex"], "VERSION_NOT_EXACT"),
        (["amp=1.0.0"], "HOST_UNKNOWN"),
        (["Codex=1.0.0"], "HOST_UNKNOWN"),
        (["codex=0.180.0", "codex=0.181.0"], "HOST_REPEATED"),
        (["codex=0.180.0", "codex=0.180.0"], "HOST_REPEATED"),
    ],
)
def test_the_command_line_rejects_by_name(
    arguments: list[str], code: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = [part for argument in arguments for part in ("--host", argument)]
    assert main(["--hosts", str(tmp_path), *options]) == 2
    assert f"live: outcome={code} " in capsys.readouterr().err
