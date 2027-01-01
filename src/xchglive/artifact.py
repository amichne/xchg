"""Which files a host consists of, as digests of what the install put on this disk."""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, override

from xchg.jsonvalue import Rejected, load, obj, text

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from xchg.jsonvalue import JsonObject
    from xchglive.driver import Driver
    from xchglive.install import Release

_LOCK = ".package-lock.json"
"""npm writes it into `node_modules`. It lists what is installed there, and only that."""
_HEX = re.compile(r"[0-9a-f]{64}")


class Algorithm(StrEnum):
    """Each algorithm of an npm integrity value that proves a package. SHA-1 does not."""

    SHA256 = "sha256"
    SHA384 = "sha384"
    SHA512 = "sha512"

    @property
    def size(self) -> int:
        """The length of a digest in bytes."""
        match self:
            case Algorithm.SHA256:
                return 32
            case Algorithm.SHA384:
                return 48
            case Algorithm.SHA512:
                return 64


@dataclass(frozen=True, slots=True)
class Integrity:
    """The digest of a package's archive, which npm checked when it unpacked the archive."""

    algorithm: Algorithm
    digest: bytes

    def __post_init__(self) -> None:
        if len(self.digest) != self.algorithm.size:
            raise Rejected("INVALID_DIGEST", f"A {self.algorithm} digest has another length")

    @classmethod
    def parse(cls, value: str) -> Integrity:
        name, _, digest = value.partition("-")
        if name not in set(Algorithm):
            raise Rejected("INVALID_DIGEST", f"{value!r} names none of {', '.join(Algorithm)}")
        try:
            found = cls(Algorithm(name), base64.b64decode(digest, validate=True))
        except binascii.Error as error:
            raise Rejected("INVALID_DIGEST", f"{value!r} is not base64") from error
        if str(found) != value:
            raise Rejected("INVALID_DIGEST", f"{value!r} is not the usual form of its digest")
        return found

    @override
    def __str__(self) -> str:
        return f"{self.algorithm}-{base64.b64encode(self.digest).decode()}"


@dataclass(frozen=True, slots=True)
class NoIntegrity:
    """npm installed the package and recorded no integrity value, so nothing identifies it."""


@dataclass(frozen=True, slots=True)
class FileDigest:
    """The SHA-256 of the content of one file."""

    digest: str

    def __post_init__(self) -> None:
        if not _HEX.fullmatch(self.digest):
            raise Rejected("INVALID_DIGEST", f"{self.digest!r} is not 64 lowercase hex digits")

    @classmethod
    def of(cls, path: Path) -> FileDigest:
        with path.open("rb") as file:
            return cls(hashlib.file_digest(file, "sha256").hexdigest())

    @classmethod
    def parse(cls, value: str) -> FileDigest:
        name, _, digest = value.partition(":")
        if name != "sha256":
            raise Rejected("INVALID_DIGEST", f"{value!r} does not start with sha256:")
        return cls(digest)

    @override
    def __str__(self) -> str:
        return f"sha256:{self.digest}"


@dataclass(frozen=True, slots=True)
class Package:
    name: str
    """Its place below `node_modules`, which is the name that the host's package gives it."""
    integrity: Integrity | NoIntegrity


@dataclass(frozen=True, slots=True)
class Executable:
    path: str
    """Below `node_modules`, without a symbolic link."""
    digest: FileDigest


@dataclass(frozen=True, slots=True)
class Identified:
    packages: tuple[Package, ...]
    executables: tuple[Executable, ...]

    def __post_init__(self) -> None:
        if not self.packages or not self.executables:
            raise Rejected("INVALID_ARTIFACT", "A host has a package and an executable file")

    @property
    def digests(self) -> frozenset[Integrity | NoIntegrity | FileDigest]:
        return frozenset(
            [*(p.integrity for p in self.packages), *(e.digest for e in self.executables)]
        )


class Gap(StrEnum):
    """Why nothing identifies what is installed."""

    LOCK_UNREADABLE = "LOCK_UNREADABLE"
    """npm's own list of the installed packages is absent, or has another shape."""
    PACKAGE_MISSING = "PACKAGE_MISSING"
    """That list does not hold a package that the host needs."""
    EXECUTABLE_MISSING = "EXECUTABLE_MISSING"
    """A file that the driver or the host's launcher starts is not in the install."""


@dataclass(frozen=True, slots=True)
class Unidentified:
    gap: Gap


type Artifact = Identified | Unidentified


class _Unknown(Exception):  # noqa: N818 - it carries a gap and never leaves `read_artifact`.
    def __init__(self, gap: Gap) -> None:
        super().__init__(gap)
        self.gap = gap


def same_files(left: Artifact, right: Artifact) -> bool:
    """Whether the digest sets are equal. A digest that is not there is equal to no other one."""
    match left, right:
        case Identified(), Identified():
            return left.digests == right.digests and NoIntegrity() not in left.digests
        case (Unidentified(), _) | (_, Unidentified()):
            return False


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
        document = load((release.modules / _LOCK).read_bytes(), _LOCK)
        entries = obj(obj(document, _LOCK).get("packages"), _LOCK)
        for place in sorted(_needed(entries, f"node_modules/{release.pin.package}")):
            value = obj(entries[place], place).get("integrity")
            integrity = (
                NoIntegrity() if value is None else Integrity.parse(text(value, f"{place} digest"))
            )
            yield Package(place.removeprefix("node_modules/"), integrity)
    except (OSError, Rejected) as error:
        raise _Unknown(Gap.LOCK_UNREADABLE) from error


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
    modules = release.modules.resolve()
    groups = ([release.binary(driver.host)], *(list(modules.glob(p)) for p in driver.natives))
    for group in groups:
        files = sorted({path.resolve() for path in group if path.is_file()})
        if not files or not all(file.is_relative_to(modules) for file in files):
            raise _Unknown(Gap.EXECUTABLE_MISSING)
        for file in files:
            yield Executable(file.relative_to(modules).as_posix(), FileDigest.of(file))
