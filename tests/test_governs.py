"""The actions a skill governs reach every host through its `skill.json` sidecar."""

from __future__ import annotations

import json
import shutil
from typing import TYPE_CHECKING, override

import pytest
from support import ROOT, tree

from xchg import ir
from xchg.hosts import HOSTS
from xchg.hosts.base import CLAUDE, CODEX, Convention, Projection, skill_at
from xchg.hosts.claude import Claude
from xchg.ir import ComposedSource, Invocation, Marketplace, Plugin, Skill
from xchg.jsonvalue import Rejected, array, load, obj, text
from xchg.normal import check
from xchg.paths import File
from xchg.publish import publish

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject

CASES = ROOT / "conformance/cases"
ORIGINS = ("claude", "codex", "copilot")
KOTLIN: JsonObject = {
    "action": "EDIT",
    "pattern": r"\.kts?$",
    "example": "src/main/kotlin/Order.kt",
}
PUSH: JsonObject = {
    "action": "COMMAND",
    "pattern": r"\bgit\s+push\b",
    "example": "git push -u origin topic",
}
GRADLE: JsonObject = {
    "action": "COMMAND",
    "pattern": r"(?i)^\./gradlew\b",
    "example": "./gradlew build",
}
AGENTS: JsonObject = {"action": "EDIT", "pattern": r"(^|/)AGENTS\.md$", "example": "AGENTS.md"}
FACTS: dict[str, tuple[str, Json]] = {
    "context": ("MODEL_ONLY", [AGENTS]),
    "deploy": ("EXPLICIT_ONLY", [PUSH]),
    "kotlin": ("IMPLICIT", [KOTLIN, GRADLE]),
    "notes": ("IMPLICIT", []),
    "review": ("IMPLICIT", []),
}


def facts(market: Marketplace) -> dict[str, tuple[str, Json]]:
    """Read each skill's facts from the IR document, as another implementation would."""
    result: dict[str, tuple[str, Json]] = {}
    for plugin in array(ir.encode(market)["plugins"], "plugins"):
        for item in array(obj(plugin, "plugin")["components"], "components"):
            skill = obj(item, "component")
            result[text(skill["name"], "name")] = (
                text(skill["invocation"], "invocation"),
                skill.get("governs"),
            )
    return result


@pytest.mark.parametrize("origin", ORIGINS)
def test_ingest_reads_the_governed_actions(origin: str) -> None:
    assert facts(HOSTS[origin].ingest(CASES / f"{origin}-governs/input")) == FACTS


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("origin", ORIGINS)
def test_a_projection_ingests_to_the_same_facts(origin: str, target: str, tmp_path: Path) -> None:
    source = CASES / f"{origin}-governs/input"
    projection = HOSTS[target].project(HOSTS[origin].ingest(source), source)
    publish(projection.files, tmp_path / "out")
    assert facts(HOSTS[target].ingest(tmp_path / "out")) == FACTS


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("origin", ORIGINS)
def test_a_second_projection_to_the_same_host_changes_nothing(
    origin: str, target: str, tmp_path: Path
) -> None:
    source = CASES / f"{origin}-governs/input"
    publish(HOSTS[target].project(HOSTS[origin].ingest(source), source).files, tmp_path / "one")
    again = HOSTS[target].project(HOSTS[target].ingest(tmp_path / "one"), tmp_path / "one")
    publish(again.files, tmp_path / "two")
    assert again.findings == ()
    assert tree(tmp_path / "two") == tree(tmp_path / "one")


@pytest.mark.parametrize("origin", ORIGINS)
def test_a_same_host_projection_keeps_the_sidecar_bytes(origin: str) -> None:
    source = CASES / f"{origin}-governs/input"
    projection = HOSTS[origin].project(HOSTS[origin].ingest(source), source)
    sidecars = {p: f.data for p, f in projection.files.items() if p.endswith("skill.json")}
    assert len(sidecars) == 4
    assert sidecars == {p: (source / p).read_bytes() for p in sidecars}
    assert projection.findings == ()


@pytest.mark.parametrize("target", HOSTS)
def test_the_ir_decides_the_sidecar_of_a_composed_skill(target: str, tmp_path: Path) -> None:
    case = CASES / "composed-governs"
    market = ir.decode(load((case / "market.ir.json").read_bytes(), "market.ir.json"))
    projection = HOSTS[target].project(market, case / "input")
    publish(projection.files, tmp_path / "out")
    assert {f.subject: f.code.value for f in projection.findings if "skill.json" in f.subject} == {
        "skills/deliver/skill.json": "DERIVED",
        "skills/deploy/skill.json": "REWRITTEN",
    }
    assert facts(HOSTS[target].ingest(tmp_path / "out")) == {
        "deliver": ("IMPLICIT", [KOTLIN]),
        "deploy": ("EXPLICIT_ONLY", [PUSH]),
    }


class Forgetful(Claude):
    """A host whose projection loses one sidecar."""

    @override
    def project(self, market: Marketplace, root: Path) -> Projection:
        projection = super().project(market, root)
        lost = ("xchg-lock.json", "skills/deploy/skill.json")
        files = {k: f for k, f in projection.files.items() if not k.endswith(lost)}
        return Projection(files, projection.findings)


def test_check_rejects_a_projection_that_loses_a_governed_action() -> None:
    with pytest.raises(Rejected) as outcome:
        _ = check(Forgetful(), CASES / "claude-governs/input")
    assert outcome.value.code == "NOT_NORMAL"
    assert outcome.value.message.endswith(
        'ir.plugins[0].components[1].governs[0].action: "COMMAND" -> absent'
    )


SILENT = "---\nname: deploy\n---\n"
FORBID = "policy:\n  allow_implicit_invocation: false\n"
POLICY = {
    "IMPLICIT": SILENT,
    "EXPLICIT_ONLY": "---\ndisable-model-invocation: true\n---\n",
    "MODEL_ONLY": "---\nuser-invocable: false\n---\n",
}


def skill(document: str, sidecar: str, openai: str | None = None) -> dict[str, File]:
    files = {"SKILL.md": document, "skill.json": sidecar}
    if openai is not None:
        files["agents/openai.yaml"] = openai
    return {f"skills/deploy/{name}": File(data.encode(), 0o644) for name, data in files.items()}


def sidecar(invocation: str, **changes: Json) -> str:
    document: JsonObject = {
        "type": "SKILL_FACTS",
        "schemaVersion": 1,
        "invocation": invocation,
        "governs": [],
    }
    return json.dumps({**document, **changes})


def rejection(files: dict[str, File], convention: Convention) -> Rejected:
    with pytest.raises(Rejected) as outcome:
        _ = skill_at(files, "skills/deploy", convention, "kit")
    return outcome.value


@pytest.mark.parametrize("stated", POLICY)
@pytest.mark.parametrize("native", POLICY)
def test_a_frontmatter_host_requires_the_same_policy_in_the_sidecar(
    native: str, stated: str
) -> None:
    files = skill(POLICY[native], sidecar(stated))
    if native == stated:
        assert skill_at(files, "skills/deploy", CLAUDE, "kit").invocation.value == native
        return
    outcome = rejection(files, CLAUDE)
    assert outcome.code == "CONFLICTING_POLICY"
    assert outcome.message == (
        "kit: skill 'deploy' has two invocation policies: skills/deploy/skill.json says "
        f"{stated}, but skills/deploy/SKILL.md says {native}"
    )


@pytest.mark.parametrize(
    ("openai", "stated", "conflict"),
    [
        (None, "IMPLICIT", None),
        (None, "MODEL_ONLY", None),
        (None, "EXPLICIT_ONLY", "IMPLICIT"),
        (FORBID, "EXPLICIT_ONLY", None),
        (FORBID, "IMPLICIT", "EXPLICIT_ONLY"),
        (FORBID, "MODEL_ONLY", "EXPLICIT_ONLY"),
    ],
)
def test_codex_cannot_contradict_a_model_only_sidecar(
    openai: str | None, stated: str, conflict: str | None
) -> None:
    files = skill(SILENT, sidecar(stated), openai)
    if conflict is None:
        assert skill_at(files, "skills/deploy", CODEX, "kit").invocation.value == stated
        return
    outcome = rejection(files, CODEX)
    assert outcome.code == "CONFLICTING_POLICY"
    says = "is absent, which means" if openai is None else "says"
    assert outcome.message.endswith(
        f"skill.json says {stated}, but skills/deploy/agents/openai.yaml {says} {conflict}"
    )


@pytest.mark.parametrize(
    ("document", "code"),
    [
        ("{", "INVALID_JSON"),
        ("[]", "INVALID_SHAPE"),
        (sidecar("IMPLICIT", owner="tools"), "UNKNOWN_FIELD"),
        (sidecar("IMPLICIT", schemaVersion=2), "UNSUPPORTED_SKILL_FACTS"),
        (sidecar("IMPLICIT", governs=[{**KOTLIN, "action": "READ"}]), "INVALID_SHAPE"),
        (sidecar("IMPLICIT", governs=[{**KOTLIN, "pattern": "(?=x)y"}]), "INVALID_PATTERN"),
        (sidecar("IMPLICIT", governs=[{**KOTLIN, "example": "a.md"}]), "EXAMPLE_MISMATCH"),
    ],
)
@pytest.mark.parametrize("host", HOSTS)
def test_a_malformed_sidecar_is_rejected_by_name(host: str, document: str, code: str) -> None:
    outcome = rejection(skill(SILENT, document), HOSTS[host].convention)
    assert outcome.code == code
    assert "kit: skills/deploy/skill.json" in outcome.message


@pytest.mark.parametrize(
    ("document", "code"),
    [
        ("{", "INVALID_JSON"),
        (sidecar("EXPLICIT_ONLY", governs=[{**KOTLIN, "pattern": "(?=x)y"}]), "INVALID_PATTERN"),
        (sidecar("IMPLICIT"), "CONFLICTING_POLICY"),
    ],
)
def test_a_bad_sidecar_stops_only_a_target_that_would_register_the_skill(
    document: str, code: str, tmp_path: Path
) -> None:
    source = tmp_path / "market"
    _ = shutil.copytree(CASES / "amp-unregistered-sidecar/input", source)
    path = "skills/legacy/skill.json"
    _ = (source / ".amp/plugins/release-kit" / path).write_text(document)
    market = HOSTS["amp"].ingest(source)
    for target in ("claude", "codex", "copilot"):
        with pytest.raises(Rejected) as outcome:
            _ = HOSTS[target].project(market, source)
        assert outcome.value.code == code, target
        assert path in outcome.value.message
    for target in ("amp", "pi"):
        projection = HOSTS[target].project(market, source)
        assert not [f for f in projection.findings if "legacy" in f.subject], target


def test_a_composed_model_only_skill_reports_what_codex_cannot_apply(tmp_path: Path) -> None:
    source = tmp_path / "source/deploy"
    source.mkdir(parents=True)
    _ = (source / "SKILL.md").write_text(POLICY["MODEL_ONLY"])
    _ = (source / "skill.json").write_text(sidecar("MODEL_ONLY"))
    composed = Skill(
        "deploy", "skills/deploy", "source/deploy", invocation=Invocation.MODEL_ONLY, governs=()
    )
    plugin = Plugin("kit", ComposedSource(), version="1.0.0", components=(composed,))
    projection = HOSTS["codex"].project(Marketplace("codex", "tools", (plugin,)), tmp_path)
    assert [f.subject for f in projection.findings if f.code.value == "UNSUPPORTED"] == [
        "skills/deploy"
    ]
