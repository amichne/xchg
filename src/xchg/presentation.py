"""How a plugin looks in the plugin list of a host, apart from its name and description.

No value here changes what a host loads or runs. Each host has a place for some of them, and the
projection reports the others.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from xchg.jsonvalue import Json, JsonObject, Rejected, exact, obj, optional_text, texts

MAX_PROMPTS = 3
"""Codex CLI 0.180.0 shows the first three. It is the only host that shows a prompt."""
_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
FIELDS = frozenset(
    {
        "displayName",
        "category",
        "brandColor",
        "defaultPrompts",
        "privacyPolicy",
        "termsOfService",
    }
)
INTERFACE_TEXTS = {
    "displayName": "displayName",
    "category": "category",
    "privacyPolicy": "privacyPolicyURL",
    "termsOfService": "termsOfServiceURL",
    "brandColor": "brandColor",
}
INTERFACE = {**INTERFACE_TEXTS, "defaultPrompts": "defaultPrompt"}
"""The key in the `interface` of a Codex manifest for each field."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Presentation:
    """At least one value. A plugin that states none has no `Presentation`."""

    display_name: str | None = None
    category: str | None = None
    brand_color: str | None = None
    """`#` and six hexadecimal digits, as its author spells it."""
    default_prompts: tuple[str, ...] = ()
    """What a user can ask first, at most `MAX_PROMPTS` of them."""
    privacy_policy: str | None = None
    terms_of_service: str | None = None

    def __post_init__(self) -> None:
        if not encode(self):
            raise Rejected("INVALID_SHAPE", "presentation must state at least one value")
        if self.brand_color is not None and not is_color(self.brand_color):
            raise Rejected(
                "INVALID_SHAPE", f"presentation.brandColor is {self.brand_color!r}, not '#RRGGBB'"
            )
        if len(self.default_prompts) > MAX_PROMPTS:
            raise Rejected(
                "INVALID_SHAPE", f"presentation.defaultPrompts has more than {MAX_PROMPTS} prompts"
            )


def is_color(value: str) -> bool:
    return _COLOR.fullmatch(value) is not None


def encode(value: Presentation) -> JsonObject:
    """The stated values by the name of their field in the IR document."""
    fields: tuple[tuple[str, Json], ...] = (
        ("displayName", value.display_name),
        ("category", value.category),
        ("brandColor", value.brand_color),
        ("defaultPrompts", list[Json](value.default_prompts) or None),
        ("privacyPolicy", value.privacy_policy),
        ("termsOfService", value.terms_of_service),
    )
    return {key: stated for key, stated in fields if stated is not None}


def in_interface(value: Presentation | None) -> JsonObject:
    """The stated values by their key in the `interface` of a Codex manifest."""
    stated = {} if value is None else encode(value)
    return {key: stated[field] for field, key in INTERFACE.items() if field in stated}


def decode(value: Json, where: str) -> Presentation:
    raw = exact(obj(value, where), set(FIELDS), where)
    return Presentation(
        display_name=optional_text(raw, "displayName", where),
        category=optional_text(raw, "category", where),
        brand_color=optional_text(raw, "brandColor", where),
        default_prompts=texts(raw.get("defaultPrompts", []), where + ".defaultPrompts"),
        privacy_policy=optional_text(raw, "privacyPolicy", where),
        terms_of_service=optional_text(raw, "termsOfService", where),
    )


def labelled(display_name: Json, category: Json) -> Presentation | None:
    """The two values that more than one host has. Another type or empty text is not one."""
    name = display_name if isinstance(display_name, str) and display_name else None
    group = category if isinstance(category, str) and category else None
    if name is None and group is None:
        return None
    return Presentation(display_name=name, category=group)
