"""Who may start a skill, and the two native encodings of that policy.

Claude, Copilot, Amp, and Pi read `disable-model-invocation` and `user-invocable` from
the SKILL.md frontmatter. Codex reads `policy.allow_implicit_invocation` from
`agents/openai.yaml`. `read` parses both files once, at ingest. `write` changes them to
state a policy the IR already holds; it never decides one. `confirm` compares the policy
that a skill's host-neutral sidecar states with the one that its host reads.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from xchg import blockyaml
from xchg.blockyaml import Flag, literal, replaced, undecidable
from xchg.ir import Invocation
from xchg.jsonvalue import Rejected
from xchg.paths import File

if TYPE_CHECKING:
    from collections.abc import Mapping

SKILL_FILE = "SKILL.md"
OPENAI_FILE = "agents/openai.yaml"
SIDECAR_FILE = "skill.json"
DISABLE_MODEL = "disable-model-invocation"
USER_INVOCABLE = "user-invocable"
POLICY = "policy"
ALLOW_IMPLICIT = "allow_implicit_invocation"
_DELIMITER = "---"
_NEAR_DELIMITER = re.compile(r"[\ufeff\s]*---(?:[ \t].*)?\r?(?:\n|\Z)")


class Encoding(StrEnum):
    """The file that a host reads the policy from."""

    FRONTMATTER = "FRONTMATTER"
    OPENAI = "OPENAI"


def nearest(encoding: Encoding, wanted: Invocation) -> Invocation:
    """The policy a host will apply when asked for `wanted`."""
    match encoding:
        case Encoding.FRONTMATTER:
            return wanted
        case Encoding.OPENAI:
            return Invocation.IMPLICIT if _model_may_start(wanted) else Invocation.EXPLICIT_ONLY


def _model_may_start(invocation: Invocation) -> bool:
    match invocation:
        case Invocation.IMPLICIT | Invocation.MODEL_ONLY:
            return True
        case Invocation.EXPLICIT_ONLY:
            return False


@dataclass(frozen=True, slots=True)
class _Frontmatter:
    """A SKILL.md document and where its frontmatter states the policy."""

    lines: list[str]
    end: int | None
    """The line of the closing delimiter, or None without frontmatter."""
    disable_model: Flag | None
    user_invocable: Flag | None
    stated: Invocation | None
    """The policy the keys state, or None when they leave model invocation unsaid."""


@dataclass(frozen=True, slots=True)
class _OpenAi:
    """An openai.yaml document and where it states the policy."""

    lines: list[str]
    policy_line: int | None
    indent: str
    allow: Flag | None

    @property
    def implicit(self) -> bool:
        return self.allow is None or self.allow.value


@dataclass(frozen=True, slots=True)
class _Skill:
    skill_path: str
    frontmatter: _Frontmatter
    openai_path: str
    openai: _OpenAi | None


def _parse(files: Mapping[str, File], path: str, plugin: str) -> _Skill:
    skill_path, openai_path = f"{path}/{SKILL_FILE}", f"{path}/{OPENAI_FILE}"
    if skill_path not in files:
        raise Rejected("MISSING_COMPONENT", f"{plugin}: skill {path!r} has no {SKILL_FILE}")
    openai = files.get(openai_path)
    return _Skill(
        skill_path,
        _frontmatter(files[skill_path].data, f"{plugin}: {skill_path}"),
        openai_path,
        None if openai is None else _openai(openai.data, f"{plugin}: {openai_path}"),
    )


def _frontmatter(data: bytes, where: str) -> _Frontmatter:
    text = blockyaml.decode(data, where)
    lines = blockyaml.split(text)
    if not lines or blockyaml.bare(lines[0]) != _DELIMITER:
        if _NEAR_DELIMITER.match(text):
            raise undecidable(where, "frontmatter must start with a plain '---' first line")
        return _Frontmatter(lines, None, None, None, None)
    end = next((i for i, line in enumerate(lines) if i and blockyaml.bare(line) == _DELIMITER), 0)
    if not end:
        raise undecidable(where, "the frontmatter has no closing '---' line")
    found = blockyaml.entries(["", *lines[1:end]], where)
    disable = blockyaml.flag(found, DISABLE_MODEL, where)
    user = blockyaml.flag(found, USER_INVOCABLE, where)
    return _Frontmatter(lines, end, disable, user, _stated(disable, user, where))


def _stated(disable: Flag | None, user: Flag | None, where: str) -> Invocation | None:
    model_off = disable is not None and disable.value
    user_off = user is not None and not user.value
    if model_off and user_off:
        raise Rejected(
            "UNINVOCABLE_SKILL",
            f"{where}: {DISABLE_MODEL} and {USER_INVOCABLE} leave no way to start the skill",
        )
    if model_off:
        return Invocation.EXPLICIT_ONLY
    if user_off:
        return Invocation.MODEL_ONLY
    return None if disable is None else Invocation.IMPLICIT


def _openai(data: bytes, where: str) -> _OpenAi:
    lines = blockyaml.split(blockyaml.decode(data, where))
    policy = blockyaml.only(blockyaml.entries(lines, where), POLICY, where)
    if policy is None:
        return _OpenAi(lines, None, "  ", None)
    block = blockyaml.children(policy, where)
    allow = blockyaml.flag(blockyaml.entries(block, where), ALLOW_IMPLICIT, where)
    first = next(line for line, inner in zip(policy.body, block, strict=True) if inner)
    return _OpenAi(
        lines,
        policy.line,
        blockyaml.indent(first),
        None if allow is None else Flag(policy.line + 1 + allow.line, allow.value),
    )


def read(files: Mapping[str, File], path: str, encoding: Encoding, plugin: str) -> Invocation:
    """The policy that a host with this encoding applies to the skill at `path`.

    A tree that also holds the other encoding must state the same policy there. Codex
    cannot state MODEL_ONLY, so the two files are compared on model invocation alone.
    """
    skill = _parse(files, path, plugin)
    stated, openai = skill.frontmatter.stated, skill.openai
    match encoding:
        case Encoding.FRONTMATTER:
            own = other = Invocation.IMPLICIT if stated is None else stated
        case Encoding.OPENAI:
            allowed = openai is None or openai.implicit
            own = Invocation.IMPLICIT if allowed else Invocation.EXPLICIT_ONLY
            other = own if stated is None else stated
    if openai is not None and openai.implicit != _model_may_start(other):
        raise Rejected(
            "CONFLICTING_POLICY",
            f"{plugin}: skill {path.rsplit('/', 1)[-1]!r} has two invocation policies: "
            f"{skill.skill_path} says {other.value}, but {skill.openai_path} "
            f"{'allows' if openai.implicit else 'forbids'} implicit invocation",
        )
    return own


def confirm(
    files: Mapping[str, File], path: str, encoding: Encoding, stated: Invocation, plugin: str
) -> Invocation:
    """The policy that a sidecar states, when the host's own encoding does not contradict it.

    Codex cannot state MODEL_ONLY. There the sidecar keeps what the host cannot hold.
    """
    native = read(files, path, encoding, plugin)
    if nearest(encoding, stated) is native:
        return stated
    match encoding:
        case Encoding.FRONTMATTER:
            own = f"{path}/{SKILL_FILE}"
        case Encoding.OPENAI:
            own = f"{path}/{OPENAI_FILE}"
    says = "says" if own in files else "is absent, which means"
    raise Rejected(
        "CONFLICTING_POLICY",
        f"{plugin}: skill {path.rsplit('/', 1)[-1]!r} has two invocation policies: "
        f"{path}/{SIDECAR_FILE} says {stated.value}, but {own} {says} {native.value}",
    )


def write(
    files: Mapping[str, File], path: str, encoding: Encoding, wanted: Invocation, plugin: str
) -> dict[str, File]:
    """The skill files that must change so that a host with this encoding reads `wanted`.

    The other encoding changes only when it is present and would contradict the result.
    """
    skill = _parse(files, path, plugin)
    model = _model_may_start(wanted)
    stated, openai = skill.frontmatter.stated, skill.openai
    match encoding:
        case Encoding.FRONTMATTER:
            write_openai = openai is not None
            write_frontmatter = True
        case Encoding.OPENAI:
            write_openai = openai is not None or not model
            write_frontmatter = (
                write_openai and stated is not None and _model_may_start(stated) != model
            )
    changed: dict[str, File] = {}
    if write_frontmatter:
        lines = _with_frontmatter(skill.frontmatter, wanted)
        _change(changed, files, skill.skill_path, lines)
    if write_openai:
        lines = _with_openai(openai or _OpenAi([], None, "  ", None), implicit=model)
        _change(changed, files, skill.openai_path, lines)
    return changed


def _change(
    changed: dict[str, File], files: Mapping[str, File], path: str, lines: list[str]
) -> None:
    before = files.get(path)
    after = File("".join(lines).encode(), 0o644 if before is None else before.mode)
    if after != before:
        changed[path] = after


def _with_frontmatter(document: _Frontmatter, wanted: Invocation) -> list[str]:
    lines = list(document.lines)
    eol = blockyaml.ending(lines)
    added: list[str] = []
    for key, flag, default, value in (
        (DISABLE_MODEL, document.disable_model, False, wanted is Invocation.EXPLICIT_ONLY),
        (USER_INVOCABLE, document.user_invocable, True, wanted is not Invocation.MODEL_ONLY),
    ):
        if flag is None:
            if value != default:
                added.append(f"{key}: {literal(value=value)}{eol}")
        elif flag.value != value:
            lines[flag.line] = "" if value == default else replaced(lines[flag.line], value=value)
    if document.end is not None:
        return [*lines[: document.end], *added, *lines[document.end :]]
    return [_DELIMITER + eol, *added, _DELIMITER + eol, *lines] if added else lines


def _with_openai(document: _OpenAi, *, implicit: bool) -> list[str]:
    if document.implicit == implicit:
        return document.lines
    lines = list(document.lines)
    if document.allow is not None:
        lines[document.allow.line] = replaced(lines[document.allow.line], value=implicit)
        return lines
    eol = blockyaml.ending(lines)
    statement = f"{document.indent}{ALLOW_IMPLICIT}: {literal(value=implicit)}{eol}"
    if document.policy_line is not None:
        lines.insert(document.policy_line + 1, statement)
        return lines
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += eol
    return [*lines, POLICY + ":" + eol, statement]
