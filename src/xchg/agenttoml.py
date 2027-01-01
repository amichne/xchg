"""The agent file of Codex: a TOML document with a name, a description, and instructions.

Codex registers no agent from a plugin, so a projection writes this file for an installer to put
in place. No other module writes TOML.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from xchg.agentfile import Instructions

MARKDOWN = ".md"
TOML = ".toml"


def path(markdown: str, plugin: str) -> str:
    """Where the file of an agent goes: beside its Markdown file, with the other suffix."""
    if not markdown.endswith(MARKDOWN):
        raise Rejected(
            "INVALID_SHAPE",
            f"{plugin}: the path {markdown!r} of an agent does not end with {MARKDOWN!r}",
        )
    return markdown.removesuffix(MARKDOWN) + TOML


def document(name: str, description: str, instructions: Instructions) -> bytes:
    """The whole file. Codex refuses one with another key, or with a blank value."""
    fields = (
        ("name", name),
        ("description", description),
        ("developer_instructions", instructions.text),
    )
    for key, value in fields:
        if not value.strip():
            raise Rejected("INVALID_SHAPE", f"an agent file of Codex needs a text for {key!r}")
    return "".join(f"{key} = {string(value)}\n" for key, value in fields).encode()


def string(text: str) -> str:
    """A basic string of TOML on one line, which a TOML reader reads as exactly this text.

    Each escape of a JSON string is one of TOML too. But TOML refuses a plain U+007F, which JSON
    allows, and a surrogate pair, so a character outside ASCII stands as it is.
    """
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")
