"""The one place that decides whether a test rewrites the generated files it compares."""

from __future__ import annotations

import os

import pytest


@pytest.fixture
def update() -> bool:
    """A test that rewrites a generated file asks for this, so `test_goldens.py` can find it."""
    return os.environ.get("XCHG_UPDATE_GOLDENS") == "1"
