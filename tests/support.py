"""Shared paths and helpers for the conformance and CLI tests."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from xchg import ir
from xchg.hosts import HOSTS
from xchg.jsonvalue import load

if TYPE_CHECKING:
    from xchg.ir import Marketplace
    from xchg.jsonvalue import Json

ROOT = Path(__file__).resolve().parent.parent
ALL_CASES = sorted(p for p in (ROOT / "conformance/cases").iterdir() if p.is_dir())
EXECUTABLE = 0o111


def case_spec(case: Path) -> tuple[str, list[str]]:
    """The origin to ingest and the targets to project; IR cases report their IR origin."""
    spec = json.loads((case / "case.json").read_bytes())
    if "ir" in spec:
        return json.loads((case / spec["ir"]).read_bytes())["origin"], spec["targets"]
    return spec["origin"], spec["targets"]


def ir_document(case: Path) -> Path | None:
    """The IR file a case projects directly, instead of ingesting its input tree."""
    name = json.loads((case / "case.json").read_bytes()).get("ir")
    return case / name if isinstance(name, str) else None


def market(case: Path) -> Marketplace:
    document = ir_document(case)
    if document is not None:
        return ir.decode(load(document.read_bytes(), document.name))
    origin, _ = case_spec(case)
    return HOSTS[origin].ingest(case / "input")


def check_rejection(case: Path) -> str | None:
    """The code `check` must reject this case with; its ingest succeeds."""
    code = json.loads((case / "case.json").read_bytes()).get("checkRejects")
    return code if isinstance(code, str) else None


def projection_rejection(case: Path) -> str | None:
    """The code each listed projection of this case must reject with; its IR is accepted."""
    code = json.loads((case / "case.json").read_bytes()).get("projectRejects")
    return code if isinstance(code, str) else None


def rejection(case: Path) -> str | None:
    """The code an ingest of this case must reject with, or None for an accepted case."""
    code = json.loads((case / "case.json").read_bytes()).get("rejects")
    return code if isinstance(code, str) else None


STORED_HOOKS = {
    (case, target)
    for case in ("claude-entry-hooks", "ir-hidden-hooks")
    for target in ("codex", "copilot")
}
"""Projections that a case does not list and that reject with this code.

The plugin stores a hook file where the target loads hooks by default, and has no hook component.
"""


STORED_SERVERS = {
    ("codex-replaced-mcp-file", "claude"),
    ("codex-replaced-mcp-file", "copilot"),
    ("copilot-skipped-mcp-file", "claude"),
}
"""Projections that a case does not list and that reject with this code.

The origin does not start the stored MCP file, and the target would. Another case declares the rejection.
"""


NOT_A_FILE = (
    "the generated entrypoint reads each instruction as a file, and this one is a directory"
)
UNLOADED_HOOKS = {("ir-entry-hooks", target) for target in ("codex", "copilot", "amp", "pi")}
"""Projections that a case does not list and that reject with `INVALID_EXTENSION`.

Claude does not load the hook file, as the case `ir-entry-hooks-to-another-host` declares.
"""


REFUSED = {
    ("composed-directories", "amp"): NOT_A_FILE,
    ("composed-directories", "pi"): NOT_A_FILE,
    ("composed-directory-sidecar", "amp"): NOT_A_FILE,
    ("composed-directory-sidecar", "pi"): NOT_A_FILE,
}
"""Projections that reject with a code that the case does not declare, each with its reason.

Such a pair has no output to compare. An entry whose projection no longer rejects fails the test.
A new entry needs a case that declares the same rejection.
"""


def declared(case: Path, target: str, code: str) -> bool:
    """Whether a pair of any case and any host may reject with this code."""
    if (case.name, target) in STORED_HOOKS and code == "STORED_HOOKS":
        return True
    if (case.name, target) in STORED_SERVERS and code == "STORED_SERVERS":
        return True
    if (case.name, target) in UNLOADED_HOOKS and code == "INVALID_EXTENSION":
        return True
    return code in (rejection(case), check_rejection(case), projection_rejection(case))


CASES = [
    case
    for case in ALL_CASES
    if (rejection(case), check_rejection(case), projection_rejection(case)) == (None, None, None)
]
INGEST_CASES = [case for case in CASES if ir_document(case) is None]
IR_CASES = [case for case in CASES if ir_document(case) is not None]
CHECK_REJECTED_CASES = [case for case in ALL_CASES if check_rejection(case) is not None]
PROJECTION_REJECTED_CASES = [case for case in ALL_CASES if projection_rejection(case) is not None]
REJECTED_CASES = [case for case in ALL_CASES if rejection(case) is not None]


def tree(root: Path) -> dict[str, tuple[bytes, bool]]:
    """Bytes and the executable bit, the two file properties Git preserves."""
    return {
        p.relative_to(root).as_posix(): (p.read_bytes(), bool(p.stat().st_mode & EXECUTABLE))
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def pkl_eval(module: Path, *options: str) -> subprocess.CompletedProcess[str]:
    pkl = os.environ.get("PKL_BIN", "pkl")
    return subprocess.run(
        [pkl, "eval", "--no-project", "--no-cache", "--color", "never", *options, str(module)],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def pkl_check(document: Path, schema: str = "Check.pkl") -> subprocess.CompletedProcess[str]:
    return pkl_eval(ROOT / "schema" / schema, "-p", "input=" + document.resolve().as_uri())


def without_empty(value: Json) -> Json:
    """Pkl renders absent listings and objects as empty; the Python codec omits them."""
    if isinstance(value, dict):
        return {k: without_empty(v) for k, v in value.items() if v not in ([], {})}
    if isinstance(value, list):
        return [without_empty(v) for v in value]
    return value
