"""The one request to the npm registry: the document of a package, or why there is none."""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import quote

from xchg.https import Limits, Request, get, public

if TYPE_CHECKING:
    from xchg.https import Failure, Fetched, Server

HOST = "registry.npmjs.org"
USER_AGENT = "xchg-drift"
LIMITS = Limits(size=64 * 1024 * 1024, wait=30, total=120)


def fetch(package: str) -> Fetched | Failure:
    """Get `https://registry.npmjs.org/<package>`."""
    return get(npm_registry(), asked(package), LIMITS)


def npm_registry() -> Server:
    return public(HOST)


def asked(package: str) -> Request:
    return Request(f"/{quote(package, safe='@/')}", "application/json", USER_AGENT)
