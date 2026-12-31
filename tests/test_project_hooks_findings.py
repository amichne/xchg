"""Each outcome of a translated hook entry becomes a finding that needs no other file to read."""

from __future__ import annotations

from itertools import product
from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.findings import Code, Finding
from xchg.hookbinding import EverySource, OnlySources, Payload, SessionSource, Tool
from xchg.hooktranslate import (
    Accounted,
    Dropped,
    FilesTranslated,
    NoFileKept,
    NotWritten,
    SourceFile,
    Translated,
    encode,
    findings,
    translate,
    translate_files,
)
from xchg.jsonvalue import Rejected, array, dumps, load, member, obj
from xchg.nativehooks import Field, HookHost, MissingRows, ToolWithPayload, Unmodeled, parse

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject

CASES = sorted((ROOT / "conformance/hooks/translations").iterdir())
CLAUDE, CODEX, COPILOT = HookHost


def grouped(command: str, matcher: str | None = None, **fields: Json) -> Json:
    filtered: JsonObject = {} if matcher is None else {"matcher": matcher}
    return {**filtered, "hooks": [{"type": "command", "command": command, **fields}]}


def flat(command: str, **fields: Json) -> Json:
    return {"type": "command", "bash": command, **fields}


def file(path: str, hooks: JsonObject, **fields: Json) -> SourceFile:
    return SourceFile(path, dumps({**fields, "hooks": hooks}))


def reported(source: HookHost, target: HookHost, *files: SourceFile) -> list[tuple[str, str, str]]:
    return [
        (finding.code.value, finding.subject, finding.detail)
        for each in translate_files(source, target, files).files
        for entry in each.entries
        for finding in findings("kit", entry)
    ]


SHOWN: list[tuple[HookHost, HookHost, SourceFile, tuple[str, str, str]]] = [
    (
        CODEX,
        CLAUDE,
        file("h.json", {"PreToolUse": [grouped("true", "Bash")]}),
        (
            "REWRITTEN",
            "h.json:PreToolUse[0]",
            "TOOLS_NOT_PROVEN NOT_STATED to NARROWER: the hook can start for other tools",
        ),
    ),
    (
        CLAUDE,
        COPILOT,
        file("h.json", {"SessionStart": [grouped("true", "resume|startup")]}),
        (
            "REWRITTEN",
            "h.json:SessionStart[0]",
            "SOURCES_WIDENED STARTUP RESUME to EVERY: the hook runs on every session source",
        ),
    ),
    (
        CODEX,
        COPILOT,
        file("h.json", {"Stop": [grouped("a $PLUGIN_DATA", statusMessage="Tidy")]}),
        (
            "REWRITTEN",
            "h.json:Stop[0]",
            'STATUS_NOT_WRITTEN "Tidy": the target shows no status message for the hook; '
            "VARIABLE_NOT_DOCUMENTED PLUGIN_DATA: no page says that the target sets this variable",
        ),
    ),
    (
        CLAUDE,
        COPILOT,
        file("h.json", {"Stop": [grouped("a $CLAUDE_PROJECT_DIR")]}),
        (
            "REWRITTEN",
            "h.json:Stop[0]",
            "VARIABLE_NARROWER_SCOPE CLAUDE_PROJECT_DIR EVERY_HOOK to PLUGIN_HOOKS: "
            "the target may not set this variable for the hook",
        ),
    ),
    (
        CODEX,
        CLAUDE,
        file("h.json", {"Stop": [grouped("a $CLAUDE_PROJECT_DIR")]}),
        (
            "REWRITTEN",
            "h.json:Stop[0]",
            "VARIABLE_WIDER_SCOPE CLAUDE_PROJECT_DIR NO_ROW to EVERY_HOOK: "
            "the target sets this variable for more hooks",
        ),
    ),
    (
        COPILOT,
        CODEX,
        file("h.json", {"Stop": [flat("true"), flat("true", powershell="true")]}, version=1),
        (
            "DROPPED",
            "h.json:Stop[1].powershell",
            "UNMODELED POWERSHELL: xchg cannot translate this part, "
            "so the target file has no such entry",
        ),
    ),
    (
        CLAUDE,
        CODEX,
        file("h.json", {"Stop": [grouped("true")]}, description="Guards"),
        (
            "DROPPED",
            "h.json.description",
            "UNMODELED EXTRA_FIELD: xchg cannot translate this part, "
            "so the target file has no such entry",
        ),
    ),
    (
        COPILOT,
        CLAUDE,
        file("h.json", {"preToolUse": [flat("true", matcher="bash")]}, version=1),
        (
            "DROPPED",
            "h.json:preToolUse[0]",
            "MISSING_ROWS PAYLOAD CAMEL_CASE, TOOL SHELL CAMEL_CASE: xchg knows no claude form "
            "for this, so the target file has no such entry",
        ),
    ),
]


@pytest.mark.parametrize(
    ("source", "target", "read", "finding"), SHOWN, ids=[row[3][2].split(":")[0] for row in SHOWN]
)
def test_a_finding_names_the_place_the_code_and_the_values(
    source: HookHost, target: HookHost, read: SourceFile, finding: tuple[str, str, str]
) -> None:
    assert reported(source, target, read) == [finding]


def test_an_entry_that_stays_the_same_has_no_finding() -> None:
    assert reported(CLAUDE, CODEX, file("h.json", {"Stop": [grouped("true")]})) == []


def test_a_reason_names_an_optional_part_although_no_file_leads_to_it() -> None:
    (read,) = parse(CLAUDE, file("h.json", {"Stop": [grouped("true")]}).data)
    assert not isinstance(read, Unmodeled)
    sources = OnlySources(frozenset({SessionSource.FORK}), "test")
    tool = ToolWithPayload(Tool.FILE_EDIT, Payload.CAMEL_CASE)
    rows = (Payload.CAMEL_CASE, tool, sources, EverySource(), Field.STATUS)
    entry = Accounted("h.json:Stop[0]", Dropped(0, NotWritten(read, MissingRows(COPILOT, rows))))
    detail = (
        "MISSING_ROWS PAYLOAD CAMEL_CASE, TOOL FILE_EDIT CAMEL_CASE, SOURCES FORK, SOURCES EVERY, "
        "STATUS: xchg knows no copilot form for this, so the target file has no such entry"
    )
    assert findings("kit", entry) == (Finding("kit", Code.DROPPED, "h.json:Stop[0]", detail),)


def values(encoded: Json) -> set[str]:
    """Each code and each value of an outcome. The kind of a set of sources is no value."""
    match encoded:
        case dict():
            if encoded.get("type") == "ONLY":
                return values(encoded["names"])
            return {
                leaf for key, item in encoded.items() if key != "outcome" for leaf in values(item)
            }
        case list():
            return {leaf for item in encoded for leaf in values(item)}
        case str():
            return {encoded}
        case bool() | int() | float() | None:
            return set()


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_one_file_gives_the_same_as_translate_and_a_finding_for_each_loss(case: Path) -> None:
    stated = obj(load((case / "case.json").read_bytes(), case.name), case.name)
    source, target = (member(HookHost, stated[side], side) for side in ("source", "target"))
    data = (case / "input.json").read_bytes()
    translation = translate(source, target, data)
    result = translate_files(source, target, [SourceFile("h.json", data)])
    match result:
        case FilesTranslated(data=written):
            assert isinstance(translation, Translated)
            assert written == translation.data
        case NoFileKept():
            assert not isinstance(translation, Translated)
    (outcomes,) = result.files
    for entry, encoded in zip(
        outcomes.entries, array(encode(translation)["outcomes"], "outcomes"), strict=True
    ):
        lost = obj(encoded, "outcome")["outcome"] != "SAME"
        found = findings("kit", entry)
        assert len(found) == int(lost)
        for finding in found:
            assert "\n" not in finding.detail
            for value in values(encoded):
                assert value in f"{finding.subject} {finding.detail}"


def test_several_files_become_one_in_their_order_and_each_finding_names_its_file() -> None:
    first = file("a.json", {"SessionStart": [grouped("a", "startup")]})
    second = file("b.json", {"SessionStart": [grouped("b", "clear")], "Stop": [grouped("c")]})
    result = translate_files(CLAUDE, COPILOT, [first, second])
    assert isinstance(result, FilesTranslated)
    assert load(result.data, "written") == {
        "version": 1,
        "hooks": {"SessionStart": [flat("a"), flat("b")], "Stop": [flat("c")]},
    }
    assert [subject for _, subject, _ in reported(CLAUDE, COPILOT, first, second)] == [
        "a.json:SessionStart[0]",
        "b.json:SessionStart[0]",
    ]


def test_a_file_that_reopens_an_event_loses_the_entry_and_reports_it() -> None:
    first = file("a.json", {"SessionStart": [grouped("a")], "Stop": [grouped("b")]})
    second = file("b.json", {"SessionStart": [grouped("c")], "Stop": [grouped("d")]})
    result = translate_files(CLAUDE, CODEX, [first, second])
    assert isinstance(result, FilesTranslated)
    assert load(result.data, "written") == {
        "hooks": {"SessionStart": [grouped("a")], "Stop": [grouped("b"), grouped("d")]}
    }
    assert reported(CLAUDE, CODEX, first, second) == [
        (
            "DROPPED",
            "b.json:SessionStart[0]",
            "SPLIT_EVENT SESSION_START SNAKE_CASE: an earlier file has hooks for this event and "
            "then for another one, so the target file has no such entry",
        )
    ]


ROOTS = {CLAUDE: "CLAUDE_PLUGIN_ROOT", CODEX: "PLUGIN_ROOT", COPILOT: "PLUGIN_ROOT"}


@pytest.mark.parametrize(("source", "target"), product(HookHost, HookHost))
def test_a_file_names_each_root_variable_that_the_target_spells_otherwise(
    source: HookHost, target: HookHost
) -> None:
    command = "sh ${" + ROOTS[source] + "}/a.sh"
    entry = flat(command) if source is COPILOT else grouped(command)
    version: JsonObject = {"version": 1} if source is COPILOT else {}
    read = file("h.json", {"Stop": [entry]}, **version)
    result = translate_files(source, target, [read])
    assert isinstance(result, FilesTranslated)
    assert ("${" + ROOTS[target] + "}").encode() in result.data
    (outcomes,) = result.files
    assert outcomes.roots == (() if ROOTS[source] == ROOTS[target] else (ROOTS[source],))


def test_a_spelling_that_the_target_also_writes_is_no_change_of_the_root() -> None:
    """Codex also reads Claude's variable, and only a kept command counts."""
    command = "$CLAUDE_PLUGIN_ROOT/a.sh"
    kept, dropped = grouped(command), grouped("$PLUGIN_ROOT/a.sh", "other")
    read = file("h.json", {"SessionStart": [kept, dropped]})
    result = translate_files(CODEX, CLAUDE, [read])
    assert isinstance(result, FilesTranslated)
    assert [outcomes.roots for outcomes in result.files] == [()]


def test_a_rejection_names_the_file() -> None:
    good = file("a.json", {"Stop": [grouped("a")]})
    bad = SourceFile("b.json", b'{"hooks": {"Stop": {}}}')
    with pytest.raises(Rejected, match=r"^b\.json: ") as outcome:
        _ = translate_files(CLAUDE, CODEX, [good, bad])
    assert outcome.value.code == "INVALID_SHAPE"
