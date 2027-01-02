"""Explicit records of everything a projection could not carry unchanged."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xchg.jsonvalue import JsonObject


class Code(StrEnum):
    DERIVED = "DERIVED"
    """A required target field was synthesized, or a skill's sidecar was written from the IR.

    A skill that only the target registers is one: its policy comes from the origin's files.
    So is any other stored file that the target registers because of its location.
    """
    DROPPED = "DROPPED"
    """A value has no slot on the target host and is absent from the output."""
    REFERENCE_ONLY = "REFERENCE_ONLY"
    """A component's files are in the output, but the target host will not register it.

    Codex gets an agent as a file of its own form, which it registers only outside a plugin.

    A manifest's `skills` value that xchg does not model is one too: the same host gets it
    back, and the skills under it are carried unread.
    """
    OMITTED = "OMITTED"
    """A whole plugin is absent because the target cannot express its source."""
    REWRITTEN = "REWRITTEN"
    """A payload file's bytes were changed to follow target conventions.

    A hook that the target file holds, and that can do something else there, is one too. The
    detail names each difference.
    """
    UNSUPPORTED = "UNSUPPORTED"
    """The target cannot apply a component's policy; the nearest policy was written."""
    DUPLICATE_NAME = "DUPLICATE_NAME"
    """Two plugins of one marketplace register a skill, a Pi child profile or a server for Pi under the
    same name."""
    UNREAD = "UNREAD"
    """A value of a registered hook file that xchg does not model.

    The same host gets it back unchanged, and no other host with hook files gets it as a hook.
    """


@dataclass(frozen=True, slots=True, order=True)
class Finding:
    plugin: str
    code: Code
    subject: str
    detail: str

    def to_json(self) -> JsonObject:
        return {
            "plugin": self.plugin,
            "code": self.code.value,
            "subject": self.subject,
            "detail": self.detail,
        }
