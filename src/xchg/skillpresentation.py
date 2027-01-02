"""How a skill looks in the list of a host, apart from its name and description.

No value here changes who can start a skill or what it does. Codex is the only host that shows
them, and the projection to each other host reports them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from xchg.jsonvalue import Json, JsonObject, Rejected, exact, obj, optional_text

_SPACES = r"\t-\r \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"
_SPACE = re.compile(f"[{_SPACES}]+")
_WORD = rf"[^{_SPACES}\u0000-\u001f\u007f-\u009f\ufffe\uffff]+"
"""Text without white space, a control character, or a character that YAML refuses."""
_LINE = re.compile(rf"{_WORD}(?: {_WORD})*")
MOST = {"displayName": 64, "shortDescription": 1024, "defaultPrompt": 1024}
"""The characters of each value. Codex CLI 0.180.0 shows no value that is longer."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillPresentation:
    """At least one value. A skill that states none has no `SkillPresentation`."""

    display_name: str | None = None
    short_description: str | None = None
    default_prompt: str | None = None
    """What a user can send to start the skill."""

    def __post_init__(self) -> None:
        stated = encode(self)
        if not stated:
            raise Rejected("INVALID_SHAPE", "presentation of a skill must state at least one value")
        for field, value in stated.items():
            if not is_shown(field, value):
                raise Rejected(
                    "INVALID_SHAPE",
                    f"presentation.{field} of a skill must be one line of at most {MOST[field]} "
                    "characters, with one space between words",
                )


def shown(value: str) -> str:
    """The text as Codex shows it: one space for each run of white space, and none around it."""
    return _SPACE.sub(" ", value).strip(" ")


def is_shown(field: str, value: str) -> bool:
    """Whether Codex shows the text, and shows it unchanged."""
    return len(value) <= MOST[field] and _LINE.fullmatch(value) is not None


def encode(value: SkillPresentation) -> dict[str, str]:
    """The stated values by the name of their field in the IR document."""
    fields = (
        ("displayName", value.display_name),
        ("shortDescription", value.short_description),
        ("defaultPrompt", value.default_prompt),
    )
    return {key: stated for key, stated in fields if stated is not None}


def to_json(value: SkillPresentation) -> JsonObject:
    return dict(encode(value))


def decode(value: Json, where: str) -> SkillPresentation:
    raw = exact(obj(value, where), set(MOST), where)
    return SkillPresentation(
        display_name=optional_text(raw, "displayName", where),
        short_description=optional_text(raw, "shortDescription", where),
        default_prompt=optional_text(raw, "defaultPrompt", where),
    )
