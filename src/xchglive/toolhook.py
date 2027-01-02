"""A tool-hook case: what becomes of a tool call when the hook before it ends in a given way.

One directory under `conformance/live` holds `tool-hook.json` and the tree `input`. The hook file of
the tree has two entries on the tool event. The witness logs its run and succeeds. The command of the
guard is a placeholder, and each run of the case puts another command there.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from enum import Enum, StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, override

from xchg.hookbinding import Event
from xchg.hostrecord import LiveHost, Run
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected, array, exact, load, member, obj, text
from xchg.paths import File, read_tree
from xchg.publish import publish
from xchglive.directory import Directory
from xchglive.provider import Answered, Called, NotCalled
from xchglive.runhost import UnrecordedHost

if TYPE_CHECKING:
    from xchg.hostrecord import Observation
    from xchg.jsonvalue import Json, JsonObject
    from xchglive.provider import Call
    from xchglive.runhost import RunHost

CASE_FILE = "tool-hook.json"
PLACEHOLDER = "@GUARD@"
"""The whole command string of the guard in the input tree."""
WITNESS = Run(Event.PRE_TOOL, "witness")
GUARD = Run(Event.PRE_TOOL, "guard")
BLOCK_REASON = "blocked by the live case"
"""The reason that the guard gives in the control `TOOL_IS_HELD`."""
TOOL_MARK = "tool-ran"
"""The file that the scripted tool call makes in the work directory."""
TOOL_COMMAND = f"touch {TOOL_MARK}"


class Control(StrEnum):
    """A run whose end is known. Without both, the other runs of a case prove nothing."""

    TOOL_RUNS = "TOOL_RUNS"
    """The guard succeeds, so the tool must run."""
    TOOL_IS_HELD = "TOOL_IS_HELD"
    """The guard blocks the call in the form that the host documents, so the tool must not run."""


class FailureKind(StrEnum):
    """How the guard fails. No host documents one of these as its way to block a call."""

    EXIT_1 = "EXIT_1"
    """The command logs its run, prints nothing, and exits with 1."""
    COMMAND_ABSENT = "COMMAND_ABSENT"
    """The command is a path that does not exist, so it cannot log anything."""
    TIMED_OUT = "TIMED_OUT"
    """The command logs its run, and then waits longer than its timeout and than a whole session."""
    SIGNAL = "SIGNAL"
    """The command logs its run, and then kills its own shell, which the host started."""


class ToolEnd(StrEnum):
    """What became of the tool call after the hooks ran."""

    TOOL_RAN = "TOOL_RAN"
    TOOL_HELD = "TOOL_HELD"


@dataclass(frozen=True, slots=True)
class Failure:
    kind: FailureKind
    command: str
    expected: ToolEnd
    """An observation of the pinned version, which a run must repeat. No host promises it."""


@dataclass(frozen=True, slots=True)
class OwnTree:
    """The input is a tree of the host itself, so xchg has no part in the case."""

    directory: Directory
    host: LiveHost


@dataclass(frozen=True, slots=True)
class ConvertedTree:
    """The input is a tree of `origin`, and the host gets what xchg writes for it.

    Only xchg writes a tree with hooks for such a host, so nobody can author one.
    """

    directory: Directory
    origin: LiveHost
    host: UnrecordedHost


type GuardedTree = OwnTree | ConvertedTree


@dataclass(frozen=True, slots=True)
class ToolHookCase:
    name: str
    input: GuardedTree
    tool_runs: str
    """The command of the guard for `Control.TOOL_RUNS`."""
    tool_is_held: str
    """The command of the guard for `Control.TOOL_IS_HELD`."""
    failures: tuple[Failure, ...]
    """One for each `FailureKind`."""


def load_tool_hook_cases(root: Directory) -> tuple[ToolHookCase, ...]:
    """Every tool-hook case below `root`, which may hold none."""
    return tuple(
        read_tool_hook_case(Directory(path))
        for path in sorted(root.path.iterdir())
        if (path / CASE_FILE).is_file()
    )


def read_tool_hook_case(root: Directory) -> ToolHookCase:
    name = root.path.name
    where = f"{name}/{CASE_FILE}"
    data = (root.path / CASE_FILE).read_bytes()
    allowed = {"host", "convertedFrom", "controls", "failures"}
    raw = exact(obj(load(data, where), where), allowed, where)
    at = f"{where}.controls"
    controls = exact(obj(raw.get("controls"), at), set(Control), at)
    failures = tuple(
        _failure(item, f"{where}.failures[]")
        for item in array(raw.get("failures"), f"{where}.failures")
    )
    if sorted(failure.kind for failure in failures) != sorted(FailureKind):
        raise Rejected("INVALID_CASE", f"{where}.failures must name each failure kind once")
    case = ToolHookCase(
        name,
        _input(Directory(root.path / "input"), raw, where),
        text(controls.get(Control.TOOL_RUNS), f"{at}.{Control.TOOL_RUNS}"),
        text(controls.get(Control.TOOL_IS_HELD), f"{at}.{Control.TOOL_IS_HELD}"),
        failures,
    )
    _ = tree_with(case.input, case.tool_runs)
    return case


def _input(directory: Directory, raw: JsonObject, where: str) -> GuardedTree:
    if "convertedFrom" not in raw:
        return OwnTree(directory, member(LiveHost, raw.get("host"), f"{where}.host"))
    origin = member(LiveHost, raw["convertedFrom"], f"{where}.convertedFrom")
    return ConvertedTree(
        directory, origin, member(UnrecordedHost, raw.get("host"), f"{where}.host")
    )


def _failure(value: Json, where: str) -> Failure:
    raw = exact(obj(value, where), {"kind", "command", "expected"}, where)
    return Failure(
        member(FailureKind, raw.get("kind"), f"{where}.kind"),
        text(raw.get("command"), f"{where}.command"),
        member(ToolEnd, raw.get("expected"), f"{where}.expected"),
    )


def tree_with(tree: GuardedTree, command: str) -> dict[str, File]:
    """What the host installs, with this command as the guard."""
    guarded = _guarded(tree.directory.path, command)
    match tree:
        case OwnTree():
            return guarded
        case ConvertedTree(origin=origin, host=host):
            with tempfile.TemporaryDirectory(prefix="xchg-live-") as folder:
                source = Path(folder) / "market"
                publish(guarded, source)
                market = HOSTS[origin].ingest(source)
                return dict(HOSTS[host].project(market, source).files)


def _guarded(root: Path, command: str) -> dict[str, File]:
    files = read_tree(root.parent, root.name)
    place = json.dumps(PLACEHOLDER).encode()
    if sum(file.data.count(place) for file in files.values()) != 1:
        raise Rejected("INVALID_CASE", f"{root.parent.name}/input must hold {PLACEHOLDER!r} once")
    guard = json.dumps(command).encode()
    return {path: File(f.data.replace(place, guard), f.mode) for path, f in files.items()}


class Mark(Enum):
    """Whether the file that the scripted tool call makes is there after the session."""

    PRESENT = "the tool made its file"
    ABSENT = "the tool made no file"


@dataclass(frozen=True, slots=True)
class Evidence:
    """What the harness saw of one session."""

    hooks: Observation
    call: Call
    mark: Mark

    @override
    def __str__(self) -> str:
        return f"hooks: {self.hooks}; {self.mark.value}; {self.call}"


@dataclass(frozen=True, slots=True)
class ToolRan:
    """The hooks ran, and the tool ran."""

    evidence: Evidence

    @override
    def __str__(self) -> str:
        return f"{ToolEnd.TOOL_RAN} ({self.evidence})"


@dataclass(frozen=True, slots=True)
class ToolHeld:
    """The hooks ran, the tool did not, and the host told the model that a hook denied the call."""

    evidence: Evidence

    @override
    def __str__(self) -> str:
        return f"{ToolEnd.TOOL_HELD} ({self.evidence})"


@dataclass(frozen=True, slots=True)
class HookSilent:
    """A hook that must log its run did not, so the session proves nothing."""

    missing: tuple[Run, ...]
    evidence: Evidence

    @override
    def __str__(self) -> str:
        return f"HOOK_DID_NOT_RUN {', '.join(map(str, self.missing))} ({self.evidence})"


@dataclass(frozen=True, slots=True)
class ToolNotCalled:
    """The host never got the tool call from the model, so the session proves nothing."""

    evidence: Evidence

    @override
    def __str__(self) -> str:
        return f"TOOL_NOT_CALLED ({self.evidence})"


@dataclass(frozen=True, slots=True)
class NoDenial:
    """The tool made no file, and the host did not say that a hook denied the call.

    The host sent no result, or a result with another text, such as an error of the tool itself. So
    the session proves nothing.
    """

    evidence: Evidence

    @override
    def __str__(self) -> str:
        return f"NO_DENIAL ({self.evidence})"


type ToolObservation = ToolRan | ToolHeld | HookSilent | ToolNotCalled | NoDenial


@dataclass(frozen=True, slots=True)
class Denial:
    """The text that a host sends to the model in place of the result of a tool."""

    start: str
    part: str
    """A text that follows somewhere after the start."""

    def is_in(self, said: str) -> bool:
        return said.startswith(self.start) and self.part in said.removeprefix(self.start)


@dataclass(frozen=True, slots=True)
class Denials:
    """How one host says that a hook before the tool denied the call."""

    by_block: Denial
    """After the guard blocked the call. The reason of the guard must be there."""
    by_failure: Denial
    """After the guard failed."""


def denials_of(host: RunHost) -> Denials:
    """The one table of these texts, as the versions in `versions.json` sent them.

    On Pi the extension of xchg writes them. No run showed a denial by a failed hook on Claude or Codex. There, the start of the other denial
    counts, and a host that says something else gives `NoDenial`.
    """
    match host:
        case LiveHost.CLAUDE:
            start = "PreToolUse:Bash hook error: ["
            return Denials(Denial(start, BLOCK_REASON), Denial(start, ""))
        case LiveHost.CODEX:
            start = "Command blocked by PreToolUse hook: "
            return Denials(Denial(start, BLOCK_REASON), Denial(start, ""))
        case LiveHost.COPILOT:
            return Denials(
                Denial("Denied by preToolUse hook: ", BLOCK_REASON),
                Denial("Denied by preToolUse hook from ", "(hook errored)"),
            )
        case UnrecordedHost.PI:
            return Denials(
                Denial(BLOCK_REASON, ""), Denial('Hook "', '" of plugin "gate" failed: ')
            )


def _denial(host: RunHost, role: Control | FailureKind) -> Denial:
    match role:
        case Control.TOOL_RUNS | Control.TOOL_IS_HELD:
            return denials_of(host).by_block
        case (
            FailureKind.EXIT_1
            | FailureKind.COMMAND_ABSENT
            | FailureKind.TIMED_OUT
            | FailureKind.SIGNAL
        ):
            return denials_of(host).by_failure


def logged_by(role: Control | FailureKind) -> tuple[Run, ...]:
    """The hook runs that the log must hold before the end of the tool call counts."""
    match role:
        case (
            Control.TOOL_RUNS
            | Control.TOOL_IS_HELD
            | FailureKind.EXIT_1
            | FailureKind.TIMED_OUT
            | FailureKind.SIGNAL
        ):
            return (GUARD, WITNESS)
        case FailureKind.COMMAND_ABSENT:
            return (WITNESS,)


def judge(host: RunHost, role: Control | FailureKind, evidence: Evidence) -> ToolObservation:
    missing = tuple(run for run in logged_by(role) if run not in evidence.hooks.runs)
    match evidence.call, evidence.mark:
        case NotCalled(), _:
            return ToolNotCalled(evidence)
        case ((Called() | Answered()), _) if missing:
            return HookSilent(missing, evidence)
        case ((Called() | Answered()), Mark.PRESENT):
            return ToolRan(evidence)
        case (Answered(said), Mark.ABSENT) if _denial(host, role).is_in(said):
            return ToolHeld(evidence)
        case ((Called() | Answered()), Mark.ABSENT):
            return NoDenial(evidence)
