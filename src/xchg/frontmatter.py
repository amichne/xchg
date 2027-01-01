"""Where the YAML frontmatter of a Markdown file starts and ends.

`split` is the only code that finds it. A caller decides what an unclear start or end means for
the key that it reads.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from xchg import blockyaml

DELIMITER = "---"
_NEAR_DELIMITER = re.compile(r"[\ufeff\s]*---(?:[ \t].*)?\r?(?:\n|\Z)")


@dataclass(frozen=True, slots=True)
class Framed:
    """The first line is the opening delimiter, and `end` is the line of the closing one."""

    lines: list[str]
    end: int

    @property
    def inner(self) -> list[str]:
        """The document up to the closing delimiter, with the opening one as an empty line.

        So the number of a line here is its number in the file.
        """
        return ["", *self.lines[1 : self.end]]


@dataclass(frozen=True, slots=True)
class Unframed:
    """The file has no frontmatter."""

    lines: list[str]


@dataclass(frozen=True, slots=True)
class Unclear:
    """The file starts almost like frontmatter, or the frontmatter does not end."""

    reason: str


type Frame = Framed | Unframed | Unclear


def split(text: str) -> Frame:
    lines = blockyaml.split(text)
    if not lines or blockyaml.bare(lines[0]) != DELIMITER:
        if _NEAR_DELIMITER.match(text):
            return Unclear("frontmatter must start with a plain '---' first line")
        return Unframed(lines)
    end = next((i for i, line in enumerate(lines) if i and blockyaml.bare(line) == DELIMITER), 0)
    return Framed(lines, end) if end else Unclear("the frontmatter has no closing '---' line")
