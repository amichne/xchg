"""The table in docs/evaluation.md says what each host reads from every set of policy files."""

from __future__ import annotations

import json
from itertools import product, takewhile

import pytest
from support import ROOT

from xchg.hosts import HOSTS
from xchg.hosts.base import Convention, skill_at
from xchg.jsonvalue import Rejected
from xchg.paths import File

DOCUMENT = ROOT / "docs/evaluation.md"
HEADING = "## What each host accepts\n"
HEADER = (
    "| `skill.json` | `disable-model-invocation` | `user-invocable` | `agents/openai.yaml` "
    "| Claude, Copilot, Amp, Pi | Codex |\n| --- | --- | --- | --- | --- | --- |\n"
)
SIDECARS = (None, "IMPLICIT", "EXPLICIT_ONLY", "MODEL_ONLY")
FLAGS = (None, "false", "true")
OPENAI = {
    "no file": None,
    "allows": "policy:\n  allow_implicit_invocation: true\n",
    "forbids": "policy:\n  allow_implicit_invocation: false\n",
}
SILENT_OPENAI = "interface:\n  display_name: Deploy\n"


def files(
    sidecar: str | None, disable: str | None, user: str | None, openai: str | None
) -> dict[str, File]:
    keys = {"disable-model-invocation": disable, "user-invocable": user}
    stated = "".join(f"{key}: {value}\n" for key, value in keys.items() if value is not None)
    texts = {"SKILL.md": f"---\nname: deploy\n{stated}---\n"}
    if openai is not None:
        texts["agents/openai.yaml"] = openai
    if sidecar is not None:
        texts["skill.json"] = json.dumps(
            {"type": "SKILL_FACTS", "schemaVersion": 1, "invocation": sidecar, "governs": []}
        )
    return {f"skills/deploy/{name}": File(text.encode(), 0o644) for name, text in texts.items()}


def outcome(tree: dict[str, File], convention: Convention) -> str:
    """The policy that an ingest reads, or the code that it rejects with."""
    try:
        return skill_at(tree, "skills/deploy", convention, "kit").invocation.value
    except Rejected as rejection:
        return rejection.code


def rows() -> str:
    lines: list[str] = []
    for sidecar, disable, user, state in product(SIDECARS, FLAGS, FLAGS, OPENAI):
        tree = files(sidecar, disable, user, OPENAI[state])
        found = {name: outcome(tree, host.convention) for name, host in HOSTS.items()}
        codex = found.pop("codex")
        (others,) = set(found.values())
        cells = (sidecar or "no file", disable or "absent", user or "absent", state, others, codex)
        lines.append(f"| {' | '.join(cells)} |\n")
    return "".join(lines)


def test_the_golden_table_has_the_outcome_of_every_set_of_policy_files(*, update: bool) -> None:
    """The golden command rewrites the table, so a changed outcome shows in the review."""
    before, header, rest = DOCUMENT.read_text().partition(HEADER)
    assert HEADING in before, "docs/evaluation.md has no table of what each host accepts"
    table = "".join(takewhile(lambda line: line.startswith("|"), rest.splitlines(keepends=True)))
    if update:
        _ = DOCUMENT.write_text(before + header + rows() + rest.removeprefix(table))
        return
    assert table == rows()


@pytest.mark.parametrize("sidecar", SIDECARS)
@pytest.mark.parametrize("host", HOSTS)
def test_an_openai_file_without_a_policy_is_one_that_allows(host: str, sidecar: str | None) -> None:
    convention = HOSTS[host].convention
    for disable, user in product(FLAGS, FLAGS):
        silent = files(sidecar, disable, user, SILENT_OPENAI)
        allowing = files(sidecar, disable, user, OPENAI["allows"])
        assert outcome(silent, convention) == outcome(allowing, convention)
