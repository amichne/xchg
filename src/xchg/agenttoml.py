"""The agent file of Codex: a TOML document with a name, a description, and instructions.

It can also have a table that turns the app connectors off.

Codex registers no agent from a plugin, so a projection writes this file for an installer to put
in place. No other module writes TOML.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from xchg.ir import Apps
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


def document(name: str, description: str, instructions: Instructions, apps: Apps) -> bytes:
    """The whole file. Codex refuses one with another key, or with a blank value."""
    fields = (
        ("name", name),
        ("description", description),
        ("developer_instructions", instructions.text),
    )
    for key, value in fields:
        if not value.strip():
            raise Rejected("INVALID_SHAPE", f"an agent file of Codex needs a text for {key!r}")
    stated = "".join(f"{key} = {string(value)}\n" for key, value in fields)
    return (stated + _features(apps)).encode()


def _features(apps: Apps) -> str:
    """The table that Codex documents for a custom agent with fewer capabilities."""
    match apps:
        case Apps.HOST_DEFAULT:
            return ""
        case Apps.OFF:
            return "\n[features]\napps = false\n"


def string(text: str) -> str:
    """A basic string of TOML on one line, which a TOML reader reads as exactly this text.

    Each escape of a JSON string is one of TOML too. But TOML refuses a plain U+007F, which JSON
    allows, and a surrogate pair, so a character outside ASCII stands as it is.
    """
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")
