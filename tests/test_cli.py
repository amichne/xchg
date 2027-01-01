"""The public command: outcomes, exit codes, and no output after a rejection."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest
from support import ROOT, tree

if TYPE_CHECKING:
    from pathlib import Path

COMMAND = ROOT / "bin/xchg"
CLAUDE_INPUT = ROOT / "conformance/cases/claude-basic/input"
USAGE_ERROR = 2


def run(*args: str | Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(COMMAND), *map(str, args)],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def rejection(result: subprocess.CompletedProcess[str]) -> str:
    """The rejection code; xchg prints its outcome last, after any launcher warning."""
    assert result.returncode == 1, result.stderr
    assert result.stdout == ""
    outcome = json.loads(result.stderr.splitlines()[-1])
    assert outcome["type"] == "REJECTED"
    return outcome["code"]


def test_a_launcher_warning_before_the_outcome_does_not_hide_it() -> None:
    warning = "warning: a launcher option is deprecated\n"
    outcome = json.dumps({"type": "REJECTED", "code": "UNSAFE_PATH", "message": "no"}) + "\n"
    result = subprocess.CompletedProcess(["xchg"], 1, stdout="", stderr=warning + outcome)
    assert rejection(result) == "UNSAFE_PATH"


def test_convert_from_another_directory_into_an_awkward_path(tmp_path: Path) -> None:
    out = tmp_path / "out dir $(echo nope) & more"
    result = run(
        "convert",
        "--from",
        "claude",
        "--to",
        "codex",
        "--source",
        CLAUDE_INPUT,
        "--out",
        out,
        cwd=tmp_path,
    )

    assert result.returncode == 0, result.stderr
    outcome = json.loads(result.stdout)
    assert outcome["type"] == "PROJECTED"
    assert outcome["out"] == str(out)
    assert (out / ".agents/plugins/review-kit/.codex-plugin/plugin.json").is_file()
    assert not list(tmp_path.glob(".xchg-*"))


def test_ingest_then_project_equals_convert(tmp_path: Path) -> None:
    ingested = run("ingest", "--from", "claude", "--source", CLAUDE_INPUT, cwd=tmp_path)
    assert ingested.returncode == 0, ingested.stderr
    document = tmp_path / "market.ir.json"
    _ = document.write_text(ingested.stdout)

    projected = run(
        "project",
        "--to",
        "codex",
        "--ir",
        document,
        "--source",
        CLAUDE_INPUT,
        "--out",
        tmp_path / "a",
        cwd=tmp_path,
    )
    converted = run(
        "convert",
        "--from",
        "claude",
        "--to",
        "codex",
        "--source",
        CLAUDE_INPUT,
        "--out",
        tmp_path / "b",
        cwd=tmp_path,
    )

    assert projected.returncode == converted.returncode == 0
    assert tree(tmp_path / "a") == tree(tmp_path / "b")


def test_missing_source_is_rejected(tmp_path: Path) -> None:
    result = run("ingest", "--from", "claude", "--source", tmp_path / "absent", cwd=tmp_path)
    assert rejection(result) == "UNSAFE_PATH"


def test_unknown_host_is_a_usage_error(tmp_path: Path) -> None:
    result = run("ingest", "--from", "vscode", "--source", CLAUDE_INPUT, cwd=tmp_path)
    assert result.returncode == USAGE_ERROR


def test_existing_output_is_never_replaced(tmp_path: Path) -> None:
    out = tmp_path / "taken"
    out.mkdir()
    _ = (out / "keep.txt").write_text("mine")
    result = run(
        "convert",
        "--from",
        "claude",
        "--to",
        "codex",
        "--source",
        CLAUDE_INPUT,
        "--out",
        out,
        cwd=tmp_path,
    )

    assert rejection(result) == "OUTPUT_EXISTS"
    assert tree(out) == {"keep.txt": (b"mine", False)}


def test_output_inside_the_source_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _ = shutil.copytree(CLAUDE_INPUT, source)
    result = run(
        "convert",
        "--from",
        "claude",
        "--to",
        "codex",
        "--source",
        source,
        "--out",
        source / "out",
        cwd=tmp_path,
    )
    assert rejection(result) == "UNSAFE_PATH"


def test_symbolic_link_in_a_plugin_is_rejected_without_output(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _ = shutil.copytree(CLAUDE_INPUT, source)
    (source / "plugins/review-kit/escape").symlink_to("/etc")
    result = run(
        "convert",
        "--from",
        "claude",
        "--to",
        "codex",
        "--source",
        source,
        "--out",
        tmp_path / "out",
        cwd=tmp_path,
    )

    assert rejection(result) == "UNSAFE_PATH"
    assert not (tmp_path / "out").exists()


def test_missing_component_files_are_rejected_without_output(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _ = shutil.copytree(CLAUDE_INPUT, source)
    document = tmp_path / "market.ir.json"
    ingested = run("ingest", "--from", "claude", "--source", source, cwd=tmp_path)
    _ = document.write_text(ingested.stdout)
    shutil.rmtree(source / "plugins/review-kit/skills")

    result = run(
        "project",
        "--to",
        "codex",
        "--ir",
        document,
        "--source",
        source,
        "--out",
        tmp_path / "out",
        cwd=tmp_path,
    )

    assert rejection(result) == "MISSING_COMPONENT"
    assert not (tmp_path / "out").exists()
    assert not list(tmp_path.glob(".xchg-*"))


def test_verify_accepts_a_fresh_projection_and_rejects_an_edit(tmp_path: Path) -> None:
    out = tmp_path / "out"
    converted = run(
        "convert",
        "--from",
        "claude",
        "--to",
        "codex",
        "--source",
        CLAUDE_INPUT,
        "--out",
        out,
        cwd=tmp_path,
    )
    assert converted.returncode == 0, converted.stderr

    verified = run("verify", "--from", "codex", "--source", out, cwd=tmp_path)
    assert verified.returncode == 0, verified.stderr
    assert json.loads(verified.stdout) == {
        "type": "VERIFIED",
        "host": "codex",
        "marketplace": "example-tools",
        "plugins": 1,
    }

    skill = out / ".agents/plugins/review-kit/skills/review/SKILL.md"
    _ = skill.write_text(skill.read_text() + "edited\n")
    assert rejection(run("verify", "--from", "codex", "--source", out, cwd=tmp_path)) == (
        "LOCK_MISMATCH"
    )


def test_composed_sources_that_disagree_on_a_path_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "src"
    for name, text in (("a.md", "one\n"), ("b.md", "two\n")):
        path = source / "source" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(text)
    document = tmp_path / "market.ir.json"
    _ = document.write_text(
        json.dumps(
            {
                "type": "XCHG_MARKETPLACE",
                "schemaVersion": 4,
                "origin": "codex",
                "name": "clash",
                "plugins": [
                    {
                        "name": "solo",
                        "source": {"type": "COMPOSED"},
                        "components": [
                            {
                                "kind": "INSTRUCTION",
                                "name": "a",
                                "path": "notes.md",
                                "source": "source/a.md",
                            }
                        ],
                        "files": [{"path": "notes.md", "source": "source/b.md"}],
                    }
                ],
            }
        )
    )
    result = run(
        "project",
        "--to",
        "claude",
        "--ir",
        document,
        "--source",
        source,
        "--out",
        tmp_path / "out",
        cwd=tmp_path,
    )
    assert rejection(result) == "OUTPUT_CONFLICT"
    assert not (tmp_path / "out").exists()


def test_verify_requires_a_lock(tmp_path: Path) -> None:
    result = run("verify", "--from", "claude", "--source", CLAUDE_INPUT, cwd=tmp_path)
    assert rejection(result) == "MISSING_LOCK"


def test_check_reports_a_skill_name_that_two_plugins_register(tmp_path: Path) -> None:
    source = ROOT / "conformance/cases/amp-basic/input"
    result = run("check", "--from", "amp", "--source", source, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "type": "CHECKED",
        "host": "amp",
        "marketplace": "workshop",
        "plugins": 2,
        "findings": [
            {
                "plugin": "",
                "code": "DUPLICATE_NAME",
                "subject": "plan",
                "detail": "Skill registered by craft and craft-lite",
            }
        ],
    }
    assert list(tmp_path.iterdir()) == []


def test_check_rejects_a_tree_that_projection_would_change(tmp_path: Path) -> None:
    source = ROOT / "conformance/cases/claude-without-owner/input"
    result = run("check", "--from", "claude", "--source", source, cwd=tmp_path)
    assert rejection(result) == "NOT_NORMAL"
    assert "ir.owner.name: absent" in result.stderr


def test_invalid_catalog_json_is_rejected(tmp_path: Path) -> None:
    catalog = tmp_path / ".claude-plugin/marketplace.json"
    catalog.parent.mkdir()
    _ = catalog.write_text("{not json")
    result = run("ingest", "--from", "claude", "--source", tmp_path, cwd=tmp_path)
    assert rejection(result) == "INVALID_JSON"


def claude_tree(root: Path) -> Path:
    source = root / "source"
    _ = shutil.copytree(CLAUDE_INPUT, source)
    return source


def refused(command: str, source: Path, out: Path, origin: str = "claude") -> tuple[str, str]:
    """The code and message of a rejected command; a traceback has neither."""
    target = ["--to", "copilot", "--out", str(out)] if command == "convert" else []
    result = run(command, "--from", origin, "--source", source, *target, cwd=source.parent)
    code = rejection(result)
    assert not out.exists()
    return code, json.loads(result.stderr.splitlines()[-1])["message"]


@pytest.mark.parametrize("command", ["check", "ingest", "convert"])
@pytest.mark.parametrize(
    ("value", "code"),
    [
        ('"\\ud800"', "LONE_SURROGATE"),
        ('{"\\udfff": 1}', "LONE_SURROGATE"),
        ("[" * 100 + "]" * 100, "NESTING_TOO_DEEP"),
        ('{"a":' * 700 + "1" + "}" * 700, "NESTING_TOO_DEEP"),
        ("[" * 200_000 + "]" * 200_000, "NESTING_TOO_DEEP"),
    ],
    ids=["surrogate value", "surrogate key", "one level too deep", "deep", "very deep"],
)
def test_json_that_cannot_be_written_again_is_rejected_with_its_file(
    command: str, value: str, code: str, tmp_path: Path
) -> None:
    source = claude_tree(tmp_path)
    catalog = source / ".claude-plugin/marketplace.json"
    _ = catalog.write_text('{"limit": ' + value + "," + catalog.read_text().lstrip()[1:])
    actual, message = refused(command, source, tmp_path / "out")
    assert actual == code
    assert ".claude-plugin/marketplace.json" in message


@pytest.mark.parametrize("command", ["check", "ingest", "convert"])
def test_the_nearest_json_that_can_be_written_again_is_accepted(
    command: str, tmp_path: Path
) -> None:
    source = claude_tree(tmp_path)
    catalog = source / ".claude-plugin/marketplace.json"
    value = '["\\ud83d\\ude00", "' + "[" * 200 + '", ' + "[" * 98 + "]" * 98 + "]"
    _ = catalog.write_text('{"limit": ' + value + "," + catalog.read_text().lstrip()[1:])
    target = ["--to", "copilot", "--out", str(tmp_path / "out")] if command == "convert" else []
    result = run(command, "--from", "claude", "--source", source, *target, cwd=tmp_path)
    assert result.returncode == 0, result.stderr


def nested(levels: int) -> str:
    return "[" * levels + "]" * levels


@pytest.mark.parametrize(
    ("origin", "manifest"),
    [
        ("claude", ".claude-plugin/marketplace.json"),
        ("claude", "plugins/review-kit/.claude-plugin/plugin.json"),
        ("codex", ".agents/plugins/marketplace.json"),
        ("codex", ".agents/plugins/notes/.codex-plugin/plugin.json"),
        ("copilot", ".github/plugin/marketplace.json"),
        ("copilot", ".github/plugin/pair/plugin.json"),
        ("amp", ".amp/plugins/marketplace.json"),
        ("amp", ".amp/plugins/craft/package.json"),
        ("pi", ".pi/workshop/marketplace.json"),
        ("pi", ".pi/workshop/package.json"),
        ("pi", ".pi/workshop/craft/package.json"),
    ],
)
def test_the_ir_of_a_manifest_at_the_depth_limit_can_be_projected(
    origin: str, manifest: str, tmp_path: Path
) -> None:
    """The IR wraps a manifest's values in more levels than the manifest had."""
    source = tmp_path / "source"
    _ = shutil.copytree(ROOT / f"conformance/cases/{origin}-basic/input", source)
    for lock in source.rglob("xchg-lock.json"):
        lock.unlink()
    path = source / manifest
    _ = path.write_text('{"limit": ' + nested(99) + "," + path.read_text().lstrip()[1:])
    ingested = run("ingest", "--from", origin, "--source", source, cwd=tmp_path)
    assert ingested.returncode == 0, ingested.stderr
    assert nested(99) in "".join(ingested.stdout.split())
    document = tmp_path / "market.ir.json"
    _ = document.write_text(ingested.stdout)
    out = ("--source", source, "--out", tmp_path / "out")
    result = run("project", "--to", origin, "--ir", document, *out, cwd=tmp_path)
    assert result.returncode == 0, result.stderr


def test_an_ir_deeper_than_any_ingest_prints_is_rejected(tmp_path: Path) -> None:
    source = claude_tree(tmp_path)
    ingested = run("ingest", "--from", "claude", "--source", source, cwd=tmp_path)
    market = json.loads(ingested.stdout)
    market["plugins"][0]["extensions"] = {"claude": {"manifest": {"limit": "DEEP"}}}
    document = tmp_path / "market.ir.json"
    _ = document.write_text(json.dumps(market).replace('"DEEP"', nested(100)))
    out = ("--source", source, "--out", tmp_path / "out")
    result = run("project", "--to", "claude", "--ir", document, *out, cwd=tmp_path)
    assert rejection(result) == "NESTING_TOO_DEEP"
    assert "past 105 levels" in result.stderr


def sidecar(root: Path, governs: str) -> tuple[Path, str]:
    """A tree whose one skill has a `skill.json` with this `governs`, and the file's path."""
    source = root / "source"
    _ = shutil.copytree(ROOT / "conformance/cases/claude-governs/input", source)
    path = min(source.rglob("skill.json"))
    facts = json.loads(path.read_bytes()) | {"governs": "VALUE"}
    _ = path.write_text(json.dumps(facts).replace('"VALUE"', governs))
    return source, path.relative_to(source / "plugins/release-kit").as_posix()


@pytest.mark.parametrize("command", ["check", "ingest", "convert"])
@pytest.mark.parametrize(
    ("levels", "code"),
    [(99, "INVALID_SHAPE"), (100, "NESTING_TOO_DEEP")],
)
def test_a_sidecar_has_the_depth_limit_of_every_host_file(
    command: str, levels: int, code: str, tmp_path: Path
) -> None:
    """The object of the file is one level. Below the limit, the facts decide the code."""
    source, name = sidecar(tmp_path, nested(levels))
    actual, message = refused(command, source, tmp_path / "out")
    assert actual == code
    assert f"release-kit: {name}" in message


def test_projection_applies_the_depth_limit_to_a_sidecar_it_copies(tmp_path: Path) -> None:
    """The IR decides the facts, but projection still reads the file that it replaces."""
    source, name = sidecar(tmp_path, "[]")
    ingested = run("ingest", "--from", "claude", "--source", source, cwd=tmp_path)
    assert ingested.returncode == 0, ingested.stderr
    document = tmp_path / "market.ir.json"
    _ = document.write_text(ingested.stdout)
    _ = (source / "plugins/release-kit" / name).write_text(nested(101))
    out = tmp_path / "out"
    options = ("--ir", document, "--source", source, "--out", out)
    result = run("project", "--to", "codex", *options, cwd=tmp_path)
    assert rejection(result) == "NESTING_TOO_DEEP"
    assert f"release-kit: {name}" in result.stderr
    assert not out.exists()


@pytest.mark.parametrize(
    ("name", "code", "reason"),
    [
        ("agents/critic.md", "UNDECIDABLE_MODEL", ": the file is not UTF-8"),
        ("hooks/hooks.json", "NOT_UTF_8", " is not UTF-8"),
    ],
)
def test_a_translated_file_that_is_not_utf_8_is_rejected_by_name(
    name: str, code: str, reason: str, tmp_path: Path
) -> None:
    source = claude_tree(tmp_path)
    path = source / "plugins/review-kit" / name
    path.parent.mkdir(exist_ok=True)
    _ = path.write_bytes(b"---\nmodel: \xff\n---\n")
    assert refused("convert", source, tmp_path / "out") == (code, f"review-kit: {name}{reason}")


@pytest.mark.parametrize(
    ("origin", "entry"),
    [("amp", ".amp/plugins/craft/index.js"), ("pi", ".pi/workshop/craft/native.ts")],
)
def test_an_entrypoint_that_is_not_utf_8_is_rejected_by_name(
    origin: str, entry: str, tmp_path: Path
) -> None:
    source = tmp_path / "source"
    _ = shutil.copytree(ROOT / f"conformance/cases/{origin}-basic/input", source)
    path = source / entry
    _ = path.write_bytes(path.read_bytes() + b"// \xff\n")
    assert refused("ingest", source, tmp_path / "out", origin) == (
        "NOT_UTF_8",
        f"{entry} is not UTF-8",
    )


@pytest.mark.parametrize("command", ["check", "ingest", "convert"])
def test_a_file_name_that_is_not_utf_8_is_rejected(command: str, tmp_path: Path) -> None:
    source = claude_tree(tmp_path)
    try:
        _ = (source / "plugins/review-kit/a\udcff.md").write_text("")
    except OSError:
        pytest.skip("this filesystem stores only UTF-8 names")
    assert refused(command, source, tmp_path / "out")[0] == "UNSAFE_PATH"


def test_an_output_name_that_is_not_utf_8_is_rejected_before_writing(tmp_path: Path) -> None:
    source = claude_tree(tmp_path)
    assert refused("convert", source, tmp_path / "out\udcff")[0] == "UNSAFE_PATH"


@pytest.mark.parametrize(
    ("target", "path", "reason"),
    [
        ("pi", "agents", "is not a file"),
        ("pi", ".claude-plugin/plugin.json", "is in a path that claude owns"),
        ("copilot", ".claude-plugin/plugin.json", "is in a path that claude owns"),
    ],
)
def test_a_component_file_that_the_payload_lacks_is_rejected(
    target: str, path: str, reason: str, tmp_path: Path
) -> None:
    """A directory, or a manifest that projection regenerates, is not an agent file."""
    source = claude_tree(tmp_path)
    ingested = run("ingest", "--from", "claude", "--source", source, cwd=tmp_path)
    market = json.loads(ingested.stdout)
    components = market["plugins"][0]["components"]
    next(c for c in components if c["kind"] == "AGENT")["path"] = path
    document = tmp_path / "market.ir.json"
    _ = document.write_text(json.dumps(market))
    out = ("--source", source, "--out", tmp_path / "out")
    result = run("project", "--to", target, "--ir", document, *out, cwd=tmp_path)
    assert rejection(result) == "INVALID_SHAPE"
    assert f"{path} {reason}" in result.stderr
