"""The shape of the workflow `host-drift.yml`, and the script of its one job that can write."""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import TYPE_CHECKING

import pytest
import yaml
from support import ROOT
from test_drift_cli import (
    CONFIRMED,
    LIVE,
    NEW,
    NOW,
    WHEN,
    WORK,
    Stage,
    differed,
    files,
    hung,
    matched,
)

from xchg.hostrecord import FileDigest, LiveHost, Provider, Version, output_path
from xchg.hostrecordjson import decode_record
from xchg.jsonvalue import JsonObject, array, load, obj, text
from xchglive.continuity import judge_all
from xchglive.directory import Directory
from xchglive.livecase import load_cases
from xchglive.recording import read_sides
from xchglive.releases import Published
from xchglive.report import CaseRun, HostReport
from xchglive.transcript import Recorder, Transcript

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from test_drift_cli import Act

    from xchg.hostrecord import Artifact, StoredOutput, Subject

FILE = ROOT / ".github/workflows/host-drift.yml"
SCRIPT = ROOT / "src/publishrecord.sh"
ENVIRONMENT = {
    **{name: value for name, value in os.environ.items() if not name.startswith("GIT_")},
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}
"""Without the Git settings of the machine, such as an author or a hook for every repository."""


def read() -> JsonObject:
    """Each scalar stays the text of the file, so `on` is no truth value."""
    document = yaml.BaseLoader(FILE.read_text()).get_single_data()
    return obj(load(json.dumps(document).encode(), FILE.name), FILE.name)


WORKFLOW = read()
JOBS = {name: obj(job, name) for name, job in obj(WORKFLOW["jobs"], "jobs").items()}


def steps(name: str) -> list[JsonObject]:
    return [obj(step, name) for step in array(JOBS[name]["steps"], name)]


def every(key: str) -> Iterator[tuple[str, JsonObject]]:
    """The value of `key` in each step that has it, and the step."""
    for name in JOBS:
        for step in steps(name):
            if key in step:
                yield text(step[key], key), step


def option(step: JsonObject, name: str) -> object:
    return obj(step.get("with", {}), "with").get(name)


def test_only_a_person_starts_it() -> None:
    """A pull request could bring its own code, and the job that writes would run it."""
    on = obj(WORKFLOW["on"], "on")
    assert on.keys() == {"workflow_dispatch"}
    inputs = obj(obj(on["workflow_dispatch"], "dispatch")["inputs"], "inputs")
    publish = obj(inputs["publish"], "publish")
    assert (publish["type"], publish["default"]) == ("boolean", "false")
    for job in JOBS.values():
        condition = text(job["if"], "if")
        for part in ("github.repository == 'amichne/xchg'", "github.ref == 'refs/heads/main'"):
            assert part in condition
        assert "||" not in condition


def test_one_job_can_write_to_the_repository_and_it_starts_no_host() -> None:
    assert WORKFLOW["permissions"] == {}
    assert {name: job["permissions"] for name, job in JOBS.items()} == {
        "discover": {"contents": "read"},
        "run": {"contents": "read"},
        "publish": {"contents": "write"},
        "notify": {"contents": "read", "issues": "write"},
    }
    for command, _ in every("run"):
        if "bin/drift run" in command:
            assert command in {text(each.get("run", "-"), "run") for each in steps("run")}
    assert not re.search(r"bin/live|drift run|sandbox", SCRIPT.read_text())
    for name in ("publish", "notify"):
        assert not any("bin/live" in text(each.get("run", "-"), "run") for each in steps(name))


def test_each_job_has_a_runner_whose_sandbox_the_probe_knows() -> None:
    """The probe reads the refusal of Docker, and the Docker of ubuntu-24.04 gives no reason."""
    assert {name: job["runs-on"] for name, job in JOBS.items()} == dict.fromkeys(
        JOBS, "ubuntu-26.04"
    )


def test_each_action_is_one_commit() -> None:
    used = [name for name, _ in every("uses")]
    assert used
    assert [name for name in used if not re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", name)] == []


def test_no_cache_and_no_stored_credential() -> None:
    """Whoever can write into a cache of `main` could put code into the job that writes."""
    wanted = {
        "actions/checkout": ("persist-credentials", "false"),
        "astral-sh/setup-uv": ("enable-cache", "false"),
        "actions/setup-node": ("package-manager-cache", "false"),
    }
    for name, step in every("uses"):
        action = name.partition("@")[0]
        assert action != "actions/cache"
        if action in wanted:
            key, value = wanted[action]
            assert option(step, key) == value


def test_no_expression_becomes_shell_text() -> None:
    assert [command for command, _ in every("run") if "${{" in command] == []


def test_one_push_to_one_branch_without_force() -> None:
    pushes = [(command, step) for command, step in every("run") if re.search(r"\bpush\b", command)]
    ((command, step),) = pushes
    assert step in steps("publish")
    assert command.index('= "$RECORD" ] ||') < command.index(" push https")
    assert command.split(" push https", 1)[1].split() == [
        "://github.com/amichne/xchg.git",
        "HEAD:refs/heads/host-record",
    ]
    assert step["env"] == {
        "TOKEN": "${{ github.token }}",
        "RECORD": "${{ needs.discover.outputs.record }}",
    }
    assert step["if"] == "inputs.publish && steps.commit.outputs.changed == 'true'"
    source = FILE.read_text()
    assert source.count("github.token") == 3
    assert "secrets." not in source
    assert "push" not in re.sub(r"(?m)^#.*$", "", SCRIPT.read_text())


def test_a_host_that_fails_holds_back_no_other_result() -> None:
    condition = text(JOBS["publish"]["if"], "if")
    assert condition.startswith("!cancelled() && needs.discover.result == 'success' &&")
    (left,) = (step for step in steps("run") if "upload" in text(step.get("uses", "-"), "uses"))
    assert left["if"] == "always()"
    assert option(left, "name") == "transcript-${{ matrix.host }}"
    got = [step for step in steps("publish") if "download" in text(step.get("uses", "-"), "uses")]
    assert [(option(each, "name"), option(each, "path")) for each in got] == [
        (f"transcript-{host}", f"${{{{ runner.temp }}}}/transcripts/transcript-{host}")
        for host in LiveHost
    ]
    assert [each["continue-on-error"] for each in got] == ["true"] * len(LiveHost)
    assert "transcripts/transcript-$host/$host.json" in SCRIPT.read_text()


def test_the_doubt_comes_after_the_push() -> None:
    commands = [text(step.get("run", "-"), "run") for step in steps("publish")]
    order = [
        next(at for at, command in enumerate(commands) if word in command)
        for word in (" judge", "sh commit", " push https", " doubt")
    ]
    assert order == sorted(order)


def test_two_runs_never_write_at_once() -> None:
    assert WORKFLOW["concurrency"] == {"group": "host-record", "cancel-in-progress": "false"}


def test_every_job_has_the_same_two_commits() -> None:
    """A branch can move between two jobs, and the judgment would then stand on another record."""
    record = "${{ needs.discover.outputs.record }}"
    # `notify` comes after the push and reads what is published then.
    places = (
        ("discover", "host-record"),
        ("run", record),
        ("publish", record),
        ("notify", "host-record"),
    )
    assert [name for name, _ in places] == list(JOBS)
    for name, job in places:
        found = [step for step in steps(name) if "checkout" in text(step.get("uses", "-"), "uses")]
        assert [(option(each, "path"), option(each, "ref")) for each in found] == [
            (None, "${{ github.sha }}"),
            ("host-record", job),
        ]


def test_each_live_host_has_a_runner_and_a_place() -> None:
    strategy = obj(JOBS["run"]["strategy"], "strategy")
    hosts = [host.value for host in LiveHost]
    assert obj(strategy["matrix"], "matrix")["host"] == hosts
    assert strategy["fail-fast"] == "false"
    assert f"for host in {' '.join(hosts)}; do" in SCRIPT.read_text()


class Job:
    """The directory of the job `publish`, with a repository as the checkout of the record."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.stage = Stage(folder, CONFIRMED)
        self.record = self.stage.checkout.rename(folder / "host-record")
        (folder / "bin").symlink_to(ROOT / "bin")
        _ = self.git("init", "--quiet")
        _ = self.git("add", "--all")
        _ = self.git(
            "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-qm", "before"
        )

    def git(self, *arguments: str) -> str:
        ended = subprocess.run(
            ["git", "-C", str(self.record), *arguments],
            env=ENVIRONMENT,
            capture_output=True,
            text=True,
            check=True,
        )
        return ended.stdout

    def transcript(self, *attempts: Act, control: Act = matched) -> None:
        """Put it where the job downloads the one of Codex."""
        self.save("codex", self.stage.ran(*attempts, control=control)[1])

    def save(self, place: str, transcript: Transcript) -> None:
        _ = self.stage.save(transcript, str(self.place(place) / f"{place}.json"))

    def others(self) -> None:
        """Claude and Copilot leave a transcript too, without a chosen version."""
        for host in (LiveHost.CLAUDE, LiveHost.COPILOT):
            self.save(host, Transcript(host, WORK, ()))

    def place(self, host: str) -> Path:
        found = self.folder / f"transcripts/transcript-{host}"
        found.mkdir(parents=True)
        return found

    def step(self, name: str, **environment: str) -> tuple[int, str]:
        """The exit code of a step and its log."""
        output = self.folder / "outputs"
        given = {
            **ENVIRONMENT,
            "RUNNER_TEMP": str(self.folder),
            "GITHUB_OUTPUT": str(output),
            "GITHUB_SHA": WORK.commit.text,
            "RUN_URL": WORK.run.url,
            "NOW": NOW,
            "VERSIONS": f"claude=2.1.358 codex={NEW}",
            "CONTRADICTED": "0",
            "DOWNLOADED": "claude=success codex=success copilot=success",
            **environment,
        }
        ended = subprocess.run(
            ["sh", str(SCRIPT), name],
            cwd=self.folder,
            env=given,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        return ended.returncode, ended.stdout


THREE = FileDigest("sha256:" + "3" * 64)
CLAUDE = Published(LiveHost.CLAUDE, Version("2.1.358"), WHEN)


class ClaudeBench:
    """Every case of Claude does what it expects."""

    def __init__(self) -> None:
        self.sides = [
            side
            for case in load_cases(Directory(LIVE))
            for side in read_sides(case)
            if side.proof.host is LiveHost.CLAUDE
        ]

    def install(self, release: Published) -> Artifact:
        assert release == CLAUDE
        return files(THREE)

    def run(self, host: LiveHost, version: Version) -> HostReport:
        runs = tuple(CaseRun(side.case, matched(side)) for side in self.sides)
        return HostReport(host, version, Provider.MESSAGES, files(THREE), runs)

    def read(self, subject: Subject) -> tuple[StoredOutput, ...]:
        raise AssertionError(f"Claude has no row yet, and {subject} was read")

    def ran(self) -> Transcript:
        recorder = Recorder(self)
        _ = judge_all(CONFIRMED, [CLAUDE], self.sides, WORK, recorder)
        return recorder.transcript(WORK, LiveHost.CLAUDE)


@pytest.fixture
def job(tmp_path: Path) -> Job:
    return Job(tmp_path)


def test_the_new_files_become_one_commit(job: Job) -> None:
    job.transcript(matched)
    job.others()
    code, log = job.step("judge")
    assert (code, log.splitlines()) == (
        0,
        [
            "publish: claude outcome=UNCHANGED",
            "publish: codex outcome=PUBLISHED",
            "publish: copilot outcome=UNCHANGED",
        ],
    )
    assert (job.folder / "publication/codex.json").stat().st_size
    code, log = job.step("commit")
    changed = job.git("show", "--name-status", "--format=", "HEAD").splitlines()
    assert log == f"publish: outcome=COMMITTED sequence 8, {len(changed)} files\n"
    assert [line for line in changed if line.startswith("M")] == ["M\tv1/record.json"]
    assert (job.folder / "outputs").read_text() == "changed=true\n"
    assert job.git("log", "-1", "--format=%an|%s") == (
        f"github-actions[bot]|record: sequence 8 from run {WORK.run.url.rpartition('/')[2]}\n"
    )
    assert job.git("status", "--porcelain") == ""
    assert job.step("doubt") == (0, "publish: withheld=0 contradicted=0 refused=0 missing=0\n")


def test_two_hosts_become_one_commit(job: Job) -> None:
    """The second one is judged on the record that the first one left."""
    bench = ClaudeBench()
    job.transcript(matched)
    job.save("claude", bench.ran())
    job.save("copilot", Transcript(LiveHost.COPILOT, WORK, ()))
    code, log = job.step("judge")
    assert (code, log.splitlines()[:2]) == (
        0,
        ["publish: claude outcome=PUBLISHED", "publish: codex outcome=PUBLISHED"],
    )
    assert job.step("commit")[0] == 0
    record = decode_record(load((job.record / "v1/record.json").read_bytes(), "record"))
    assert record.sequence == CONFIRMED.sequence + 2
    assert record.rows[: len(CONFIRMED.rows)] == CONFIRMED.rows
    new = record.rows[len(CONFIRMED.rows) :]
    assert [each.subject.host for each in new] == [LiveHost.CLAUDE] * len(bench.sides) + [
        LiveHost.CODEX
    ] * (len(new) - len(bench.sides))
    for each in new:
        assert (job.record / output_path(each.subject)).is_file()
    assert job.step("doubt")[0] == 0


def test_a_transcript_that_does_not_arrive_makes_the_job_red(job: Job) -> None:
    job.transcript(matched)
    job.save("copilot", Transcript(LiveHost.COPILOT, WORK, ()))
    code, log = job.step("judge")
    assert (code, log.splitlines()[0]) == (0, "publish: claude has no transcript")
    assert job.step("commit")[0] == 0
    code, log = job.step("doubt")
    assert (code, log.splitlines()[0]) == (
        1,
        "publish: withheld=0 contradicted=0 refused=0 missing=1",
    )


def test_a_file_of_a_failed_download_is_not_read(job: Job) -> None:
    """The action extracts the files before it rejects their digest."""
    job.transcript(matched)
    job.others()
    downloaded = "claude=success codex=failure copilot=success"
    code, log = job.step("judge", DOWNLOADED=downloaded)
    assert code == 0
    assert "publish: codex has no transcript" in log
    assert job.git("status", "--porcelain") == ""
    assert job.step("doubt")[0] == 1


def test_a_link_to_nothing_is_refused(job: Job) -> None:
    job.transcript(matched)
    (job.place("claude") / "claude.json").symlink_to("nothing")
    code, log = job.step("judge")
    assert (code, log.splitlines()[0]) == (0, "publish: claude outcome=TRANSCRIPT_NOT_A_FILE")


def test_an_empty_transcript_of_another_host_is_refused(job: Job) -> None:
    job.transcript(matched)
    job.save("claude", Transcript(LiveHost.COPILOT, WORK, ()))
    code, log = job.step("judge")
    assert (code, log.splitlines()[:2]) == (
        0,
        ["publish: claude outcome=UNCHANGED", "publish: claude outcome=WRONG_HOST"],
    )
    assert "refused=1" in job.step("doubt")[1]


def test_a_crash_is_no_refusal(job: Job) -> None:
    """Python ends with 1 too."""
    job.transcript(matched)
    (job.folder / "bin").unlink()
    program(job.folder / "bin/drift", "echo Traceback >&2; exit 1")
    code, log = job.step("judge")
    assert (code, log.splitlines()[-1]) == (1, "publish: outcome=NOT_JUDGED codex")


def test_a_bad_transcript_gives_only_its_code(job: Job) -> None:
    job.transcript(matched)
    path = job.folder / "transcripts/transcript-codex/codex.json"
    _ = path.write_text('{"schemaVersion": 1, "##[error]x": 1}')
    code, log = job.step("judge")
    assert code == 0
    assert "publish: codex outcome=UNKNOWN_FIELD" in log.splitlines()
    assert "##[" not in log
    assert "##[error]x" in (job.folder / "publication/codex.log").read_text()
    assert job.git("status", "--porcelain") == ""
    assert job.step("doubt")[0] == 1


@pytest.mark.parametrize("name", ["claude", "copilot"])
def test_a_refused_transcript_holds_back_no_other_host(name: str, job: Job) -> None:
    job.transcript(matched)
    good = job.folder / "transcripts/transcript-codex/codex.json"
    _ = (job.place(name) / f"{name}.json").write_bytes(good.read_bytes())
    code, log = job.step("judge")
    assert code == 0
    assert f"publish: {name} outcome=NOT_CHOSEN" in log
    assert "publish: codex outcome=PUBLISHED" in log
    assert job.step("commit")[0] == 0
    code, log = job.step("doubt")
    assert (code, log.splitlines()[0]) == (
        1,
        "publish: withheld=0 contradicted=0 refused=1 missing=1",
    )


def test_a_damaged_record_stops_the_job(job: Job) -> None:
    job.transcript(matched)
    _ = (job.record / "v1/record.json").write_text("{")
    code, log = job.step("judge")
    assert (code, log.splitlines()[-1]) == (1, "publish: outcome=NOT_JUDGED codex")


def test_a_version_that_nobody_chose_is_refused(job: Job) -> None:
    job.transcript(matched)
    code, log = job.step("judge", VERSIONS="codex=0.180.0")
    assert code == 0
    assert "publish: codex outcome=NOT_CHOSEN" in log
    assert job.git("status", "--porcelain") == ""


def test_without_a_transcript_the_job_fails(job: Job) -> None:
    code, log = job.step("judge")
    assert (code, log.splitlines()[-1]) == (1, "publish: outcome=NO_TRANSCRIPT")


def test_without_a_change_there_is_no_commit(job: Job) -> None:
    before = job.git("rev-parse", "HEAD")
    assert job.step("commit") == (0, "publish: outcome=UNCHANGED\n")
    assert (job.folder / "outputs").read_text() == "changed=false\n"
    assert job.git("rev-parse", "HEAD") == before


@pytest.mark.parametrize(
    "kind", ["outside", "another file", "changed output", "removed", "link", "executable", "name"]
)
def test_another_change_is_never_committed(kind: str, job: Job) -> None:
    stored = next((job.record / "v1/runs").rglob("*.json"))
    new = job.record / "v1/reports/new.json"
    new.parent.mkdir(parents=True)
    match kind:
        case "outside":
            _ = (job.record / "README.md").write_text("x")
        case "another file":
            _ = (job.record / "v1/other.json").write_text("x")
        case "changed output":
            _ = stored.write_text("x")
        case "removed":
            stored.unlink()
        case "link":
            new.symlink_to("/etc/hostname")
        case "executable":
            _ = new.write_text("x")
            new.chmod(0o755)
        case _:
            _ = new.with_name("a b\n.json").write_text("x")
    before = job.git("rev-parse", "HEAD")
    code, log = job.step("commit")
    assert (code, log) == (
        1,
        "publish: outcome=NOT_THE_RECORD 1 changes are no new file of the record\n",
    )
    assert job.git("rev-parse", "HEAD") == before


@pytest.mark.parametrize(
    ("attempts", "control", "contradicted", "fails"),
    [
        ((differed,), differed, "0", True),
        ((hung,), matched, "1", True),
        ((hung,), matched, "0", False),
        ((differed, differed), matched, "0", False),
    ],
    ids=["withheld", "contradicted", "inconclusive", "regressed"],
)
def test_only_doubt_makes_the_job_red(
    attempts: tuple[Act, ...], control: Act, contradicted: str, job: Job, *, fails: bool
) -> None:
    job.transcript(*attempts, control=control)
    job.others()
    assert job.step("judge")[0] == 0
    code, log = job.step("doubt", CONTRADICTED=contradicted)
    assert (code, "outcome=IN_DOUBT" in log) == (int(fails), fails)


def program(path: Path, body: str) -> None:
    path.parent.mkdir(exist_ok=True)
    _ = path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


def command_of(job: str, name: str) -> str:
    (found,) = (step for step in steps(job) if step.get("name") == name)
    return text(found["run"], "run")


def bash(command: str, folder: Path, **environment: str) -> tuple[int, str]:
    """Run the text of a step as GitHub does, with the programs of the folder `bin` first."""
    given = {**ENVIRONMENT, "PATH": f"{folder / 'bin'}:{os.environ['PATH']}", **environment}
    ended = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", command],
        cwd=folder,
        env=given,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return ended.returncode, ended.stdout


@pytest.mark.parametrize(
    ("answer", "code", "pushed"),
    [
        ('printf "%s\\trefs/heads/host-record\\n" "$RECORD"', 0, True),
        ("true", 1, False),
        ('printf "%s\\trefs/heads/host-record\\n" 1111', 1, False),
        ("exit 128", 128, False),
    ],
    ids=["same", "gone", "moved", "no answer"],
)
def test_the_push_needs_the_branch_that_was_judged(
    answer: str, code: int, tmp_path: Path, *, pushed: bool
) -> None:
    program(
        tmp_path / "bin/git", f'case "$1" in ls-remote) {answer} ;; *) echo "$@" >> pushed ;; esac'
    )
    command = command_of("publish", "Push to host-record")
    ended, log = bash(command, tmp_path, RECORD="2" * 40, TOKEN=WORK.commit.text[:9])
    assert (ended, (tmp_path / "pushed").exists()) == (code, pushed)
    assert WORK.commit.text[:9] not in log
    assert ("BRANCH_MOVED" in log) == (code == 1)


def test_a_choice_that_fails_ends_its_step(tmp_path: Path) -> None:
    program(
        tmp_path / "bin/drift",
        """echo 'drift: outcome=REGISTRY_CHANGED ##[error]x' >&2; echo '##[error]y' >&2; exit 2""",
    )
    command = command_of("discover", "Choose the versions")
    output = tmp_path / "outputs"
    ended = bash(command, tmp_path, VERSIONS="", GITHUB_OUTPUT=str(output))
    assert ended == (2, "choose: outcome=REGISTRY_CHANGED\n")
    assert not output.exists()
    assert "##[error]x" in (tmp_path / "choice/choice.log").read_text()


def test_issues_are_only_for_what_is_published() -> None:
    """The last step of `publish` fails for a withheld case, and that case needs its issue."""
    job = JOBS["notify"]
    assert job["needs"] == ["discover", "publish"]
    assert text(job["if"], "if").startswith(
        "!cancelled() && inputs.publish && needs.discover.result == 'success' &&"
    )
    uses = [
        text(step["uses"], "uses").partition("@")[0] for step in steps("notify") if "uses" in step
    ]
    assert uses == ["actions/checkout", "actions/checkout", "astral-sh/setup-uv"]
    token = {"GH_TOKEN": "${{ github.token }}"}
    assert [step.get("env") for step in steps("notify") if "run" in step] == [token, None, token]


def test_the_notices_come_from_every_issue_and_the_published_record(tmp_path: Path) -> None:
    """Without the closed ones, or the later pages, each run would open an issue again."""
    program(tmp_path / "bin/gh", 'echo "$*" >> calls; echo listed')
    program(tmp_path / "bin/drift", 'echo "$*" >> calls; cat "$5"')
    for name in ("List every issue", "Find what has no issue"):
        code, _ = bash(command_of("notify", name), tmp_path, RUNNER_TEMP=str(tmp_path))
        assert code == 0
    assert (tmp_path / "calls").read_text().splitlines() == [
        "api --paginate --slurp repos/amichne/xchg/issues?state=all&per_page=100",
        f"notice --record host-record/v1/record.json --issues {tmp_path}/issues.json",
    ]
    assert (tmp_path / "notices.json").read_text() == "listed\n"


@pytest.mark.parametrize("fails", [False, True])
def test_each_new_issue_is_one_request(tmp_path: Path, *, fails: bool) -> None:
    """A request that fails ends the step. The next run opens what is missing."""
    bodies = ["a \\ `b`\n\n<!-- c -->\n", "d"]
    issues = [{"title": f"title {at}", "body": body} for at, body in enumerate(bodies)]
    _ = (tmp_path / "notices.json").write_text(json.dumps({"issues": issues}))
    program(
        tmp_path / "bin/gh", f'echo "$*" >> calls; cat >> sent; echo >> sent; exit {int(fails)}'
    )
    command = command_of("notify", "Open the new issues")
    code, _ = bash(command, tmp_path, RUNNER_TEMP=str(tmp_path))
    count = 1 if fails else len(issues)
    assert code == int(fails)
    sent = (tmp_path / "sent").read_text().splitlines()
    assert [json.loads(line) for line in sent if line] == issues[:count]
    calls = (tmp_path / "calls").read_text().splitlines()
    assert len(calls) == count
    assert all(call.startswith("api -X POST repos/amichne/xchg/issues --input -") for call in calls)


def test_the_files_of_a_failed_step_are_kept() -> None:
    uploads = [step for name, step in every("uses") if "upload" in name]
    assert [(option(each, "name"), each["if"]) for each in uploads] == [
        ("choice", "always()"),
        ("transcript-${{ matrix.host }}", "always()"),
        ("publication", "always()"),
    ]
    assert option(uploads[-1], "overwrite") == "true"


def test_only_a_download_can_fail_and_go_on() -> None:
    tolerated = [step for name in JOBS for step in steps(name) if "continue-on-error" in step]
    hosts = [host.value for host in LiveHost]
    assert [each["id"] for each in tolerated] == hosts
    (judge,) = (step for command, step in every("run") if command.endswith(" judge"))
    assert obj(judge["env"], "env")["DOWNLOADED"] == " ".join(
        f"{host}=${{{{ steps.{host}.outcome }}}}" for host in hosts
    )
    assert WORKFLOW["defaults"] == {"run": {"shell": "bash"}}


def test_the_shell_reads_every_command() -> None:
    _ = subprocess.run(["sh", "-n", str(SCRIPT)], check=True)
    for command, _ in every("run"):
        _ = subprocess.run(["bash", "-n"], input=command, text=True, check=True)
