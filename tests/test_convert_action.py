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

STAND_IN = """#!/bin/sh
printf '%s\\n' "$@" > "$RUNNER_TEMP/arguments"
mkdir -p "$XDG_CACHE_HOME/xchg"
for each in $COPIES; do echo > "$XDG_CACHE_HOME/xchg/$each"; done
echo '{"type": "PROJECTED"}'
exit "$CODE"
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
    error: str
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
        return self.start(action, inputs or {}, COPIES=copies, CODE=str(code))

    def start(self, action: Path, inputs: dict[str, str], **more: str) -> Ended:
        outputs = self.folder / "outputs"
        outputs.touch()
        given = {
            "FROM": "claude",
            "TO": "codex",
            "SOURCE": "market",
            "OUT": "out",
            "HOST_VERSION": "",
            "REQUIRE_VALIDATED": "false",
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
                **more,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        asked = self.folder / "arguments"
        return Ended(
            ended.returncode,
            ended.stderr,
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
    assert "INVALID_INPUT" in ended.error


@pytest.mark.parametrize(
    ("copies", "record"),
    [
        ("", None),
        ("host-record-0.json", None),
        ("host-record-9.json host-record-10.json", "xchg-host-record-10"),
        ("host-record-3.json host-record-x.json other.json", "xchg-host-record-3"),
        ("host-record-9007199254740991.json", "xchg-host-record-9007199254740991"),
    ],
)
@pytest.mark.parametrize("code", [0, 1])
def test_the_newest_copy_names_the_cache_also_after_a_refusal(
    copies: str, record: str | None, code: int, runner: Runner
) -> None:
    ended = runner.run(copies=copies, code=code)
    assert ended.code == code
    assert ended.outputs.get("record") == record
    assert ("outcome" in ended.outputs) is (code == 0)


def test_the_action_converts_as_the_command_does(runner: Runner) -> None:
    ended = runner.start(ROOT, {"SOURCE": str(CASE / "input")})
    assert ended.code == 0, ended.error
    outcome = Path(ended.outputs["outcome"]).read_bytes()
    assert obj(load(outcome, "outcome"), "outcome")["type"] == "PROJECTED"
    assert tree(runner.folder / "out") == tree(CASE / "expected/codex")
