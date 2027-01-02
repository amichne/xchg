"""`action.yml`: the action gives its inputs to `bin/xchg convert`, and keeps the record between runs."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from support import ROOT, tree

from xchg.jsonvalue import JsonObject, array, load, obj, text

ACTION = ROOT / "action.yml"
SCRIPT = ROOT / "src/convertaction.sh"
CASE = ROOT / "conformance/cases/claude-basic"
HOSTILE = '$(touch started) "; touch started; `touch started`'

ASKS = {"HOST_VERSION": "codex=0.180.0"}

STAND_IN = """#!/bin/sh
here=$(dirname "$0")
printf '%s\\n' "$@" > "$here/../../arguments"
env > "$here/../../environment"
. "$here/plan"
mkdir -p "$XDG_CACHE_HOME/xchg"
for each in $COPIES; do echo > "$XDG_CACHE_HOME/xchg/$each"; done
if [ "$CODE" != 0 ]; then
  echo '##[set-output name=outcome]refused' >&2
  exit "$CODE"
fi
echo '{"type": "PROJECTED", "detail": "##[set-output name=outcome]other"}'
"""


def read(path: Path) -> JsonObject:
    """Each scalar stays the text of the file."""
    document = yaml.BaseLoader(path.read_text()).get_single_data()
    return obj(load(json.dumps(document).encode(), path.name), path.name)


DOCUMENT = read(ACTION)
STEPS = [obj(step, "step") for step in array(obj(DOCUMENT["runs"], "runs")["steps"], "runs.steps")]


@dataclass
class Ended:
    code: int
    log: str
    arguments: list[str]
    outputs: dict[str, str]


@dataclass
class Runner:
    folder: Path

    def run(
        self, inputs: dict[str, str] | None = None, *, copies: str = "", code: int = 0
    ) -> Ended:
        """Run the script of the step with a stand-in for `bin/xchg`."""
        action = self.folder / "action"
        (action / "bin").mkdir(parents=True)
        command = action / "bin/xchg"
        _ = command.write_text(STAND_IN)
        command.chmod(0o755)
        _ = (action / "bin/plan").write_text(f"COPIES='{copies}' CODE={code}\n")
        return self.start(action, inputs or {})

    def start(self, action: Path, inputs: dict[str, str]) -> Ended:
        outputs = self.folder / "outputs"
        outputs.touch()
        given = {
            "FROM": "claude",
            "TO": "codex",
            "SOURCE": "market",
            "OUT": "out",
            "HOST_VERSION": "",
            "REQUIRE_VALIDATED": "false",
            "RESTORED": "",
        }
        ended = subprocess.run(
            ["bash", str(SCRIPT)],
            cwd=self.folder,
            env={
                **os.environ,
                **given,
                **inputs,
                "GITHUB_ACTION_PATH": str(action),
                "GITHUB_OUTPUT": str(outputs),
                "RUNNER_TEMP": str(self.folder),
                "XDG_CACHE_HOME": str(self.folder / "record"),
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        asked = self.folder / "arguments"
        return Ended(
            ended.returncode,
            ended.stdout,
            asked.read_text().splitlines() if asked.exists() else [],
            dict(line.split("=", 1) for line in outputs.read_text().splitlines()),
        )


@pytest.fixture
def runner(tmp_path: Path) -> Runner:
    return Runner(tmp_path)


def test_each_input_reaches_the_script_in_a_variable() -> None:
    (step,) = (each for each in STEPS if each.get("id") == "convert")
    environment = obj(step["env"], "env")
    inputs = obj(DOCUMENT["inputs"], "inputs")
    restored = {"RESTORED": "${{ steps.record.outputs.cache-matched-key }}"}
    assert restored.items() <= environment.items()
    assert {name.upper().replace("-", "_"): f"${{{{ inputs.{name} }}}}" for name in inputs} == {
        name: value for name, value in environment.items() if "inputs." in text(value, name)
    }
    assert step["run"] == 'bash "$GITHUB_ACTION_PATH/src/convertaction.sh"'
    assert [each for each in STEPS if "${{" in text(each.get("run", "-"), "run")] == []


def test_each_action_is_one_commit_and_the_python_is_one_of_ci() -> None:
    used = [text(step["uses"], "uses") for step in STEPS if "uses" in step]
    assert [name for name in used if not re.fullmatch(r"[\w/-]+@[0-9a-f]{40}", name)] == []
    (step,) = (each for each in STEPS if each.get("id") == "convert")
    python = text(obj(step["env"], "env")["UV_PYTHON"], "UV_PYTHON")
    ci = obj(obj(read(ROOT / ".github/workflows/ci.yml")["jobs"], "jobs")["python"], "python")
    matrix = obj(obj(ci["strategy"], "strategy")["matrix"], "matrix")
    assert python in array(matrix["python"], "python")


@pytest.mark.parametrize(
    ("inputs", "more"),
    [
        ({}, []),
        ({"HOST_VERSION": "codex=0.180.0"}, ["--host-version=codex=0.180.0"]),
        (
            {"HOST_VERSION": "codex=0.180.0", "REQUIRE_VALIDATED": "true"},
            ["--host-version=codex=0.180.0", "--require-validated"],
        ),
        ({"REQUIRE_VALIDATED": "true"}, ["--require-validated"]),
    ],
)
def test_the_options_follow_the_inputs(
    inputs: dict[str, str], more: list[str], runner: Runner
) -> None:
    ended = runner.run(inputs)
    assert ended.code == 0
    fixed = ["convert", "--from=claude", "--to=codex", "--source=market", "--out=out"]
    assert ended.arguments == [*fixed, *more]


def test_an_input_is_never_shell_text(runner: Runner) -> None:
    ended = runner.run({"SOURCE": HOSTILE, "HOST_VERSION": HOSTILE})
    assert f"--source={HOSTILE}" in ended.arguments
    assert f"--host-version={HOSTILE}" in ended.arguments
    assert not (runner.folder / "started").exists()


@pytest.mark.parametrize("value", ["", "yes", "True"])
def test_another_value_than_true_or_false_stops_the_step(value: str, runner: Runner) -> None:
    ended = runner.run({"REQUIRE_VALIDATED": value})
    assert (ended.code, ended.arguments) == (2, [])
    assert "INVALID_INPUT" in ended.log


@pytest.mark.parametrize(
    ("copies", "record"),
    [
        ("", None),
        ("host-record-0.json", None),
        ("host-record-9.json host-record-10.json", "xchg-host-record-10-after-none"),
        ("host-record-3.json host-record-x.json other.json", "xchg-host-record-3-after-none"),
        ("host-record-9007199254740991.json", "xchg-host-record-9007199254740991-after-none"),
    ],
)
@pytest.mark.parametrize("code", [0, 1])
def test_the_newest_copy_names_the_cache_also_after_a_refusal(
    copies: str, record: str | None, code: int, runner: Runner
) -> None:
    ended = runner.run(ASKS, copies=copies, code=code)
    assert ended.code == code
    assert ended.outputs.get("record") == record
    assert ("outcome" in ended.outputs) is (code == 0)


@pytest.mark.parametrize(
    ("restored", "record"),
    [
        ("xchg-host-record-7-after-6", None),
        ("xchg-host-record-7-after-none", None),
        ("xchg-host-record-6-after-5", "xchg-host-record-7-after-6"),
        ("xchg-host-record-x\noutcome=y-after-5", "xchg-host-record-7-after-none"),
    ],
)
def test_a_cache_that_went_back_gets_the_newest_copy_again(
    restored: str, record: str | None, runner: Runner
) -> None:
    """A slow job can save an older copy last, and a restore takes the last one. A key is never written
    twice, so the next key also names what was restored."""
    ended = runner.run(
        {**ASKS, "RESTORED": restored}, copies="host-record-6.json host-record-7.json"
    )
    assert ended.outputs.get("record") == record


def test_a_call_without_a_version_names_no_copy(runner: Runner) -> None:
    """An earlier call in the job can have left one, and then this call restored nothing."""
    assert "record" not in runner.run(copies="host-record-7.json").outputs


@pytest.mark.parametrize("code", [0, 1])
def test_no_output_of_xchg_is_a_command_of_the_runner(code: int, runner: Runner) -> None:
    """A message can quote a marketplace, and the runner reads `##[...]` anywhere in a line."""
    first, *shown, last = runner.run(code=code).log.splitlines()
    token = first.removeprefix("::stop-commands::")
    assert re.fullmatch(r"[0-9a-f]{32}", token)
    assert last == f"::{token}::"
    assert "##[set-output" in "".join(shown)
    assert token not in "".join(shown)


@pytest.mark.parametrize("name", ["FROM", "TO", "SOURCE", "OUT"])
def test_an_empty_input_stops_the_step(name: str, runner: Runner) -> None:
    """GitHub does not enforce `required`, and an empty source would be the whole workspace."""
    ended = runner.run({name: ""})
    assert (ended.code, ended.arguments) == (2, [])
    assert f"INVALID_INPUT: {name.lower()} is empty" in ended.log


def test_xchg_gets_no_other_variable_of_the_job(runner: Runner) -> None:
    given = {
        "PYTHONPATH": "src",
        "UV_CONFIG_FILE": "uv.toml",
        "GITHUB_TOKEN": "secret",
        "HTTPS_PROXY": "http://proxy",
        "XDG_DATA_HOME": "/data",
        "UV_PYTHON": "3.13.18",
    }
    assert runner.run(given).code == 0
    seen = (runner.folder / "environment").read_text().splitlines()
    assert {"HTTPS_PROXY=http://proxy", "XDG_DATA_HOME=/data", "UV_PYTHON=3.13.18"} <= {*seen}
    assert [line for line in seen if re.match("PYTHONPATH|UV_CONFIG|GITHUB_", line)] == []


def test_the_action_converts_as_the_command_does(runner: Runner) -> None:
    """Also in a repository with settings and modules of its own."""
    _ = (runner.folder / "uv.toml").write_text('required-version = ">=99"\n')
    _ = (runner.folder / "json.py").write_text("raise SystemExit(9)\n")
    hostile = {"PYTHONPATH": str(runner.folder), "UV_FROZEN": "1", "UV_NO_CONFIG": "1"}
    ended = runner.start(ROOT, {"SOURCE": str(CASE / "input"), **hostile})
    assert ended.code == 0, ended.log
    outcome = Path(ended.outputs["outcome"]).read_bytes()
    assert obj(load(outcome, "outcome"), "outcome")["type"] == "PROJECTED"
    assert tree(runner.folder / "out") == tree(CASE / "expected/codex")
