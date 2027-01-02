"""A tool-hook case: what becomes of a tool call when the hook before it ends in a given way.

One directory under `conformance/live` holds `tool-hook.json` and the tree `input`. The hook file of
the tree has two entries on the tool event. The witness logs its run and succeeds. The command of the
guard is a placeholder, and each run of the case puts another command there.
"""

from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass
from enum import Enum, StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, override

from xchg.findings import Code
from xchg.hookbinding import Event
from xchg.hostrecord import LiveHost, Run
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected, array, exact, load, member, obj, text
from xchg.paths import File, read_tree
from xchg.publish import publish
from xchglive.directory import Directory
from xchglive.livecase import WRITTEN_FILE, FileWrite, ShellCall
from xchglive.provider import Answered, Called, NotCalled
from xchglive.runhost import UnrecordedHost

if TYPE_CHECKING:
    from xchg.hostrecord import Observation
    from xchg.jsonvalue import Json, JsonObject
    from xchglive.livecase import Session
    from xchglive.provider import Call
    from xchglive.runhost import RunHost

CASE_FILE = "tool-hook.json"
PLACEHOLDER = "@GUARD@"
"""The whole command string of the guard in the input tree."""
WITNESS = Run(Event.PRE_TOOL, "witness")
GUARD = Run(Event.PRE_TOOL, "guard")
BLOCK_REASON = "blocked by the live case"
"""The reason that the guard gives in the control `TOOL_IS_HELD`."""
SHELL_MARK = "tool-ran"
"""The file that the scripted call of the shell tool makes in the work directory."""


class Tool(StrEnum):
    """The tool that the scripted model calls. Each one makes a file when it runs."""

    SHELL = "SHELL"
    FILE_WRITE = "FILE_WRITE"


def session_of(tool: Tool) -> Session:
    match tool:
        case Tool.SHELL:
            return ShellCall(f"touch {SHELL_MARK}")
        case Tool.FILE_WRITE:
            return FileWrite()


def mark_of(tool: Tool) -> str:
    """The name of the file that is in the work directory when the tool ran."""
    match tool:
        case Tool.SHELL:
            return SHELL_MARK
        case Tool.FILE_WRITE:
            return WRITTEN_FILE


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


@dataclass(frozen=True, slots=True)
class Trial:
    """One session of a case: the tool that the model calls, and how the guard before it ends."""

    tool: Tool
    role: Control | FailureKind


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
    tool: Tool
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
    allowed = {"host", "convertedFrom", "tool", "controls", "failures"}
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
        member(Tool, raw.get("tool"), f"{where}.tool"),
        text(controls.get(Control.TOOL_RUNS), f"{at}.{Control.TOOL_RUNS}"),
        text(controls.get(Control.TOOL_IS_HELD), f"{at}.{Control.TOOL_IS_HELD}"),
        failures,
    )
    for command in (case.tool_runs, case.tool_is_held, *(each.command for each in failures)):
        _ = tree_with(case.input, command)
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
                projection = HOSTS[host].project(market, source)
            for found in projection.findings:
                if found.plugin and found.code is Code.DROPPED:
                    raise Rejected("INVALID_CASE", f"{host} does not get {found.subject}")
            return dict(projection.files)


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
    """A text that follows somewhere after the start, and no digit comes after it."""

    def is_in(self, said: str) -> bool:
        rest = said.removeprefix(self.start)
        # Without the digit, the exit code 1 would also be in the exit code 127.
        named = re.search(re.escape(self.part) + r"(?!\d)", rest)
        return said.startswith(self.start) and named is not None


def _claude_name(tool: Tool) -> str:
    match tool:
        case Tool.SHELL:
            return "Bash"
        case Tool.FILE_WRITE:
            return "Write"


def denial_of(host: RunHost, trial: Trial) -> Denial:
    """The one table of these texts, as the versions in `versions.json` sent them.

    After a block the reason of the guard must be there. On Pi the extension of xchg writes the
    texts, and each one names the cause. No run showed a denial by a failed hook on Claude or Codex.
    There, the start of the other denial counts, and a host that says something else gives
    `NoDenial`.
    """
    role = trial.role
    match host:
        case LiveHost.CLAUDE:
            return Denial(f"PreToolUse:{_claude_name(trial.tool)} hook error: [", _reason(role))
        case LiveHost.CODEX:
            return Denial("Command blocked by PreToolUse hook: ", _reason(role))
        case LiveHost.COPILOT:
            match role:
                case Control():
                    return Denial("Denied by preToolUse hook: ", BLOCK_REASON)
                case FailureKind():
                    return Denial("Denied by preToolUse hook from ", "(hook errored)")
        case UnrecordedHost.PI:
            match role:
                case Control():
                    return Denial(BLOCK_REASON, "")
                case FailureKind():
                    return Denial('Hook "', f'" of plugin "gate" failed: {_cause(role)}')


def _reason(role: Control | FailureKind) -> str:
    match role:
        case Control():
            return BLOCK_REASON
        case FailureKind():
            return ""


def _cause(kind: FailureKind) -> str:
    """What the extension of xchg says about the way in which the guard failed."""
    match kind:
        case FailureKind.EXIT_1:
            return "it ended with the exit code 1"
        case FailureKind.COMMAND_ABSENT:
            return "it ended with the exit code 127: "
        case FailureKind.TIMED_OUT:
            return "it did not end within"
        case FailureKind.SIGNAL:
            return "the signal SIGKILL ended it"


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


def judge(host: RunHost, trial: Trial, evidence: Evidence) -> ToolObservation:
    missing = tuple(run for run in logged_by(trial.role) if run not in evidence.hooks.runs)
    match evidence.call, evidence.mark:
        case NotCalled(), _:
            return ToolNotCalled(evidence)
        case ((Called() | Answered()), _) if missing:
            return HookSilent(missing, evidence)
        case ((Called() | Answered()), Mark.PRESENT):
            return ToolRan(evidence)
        case (Answered(said), Mark.ABSENT) if denial_of(host, trial).is_in(said):
            return ToolHeld(evidence)
        case ((Called() | Answered()), Mark.ABSENT):
            return NoDenial(evidence)
