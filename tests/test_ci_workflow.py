"""The workflow proves `bin/check` on each supported Python and says so in one check run.

The matrix of `.github/workflows/ci.yml` is the one place that states the exact Pythons.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = "\n".join(
    line
    for line in (ROOT / ".github/workflows/ci.yml").read_text().splitlines()
    if not line.lstrip().startswith("#")
)


def _jobs() -> dict[str, str]:
    """The text of each job below its name."""
    _, jobs = re.split(r"^jobs:\n", WORKFLOW, flags=re.MULTILINE)
    _, *parts = re.split(r"^  ([\w-]+):\n", jobs, flags=re.MULTILINE)
    return dict(zip(parts[::2], parts[1::2], strict=True))


def _only(pattern: str, text: str) -> str:
    (found,) = re.findall(pattern, text, flags=re.MULTILINE)
    return found


def _supported() -> list[str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    bounds = re.fullmatch(r">=3\.(\d+),<3\.(\d+)", project["requires-python"])
    assert bounds is not None
    return [f"3.{minor}" for minor in range(int(bounds[1]), int(bounds[2]))]


def test_each_supported_minor_version_has_one_exact_python() -> None:
    pins = _only(r"^        python: \[(.*)\]$", _jobs()["python"]).split(", ")
    assert [pin for pin in pins if not re.fullmatch(r"3\.\d+\.\d+", pin)] == []
    assert [pin.rpartition(".")[0] for pin in pins] == _supported()
    # No other line names a Python, so the matrix is the one place.
    assert re.findall(r"(?<![\d.])3\.\d+(?:\.\d+)?(?![\d.])", WORKFLOW) == pins


def test_every_command_of_the_check_uses_the_python_of_the_matrix() -> None:
    # Job variables reach `bin/check` and each `uv` that it starts.
    job = _jobs()["python"]
    environment = _only(r"^    env:\n((?:      .*\n)+)", job)
    assert environment.splitlines() == [
        "      UV_PYTHON: ${{ matrix.python }}",
        "      UV_PYTHON_PREFERENCE: only-managed",
    ]
    assert WORKFLOW.count("UV_PYTHON") == 2
    assert WORKFLOW.count("bin/check") == 1
    assert _only(r"^        run: (bin/.*)$", job) == "bin/check"


def test_the_check_run_needs_every_other_job() -> None:
    jobs = _jobs()
    check = jobs.pop("check")
    assert _only(r"^    needs: \[(.*)\]$", check).split(", ") == list(jobs)
    # A job without `always()` is skipped after a failure, and GitHub takes a skipped check as passed.
    assert _only(r"^    if: (.*)$", check) == "always()"
    # Either key would change the name of the run.
    assert re.findall(r"^    (?:name|strategy):", check, flags=re.MULTILINE) == []
    assert "continue-on-error" not in WORKFLOW


@pytest.mark.parametrize("other", ["failure", "cancelled", "skipped", ""])
def test_the_check_run_passes_only_when_every_job_passed(other: str) -> None:
    jobs = _jobs()
    check = jobs.pop("check")
    assert _only(r"^          RESULTS: (.*)$", check) == "${{ join(needs.*.result, ' ') }}"
    command = _only(r"^        run: (.*)$", check)

    def passes(results: list[str]) -> bool:
        environment = {"RESULTS": " ".join(results)}
        return not subprocess.run(["sh", "-c", command], env=environment, check=False).returncode

    passed = ["success"] * len(jobs)
    assert passes(passed)
    for at in range(len(jobs)):
        assert not passes([*passed[:at], other, *passed[at + 1 :]])
