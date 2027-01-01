"""Which files a host consists of, as digests of what the install put on this disk."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from xchg.hostrecord import (
    Executable,
    FileDigest,
    Gap,
    Identified,
    Integrity,
    NoIntegrity,
    Package,
    Unidentified,
)
from xchg.jsonvalue import Rejected, load, obj, text
from xchglive.foreign import Contents, NotAFile, TooLarge, read_file

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from xchg.hostrecord import Artifact
    from xchg.jsonvalue import JsonObject
    from xchglive.driver import Driver
    from xchglive.install import Release

_LOCK = ".package-lock.json"
"""npm writes it into `node_modules`. It lists what is installed there, and only that."""
_MOST_LOCK_BYTES = 16 * 1024 * 1024
"""The install script of a host can write the file too, and the reader can be outside of its sandbox."""


class _Unknown(Exception):  # noqa: N818 - it carries a gap and never leaves `read_artifact`.
    def __init__(self, gap: Gap) -> None:
        super().__init__(gap)
        self.gap = gap


def digest_of(path: Path) -> FileDigest:
    with path.open("rb") as file:
        return FileDigest(f"sha256:{hashlib.file_digest(file, 'sha256').hexdigest()}")


def read_artifact(driver: Driver, release: Release) -> Artifact:
    """Read the lock and hash the files, without the registry and without a start of the host."""
    try:
        return Identified(
            tuple(_packages(release)),
            tuple(_executables(driver, release)),
        )
    except _Unknown as unknown:
        return Unidentified(unknown.gap)


def _packages(release: Release) -> Iterator[Package]:
    """The host's package and everything installed that it needs, and no other host's package."""
    try:
        document = load(_lock(release.modules / _LOCK), _LOCK)
        entries = obj(obj(document, _LOCK).get("packages"), _LOCK)
        for place in sorted(_needed(entries, f"node_modules/{release.pin.package}")):
            value = obj(entries[place], place).get("integrity")
            integrity = (
                NoIntegrity() if value is None else Integrity(text(value, f"{place} digest"))
            )
            yield Package(place.removeprefix("node_modules/"), integrity)
    except (OSError, Rejected) as error:
        raise _Unknown(Gap.LOCK_UNREADABLE) from error


def _lock(path: Path) -> bytes:
    match read_file(path, _MOST_LOCK_BYTES):
        case Contents(data):
            return data
        case NotAFile() | TooLarge():
            raise _Unknown(Gap.LOCK_UNREADABLE)


def _needed(entries: JsonObject, first: str) -> set[str]:
    """Follow the dependencies. npm leaves out an optional one, such as another platform's."""
    found: set[str] = set()
    if first not in entries:
        raise _Unknown(Gap.PACKAGE_MISSING)
    open_places = [first]
    while open_places:
        place = open_places.pop()
        if place in found:
            continue
        found.add(place)
        entry = obj(entries[place], place)
        required, optional, peers = (
            set(obj(entry.get(kind, {}), f"{place} {kind}"))
            for kind in ("dependencies", "optionalDependencies", "peerDependencies")
        )
        for name in required | optional | peers:
            at = _places(place, name) & entries.keys()
            if at:
                open_places.append(max(at, key=len))
            elif name in required - optional:
                raise _Unknown(Gap.PACKAGE_MISSING)
    return found


def _places(place: str, name: str) -> set[str]:
    """Where Node looks for a package: below the one that needs it, then below each parent."""
    found = {f"node_modules/{name}"}
    while place:
        found.add(f"{place}/node_modules/{name}")
        place = place.rpartition("/node_modules/")[0]
    return found


def _executables(driver: Driver, release: Release) -> Iterator[Executable]:
    try:
        modules = release.modules.resolve()
        groups = ([release.binary(driver.host)], *(list(modules.glob(p)) for p in driver.natives))
        for group in groups:
            files = sorted({path.resolve() for path in group if path.is_file()})
            if not files or not all(file.is_relative_to(modules) for file in files):
                raise _Unknown(Gap.EXECUTABLE_MISSING)
            for file in files:
                yield Executable(file.relative_to(modules).as_posix(), digest_of(file))
    except OSError as error:
        raise _Unknown(Gap.EXECUTABLE_MISSING) from error
