"""`bin/drift run` with a stand-in for `sudo` and one for `npm`, as processes. No host starts here."""

from __future__ import annotations

import json
import os
import shutil
import sys
from typing import TYPE_CHECKING

import pytest
from support import ROOT
from test_drift_cli import NOW, OLD, SIDES, WORK
from test_host_record import EMPTY

from xchg.hostrecord import (
    Gap,
    Identified,
    Inconclusive,
    LiveHost,
    Record,
    StopCode,
    Unidentified,
)
from xchg.hostrecordjson import decode_record, encode_record
from xchg.jsonvalue import JsonObject, dumps, load, obj
from xchglive import bench
from xchglive.artifact import read_artifact
from xchglive.driftcli import main
from xchglive.hosts import driver_of
from xchglive.install import Pin, Release
from xchglive.transcript import HostRan, Transcript, decode

if TYPE_CHECKING:
    from pathlib import Path


ONE, TWO, THREE = "0.181.0", "0.182.0", "0.183.0"
CASES = len(SIDES)


class Leg:
    """What the job of one host has: the choice, the record, and the tools on its `PATH`."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folder = folder
        self.tools, self.python = folder / "tools", folder / "python"
        for each in (self.tools, self.python):
            each.mkdir()
        for name in ("sudo", "npm"):
            path = self.tools / name
            _ = path.write_text(
                f'#!/bin/sh\nexec "{sys.executable}" "{ROOT}/tests/standins.py" "{folder}" {name} "$@"\n'
            )
            path.chmod(0o755)
        monkeypatch.setenv("PATH", f"{self.tools}{os.pathsep}/usr/bin{os.pathsep}/bin")
        record = folder / "record/v1/record.json"
        record.parent.mkdir(parents=True)
        _ = record.write_bytes(dumps(encode_record(EMPTY)))

    def run(self, *versions: str, plan: dict[str, list[str]] | None = None, **options: str) -> int:
        """`plan` has what each run of a version does, and which other steps fail."""
        _ = (self.folder / "plan.json").write_text(json.dumps(plan or {}))
        chosen = [{"version": each, "publishedAt": "2026-12-02T00:00:00Z"} for each in versions]
        choice = {"host": "codex", "mode": "NAMED", "chosen": chosen}
        document = {"schemaVersion": 1, "now": NOW, "sequence": 0, "hosts": [choice]}
        _ = (self.folder / "choice.json").write_text(json.dumps(document))
        places = {
            "--choice": "choice.json",
            "--record": "record",
            "--hosts": "hosts",
            "--python": "python",
            "--transcript": "transcript.json",
            "--log": "log.txt",
        }
        return main(
            [
                *("run", "--host", "codex", "--user", "nobody"),
                *("--commit", WORK.commit.text, "--run", WORK.run.url),
                *(
                    word
                    for name, file in places.items()
                    for word in (name, str(self.folder / file))
                ),
                *(word for name, value in options.items() for word in (f"--{name}", value)),
            ]
        )

    @property
    def transcript(self) -> Transcript:
        return decode((self.folder / "transcript.json").read_bytes())

    @property
    def log(self) -> str:
        return (self.folder / "log.txt").read_text()

    def calls(self, name: str) -> list[list[str]]:
        lines = (self.folder / "calls").read_text().splitlines()
        return [words for each in lines if (words := json.loads(each))[0] == name]

    def publish(self) -> Record:
        """Judge the transcript again, as the job that can write does."""
        place = ["--record", str(self.folder / "record"), "--out", str(self.folder / "record")]
        job = ["--commit", WORK.commit.text, "--now", NOW, "--run", WORK.run.url]
        file = str(self.folder / "transcript.json")
        assert main(["publish", *place, *job, "--transcript", file]) == 0
        data = (self.folder / "record/v1/record.json").read_bytes()
        return decode_record(load(data, "record"))


@pytest.fixture
def leg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Leg:
    return Leg(tmp_path, monkeypatch)


def printed(capsys: pytest.CaptureFixture[str]) -> JsonObject:
    return obj(load(capsys.readouterr().out.encode(), "output"), "output")


def outcomes(record: Record, version: str) -> set[str]:
    return {
        type(each.result).__name__ if not hasattr(each.result, "outcome") else "Concluded"
        for each in record.rows
        if each.subject.version.text == version
    }


def test_each_version_has_its_own_hosts_and_its_own_sandbox(
    leg: Leg, capsys: pytest.CaptureFixture[str]
) -> None:
    assert leg.run(ONE, TWO, plan={ONE: ["matched"], TWO: ["matched"]}) == 0
    assert printed(capsys) == {
        "schemaVersion": 1,
        "outcome": "COMPLETE",
        "host": "codex",
        "judged": [ONE, TWO],
        "postponed": [],
        "lost": [],
    }
    first, *others = leg.calls("sudo")
    path = os.environ["PATH"]
    sandbox = ["sudo", "-n", "timeout", "--signal=KILL", "600", "sh", str(ROOT / "src/sandbox.sh")]
    assert first[:7] == sandbox
    assert first[-4:] == ["nobody", "run", "bin/live", "--help"]
    wanted = [
        [
            *(*sandbox, str(ROOT), str(leg.folder / "hosts/codex" / version), str(leg.python)),
            *(path, "nobody", mode, "bin/live", *command, "--host", f"codex={version}", *rest),
        ]
        for version in (ONE, TWO)
        for mode, command, rest in (
            ("prepare", ["--install", "prepare"], []),
            ("run", ["--skip-tool-hooks"], ["--report", "-"]),
        )
    ]
    assert others == wanted
    assert all("--ignore-scripts" in call for call in leg.calls("npm"))
    assert len(leg.calls("npm")) == 2
    record = leg.publish()
    assert len(record.rows) == 2 * CASES
    assert outcomes(record, ONE) == outcomes(record, TWO) == {"Concluded"}


def test_exit_1_with_a_valid_report_is_read(leg: Leg) -> None:
    """`bin/live` exits with 1 for each difference, and a difference is a result."""
    plan = {OLD.text: ["matched", "matched"], ONE: ["differed", "differed"]}
    assert leg.run(OLD.text, plan=plan) == 0
    assert outcomes(leg.publish(), OLD.text) == {"Concluded"}
    shutil.rmtree(leg.folder / "hosts")
    (leg.folder / "log.txt").unlink()
    assert leg.run(ONE, plan=plan) == 0
    (tried,) = leg.transcript.tried
    versions = [each.report.version.text for each in tried.answers if isinstance(each, HostRan)]
    assert versions == [ONE, OLD.text, ONE]
    assert outcomes(leg.publish(), ONE) == {"Concluded"}


def test_a_download_that_fails_keeps_what_was_judged_before(
    leg: Leg, capsys: pytest.CaptureFixture[str]
) -> None:
    plan = {ONE: ["matched"], THREE: ["matched"], "download fails": [TWO]}
    assert leg.run(ONE, TWO, THREE, plan=plan) == 1
    output = printed(capsys)
    assert output["outcome"] == "STOPPED"
    assert output["judged"] == [ONE]
    assert output["postponed"] == [THREE]
    assert output["stopped"] == {"version": TWO, "code": "DOWNLOAD_FAILED"}
    assert [each.candidate.release.version.text for each in leg.transcript.tried] == [ONE]
    assert outcomes(leg.publish(), ONE) == {"Concluded"}


def test_a_prepare_that_fails_still_leads_to_a_run(leg: Leg) -> None:
    """The run then says what is wrong with the host, and that counts as a try."""
    assert leg.run(ONE, plan={ONE: ["hung"], "prepare fails": [ONE]}) == 0
    assert outcomes(leg.publish(), ONE) == {"Inconclusive"}


@pytest.mark.parametrize(
    ("act", "code", "stop"),
    [
        ("nothing", "NO_REPORT", StopCode.FAILED),
        ("killed", "NO_REPORT", StopCode.FAILED),
        ("cut", "INVALID_JSON", StopCode.FAILED),
        ("flood", "REPORT_TOO_LARGE", StopCode.FAILED),
        ("other version", "WRONG_REPORT", StopCode.FAILED),
        ("a case less", "WRONG_REPORT", StopCode.FAILED),
        ("slow", "TIMED_OUT", StopCode.TIMED_OUT),
    ],
)
def test_a_run_without_a_report_is_a_try_and_the_job_fails(  # noqa: PLR0913 - one table.
    act: str,
    code: str,
    stop: StopCode,
    leg: Leg,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Otherwise a version that breaks its run would come first again on every day."""
    if act == "slow":
        monkeypatch.setattr(bench, "SECONDS", 1)
    assert leg.run(ONE, TWO, plan={ONE: [act], TWO: ["matched"]}) == 1
    output = printed(capsys)
    assert output["outcome"] == "REPORT_LOST"
    assert output["judged"] == [ONE, TWO]
    assert output["lost"] == [{"version": ONE, "code": code}]
    ((answer,), _) = (each.answers for each in leg.transcript.tried)
    assert isinstance(answer, HostRan)
    assert [each.conclusion for each in answer.report.runs] == [Inconclusive(stop)] * CASES
    assert isinstance(answer.report.artifact, Identified)
    record = leg.publish()
    assert outcomes(record, ONE) == {"Inconclusive"}
    assert outcomes(record, TWO) == {"Concluded"}


def test_without_a_sandbox_that_holds_nothing_is_tried(
    leg: Leg, capsys: pytest.CaptureFixture[str]
) -> None:
    """The runner is at fault, so no version loses a try."""
    assert leg.run(ONE, plan={"no sandbox": []}) == 2
    assert "outcome=SANDBOX_UNUSABLE" in capsys.readouterr().err
    assert leg.transcript.tried == ()
    assert not (leg.folder / "hosts/codex").exists()


def test_no_version_starts_after_the_time_is_up(
    leg: Leg, capsys: pytest.CaptureFixture[str]
) -> None:
    assert leg.run(ONE, TWO, minutes="0") == 0
    output = printed(capsys)
    assert (output["judged"], output["postponed"]) == ([], [ONE, TWO])
    assert leg.transcript.tried == ()


def test_a_host_that_the_choice_leaves_out_has_an_empty_transcript(leg: Leg) -> None:
    assert leg.run(host="claude") == 0
    assert leg.transcript.host is LiveHost.CLAUDE
    assert leg.transcript.tried == ()


def test_the_log_has_what_the_commands_said(leg: Leg, capsys: pytest.CaptureFixture[str]) -> None:
    """Foreign text stays out of the output of the job, which GitHub reads for commands."""
    assert leg.run(ONE, plan={ONE: ["matched"]}) == 0
    said = capsys.readouterr()
    for text in ("what the command says about itself", "the output of a prepare"):
        assert text in leg.log
        assert text not in said.out + said.err


def test_old_hosts_are_not_used(leg: Leg, capsys: pytest.CaptureFixture[str]) -> None:
    (leg.folder / "hosts/codex" / ONE).mkdir(parents=True)
    assert leg.run(ONE, plan={ONE: ["matched"]}) == 1
    assert obj(printed(capsys)["stopped"], "stopped")["code"] == "HOSTS_NOT_EMPTY"


@pytest.mark.parametrize("kind", ["pipe", "link", "large", "closed"])
def test_an_install_cannot_stop_the_reader_of_its_files(kind: str, tmp_path: Path) -> None:
    """The install script of a host writes them, and the reader runs outside of the sandbox."""
    modules = tmp_path / "node_modules"
    (modules / ".bin").mkdir(parents=True)
    lock = modules / ".package-lock.json"
    match kind:
        case "pipe":
            os.mkfifo(lock)
        case "link":
            lock.symlink_to("/dev/zero")
        case "large":
            with lock.open("wb") as file:
                _ = file.truncate(1 << 40)
        case _:
            lock.mkdir()
    release = Release(Pin("@openai/codex", OLD), tmp_path)
    found = read_artifact(driver_of(LiveHost.CODEX), release)
    assert found == Unidentified(Gap.LOCK_UNREADABLE)
