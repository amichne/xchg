"""Read a file that the code of a host could have put there."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class Contents:
    data: bytes


@dataclass(frozen=True, slots=True)
class NotAFile:
    """It is a symbolic link, a directory, a pipe, or a device."""


@dataclass(frozen=True, slots=True)
class TooLarge:
    """It has more bytes than the reader allows."""


def read_file(path: Path, most: int) -> Contents | NotAFile | TooLarge:
    """Never wait for a pipe, and never hold more than `most` bytes. Only the last part may be no link."""
    if path.is_symlink():
        return NotAFile()
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        return NotAFile()
    with os.fdopen(descriptor, "rb") as file:
        data = file.read(most + 1)
    return TooLarge() if len(data) > most else Contents(data)
