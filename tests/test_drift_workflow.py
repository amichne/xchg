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
from test_drift_cli import CONFIRMED, NEW, NOW, WORK, Stage, differed, hung, matched

from xchg.hostrecord import LiveHost
from xchg.jsonvalue import JsonObject, array, load, obj, text

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from test_drift_cli import Act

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


def test_one_job_can_write_and_it_starts_no_host() -> None:
    assert WORKFLOW["permissions"] == {}
    assert {name: job["permissions"] for name, job in JOBS.items()} == {
        "discover": {"contents": "read"},
        "run": {"contents": "read"},
        "publish": {"contents": "write"},
    }
    for command, _ in every("run"):
        if "bin/drift run" in command:
            assert command in {text(each.get("run", "-"), "run") for each in steps("run")}
    assert not re.search(r"bin/live|drift run|sandbox", SCRIPT.read_text())
    assert not any("bin/live" in text(each.get("run", "-"), "run") for each in steps("publish"))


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
    assert source.count("github.token") == 1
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
    for name, job in (("discover", "host-record"), ("run", record), ("publish", record)):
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
        place = self.place("codex")
        _ = self.stage.save(
            self.stage.ran(*attempts, control=control)[1], str(place / "codex.json")
        )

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


@pytest.fixture
def job(tmp_path: Path) -> Job:
    return Job(tmp_path)


def test_the_new_files_become_one_commit(job: Job) -> None:
    job.transcript(matched)
    code, log = job.step("judge")
    assert (code, log.splitlines()) == (
        0,
        [
            "publish: claude has no transcript",
            "publish: codex outcome=PUBLISHED",
            "publish: copilot has no transcript",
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
    assert job.step("doubt") == (0, "publish: withheld=0 contradicted=0 refused=0\n")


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
    assert (code, log.splitlines()[0]) == (1, "publish: withheld=0 contradicted=0 refused=1")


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
    assert job.step("judge")[0] == 0
    code, log = job.step("doubt", CONTRADICTED=contradicted)
    assert (code, "outcome=IN_DOUBT" in log) == (int(fails), fails)


def test_the_shell_reads_every_command() -> None:
    _ = subprocess.run(["sh", "-n", str(SCRIPT)], check=True)
    for command, _ in every("run"):
        _ = subprocess.run(["bash", "-n"], input=command, text=True, check=True)
