"""Relative-path admission and symlink-free reads beneath a directory or a tree in memory."""

from __future__ import annotations

import stat
import unicodedata
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, override

from xchg.jsonvalue import Rejected, encodable

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


@dataclass(frozen=True, slots=True)
class File:
    data: bytes
    mode: int


@dataclass(frozen=True, slots=True)
class Memory:
    """A complete projected tree that is not on disk, keyed by its safe relative paths."""

    files: Mapping[str, File]

    def below(self, rel: str) -> dict[str, File]:
        """The files below a directory, in the order that a walk of a disk visits them."""
        prefix = rel + "/"
        keys = sorted((k for k in self.files if k.startswith(prefix)), key=lambda k: k.split("/"))
        return {key.removeprefix(prefix): self.files[key] for key in keys}


def utf8(data: bytes, where: str) -> str:
    """The text of a file that xchg must parse or change."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Rejected("NOT_UTF_8", f"{where} is not UTF-8") from error


SKIPPED = ".git"
"""The name that a tree read leaves out at every depth. A submodule has a file in place of the directory."""

type Root = Path | Memory
"""Where an ingest reads a marketplace from."""


def relative(path: str) -> str:
    """Normalize `./a/b/` to `a/b`; reject absolute, parent, empty, and Windows paths."""
    trimmed = path.removeprefix("./").rstrip("/")
    parts = trimmed.split("/")
    if (
        not trimmed
        or path.startswith("/")
        or "\\" in path
        or "\0" in path
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise Rejected("UNSAFE_PATH", f"{path!r} is not a safe relative path")
    return trimmed


@dataclass(frozen=True, slots=True)
class PluginPath:
    """A place in a directory, such as a plugin's, without its spelling. No parts name the root."""

    parts: tuple[str, ...]

    @classmethod
    def of_key(cls, key: str) -> PluginPath:
        """The path of a tree key or a component, which is normalized already."""
        return cls(tuple(key.split("/")))

    @property
    def is_root(self) -> bool:
        return not self.parts

    def within(self, other: PluginPath) -> bool:
        return self.parts[: len(other.parts)] == other.parts

    @override
    def __str__(self) -> str:
        return "/".join(self.parts) or "."


def first_nested[T](
    directories: Iterable[tuple[PluginPath, T]],
) -> tuple[tuple[PluginPath, T], tuple[PluginPath, T]] | None:
    """An outer directory and one that equals it or is inside it, or None.

    Sorted by their parts, every directory below another one follows it directly.
    """
    ordered = sorted(directories, key=lambda directory: directory[0].parts)
    return next(((a, b) for a, b in pairwise(ordered) if b[0].within(a[0])), None)


def plugin_path(spelling: str) -> PluginPath:
    """Normalize any spelling of a path in the plugin; reject one that leads elsewhere.

    The rule is lexical. A tree read rejects symbolic links, so `a/..` is where `a` is.
    """
    if not spelling:
        raise Rejected("UNSAFE_PATH", f"{spelling!r} is empty")
    if spelling.startswith("/"):
        raise Rejected("UNSAFE_PATH", f"{spelling!r} is an absolute path")
    if "\\" in spelling:
        raise Rejected("UNSAFE_PATH", f"{spelling!r} holds a backslash")
    if any(unicodedata.category(character) == "Cc" for character in spelling):
        raise Rejected("UNSAFE_PATH", f"{spelling!r} holds a control character")
    parts: list[str] = []
    for part in spelling.split("/"):
        if part == "..":
            if not parts:
                raise Rejected("UNSAFE_PATH", f"{spelling!r} leaves the plugin directory")
            _ = parts.pop()
        elif part not in {"", "."}:
            parts.append(part)
    return PluginPath(tuple(parts))


def canonical(path: str) -> str:
    """Admit only an already-normalized relative path, as the IR contract requires."""
    if relative(path) != path:
        raise Rejected("UNSAFE_PATH", f"{path!r} is not a normalized relative path")
    return path


def _admit(root: Path, rel: str) -> Path:
    current = root
    for part in rel.split("/"):
        current /= part
        if current.is_symlink():
            raise Rejected("UNSAFE_PATH", f"{rel!r} passes through a symbolic link")
    return current


def read_optional(root: Root, rel: str) -> bytes | None:
    match root:
        case Path():
            return _read_disk(root, rel)
        case Memory():
            file = root.files.get(relative(rel))
            return None if file is None else file.data


def _read_disk(root: Path, rel: str) -> bytes | None:
    path = _admit(root, relative(rel))
    if not path.exists():
        return None
    if not stat.S_ISREG(path.lstat().st_mode):
        raise Rejected("UNSAFE_PATH", f"{rel!r} is not a regular file")
    return path.read_bytes()


def read_required(root: Root, rel: str) -> bytes:
    data = read_optional(root, rel)
    if data is None:
        raise Rejected("MISSING_FILE", f"{rel!r} does not exist")
    return data


def read_entry(root: Path, rel: str) -> dict[str, File]:
    """Read one regular file as `{"": file}`, or every file below a directory."""
    path = _admit(root, relative(rel))
    if not path.exists():
        raise Rejected("MISSING_FILE", f"{rel!r} does not exist")
    mode = path.lstat().st_mode
    if stat.S_ISREG(mode):
        return {"": File(path.read_bytes(), stat.S_IMODE(mode))}
    return read_tree(root, rel)


def holders(root: Root, parent: str, name: str) -> list[str]:
    """The directories directly below `parent` that hold a file called `name`."""
    match root:
        case Path():
            folder = root / parent
            if folder.is_symlink() or not folder.is_dir():
                return []
            return sorted(p.name for p in folder.iterdir() if (p / name).is_file())
        case Memory():
            parts = (key.split("/") for key in root.below(parent))
            return [directory for directory, *rest in parts if rest == [name]]


def read_tree(root: Root, rel: str) -> dict[str, File]:
    """Read every regular file below `rel`, keyed by its path relative to `rel`."""
    match root:
        case Path():
            return _walk_disk(root, rel)
        case Memory():
            files = root.below(relative(rel))
            if not files:
                raise Rejected("MISSING_FILE", f"Plugin directory {rel!r} does not exist")
            return files


def _walk_disk(root: Path, rel: str) -> dict[str, File]:
    base = _admit(root, relative(rel))
    if not base.is_dir():
        raise Rejected("MISSING_FILE", f"Plugin directory {rel!r} does not exist")
    files: dict[str, File] = {}

    def walk(folder: Path) -> None:
        for child in sorted(folder.iterdir()):
            if child.name == SKIPPED:
                continue
            if not encodable(child.name):
                raise Rejected("UNSAFE_PATH", f"{rel!r} contains the non-UTF-8 name {child.name!r}")
            mode = child.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise Rejected("UNSAFE_PATH", f"{rel!r} contains a symbolic link")
            if stat.S_ISDIR(mode):
                walk(child)
            elif stat.S_ISREG(mode):
                files[child.relative_to(base).as_posix()] = File(
                    child.read_bytes(), stat.S_IMODE(mode)
                )
            else:
                raise Rejected("UNSAFE_PATH", f"{rel!r} contains a non-regular file")

    walk(base)
    return files
