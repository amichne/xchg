"""What every test gets, and the one place that decides whether a test rewrites generated files."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Never

import pytest

from xchg import hostcheck

if TYPE_CHECKING:
    from xchg.hostrecord import LiveHost


@pytest.fixture
def update() -> bool:
    """A test that rewrites a generated file asks for this, so `test_goldens.py` can find it."""
    return os.environ.get("XCHG_UPDATE_GOLDENS") == "1"


@pytest.fixture(autouse=True)
def no_installed_host(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the file with the scripts for it can ask for an installed version in this process."""

    def refuse(host: LiveHost) -> Never:
        pytest.fail(f"this test would start the installed {host}")

    if request.path.name != "test_installed_host.py":
        monkeypatch.setattr(hostcheck, "installed_version", refuse)
