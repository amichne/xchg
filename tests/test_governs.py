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
from xchg.ir import ComposedSource, Invocation, LocalSource, Marketplace, Plugin, Skill
from xchg.jsonvalue import Rejected, array, dumps, load, obj, text
from xchg.normal import check
from xchg.paths import File, Memory
from xchg.publish import publish

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from xchg.findings import Finding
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


UNAPPLIED = [("UNSUPPORTED", "skills/context")]
"""The one policy in the `*-governs` cases that Codex cannot apply."""


def outcomes(findings: Iterable[Finding]) -> list[tuple[str, str]]:
    return [(finding.code.value, finding.subject) for finding in findings]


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
def test_a_second_projection_to_the_same_host_repeats_only_what_codex_cannot_apply(
    origin: str, target: str, tmp_path: Path
) -> None:
    source = CASES / f"{origin}-governs/input"
    publish(HOSTS[target].project(HOSTS[origin].ingest(source), source).files, tmp_path / "one")
    again = HOSTS[target].project(HOSTS[target].ingest(tmp_path / "one"), tmp_path / "one")
    publish(again.files, tmp_path / "two")
    assert outcomes(again.findings) == (UNAPPLIED if target == "codex" else [])
    assert tree(tmp_path / "two") == tree(tmp_path / "one")


@pytest.mark.parametrize("origin", ORIGINS)
def test_a_same_host_projection_keeps_the_sidecar_bytes(origin: str) -> None:
    source = CASES / f"{origin}-governs/input"
    projection = HOSTS[origin].project(HOSTS[origin].ingest(source), source)
    sidecars = {p: f.data for p, f in projection.files.items() if p.endswith("skill.json")}
    assert len(sidecars) == 4
    assert sidecars == {p: (source / p).read_bytes() for p in sidecars}


def test_every_codex_tree_reports_the_policy_that_codex_cannot_apply(tmp_path: Path) -> None:
    """A finding says what holds for the target, whoever wrote the tree and however often."""
    codex, source = HOSTS["codex"], CASES / "codex-governs/input"
    projection = codex.project(codex.ingest(source), source)
    publish(projection.files, tmp_path / "out")
    assert outcomes(projection.findings) == UNAPPLIED
    assert outcomes(check(codex, source).findings) == UNAPPLIED
    assert outcomes(check(codex, tmp_path / "out").findings) == UNAPPLIED


@pytest.mark.parametrize("formatted", [True, False])
def test_a_rewritten_sidecar_says_when_its_format_changed(
    tmp_path: Path, *, formatted: bool
) -> None:
    before = sidecar("EXPLICIT_ONLY")
    files = skill(SILENT, dumps(json.loads(before)).decode() if formatted else before)
    for name, file in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_bytes(file.data)
    composed = Skill(
        "deploy", "skills/deploy", "skills/deploy", invocation=Invocation.IMPLICIT, governs=()
    )
    plugin = Plugin("kit", ComposedSource(), version="1.0.0", components=(composed,))
    projection = HOSTS["claude"].project(Marketplace("claude", "tools", (plugin,)), tmp_path)
    detail = "States the skill's facts as the IR does"
    assert [f.detail for f in projection.findings if f.subject.endswith("skill.json")] == [
        detail if formatted else detail + "; the file was also reformatted"
    ]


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


def with_skills_value(host: str, kept: Json, root: Path) -> Path:
    """The `*-governs` tree of a host, whose plugin manifest registers `kept` instead."""
    _ = shutil.copytree(CASES / f"{host}-governs/input", root / "market")
    [plugin] = HOSTS[host].ingest(root / "market").plugins
    assert isinstance(plugin.source, LocalSource)
    [manifest] = [
        path
        for path in (root / "market" / plugin.source.path).rglob("plugin.json")
        if "skills" not in path.parts
    ]
    document = obj(json.loads(manifest.read_bytes()), "manifest")
    _ = manifest.write_text(json.dumps({**document, "skills": kept}))
    return root / "market" / plugin.source.path


@pytest.mark.parametrize(
    "document",
    [
        sidecar("EXPLICIT_ONLY", governs=[PUSH]),
        "{",
        sidecar("EXPLICIT_ONLY", owner="tools"),
        sidecar("MODEL_ONLY"),
    ],
    ids=["valid", "not JSON", "unknown field", "another policy"],
)
@pytest.mark.parametrize("host", ORIGINS)
def test_a_sidecar_under_a_carried_skills_path_is_neither_read_nor_written(
    host: str, document: str, tmp_path: Path
) -> None:
    """Carried means unread, so nothing below the path can reject the tree or change."""
    plugin = with_skills_value(host, ["./abilities/"], tmp_path)
    skill_file, facts_file = (plugin / "abilities/x" / n for n in ("SKILL.md", "skill.json"))
    skill_file.parent.mkdir(parents=True)
    _ = skill_file.write_text(POLICY["EXPLICIT_ONLY"])
    _ = facts_file.write_text(document)
    source = tmp_path / "market"

    checked = check(HOSTS[host], source)
    assert outcomes(checked.findings).count(("REFERENCE_ONLY", f"{host}.manifest.skills")) == 1
    assert not [f for f in checked.findings if "abilities" in f.subject]
    files = HOSTS[host].project(checked.market, source).files
    for path in (skill_file, facts_file):
        assert files[path.relative_to(source).as_posix()].data == path.read_bytes()


@pytest.mark.parametrize(
    "document", [sidecar("EXPLICIT_ONLY", governs=[PUSH]), "{"], ids=["valid", "not JSON"]
)
@pytest.mark.parametrize("host", ORIGINS)
def test_a_sidecar_below_a_skills_string_without_a_direct_skill_is_neither_read_nor_written(
    host: str, document: str, tmp_path: Path
) -> None:
    """Codex and Copilot scan only one level down, and Claude does not scan the string."""
    plugin = with_skills_value(host, "./abilities/", tmp_path)
    nested = plugin / "abilities/group/deploy"
    nested.mkdir(parents=True)
    _ = (nested / "SKILL.md").write_text(POLICY["EXPLICIT_ONLY"])
    _ = (nested / "skill.json").write_text(document)
    source = tmp_path / "market"

    checked = check(HOSTS[host], source)
    assert checked.to_json()["type"] == "CHECKED"
    assert not [f for f in checked.findings if "abilities" in f.subject]
    files = HOSTS[host].project(checked.market, source).files
    for path in (nested / "SKILL.md", nested / "skill.json"):
        assert files[path.relative_to(source).as_posix()].data == path.read_bytes()


def test_claude_still_reads_the_sidecars_that_it_scans_beside_a_carried_value(
    tmp_path: Path,
) -> None:
    """Claude scans `skills` whatever the manifest says; the other hosts scan what it names."""
    for host in ORIGINS:
        plugin = with_skills_value(host, ["./skills/", "./abilities/"], tmp_path / host)
        _ = (plugin / "skills/deploy/skill.json").write_text("{")
        source = tmp_path / host / "market"
        if host != "claude":
            assert check(HOSTS[host], source).market.plugins[0].of(Skill) == ()
            continue
        with pytest.raises(Rejected) as outcome:
            _ = check(HOSTS[host], source)
        assert outcome.value.code == "INVALID_JSON"
        assert "skills/deploy/skill.json" in outcome.value.message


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
    ("line", "stated", "agrees"),
    [
        ("disable-model-invocation: true", "EXPLICIT_ONLY", True),
        ("disable-model-invocation: true", "IMPLICIT", False),
        ("disable-model-invocation: true", "MODEL_ONLY", False),
        ("disable-model-invocation: false", "IMPLICIT", True),
        ("disable-model-invocation: false", "EXPLICIT_ONLY", False),
        ("user-invocable: false", "MODEL_ONLY", True),
        ("user-invocable: false", "IMPLICIT", False),
        ("user-invocable: true", "IMPLICIT", True),
        ("user-invocable: true", "MODEL_ONLY", False),
    ],
)
def test_codex_compares_the_frontmatter_with_a_sidecar(
    line: str, stated: str, *, agrees: bool
) -> None:
    """The frontmatter and the sidecar disagree on Codex exactly as on every other host."""
    explicit = stated == "EXPLICIT_ONLY"
    allow = "policy:\n  allow_implicit_invocation: true\n"
    for openai in (FORBID,) if explicit else (None, allow):
        files = skill(f"---\n{line}\n---\n", sidecar(stated), openai)
        if agrees:
            assert skill_at(files, "skills/deploy", CODEX, "kit").invocation.value == stated
            continue
        outcome = rejection(files, CODEX)
        assert outcome.code == "CONFLICTING_POLICY"
        assert "skills/deploy/SKILL.md" in outcome.message


@pytest.mark.parametrize(
    ("document", "code"),
    [
        ("{", "INVALID_JSON"),
        ('{"type": "\xff"}', "INVALID_JSON"),
        ("[" * 101 + "]" * 101, "NESTING_TOO_DEEP"),
        (sidecar("IMPLICIT", owner="\ud800"), "LONE_SURROGATE"),
        (sidecar("IMPLICIT", schemaVersion=float("inf")), "NON_FINITE_NUMBER"),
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
    files = skill(SILENT, "")
    files["skills/deploy/skill.json"] = File(document.encode("latin-1"), 0o644)
    outcome = rejection(files, HOSTS[host].convention)
    assert outcome.code == code
    assert "kit: skills/deploy/skill.json" in outcome.message


def test_a_directory_named_like_the_sidecar_is_rejected() -> None:
    files = skill(SILENT, "")
    files["skills/deploy/skill.json/notes.md"] = files.pop("skills/deploy/skill.json")
    outcome = rejection(files, CLAUDE)
    assert outcome.code == "INVALID_SHAPE"
    assert outcome.message == "kit: skills/deploy/skill.json is not a file"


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


@pytest.mark.parametrize("wanted", POLICY)
@pytest.mark.parametrize("stated", POLICY)
@pytest.mark.parametrize("openai", [None, FORBID])
@pytest.mark.parametrize("target", HOSTS)
def test_a_projection_leaves_every_policy_file_in_agreement(
    target: str, openai: str | None, stated: str, wanted: str, tmp_path: Path
) -> None:
    """Ingest compares every policy file with the sidecar, so an accepted tree is one that agrees."""
    source = tmp_path / "source"
    for name, file in skill(POLICY[stated], sidecar(stated), openai).items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_bytes(file.data)
    composed = Skill(
        "deploy", "skills/deploy", "skills/deploy", invocation=Invocation(wanted), governs=()
    )
    plugin = Plugin("kit", ComposedSource(), version="1.0.0", components=(composed,))
    projection = HOSTS[target].project(Marketplace(target, "tools", (plugin,)), source)
    projected = HOSTS[target].ingest(Memory(projection.files))
    assert facts(projected) == {"deploy": (wanted, [])}
    details = {f.subject: f.detail for f in projection.findings if "policy as" in f.detail}
    applied = "EXPLICIT_ONLY" if wanted == "EXPLICIT_ONLY" else "IMPLICIT"
    for name, policy in (("SKILL.md", wanted), ("agents/openai.yaml", applied)):
        detail = f"States the skill's invocation policy as {policy}"
        assert details.pop(f"skills/deploy/{name}", detail) == detail
    assert details == {}
    document = next(f.data for p, f in projection.files.items() if p.endswith("SKILL.md")).decode()
    if wanted != "MODEL_ONLY":
        assert "user-invocable: false" not in document
    if wanted != "EXPLICIT_ONLY":
        assert "disable-model-invocation: true" not in document


def test_codex_keeps_its_own_tree_when_no_sidecar_states_the_policy(tmp_path: Path) -> None:
    """Without a sidecar, Codex has nothing to compare the frontmatter with, so it stays."""
    path = tmp_path / "kit/skills/deploy/SKILL.md"
    path.parent.mkdir(parents=True)
    _ = path.write_text(POLICY["EXPLICIT_ONLY"])
    own = Skill("deploy", "skills/deploy", invocation=Invocation.IMPLICIT, governs=())
    plugin = Plugin("kit", LocalSource("kit"), version="1.0.0", components=(own,))
    projection = HOSTS["codex"].project(Marketplace("codex", "tools", (plugin,)), tmp_path)
    assert projection.files[".agents/plugins/kit/skills/deploy/SKILL.md"].data == path.read_bytes()
