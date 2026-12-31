"""The `skill.json` sidecar: a skill's facts in one host-neutral encoding."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from xchg import governs
from xchg.ir import Invocation
from xchg.jsonvalue import Rejected, exact, member, obj

if TYPE_CHECKING:
    from xchg.governs import GovernedAction
    from xchg.jsonvalue import Json, JsonObject

TYPE = "SKILL_FACTS"
SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class SkillFacts:
    invocation: Invocation
    governs: tuple[GovernedAction, ...]


def decode(value: Json, where: str) -> SkillFacts:
    raw = exact(obj(value, where), {"type", "schemaVersion", "invocation", "governs"}, where)
    version = raw.get("schemaVersion")
    if raw.get("type") != TYPE or type(version) is not int or version != SCHEMA_VERSION:
        raise Rejected(
            "UNSUPPORTED_SKILL_FACTS", f"{where} is not {TYPE} schemaVersion {SCHEMA_VERSION}"
        )
    return SkillFacts(
        member(Invocation, raw.get("invocation"), where + ".invocation"),
        governs.decode(raw.get("governs"), where + ".governs"),
    )


def encode(facts: SkillFacts) -> JsonObject:
    return {
        "type": TYPE,
        "schemaVersion": SCHEMA_VERSION,
        "invocation": facts.invocation.value,
        "governs": governs.encode(facts.governs),
    }
