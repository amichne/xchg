"""The `skill.json` sidecar: a skill's facts in one host-neutral encoding.

It travels with the skill to every host, so a program in an installed plugin can read it
without knowing the host. `read` is the only reader.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from xchg import governs
from xchg.invocation import SIDECAR_FILE
from xchg.ir import Invocation
from xchg.jsonvalue import Rejected, exact, load, member, obj

if TYPE_CHECKING:
    from collections.abc import Mapping

    from xchg.governs import GovernedAction
    from xchg.jsonvalue import Json, JsonObject
    from xchg.paths import File

TYPE = "SKILL_FACTS"
SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class SkillFacts:
    invocation: Invocation
    governs: tuple[GovernedAction, ...]


def read(files: Mapping[str, File], path: str, plugin: str) -> SkillFacts | None:
    """The facts in the sidecar of the skill at `path`, or None when it has no sidecar."""
    name = f"{path}/{SIDECAR_FILE}"
    file = files.get(name)
    if file is None:
        if any(key.startswith(name + "/") for key in files):
            raise Rejected("INVALID_SHAPE", f"{plugin}: {name} is not a file")
        return None
    where = f"{plugin}: {name}"
    return decode(load(file.data, where), where)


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
