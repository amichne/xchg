"""The issues that the last job of `host-drift.yml` opens."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from test_host_record import BASIS, STOP, TIMED_OUT, row

from xchg.hostrecord import (
    CONTRADICTION,
    Basis,
    Concluded,
    Confirmed,
    EventFeature,
    PlaceFeature,
    Ran,
    Record,
    Regressed,
    SameArtifact,
    Unstable,
    Version,
    Withheld,
    WithheldReason,
)
from xchg.hostrecordjson import encode_record
from xchg.jsonvalue import JsonObject, Rejected, array, dumps, load, obj, text
from xchglive.driftcli import main
from xchglive.notice import known, notices

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hostrecord import Result, Row

AUTHOR = "github-actions[bot]"
NO_CONTROL = Withheld(WithheldReason.NO_CONTROL)
STOP_FEATURE = EventFeature.HOOK_EVENT_STOP
PLACE = PlaceFeature.HOOKS_MANIFEST_FILE


def of(case: str, result: Result, version: str = "0.181.0", *, second: int = 0) -> Row:
    base = row(version)
    at = replace(base.ran_at, text=f"2027-01-02T03:04:{second:02}Z")
    return replace(base, subject=replace(base.subject, case=case), ran_at=at, result=result)


def regressed(case: str, *scope: PlaceFeature, version: str = "0.181.0") -> Row:
    outcome = Regressed((STOP,), (), frozenset({STOP_FEATURE, *scope}))
    return of(case, Concluded(outcome, Ran()), version)


def record(*rows: Row) -> Record:
    return Record(1, rows)


def keys(*rows: Row) -> list[str]:
    return [each.key for each in notices(record(*rows))]


def issue(body: str | None, author: str = AUTHOR) -> JsonObject:
    return {"number": 1, "state": "closed", "user": {"login": author}, "body": body}


def listed(*issues: JsonObject) -> bytes:
    """As `gh api --paginate --slurp` prints them: an array of pages."""
    return dumps([[], list(issues)])


def test_each_host_version_and_scope_has_one_notice() -> None:
    assert keys(
        regressed("b"),
        regressed("a"),
        regressed("c", PLACE),
        regressed("a", version="0.182.0"),
        of("d", NO_CONTROL),
        of("e", Withheld(WithheldReason.CONTROL_DIFFERED)),
    ) == [
        "codex 0.181.0 REGRESSED HOOKS_MANIFEST_FILE HOOK_EVENT_STOP",
        "codex 0.181.0 REGRESSED HOOK_EVENT_STOP",
        "codex 0.181.0 WITHHELD",
        "codex 0.182.0 REGRESSED HOOK_EVENT_STOP",
    ]


def test_the_text_has_the_cases_and_no_hook_text() -> None:
    """A host writes the marker of a run, so its text stays out."""
    hostile = replace(STOP, marker="@everyone <script>")
    outcome = Regressed((), (hostile,), frozenset({STOP_FEATURE}))
    (notice,) = notices(record(of("b", Concluded(outcome, Ran())), regressed("a")))
    assert notice.title == "codex 0.181.0 regressed: HOOK_EVENT_STOP"
    assert notice.body.index("`a`") < notice.body.index("`b`")
    assert "`HOOK_EVENT_STOP`" in notice.body
    assert "https://github.com/o/r/actions/runs/1" in notice.body
    assert "everyone" not in notice.body + notice.title


def test_a_withheld_case_has_its_reason() -> None:
    (notice,) = notices(record(of("a", NO_CONTROL)))
    assert notice.title == "codex 0.181.0 has cases without a result that counts"
    assert "- `a`: `NO_CONTROL`" in notice.body


@pytest.mark.parametrize(
    "rows",
    [
        (row("0.181.0"),),
        (of("a", TIMED_OUT),),
        (of("a", Concluded(Unstable((STOP,), (), frozenset({STOP_FEATURE})), Ran())),),
        (of("a", NO_CONTROL), of("a", Concluded(Confirmed(), Ran()), second=1)),
    ],
    ids=["confirmed", "inconclusive", "unstable", "withheld, then confirmed"],
)
def test_nothing_else_has_a_notice(rows: tuple[Row, ...]) -> None:
    assert keys(*rows) == []


def test_a_contradiction_has_a_notice_beside_the_outcome_that_it_doubts() -> None:
    """It names the version that ran, and not each version of the same binary."""
    assert keys(regressed("a"), of("a", CONTRADICTION, "0.182.0", second=1)) == [
        "codex 0.181.0 REGRESSED HOOK_EVENT_STOP",
        "codex 0.182.0 CONTRADICTED",
    ]


def test_a_try_without_a_result_does_not_hide_a_withheld_one() -> None:
    """The job that was to open the issue can have failed in between."""
    assert keys(of("a", NO_CONTROL), of("a", TIMED_OUT, second=1)) == ["codex 0.181.0 WITHHELD"]


def test_a_contradiction_is_not_hidden_by_an_earlier_withheld_case() -> None:
    withheld, contradicted = notices(record(of("b", NO_CONTROL), of("a", CONTRADICTION)))[::-1]
    assert known(listed(issue(withheld.body))) == {withheld.key}
    assert contradicted.key == "codex 0.181.0 CONTRADICTED"
    assert contradicted.title == "codex 0.181.0 contradicts the record"
    assert "- `a`" in contradicted.body


def test_a_result_of_one_file_for_two_versions_has_a_notice_for_each() -> None:
    copied = replace(
        regressed("a", version="0.182.0"),
        result=Concluded(
            Regressed((STOP,), (), frozenset({STOP_FEATURE})), SameArtifact(Version("0.181.0"))
        ),
    )
    assert keys(regressed("a"), copied) == [
        "codex 0.181.0 REGRESSED HOOK_EVENT_STOP",
        "codex 0.182.0 REGRESSED HOOK_EVENT_STOP",
    ]


def test_another_basis_gives_no_second_notice() -> None:
    first = regressed("a")
    other = Basis("sha256:" + "9" * 64)
    assert other != BASIS
    again = replace(first, subject=replace(first.subject, basis=other))
    (notice,) = notices(record(first, again))
    assert notice.body.count("`a`") == 1


def test_only_an_issue_of_the_workflow_counts() -> None:
    """Anyone can open an issue with the marker, and it would hide a regression."""
    (notice,) = notices(record(regressed("a")))
    assert known(listed(issue(notice.body))) == {notice.key}
    assert known(listed(issue(notice.body, "someone"), issue(None), issue("text"))) == frozenset()
    assert known(listed({**issue(notice.body), "user": None})) == frozenset()


def test_a_list_of_issues_in_another_shape_rejects() -> None:
    with pytest.raises(Rejected):
        _ = known(b'{"message": "Not Found"}')


def test_the_command_prints_what_is_new(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    held = record(regressed("a"), of("b", NO_CONTROL))
    first, second = notices(held)
    _ = (tmp_path / "record.json").write_bytes(dumps(encode_record(held)))
    _ = (tmp_path / "issues.json").write_bytes(listed(issue(first.body)))
    places = ["--record", str(tmp_path / "record.json"), "--issues", str(tmp_path / "issues.json")]
    assert main(["notice", *places]) == 0
    output = obj(load(capsys.readouterr().out.encode(), "output"), "output")
    shown = [obj(each, "issue") for each in array(output["issues"], "issues")]
    assert [(text(each["title"], "title"), each["body"]) for each in shown] == [
        (second.title, second.body)
    ]
