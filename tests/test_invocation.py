"""A skill's invocation policy survives projection between hosts, or the loss is a finding."""

from __future__ import annotations

import json
import shutil
from typing import TYPE_CHECKING, override

import pytest
from support import ROOT, tree

from xchg import invocation, ir
from xchg.hosts import HOSTS
from xchg.hosts.base import Projection
from xchg.hosts.claude import Claude
from xchg.invocation import Encoding
from xchg.ir import ComposedSource, Invocation, LocalSource, Marketplace, Plugin, Skill
from xchg.jsonvalue import Rejected, array, dumps, obj, text
from xchg.normal import check
from xchg.paths import File, Memory
from xchg.publish import publish

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject

CASES = ROOT / "conformance/cases"
IMPLICIT, EXPLICIT_ONLY, MODEL_ONLY = "IMPLICIT", "EXPLICIT_ONLY", "MODEL_ONLY"
FRONTMATTER = {
    "context": MODEL_ONLY,
    "deploy": EXPLICIT_ONLY,
    "notes": IMPLICIT,
    "review": IMPLICIT,
}
ORIGINS = {
    "claude": FRONTMATTER,
    "copilot": FRONTMATTER,
    "codex": {
        "deploy": EXPLICIT_ONLY,
        "notes": IMPLICIT,
        "review": IMPLICIT,
        "tag": EXPLICIT_ONLY,
    },
}


def invocations(market: Marketplace) -> dict[str, str]:
    """Read the policies from the IR document, as another implementation would."""
    result: dict[str, str] = {}
    for plugin in array(ir.encode(market)["plugins"], "plugins"):
        for item in array(obj(plugin, "plugin").get("components", []), "components"):
            component = obj(item, "component")
            if component["kind"] == "SKILL":
                name = text(component["name"], "name")
                result[name] = text(component.get("invocation"), name)
    return result


@pytest.mark.parametrize("origin", ORIGINS)
def test_ingest_reads_the_invocation_policy(origin: str) -> None:
    market = HOSTS[origin].ingest(CASES / f"{origin}-invocation/input")
    assert invocations(market) == ORIGINS[origin]


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("origin", ORIGINS)
def test_projection_writes_the_policy_in_the_target_encoding(
    origin: str, target: str, tmp_path: Path
) -> None:
    source = CASES / f"{origin}-invocation/input"
    projection = HOSTS[target].project(HOSTS[origin].ingest(source), source)
    publish(projection.files, tmp_path / "out")
    unsupported = [f.subject for f in projection.findings if f.code.value == "UNSUPPORTED"]
    expected = dict(ORIGINS[origin])
    if target == "codex" and "context" in expected:
        expected["context"] = IMPLICIT
        assert unsupported == ["skills/context"]
    else:
        assert unsupported == []
    assert invocations(HOSTS[target].ingest(tmp_path / "out")) == expected


class Forgetful(Claude):
    """A host whose projection loses a policy, as a defect in a new per-kind fact would."""

    @override
    def project(self, market: Marketplace, root: Path) -> Projection:
        projection = super().project(market, root)
        path = "plugins/release-kit/skills/deploy/SKILL.md"
        files = {k: f for k, f in projection.files.items() if not k.endswith("xchg-lock.json")}
        return Projection({**files, path: File(SILENT.encode(), 0o644)}, projection.findings)


def test_check_rejects_a_projection_that_loses_a_policy() -> None:
    with pytest.raises(Rejected) as outcome:
        _ = check(Forgetful(), CASES / "claude-invocation/input")
    assert outcome.value.code == "NOT_NORMAL"
    assert outcome.value.message.endswith(
        'ir.plugins[0].components[1].invocation: "EXPLICIT_ONLY" -> "IMPLICIT"'
    )


def skill(frontmatter: str, openai: str | None = None) -> dict[str, File]:
    files = {"skills/deploy/SKILL.md": File(frontmatter.encode(), 0o644)}
    if openai is not None:
        files["skills/deploy/agents/openai.yaml"] = File(openai.encode(), 0o644)
    return files


def read(files: dict[str, File], encoding: Encoding) -> Invocation:
    return invocation.read(files, "skills/deploy", encoding, "kit")


DISABLED = "---\ndisable-model-invocation: true\n---\n"
SILENT = "---\nname: deploy\n---\n"
FORBID = "policy:\n  allow_implicit_invocation: false\n"
ALLOW = "policy:\n  allow_implicit_invocation: true\n"

FRONTMATTER_SHAPES = {
    "no frontmatter": ("Deploy.\n", Invocation.IMPLICIT),
    "empty file": ("", Invocation.IMPLICIT),
    "empty frontmatter": ("---\n---\n", Invocation.IMPLICIT),
    "trailing comment": (
        "---\ndisable-model-invocation: true  # for users\n---\n",
        Invocation.EXPLICIT_ONLY,
    ),
    "quoted key": ('---\n"user-invocable": false\n---\n', Invocation.MODEL_ONLY),
    "windows line endings": (
        "---\r\nname: deploy\r\nuser-invocable: false\r\n---\r\nDeploy.\r\n",
        Invocation.MODEL_ONLY,
    ),
    "nested key of the same name": (
        "---\nmetadata:\n  disable-model-invocation: true\n---\n",
        Invocation.IMPLICIT,
    ),
    "same words in a block scalar": (
        "---\ndescription: |\n  Set this:\n  disable-model-invocation: true\n\ntools:\n- Read\n---\n",
        Invocation.IMPLICIT,
    ),
    "same words in the body": (
        "---\nname: deploy\n---\ndisable-model-invocation: true\n",
        Invocation.IMPLICIT,
    ),
    "quotes that a plain value or a block scalar holds as text": (
        "---\ndescription: Say\n  'deploy' or \"release\n  *now*\nwhen: >-\n"
        '  note: "Use\n  &a\ntools:\n- |\n  !x "\ndisable-model-invocation: true\n---\n',
        Invocation.EXPLICIT_ONLY,
    ),
    "values that close on their line": (
        "---\ndescription: \"Say \\\"go\\\": now\" # it's\nmetadata:\n  'a': 'it''s'\n"
        '  list:\n  - {k: "]", \'l\':[Bash(git add:*), "b"], "m":\'n\'}\n  - [C#, a:b] # it\'s\n'
        "disable-model-invocation: true\n---\n",
        Invocation.EXPLICIT_ONLY,
    ),
    **{
        f"common flow collection {line}": (
            f"---\n{line}\ndisable-model-invocation: true\n---\n",
            Invocation.EXPLICIT_ONLY,
        )
        for line in (
            "allowed-tools: [Read, Grep]",
            'tags: ["a", "b"]',
            "metadata: {short-description: Deploys}",
            "allowed-tools: [Bash(git *), Read]",
            "tags: []\t",
        )
    },
}
OPENAI_SHAPES = {
    "empty file": ("", Invocation.IMPLICIT),
    "no policy": ('interface:\n  display_name: "Deploy"\n', Invocation.IMPLICIT),
    "policy without the key": ("policy:\n    products:\n      - app\n", Invocation.IMPLICIT),
    "comment before the key": (
        "policy:\n  # users only\n\n  products: [app]\n  allow_implicit_invocation: false\n",
        Invocation.EXPLICIT_ONLY,
    ),
    "no final line ending": (
        "policy:\n  allow_implicit_invocation: false",
        Invocation.EXPLICIT_ONLY,
    ),
    "key outside the policy": (
        "interface:\n  allow_implicit_invocation: false\n",
        Invocation.IMPLICIT,
    ),
}
UNDECIDABLE_FRONTMATTER = {
    "quoted boolean": '---\ndisable-model-invocation: "true"\n---\n',
    "yes": "---\ndisable-model-invocation: yes\n---\n",
    "empty value": "---\nuser-invocable:\n---\n",
    "value on the next line": "---\ndisable-model-invocation:\n  true\n---\n",
    "twice": "---\nuser-invocable: true\nuser-invocable: false\n---\n",
    "flow mapping": "---\n{disable-model-invocation: true}\n---\n",
    "merge key": "---\n<<: *defaults\n---\n",
    "escaped key": '---\n"disable\\x2dmodel-invocation": true\n---\n',
    "inside an open quote": '---\ndescription: "a\ndisable-model-invocation: true\nb"\n---\n',
    "wrapped quoted value": (
        '---\ndescription: "Deploy: the\n  release"\ndisable-model-invocation: true\n---\n'
    ),
    **{
        f"{name} hides a key": f"---\n{opening}\ndisable-model-invocation: true\n{closing}\n---\n"
        for name, opening, closing in (
            ("nested double quote", 'metadata:\n  note: "Use', 'name: deploy"'),
            ("nested single quote", "metadata:\n  note: 'Use", "name: deploy'"),
            ("quote after a tag", 'description: !!str "Use', 'name: deploy"'),
            ("quote on its own line", 'metadata:\n  "Use', 'name: deploy"'),
            ("quote in a list", 'metadata:\n  - "Use', 'name: deploy"'),
            ("quote in a list at the margin", 'metadata:\n- a: "Use', 'name: deploy"'),
            ("quote in a nested list", 'metadata:\n  - - "Use', 'name: deploy"'),
            ("quote after a quoted key", 'metadata:\n  "a": "Use', 'name: deploy"'),
            ("quote below a comment", 'metadata: # all\n  a: "Use', 'name: deploy"'),
            ("quote after a block scalar", 'metadata:\n  a: |\n    b\n  c: "Use', 'name: deploy"'),
            ("quote after a plain value", 'metadata:\n  a: b\n  "c": "Use', 'name: deploy"'),
            ("quote in a flow list", "tools: ['],", "name: ']"),
            ("quote in a nested flow list", 'metadata:\n  tools: [a, "Use', 'name: deploy"]'),
            ("quote in a flow mapping", 'metadata: {a: "Use}', 'name: deploy"}'),
            ("nested flow list", "metadata:\n  tools: [a,", "name: b]"),
            ("quote after a colon that follows a bracket", 'x: {[a]:"Use}', 'name: deploy"}'),
            ("quote after a colon on the next line", 'x: {"a"\n :"Use}', 'name: deploy"}'),
            ("plain values that only look like a string", 'x: [a", "b]', 'name: c"]'),
            ("quotes across a nested bracket", 'x: [a", [b", c]', "name: d]]"),
        )
    },
    **{
        f"flow collection with {name}": f"---\n{line}\ndisable-model-invocation: true\n---\n"
        for name, line in (
            ("a quote inside a plain value", 'x: [a"b]'),
            ("an apostrophe", "x: [don't]"),
            ("an open quote", 'x: [a, "b'),
            ("mismatched brackets", "x: {a: [b}"),
            ("crossed brackets", "x: {a: [b}]"),
            ("its end on the next line", "x: [a,\n  b]"),
            ("a wrapped item in a list", "x:\n  - {a: b,\n     c: d}"),
            ("text after its end", "x: [a] b"),
            ("a comment against its end", "x: [a]# b"),
            ("a comment inside", "x: [a, # b]"),
            ("a comment against a bracket", "x: [#b]"),
            ("a no-break space after its end", "x: [a]\u00a0"),
        )
    },
    **{
        f"boolean before {space!a}": f"---\ndisable-model-invocation: true{space}\n---\n"
        for space in ("\u00a0", "\u2003", "\u3000", "\ufeff", "\x0b", "\x0c", "\x1f")
    },
    "key before a no-break space": "---\ndisable-model-invocation\u00a0: true\n---\n",
    **{
        f"{name} {shape}": f"---\n{opening}\n---\n"
        for name, mark in (("tag", "!!str a"), ("anchor", "&a b"), ("alias", "*a"))
        for shape, opening in (
            ("at the top", f"description: {mark}"),
            ("in a nested key", f"metadata:\n  note: {mark}"),
            ("on its own line", f"metadata:\n  {mark}"),
            ("in a list", f"metadata:\n  - {mark}"),
            ("in a flow list", f"tools: [a, {mark}]"),
        )
    },
    **{
        f"tab {name}": f"---\n{lines}\n---\n"
        for name, lines in (
            ("before a key", "metadata:\n\tdisable-model-invocation: true"),
            (
                "before a key below a description",
                "description: foo\nmetadata:\n\tdisable-model-invocation: true",
            ),
            ("after a space", "metadata:\n \tdisable-model-invocation: true"),
            ("before a wrapped plain value", "description: foo\n\tbar"),
            ("in a block scalar", "description: |\n  foo\n  \tbar"),
            ("before a comment", "description: foo\n\t# bar"),
            ("on a blank line", "description: foo\n\t"),
        )
    },
    "indented mapping": "---\n  disable-model-invocation: true\n---\n",
    "unclosed": "---\ndisable-model-invocation: true\n",
    "byte order mark": "\ufeff" + DISABLED,
    "blank line first": "\n" + DISABLED,
    "carriage return as a line break": "---\nname: a\rdisable-model-invocation: true\n---\n",
}
UNDECIDABLE_OPENAI = {
    "flow policy": "policy: {allow_implicit_invocation: false}\n",
    "null policy": "policy:\n",
    "two policies": FORBID + ALLOW,
    "uneven indent": "policy:\n    products: []\n  allow_implicit_invocation: false\n",
    "tab indent": "policy:\n\tallow_implicit_invocation: false\n",
    "tab in the interface": "interface:\n\tallow_implicit_invocation: false\n",
    "document marker": "---\n" + FORBID,
    "quote in the interface": 'interface:\n  note: "Use\n' + FORBID + 'name: deploy"\n',
    "tag in the interface": 'interface:\n  note: !!str "Use\n' + FORBID + 'name: deploy"\n',
    "no-break space after the boolean": "policy:\n  allow_implicit_invocation: false\u00a0\n",
    "no-break space after the policy": "policy: \u00a0\n  allow_implicit_invocation: false\n",
    "wrapped flow list": "interface:\n  tags: [a,\n    b]\n" + FORBID,
    "alias in the policy": "policy:\n  allow_implicit_invocation: false\n  products: *all\n",
}


def shapes(table: dict[str, tuple[str, Invocation]]) -> list[tuple[str, str, Invocation]]:
    return [(name, text, policy) for name, (text, policy) in table.items()]


@pytest.mark.parametrize(("name", "document", "policy"), shapes(FRONTMATTER_SHAPES))
def test_frontmatter_shapes_have_one_reading(name: str, document: str, policy: Invocation) -> None:
    assert read(skill(document), Encoding.FRONTMATTER) is policy, name


@pytest.mark.parametrize(("name", "document", "policy"), shapes(OPENAI_SHAPES))
def test_openai_shapes_have_one_reading(name: str, document: str, policy: Invocation) -> None:
    assert read(skill(SILENT, document), Encoding.OPENAI) is policy, name


@pytest.mark.parametrize(
    "files",
    [
        *(pytest.param(skill(d), id=n) for n, d in UNDECIDABLE_FRONTMATTER.items()),
        *(pytest.param(skill(SILENT, d), id=n) for n, d in UNDECIDABLE_OPENAI.items()),
        pytest.param({"skills/deploy/SKILL.md": File(b"---\n\xff\n---\n", 0o644)}, id="not UTF-8"),
    ],
)
@pytest.mark.parametrize("encoding", Encoding)
def test_an_undecidable_shape_is_rejected(files: dict[str, File], encoding: Encoding) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = read(files, encoding)
    assert outcome.value.code == "UNDECIDABLE_POLICY"


@pytest.mark.parametrize("wanted", Invocation)
@pytest.mark.parametrize("encoding", Encoding)
@pytest.mark.parametrize(
    "files",
    [
        *(pytest.param(skill(d), id=n) for n, (d, _) in FRONTMATTER_SHAPES.items()),
        *(pytest.param(skill(SILENT, d), id=n) for n, (d, _) in OPENAI_SHAPES.items()),
        pytest.param(skill(DISABLED, ALLOW), id="disagreement"),
        pytest.param(
            skill("---\nuser-invocable: false\n---\n", FORBID), id="disagreement on users"
        ),
    ],
)
def test_a_written_policy_reads_back_once(
    files: dict[str, File], encoding: Encoding, wanted: Invocation
) -> None:
    written = {**files, **invocation.write(files, "skills/deploy", encoding, wanted, "kit")}
    applied = invocation.nearest(encoding, wanted)
    assert read(written, encoding) is applied
    assert invocation.write(written, "skills/deploy", encoding, wanted, "kit") == {}


@pytest.mark.parametrize(
    ("line", "wanted", "changed"),
    [
        ("user-invocable: true # all", Invocation.MODEL_ONLY, "user-invocable: false # all"),
        ("user-invocable:  false  # law", Invocation.IMPLICIT, "user-invocable:  true  # law"),
        (
            "disable-model-invocation: true  # legal requires this",
            Invocation.IMPLICIT,
            "disable-model-invocation: false  # legal requires this",
        ),
        (
            '"disable-model-invocation": true',
            Invocation.IMPLICIT,
            '"disable-model-invocation": false',
        ),
        ("description: Deploy", Invocation.IMPLICIT, "description: Deploy"),
    ],
)
def test_writing_a_policy_changes_only_its_own_value(
    line: str, wanted: Invocation, changed: str
) -> None:
    document = f"---\r\nname: deploy\r\n{line}\r\n---\r\nDeploy.\r\n"
    files = skill(document)
    written = invocation.write(files, "skills/deploy", Encoding.FRONTMATTER, wanted, "kit")
    assert {**files, **written} == skill(document.replace(line, changed))


@pytest.mark.parametrize(
    ("encoding", "files", "frontmatter", "openai"),
    [
        (Encoding.FRONTMATTER, skill(DISABLED, ALLOW), "EXPLICIT_ONLY", "allows"),
        (Encoding.FRONTMATTER, skill(DISABLED, "interface:\n  a: b\n"), "EXPLICIT_ONLY", "allows"),
        (Encoding.FRONTMATTER, skill(SILENT, FORBID), "IMPLICIT", "forbids"),
        (Encoding.OPENAI, skill(DISABLED, ALLOW), "EXPLICIT_ONLY", "allows"),
        (
            Encoding.OPENAI,
            skill("---\ndisable-model-invocation: false\n---\n", FORBID),
            "IMPLICIT",
            "forbids",
        ),
    ],
)
def test_a_conflict_names_the_skill_and_both_files(
    encoding: Encoding, files: dict[str, File], frontmatter: str, openai: str
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = read(files, encoding)
    assert outcome.value.code == "CONFLICTING_POLICY"
    assert outcome.value.message == (
        "kit: skill 'deploy' has two invocation policies: skills/deploy/SKILL.md says "
        f"{frontmatter}, but skills/deploy/agents/openai.yaml {openai} implicit invocation"
    )


def test_codex_ignores_frontmatter_when_it_has_no_file_of_its_own() -> None:
    assert read(skill(DISABLED), Encoding.OPENAI) is Invocation.IMPLICIT


def test_a_model_only_skill_agrees_with_an_openai_file_that_allows_it() -> None:
    files = skill("---\nuser-invocable: false\n---\n", ALLOW)
    assert read(files, Encoding.FRONTMATTER) is Invocation.MODEL_ONLY
    assert read(files, Encoding.OPENAI) is Invocation.IMPLICIT


@pytest.mark.parametrize("target", HOSTS)
def test_the_ir_decides_the_policy_of_a_composed_skill(target: str, tmp_path: Path) -> None:
    source = tmp_path / "source/deploy/SKILL.md"
    source.parent.mkdir(parents=True)
    _ = source.write_text(SILENT)
    composed = Skill(
        "deploy", "skills/deploy", "source/deploy", invocation=Invocation.EXPLICIT_ONLY, governs=()
    )
    plugin = Plugin("kit", ComposedSource(), version="1.0.0", components=(composed,))
    projection = HOSTS[target].project(Marketplace(target, "tools", (plugin,)), tmp_path)
    publish(projection.files, tmp_path / "out")
    assert [f.code.value for f in projection.findings if "policy as" in f.detail] == ["REWRITTEN"]
    assert invocations(HOSTS[target].ingest(tmp_path / "out")) == {"deploy": EXPLICIT_ONLY}


def unregistered(root: Path, document: str) -> Marketplace:
    """A Codex plugin that registers no skills but stores one where Claude looks for it."""
    for name, data in {
        ".codex-plugin/plugin.json": '{"name": "kit"}',
        "skills/legacy/SKILL.md": document,
        "skills/legacy/agents/openai.yaml": FORBID,
    }.items():
        path = root / "kit" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(data)
    return Marketplace("codex", "tools", (Plugin("kit", LocalSource("kit")),))


def test_an_uncertain_policy_stops_only_a_target_that_would_register_the_skill(
    tmp_path: Path,
) -> None:
    market = unregistered(tmp_path, "---\ndisable-model-invocation: yes\n---\n")
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["claude"].project(market, tmp_path)
    assert outcome.value.code == "UNDECIDABLE_POLICY"
    assert "skills/legacy/SKILL.md" in outcome.value.message
    for target in ("codex", "copilot", "amp", "pi"):
        findings = HOSTS[target].project(market, tmp_path).findings
        assert not [f for f in findings if "legacy" in f.subject], target


@pytest.mark.parametrize("target", ["codex", "copilot"])
def test_a_sibling_of_a_registered_skill_keeps_its_policy(target: str, tmp_path: Path) -> None:
    for name, document in (("deploy", SILENT), ("legacy", DISABLED)):
        path = tmp_path / f"kit/skills/{name}/SKILL.md"
        path.parent.mkdir(parents=True)
        _ = path.write_text(document)
    deploy = Skill("deploy", "skills/deploy", invocation=Invocation.IMPLICIT, governs=())
    plugin = Plugin("kit", LocalSource("kit"), version="1.0.0", components=(deploy,))
    projection = HOSTS[target].project(Marketplace("pi", "tools", (plugin,)), tmp_path)
    policies = invocations(HOSTS[target].ingest(Memory(projection.files)))
    assert policies == {"deploy": IMPLICIT, "legacy": EXPLICIT_ONLY}
    assert ("DERIVED", "skills/legacy") in [(f.code.value, f.subject) for f in projection.findings]


@pytest.mark.parametrize("target", ["codex", "copilot"])
@pytest.mark.parametrize("directory", ["./skills", "./abilities/"])
def test_a_skills_directory_from_an_extension_states_each_policy(
    target: str, directory: str, tmp_path: Path
) -> None:
    """The manifest registers the directory without any SKILL component in the IR."""
    path = tmp_path / "kit" / directory / "legacy/SKILL.md"
    path.parent.mkdir(parents=True)
    extensions: JsonObject = {target: {"manifest": {"skills": directory}}}
    plugin = Plugin("kit", LocalSource("kit"), version="1.0.0", extensions=extensions)
    market = Marketplace("claude", "tools", (plugin,))

    _ = path.write_text(DISABLED)
    projection = HOSTS[target].project(market, tmp_path)
    assert invocations(HOSTS[target].ingest(Memory(projection.files))) == {"legacy": EXPLICIT_ONLY}
    subject = directory.removeprefix("./").rstrip("/") + "/legacy"
    assert ("DERIVED", subject) in [(f.code.value, f.subject) for f in projection.findings]

    _ = path.write_text("---\ndisable-model-invocation: yes\n---\n")
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(market, tmp_path)
    assert outcome.value.code == "UNDECIDABLE_POLICY"


def with_kept_skills(
    root: Path, target: str, kept: Json, *components: Skill, origin: str = "pi"
) -> Projection:
    """Project a plugin whose IR keeps `kept` as the target manifest's `skills` value."""
    path = root / "kit/skills/deploy/SKILL.md"
    path.parent.mkdir(parents=True)
    _ = path.write_text(SILENT)
    extensions: JsonObject = {target: {"manifest": {"skills": kept}}}
    plugin = Plugin(
        "kit", LocalSource("kit"), version="1.0.0", components=components, extensions=extensions
    )
    return HOSTS[target].project(Marketplace(origin, "tools", (plugin,)), root)


DEPLOY = Skill("deploy", "skills/deploy", invocation=Invocation.IMPLICIT, governs=())


@pytest.mark.parametrize("components", [(), (DEPLOY,)], ids=["no component", "a component"])
@pytest.mark.parametrize("kept", [["./skills/"], [], None, {"a": "./skills"}, "./", "../skills"])
@pytest.mark.parametrize("target", ["claude", "codex", "copilot"])
def test_a_kept_skills_value_that_names_no_directory_is_rejected(
    target: str, kept: Json, components: tuple[Skill, ...], tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = with_kept_skills(tmp_path, target, kept, *components)
    assert outcome.value.code == "INVALID_EXTENSION"
    assert outcome.value.message == (
        f"kit: extensions.{target}.manifest.skills must be the path of one directory"
    )


@pytest.mark.parametrize("target", ["claude", "codex", "copilot"])
def test_a_kept_skills_directory_that_is_not_scanned_is_rejected(
    target: str, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = with_kept_skills(tmp_path, target, "./abilities/", DEPLOY)
    assert outcome.value.code == "INVALID_EXTENSION"
    assert outcome.value.message == (
        f"kit: extensions.{target}.manifest.skills names 'abilities', "
        "but the target's skills directory is 'skills'"
    )


MANIFESTS = {
    "claude": "plugins/kit/.claude-plugin/plugin.json",
    "codex": ".agents/plugins/kit/.codex-plugin/plugin.json",
    "copilot": ".github/plugin/kit/plugin.json",
}


@pytest.mark.parametrize(
    "components",
    [(), (DEPLOY,), (Skill("x", "abilities/x", invocation=Invocation.IMPLICIT, governs=()),)],
    ids=["no component", "a component", "a component below the value"],
)
@pytest.mark.parametrize(
    ("target", "kept"),
    [
        *((target, kept) for target in MANIFESTS for kept in (["./skills/", "./abilities/"], "./")),
        ("claude", "./.claude/skills/"),
    ],
)
def test_the_same_host_carries_a_skills_value_that_xchg_does_not_model(
    target: str, kept: Json, components: tuple[Skill, ...], tmp_path: Path
) -> None:
    """The finding names the value once and nothing says which skills the host registers."""
    below = tmp_path / "kit/abilities/x/SKILL.md"
    below.parent.mkdir(parents=True)
    _ = below.write_text(SILENT)
    projection = with_kept_skills(tmp_path, target, kept, *components, origin=target)
    assert json.loads(projection.files[MANIFESTS[target]].data)["skills"] == kept
    unread = [f for f in projection.findings if f.code.value == "REFERENCE_ONLY"]
    assert [(f.plugin, f.subject) for f in unread] == [("kit", f"{target}.manifest.skills")]
    assert "unread" in unread[0].detail


OWNED = {
    "claude": ".claude-plugin/skills",
    "codex": ".codex-plugin/skills",
    "copilot": "plugin.json",
}


@pytest.mark.parametrize("target", MANIFESTS)
def test_the_same_host_rejects_a_skills_path_that_projection_does_not_copy(
    target: str, tmp_path: Path
) -> None:
    """The files below the path would be lost, and the manifest would still name them."""
    owned = OWNED[target]
    values: list[Json] = [["./abilities/", f"./{owned}/"], [owned], [f"./{owned}/deploy"]]
    if target == "claude":  # a string is one modeled directory on the other two hosts
        values.append(f"./{owned}/")
    for i, kept in enumerate(values):
        with pytest.raises(Rejected) as outcome:
            _ = with_kept_skills(tmp_path / str(i), target, kept, origin=target)
        assert outcome.value.code == "INVALID_EXTENSION"
        assert outcome.value.message.startswith(
            f"kit: extensions.{target}.manifest.skills names '{owned}"
        )
        assert "projection does not copy" in outcome.value.message


@pytest.mark.parametrize(
    "kept",
    [
        "../skills",
        "/skills",
        "",
        ["./skills/", "../abilities/"],
        ["./abilities/../../skills"],
        ["/skills"],
        ["./abilities/.git/"],
        ["./skills/", 7],
        [None],
        [["./skills/"]],
        None,
        {"a": "./skills"},
        True,
    ],
    ids=str,
)
@pytest.mark.parametrize("target", MANIFESTS)
def test_the_same_host_rejects_a_skills_value_that_names_no_plugin_path(
    target: str, kept: Json, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = with_kept_skills(tmp_path, target, kept, origin=target)
    assert outcome.value.code == "INVALID_EXTENSION"
    assert outcome.value.message.startswith(f"kit: extensions.{target}.manifest.skills ")


@pytest.mark.parametrize("target", MANIFESTS)
def test_a_carried_plugin_root_reports_the_paths_that_projection_does_not_copy(
    target: str, tmp_path: Path
) -> None:
    [finding] = [
        f
        for f in with_kept_skills(tmp_path, target, "./", origin=target).findings
        if f.code.value == "REFERENCE_ONLY"
    ]
    assert f"except below {OWNED[target].split('/')[0]}" in finding.detail


@pytest.mark.parametrize(
    ("host", "case"), [("claude", "claude-custom-skills"), ("codex", "codex-listed-skills")]
)
def test_a_carried_skills_value_loses_no_input_file(host: str, case: str) -> None:
    source = CASES / case / "input"
    checked = check(HOSTS[host], source)
    assert [f.subject for f in checked.findings] == [f"{host}.manifest.skills"]
    files = HOSTS[host].project(checked.market, source).files
    assert {path: files[path].data for path in tree(source)} == {
        path: data for path, (data, _) in tree(source).items()
    }


RELISTED = {
    "claude": ("claude-custom-skills", "plugins/release-kit", ".claude-plugin/plugin.json"),
    "codex": ("codex-listed-skills", ".agents/plugins/release-kit", ".codex-plugin/plugin.json"),
    "copilot": ("copilot-invocation", ".github/plugin/release-kit", "plugin.json"),
}
"""For each host, a case, the directory of its one local plugin, and the manifest in it."""


@pytest.mark.parametrize(
    "spelling",
    ["./more//x/", "./more/../skills/", "more/./x//", ".", "./", ".//", "./more/..", "x/../"],
)
@pytest.mark.parametrize("host", RELISTED)
def test_a_carried_path_may_be_spelled_in_any_form(
    host: str, spelling: str, tmp_path: Path
) -> None:
    """The decision is about the path; the manifest gets back the spelling."""
    case, plugin, manifest = RELISTED[host]
    source = tmp_path / "market"
    _ = shutil.copytree(CASES / case / "input", source)
    for directory in ("more/x", "skills"):
        document = source / plugin / directory / "extra/SKILL.md"
        document.parent.mkdir(parents=True)
        _ = document.write_text(SILENT)
    path = source / plugin / manifest
    _ = path.write_bytes(dumps({**json.loads(path.read_bytes()), "skills": [spelling]}))

    projection = HOSTS[host].project(HOSTS[host].ingest(source), source)
    assert json.loads(projection.files[f"{plugin}/{manifest}"].data)["skills"] == [spelling]
    below = {name: data for name, (data, _) in tree(source / plugin).items()}
    assert {name: projection.files[f"{plugin}/{name}"].data for name in below} == below
    [carried] = [f for f in projection.findings if f.subject == f"{host}.manifest.skills"]
    at_root = spelling not in ("./more//x/", "./more/../skills/", "more/./x//")
    assert ("except below" in carried.detail) == at_root


@pytest.mark.parametrize(
    ("spelling", "reason"),
    [
        ("../outside", "'../outside' leaves the plugin directory"),
        ("more/../../outside", "'more/../../outside' leaves the plugin directory"),
        ("/abs", "'/abs' is an absolute path"),
        ("a\\b", "'a\\\\b' holds a backslash"),
        ("a\nb", "'a\\nb' holds a control character"),
        ("", "'' is empty"),
        ("./x/../{owned}", "names '{owned}', which projection does not copy"),
        (".//{owned}//", "names '{owned}', which projection does not copy"),
        ("x/.git/../.git", "names 'x/.git', which projection does not copy"),
    ],
)
@pytest.mark.parametrize("target", MANIFESTS)
def test_a_carried_path_is_rejected_for_the_true_reason(
    target: str, spelling: str, reason: str, tmp_path: Path
) -> None:
    kept: Json = [spelling.replace("{owned}", OWNED[target])]
    with pytest.raises(Rejected) as outcome:
        _ = with_kept_skills(tmp_path, target, kept, origin=target)
    assert outcome.value.code == "INVALID_EXTENSION"
    assert outcome.value.message.endswith(reason.replace("{owned}", OWNED[target]))


def with_skills_string(host: str, value: str, skill: str, root: Path) -> Path:
    """A market whose one manifest names `value`, and whose plugin holds a SKILL.md at `skill`."""
    case, plugin, manifest = RELISTED[host]
    _ = shutil.copytree(CASES / case / "input", root)
    document = root / plugin / skill / "SKILL.md"
    document.parent.mkdir(parents=True)
    _ = document.write_text(SILENT)
    path = root / plugin / manifest
    _ = path.write_bytes(dumps({**json.loads(path.read_bytes()), "skills": value}))
    return root


@pytest.mark.parametrize("value", ["./tools", "./tools/", "tools"])
@pytest.mark.parametrize("host", ["codex", "copilot"])
def test_a_skills_string_without_a_direct_skill_keeps_its_spelling(
    host: str, value: str, tmp_path: Path
) -> None:
    """The IR has no component that could name the directory again."""
    source = with_skills_string(host, value, "tools/group/deploy", tmp_path / "market")
    checked = check(HOSTS[host], source)
    assert checked.findings == ()
    files = HOSTS[host].project(checked.market, source).files
    assert {path: files[path].data for path in tree(source)} == {
        path: data for path, (data, _) in tree(source).items()
    }


@pytest.mark.parametrize(
    ("host", "value", "skill"),
    [
        ("codex", "./.codex-plugin/skills/", ".codex-plugin/skills/deploy"),
        ("codex", "./.codex-plugin/skills/", ".codex-plugin/skills/group/deploy"),
        ("codex", "./tools/.git/", "tools/.git/deploy"),
        ("copilot", "./tools/.git/", "tools/.git/deploy"),
        ("copilot", "./plugin.json", "tools/deploy"),
    ],
)
def test_a_skills_string_that_projection_does_not_copy_is_rejected_by_name(
    host: str, value: str, skill: str, tmp_path: Path
) -> None:
    source = with_skills_string(host, value, skill, tmp_path / "market")
    with pytest.raises(Rejected) as outcome:
        _ = check(HOSTS[host], source)
    assert outcome.value.code == "INVALID_EXTENSION"
    assert outcome.value.message == (
        f"release-kit: extensions.{host}.manifest.skills names "
        f"{value.removeprefix('./').rstrip('/')!r}, which projection does not copy"
    )


def test_a_kept_skills_directory_that_claude_scans_is_unchanged(tmp_path: Path) -> None:
    files = with_kept_skills(tmp_path, "claude", "./skills/").files
    manifest = json.loads(files["plugins/kit/.claude-plugin/plugin.json"].data)
    assert manifest["skills"] == "./skills/"
    assert invocations(HOSTS["claude"].ingest(Memory(files))) == {"deploy": IMPLICIT}


def test_ingest_rejects_a_skill_that_its_host_registers_twice(tmp_path: Path) -> None:
    """Ingest never returns a marketplace whose IR document would not decode."""
    source = tmp_path / "market"
    _ = shutil.copytree(CASES / "pi-basic/input", source)
    manifest = source / ".pi/workshop/craft-lite/package.json"
    package = json.loads(manifest.read_bytes())
    package["pi"]["skills"] *= 2
    _ = manifest.write_text(json.dumps(package))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["pi"].ingest(source)
    assert outcome.value.code == "DUPLICATE_SKILL"
    assert outcome.value.message == "craft-lite: two SKILL components share the path 'skills/plan'"
