"""A directory that means the same place for xchg and for a host that starts elsewhere."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from xchg.jsonvalue import Rejected


@dataclass(frozen=True, slots=True)
class Directory:
    """An absolute path of a directory that exists. A host never gets another path of a tree."""

    path: Path

    def __post_init__(self) -> None:
        if not self.path.is_absolute() or not self.path.is_dir():
            raise Rejected("NO_DIRECTORY", f"{self.path} is not an absolute path of a directory")

    @classmethod
    def parse(cls, value: str) -> Directory:
        """Read a command-line argument, which may be relative to the caller's directory."""
        return cls(Path(value).resolve())
