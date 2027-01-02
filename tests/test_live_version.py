"""The version text of `bin/live --host`, parsed once."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from xchg.hostrecord import LiveHost, Version
from xchglive.cli import main
from xchglive.runhost import UnrecordedHost
from xchglive.version import EveryPin, Named, parse_hosts

if TYPE_CHECKING:
    from pathlib import Path


def test_each_named_host_has_its_version() -> None:
    found = parse_hosts(["codex=0.181.0", "copilot=1.0.130-23", "pi=1.12.1"])
    assert found == Named(
        {
            LiveHost.CODEX: Version("0.181.0"),
            LiveHost.COPILOT: Version("1.0.130-23"),
            UnrecordedHost.PI: Version("1.12.1"),
        }
    )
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
