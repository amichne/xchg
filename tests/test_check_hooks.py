"""What `check` says about the registered hook files that xchg's hook model cannot read."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest
from support import ALL_CASES, INGEST_CASES, ROOT, case_spec, market

from xchg import ir
from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.hosts.base import hook_components
from xchg.jsonvalue import Rejected, dumps
from xchg.nativehooks import HookHost, SpellingOnly, Unmodeled, parse
from xchg.normal import check

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject

CASES = ROOT / "conformance/cases"
HOSTED = [case for case in INGEST_CASES if case_spec(case)[0] in set(HookHost)]


def unread(case: Path) -> list[tuple[str, str, str]]:
    checked = check(HOSTS[case_spec(case)[0]], case / "input")
    return [(f.plugin, f.subject, f.detail) for f in checked.findings if f.code is Code.UNREAD]


def entry(feature: str) -> str:
    return (
        f"UNMODELED {feature}: xchg does not model this part, so a projection to another host "
        "with hook files drops each hook that has it"
    )


FIELD = (
    "UNMODELED EXTRA_FIELD: xchg does not model this field, so a projection to another host "
    "with hook files drops it, unless something else uses the file"
)


def test_check_reports_the_copilot_hook_that_no_other_host_can_receive() -> None:
    """The `preToolUse` hook of the same file is read, so it has no finding."""
    assert unread(CASES / "copilot-basic") == [
        ("pair", "hooks.json:sessionStart[0].powershell", entry("POWERSHELL"))
    ]


def test_check_reports_each_unread_part_of_each_codex_hook_file() -> None:
    session, turn = "hooks/session.hooks.json", "hooks/turn.hooks.json"
    assert unread(CASES / "codex-unread-hooks") == [
        (
            "notes",
            f"{session}:SessionStart[2].hooks[0].additionalContextLimit",
            entry("EXTRA_FIELD"),
        ),
        ("notes", f"{turn}.description", FIELD),
    ]


def test_the_unread_case_holds_a_hook_that_is_read_in_another_spelling() -> None:
    """Without one, the case would not show that such a hook has no finding."""
    path = "input/.agents/plugins/notes/hooks/session.hooks.json"
    read = parse(HookHost.CODEX, (CASES / "codex-unread-hooks" / path).read_bytes())
    assert [type(found) for found in read if isinstance(found, SpellingOnly)] == [SpellingOnly]


@pytest.mark.parametrize("name", ["claude-basic", "codex-basic", "codex-stored-components"])
def test_check_reports_no_unread_hook_when_each_registered_one_is_modeled(name: str) -> None:
    assert unread(CASES / name) == []


@pytest.mark.parametrize("host", ["amp", "pi"])
def test_check_reports_no_unread_hook_on_a_host_without_hook_files(host: str) -> None:
    case = CASES / f"{host}-basic"
    assert list((case / "input").rglob("*hooks.json"))
    assert unread(case) == []


def codex_tree(root: Path, name: str, data: bytes) -> Path:
    """The tree of `codex-basic` with other bytes in one file of its plugin."""
    _ = shutil.copytree(CASES / "codex-basic/input", root / "input")
    _ = (root / "input/.agents/plugins/notes" / name).write_bytes(data)
    return root / "input"


def hook_file(hooks: Json) -> bytes:
    return dumps({"hooks": hooks})


def test_check_says_that_only_the_last_of_equal_commands_can_convert(tmp_path: Path) -> None:
    source = tmp_path / "input"
    _ = shutil.copytree(CASES / "claude-basic/input", source)
    hook: Json = {"type": "command", "command": "true"}
    (file,) = source.rglob("hooks.json")
    _ = file.write_bytes(hook_file({"Stop": [{"hooks": [hook]}, {"hooks": [hook]}]}))
    found = [f for f in check(HOSTS["claude"], source).findings if f.code is Code.UNREAD]
    assert [(f.subject, f.detail) for f in found] == [
        (
            "hooks/hooks.json:Stop[0].hooks[0].command",
            "UNMODELED REPEATED_COMMAND: the host runs equal commands for one event only once, "
            "and this one does not convert",
        )
    ]


def test_both_commands_name_the_hooks_of_an_event_that_claude_refuses(tmp_path: Path) -> None:
    source = tmp_path / "input"
    _ = shutil.copytree(CASES / "claude-basic/input", source)
    hook: JsonObject = {"type": "command", "command": "true"}
    (file,) = source.rglob("hooks.json")
    _ = file.write_bytes(
        hook_file({"Stop": [{"hooks": [hook]}, {"hooks": [{**hook, "if": None}]}]})
    )
    why = "no hook of this event, because it refuses a value of the file"
    claude = HOSTS["claude"]
    (unread,) = (f for f in check(claude, source).findings if "REFUSED_EVENT" in f.detail)
    assert (unread.code, unread.subject) == (Code.UNREAD, "hooks/hooks.json:Stop[0]")
    assert why in unread.detail
    crossed = HOSTS["codex"].project(claude.ingest(source), source).findings
    (dropped,) = (f for f in crossed if "REFUSED_EVENT" in f.detail)
    assert (dropped.code, dropped.subject) == (Code.DROPPED, "hooks/hooks.json:Stop[0]")
    assert why in dropped.detail


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"{", "INVALID_JSON"),
        (b"\xff", "NOT_UTF_8"),
        (hook_file([]), "INVALID_SHAPE"),
        (hook_file({"SessionStart": {}}), "INVALID_SHAPE"),
    ],
    ids=["no JSON", "no UTF-8", "no events", "no list of entries"],
)
def test_check_rejects_a_malformed_hook_file_like_a_projection_to_another_host(
    data: bytes, code: str, tmp_path: Path
) -> None:
    source, codex = codex_tree(tmp_path, "hooks/session.hooks.json", data), HOSTS["codex"]
    with pytest.raises(Rejected) as crossed:
        _ = HOSTS["claude"].project(codex.ingest(source), source)
    with pytest.raises(Rejected) as checked:
        _ = check(codex, source)
    assert checked.value.code == code
    assert str(checked.value) == str(crossed.value)


def test_check_does_not_read_a_hook_file_that_the_host_does_not_register(tmp_path: Path) -> None:
    source = codex_tree(tmp_path, "hooks/hooks.json", b"{")
    assert not check(HOSTS["codex"], source).findings


def unmodeled(case: Path) -> set[tuple[str, str, str]]:
    """Each entry of the registered hook files that `parse` cannot read, from the input tree."""
    host = HookHost(case_spec(case)[0])
    found: set[tuple[str, str, str]] = set()
    for plugin in market(case).plugins:
        for hooks in hook_components(plugin):
            assert isinstance(plugin.source, ir.LocalSource)
            data = (case / "input" / plugin.source.path / hooks.path).read_bytes()
            for item in parse(host, data):
                if isinstance(item, Unmodeled):
                    # A field of the file is no part of an event, so it has no index.
                    mark = ":" if "[" in item.where else "."
                    subject = f"{hooks.path}{mark}{item.where}"
                    found.add((plugin.name, subject, item.feature.value))
    return found


@pytest.mark.parametrize("case", HOSTED, ids=lambda c: c.name)
def test_check_reports_exactly_the_entries_that_the_model_cannot_read(case: Path) -> None:
    reported = [
        (plugin, subject, detail.removeprefix("UNMODELED ").partition(":")[0])
        for plugin, subject, detail in unread(case)
    ]
    assert len(reported) == len(set(reported))
    assert set(reported) == unmodeled(case)


def test_the_cases_have_an_unread_entry_after_the_first_hook_file() -> None:
    """Without one, the test above could not tell when `check` reads only the first file."""
    files = {
        case.name: [
            hooks.path for plugin in market(case).plugins for hooks in hook_components(plugin)
        ]
        for case in HOSTED
    }
    assert any(
        subject.startswith(path)
        for case in HOSTED
        for _, subject, _ in unmodeled(case)
        for path in files[case.name][1:]
    )


def test_a_projection_reports_no_value_as_unread() -> None:
    """Only `check` does, because a projection to another host reports what it drops."""
    for case in ALL_CASES:
        for path in (case / "expected").glob("*.findings.json"):
            assert '"UNREAD"' not in path.read_text(), path
