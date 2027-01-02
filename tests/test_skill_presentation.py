"""How a skill looks in the list of a host: read from `agents/openai.yaml`, and written there."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from xchg.hosts import HOSTS
from xchg.ir import Invocation, LocalSource, Marketplace, Person, Plugin, Skill
from xchg.jsonvalue import Rejected
from xchg.normal import check
from xchg.openaiinterface import Interface, read, write
from xchg.skillpresentation import SkillPresentation

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.findings import Finding
    from xchg.hosts.base import Projection

EVERY = SkillPresentation(
    display_name="Deploy",
    short_description="Ship the release",
    default_prompt='Use $deploy to ship "main".',
)
BLOCK = (
    "interface:\n"
    '  display_name: "Deploy"\n'
    '  short_description: "Ship the release"\n'
    '  default_prompt: "Use $deploy to ship \\"main\\"."\n'
)
OTHERS = ("amp", "claude", "copilot", "pi")
WHERE = "kit: agents/openai.yaml"


def named(name: str) -> SkillPresentation:
    return SkillPresentation(display_name=name)


def shown(value: str) -> Interface:
    return read(f"interface:\n  display_name: {value}\n".encode(), WHERE)


@pytest.mark.parametrize(
    ("value", "name"),
    [
        ('"Deploy"', "Deploy"),
        ("'It''s'", "It's"),
        ("Deploy it", "Deploy it"),
        ("Deploy # note", "Deploy"),
        ('"A \\"q\\" \\u00e9 \\\\ b"', 'A "q" é \\ b'),
        ('"\\\\ud800 \\\\\\\\U0000d800"', "\\ud800 \\\\U0000d800"),
        ('"  a  b\\tc\\nd "', "a b c d"),
        ('"a\u00a0b"', "a b"),
        (">\n    Fold\n    ed", "Fold ed"),
        ("|\n    # Title\n    Foo", "# Title Foo"),
        (">\n    Foo\n    # Bar", "Foo # Bar"),
        ("|\n    Foo\n  # note", "Foo"),
        ("a\n\n    b", "a b"),
        ("\n    Next", "Next"),
        ('\n    "5"', "5"),
        ("$deploy it", "$deploy it"),
        ("\U0001f680 x", "\U0001f680 x"),
        ("\U0001f680" * 64, "\U0001f680" * 64),
        ("True", "True"),
        ("true", "true"),
        (f'"{"n" * 64}"', "n" * 64),
    ],
)
def test_a_value_reads_as_codex_shows_it(value: str, name: str) -> None:
    assert shown(value) == Interface(named(name), ())


@pytest.mark.parametrize("value", ['""', '" "', "null", "NULL", "~", "", f'"{"n" * 65}"'])
def test_a_value_that_codex_ignores_is_none(value: str) -> None:
    assert shown(value) == Interface(None, ())


@pytest.mark.parametrize("value", ["5", "1.50", "2026-01-01", "-1", ".5", '"a\\u0007b"'])
def test_a_value_that_xchg_cannot_give_back_stays_in_the_file(value: str) -> None:
    assert shown(value) == Interface(None, ("display_name",))


@pytest.mark.parametrize(
    "document",
    [
        'interface: {display_name: "Deploy"}\n',
        "interface:\n  display_name: A\n  display_name: B\n",
        "interface:\n  display_name: A\ninterface:\n  display_name: B\n",
        "interface:\n  display_name: A\ndependencies: {}\ndependencies: {}\n",
        "interface:\n  display_name: A\n  short_description: Use: x\n",
        "interface:\n  display_name: A\n  brand_color: Use: x\n",
        "interface:\n  display_name: A\ndependencies: Use: x\n",
        "interface:\n  display_name: a\n    # c\n    b\n",
        'interface:\n  display_name: "\\ud83d\\ude80 Ship"\n',
        'interface:\n  display_name: "\\U0000D83D\\U0000DE80 Ship"\n',
        "interface:\n  display_name: [a]\n",
        "interface: null\n",
    ],
    ids=[
        "flow",
        "key-twice",
        "block-twice",
        "other-key-twice",
        "key-in-a-value",
        "key-in-another-value",
        "key-in-a-value-beside-it",
        "text-below-a-comment",
        "half-of-a-surrogate-pair",
        "half-of-a-long-surrogate-pair",
        "list",
        "null",
    ],
)
def test_an_interface_of_another_form_stays_in_the_file(document: str) -> None:
    assert read(document.encode(), WHERE) == Interface(None, ("interface",))
    with pytest.raises(Rejected) as refusal:
        _ = write(document.encode(), EVERY, WHERE)
    assert refusal.value.code == "UNDECIDABLE_POLICY"


def test_another_key_of_the_interface_is_named() -> None:
    document = "interface:\n  display_name: A\n  brand_color: '#123456'\n  icon_small: ./a.png\n"
    assert read(document.encode(), WHERE) == Interface(named("A"), ("brand_color", "icon_small"))


@pytest.mark.parametrize("limit", [("short_description", 1024), ("default_prompt", 1024)])
def test_codex_ignores_a_longer_text(limit: tuple[str, int]) -> None:
    key, most = limit
    for length, kept in ((most, True), (most + 1, False)):
        document = f"interface:\n  {key}: {'x' * length}\n"
        assert (read(document.encode(), WHERE).presentation is not None) is kept


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (None, BLOCK),
        ("", BLOCK),
        ("interface:\n", BLOCK),
        ("interface:", BLOCK),
        (
            BLOCK + "policy: # who\n  allow_implicit_invocation: false\n",
            BLOCK + "policy: # who\n  allow_implicit_invocation: false\n",
        ),
        (BLOCK.replace('"Deploy"', "|\n  # note"), BLOCK.replace('"Deploy"', '"Deploy"\n  # note')),
        (BLOCK, BLOCK),
        (
            "policy:\n  allow_implicit_invocation: false\n",
            BLOCK + "policy:\n  allow_implicit_invocation: false\n",
        ),
        (
            "# Ours\ninterface:\n    brand_color: '#123456'\n    display_name: >\n      Old\n"
            "      name\n\n    # Next\n    short_description: Ship the release # kept\n"
            "dependencies:\n  tools: []\n",
            '# Ours\ninterface:\n    default_prompt: "Use $deploy to ship \\"main\\"."\n'
            "    brand_color: '#123456'\n    display_name: \"Deploy\"\n\n    # Next\n"
            "    short_description: Ship the release # kept\ndependencies:\n  tools: []\n",
        ),
        (
            "interface: # ours\n  # None yet.\n",
            BLOCK.replace(":\n", ": # ours\n", 1) + "  # None yet.\n",
        ),
        (
            BLOCK.replace('"Deploy"', "|-\n    Old\n    # name\n  # note"),
            BLOCK.replace('"Deploy"', '"Deploy"\n  # note'),
        ),
        ("interface:\r\n  display_name: Old\r\n", BLOCK.replace("\n", "\r\n")),
    ],
    ids=[
        "absent",
        "empty",
        "no-block",
        "no-end",
        "comment-beside-it",
        "empty-block-text",
        "same",
        "policy",
        "other-lines",
        "comment",
        "hash",
        "crlf",
    ],
)
def test_a_write_changes_only_what_differs(before: str | None, after: str) -> None:
    written = write(None if before is None else before.encode(), EVERY, WHERE)
    shown_after = read(written, WHERE).presentation
    assert shown_after == EVERY
    if before is None or "\r" not in before:
        assert written.decode() == after
    else:
        assert "\n" not in written.decode().replace("\r\n", "")


@pytest.mark.parametrize(
    "value", ["", " a", "a ", "a  b", "a\nb", "a\u00a0b", "a\x07b", "a\x7f", "a\ufffe", "n" * 65]
)
def test_the_model_has_only_text_that_codex_shows_unchanged(value: str) -> None:
    with pytest.raises(Rejected) as refusal:
        _ = named(value)
    assert refusal.value.code == "INVALID_SHAPE"


def test_the_model_states_at_least_one_value() -> None:
    with pytest.raises(Rejected):
        _ = SkillPresentation()


def kit(root: Path, presentation: SkillPresentation | None, openai: str | None) -> Plugin:
    place = root / "kit/skills/deploy"
    (place / "agents").mkdir(parents=True)
    _ = (place / "SKILL.md").write_text("---\nname: deploy\ndescription: Ship.\n---\nShip.\n")
    if openai is not None:
        _ = (place / "agents/openai.yaml").write_text(openai)
    skill = Skill(
        "deploy",
        "skills/deploy",
        invocation=Invocation.IMPLICIT,
        governs=(),
        presentation=presentation,
    )
    return Plugin("kit", LocalSource("kit"), version="1.0.0", components=(skill,))


def projected(host: str, origin: str, root: Path, plugin: Plugin) -> Projection:
    market = Marketplace(origin, "tools", (plugin,), owner=Person("Tools"))
    return HOSTS[host].project(market, root)


def stated(projection: Projection) -> str | None:
    found = [file for path, file in projection.files.items() if path.endswith("openai.yaml")]
    return found[0].data.decode() if found else None


def about(projection: Projection) -> list[tuple[str, str, str]]:
    return [
        (finding.code.value, finding.subject, finding.detail)
        for finding in projection.findings
        if is_about_looks(finding)
    ]


def is_about_looks(finding: Finding) -> bool:
    return "display_name" in finding.detail or " looks" in finding.detail


def test_codex_reads_back_an_escape_that_a_prompt_names() -> None:
    wanted = SkillPresentation(default_prompt=r"Explain the literal escape \ud800")
    assert read(write(None, wanted, WHERE), WHERE) == Interface(wanted, ())


def test_a_new_file_makes_the_ignored_frontmatter_count(tmp_path: Path) -> None:
    """Codex reads no frontmatter, but an ingest compares it with each `openai.yaml`."""
    plugin = kit(tmp_path, EVERY, None)
    header = "---\nname: deploy\ndescription: Ship.\ndisable-model-invocation: true\n---\nShip.\n"
    _ = (tmp_path / "kit/skills/deploy/SKILL.md").write_text(header)
    result = projected("codex", "codex", tmp_path, plugin)
    for name, file in result.files.items():
        place = tmp_path / "tree" / name
        place.parent.mkdir(parents=True, exist_ok=True)
        _ = place.write_bytes(file.data)
    [found] = check(HOSTS["codex"], tmp_path / "tree").market.plugins
    [skill] = found.of(Skill)
    assert (skill.invocation, skill.presentation) == (Invocation.IMPLICIT, EVERY)


@pytest.mark.parametrize("origin", ["pi", "codex"])
def test_codex_gets_a_file_that_states_the_values(origin: str, tmp_path: Path) -> None:
    result = projected("codex", origin, tmp_path, kit(tmp_path, EVERY, None))
    assert stated(result) == BLOCK
    assert about(result) == [
        ("DERIVED", "skills/deploy/agents/openai.yaml", "States how the skill looks")
    ]


def test_the_ir_wins_over_the_file(tmp_path: Path) -> None:
    old = BLOCK.replace('"Deploy"', "Old")
    result = projected("codex", "codex", tmp_path, kit(tmp_path, EVERY, old))
    assert stated(result) == BLOCK
    assert about(result) == [
        (
            "REWRITTEN",
            "skills/deploy/agents/openai.yaml",
            "States how the skill looks as the IR does",
        )
    ]


@pytest.mark.parametrize("host", OTHERS)
def test_another_host_reports_each_value(host: str, tmp_path: Path) -> None:
    result = projected(host, "codex", tmp_path, kit(tmp_path, EVERY, None))
    assert stated(result) is None
    assert about(result) == [
        (
            "DROPPED",
            "skills/deploy",
            f"No {host} list shows display_name, short_description, default_prompt of a skill",
        )
    ]


@pytest.mark.parametrize("host", OTHERS)
def test_a_file_that_goes_along_agrees_with_the_ir(host: str, tmp_path: Path) -> None:
    old = BLOCK.replace('"Deploy"', "Old") + "  brand_color: '#123456'\n"
    result = projected(host, "codex", tmp_path, kit(tmp_path, EVERY, old))
    assert stated(result) == BLOCK + "  brand_color: '#123456'\n"
    dropped = [detail for code, _, detail in about(result) if code == "DROPPED"]
    assert dropped == [
        f"No {host} list shows display_name, short_description, default_prompt, brand_color "
        "of a skill"
    ]


def test_codex_shows_what_only_the_file_states(tmp_path: Path) -> None:
    """Claude does not read the file, so an ingest of its tree has no value for the IR."""
    result = projected("codex", "claude", tmp_path, kit(tmp_path, None, BLOCK))
    assert stated(result) == BLOCK
    assert about(result) == [
        (
            "DERIVED",
            "skills/deploy/agents/openai.yaml",
            "For Codex, this file states display_name, short_description, default_prompt, which "
            "the IR does not",
        )
    ]


@pytest.mark.parametrize("document", ["dependencies: {}\ndependencies: {}\n", "other: Use: x\n"])
def test_no_value_goes_into_a_file_that_codex_ignores(document: str) -> None:
    assert read(document.encode(), WHERE) == Interface(None, ())
    with pytest.raises(Rejected) as refusal:
        _ = write(document.encode(), EVERY, WHERE)
    assert refusal.value.code == "UNDECIDABLE_POLICY"


def test_codex_keeps_a_value_that_the_ir_of_codex_does_not_state(tmp_path: Path) -> None:
    openai = "interface:\n  display_name: Deploy\n  brand_color: '#123456'\n"
    result = projected("codex", "codex", tmp_path, kit(tmp_path, None, openai))
    assert [detail for _, _, detail in about(result)] == [
        "For Codex, this file states display_name, which the IR does not"
    ]


@pytest.mark.parametrize("host", OTHERS)
def test_another_host_reports_what_only_the_file_of_codex_states(host: str, tmp_path: Path) -> None:
    result = projected(host, "codex", tmp_path, kit(tmp_path, named("Deploy"), BLOCK))
    assert about(result) == [
        (
            "DROPPED",
            "skills/deploy",
            f"No {host} list shows display_name, short_description, default_prompt of a skill",
        )
    ]


def test_a_value_that_the_ir_replaces_is_no_value_of_the_file(tmp_path: Path) -> None:
    openai = "interface:\n  display_name: 5\n"
    result = projected("codex", "claude", tmp_path, kit(tmp_path, named("Deploy"), openai))
    assert [code for code, _, _ in about(result)] == ["REWRITTEN"]


@pytest.mark.parametrize("value", ["Deploy", "5", "[a]"])
def test_a_codex_tree_is_in_normal_form(value: str, tmp_path: Path) -> None:
    openai = f"interface:\n  display_name: {value}\n"
    result = projected("codex", "pi", tmp_path, kit(tmp_path, None, openai))
    for name, file in result.files.items():
        place = tmp_path / "tree" / name
        place.parent.mkdir(parents=True, exist_ok=True)
        _ = place.write_bytes(file.data)
    [plugin] = check(HOSTS["codex"], tmp_path / "tree").market.plugins
    [skill] = plugin.of(Skill)
    assert skill.presentation == (named("Deploy") if value == "Deploy" else None)
