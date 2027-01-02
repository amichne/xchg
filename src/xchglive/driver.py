"""One run of one host: install a tree, trust it, run a scripted session, read what its hooks wrote.

`run_host` is the whole interface. Each way that a run can end is a case of `Outcome`.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Protocol, override

from xchg.hostrecord import Observation, StopCode
from xchg.jsonvalue import Rejected
from xchglive.livecase import WRITTEN_FILE, FileWrite, ShellCall, TextAnswer
from xchglive.observation import LOG_VARIABLE, parse_log
from xchglive.provider import FakeProvider, Progress
from xchglive.toolhook import Evidence, Mark, judge, mark_of, session_of

if TYPE_CHECKING:
    from collections.abc import Callable

    from xchg.hostrecord import Provider, Version
    from xchglive.directory import Directory
    from xchglive.install import Pin, Release
    from xchglive.livecase import Session
    from xchglive.runhost import RunHost
    from xchglive.toolhook import ToolObservation, Trial

PROMPT = "Run the scripted step."
_VERSION = re.compile(r"\d+\.\d+\.\d+(?:[-+.0-9A-Za-z]*[0-9A-Za-z])?")
"""The whole word that starts as a version, without the full stop of a sentence after it."""
_SHOWN = 2000
"""How many characters of a host's output a message keeps. The end names the error."""


@dataclass(frozen=True, slots=True)
class Ran:
    observation: Observation


@dataclass(frozen=True, slots=True)
class Installed:
    """A binary that reports the version that the run asks for."""

    version: Version


@dataclass(frozen=True, slots=True)
class BinaryMissing:
    code: ClassVar = StopCode.BINARY_MISSING
    path: Path

    @override
    def __str__(self) -> str:
        return f"{self.code} {self.path}: install the hosts with `bin/live --install`"


@dataclass(frozen=True, slots=True)
class WrongVersion:
    code: ClassVar = StopCode.WRONG_VERSION
    expected: Version
    reported: str

    @override
    def __str__(self) -> str:
        return (
            f"{self.code} the binary reports {self.reported!r}, and the case needs {self.expected}"
        )


@dataclass(frozen=True, slots=True)
class Refused:
    """The host did not install the marketplace or a plugin of it."""

    code: ClassVar = StopCode.REFUSED
    message: str

    @override
    def __str__(self) -> str:
        return f"{self.code} {self.message}"


@dataclass(frozen=True, slots=True)
class AccountNeeded:
    code: ClassVar = StopCode.ACCOUNT_NEEDED
    message: str

    @override
    def __str__(self) -> str:
        return f"{self.code} {self.message}"


@dataclass(frozen=True, slots=True)
class ForeignKey:
    """The host sent a key that the driver did not give it. Nobody prints that key."""

    code: ClassVar = StopCode.FOREIGN_KEY

    @override
    def __str__(self) -> str:
        return f"{self.code} {Progress.FOREIGN_KEY.value}"


@dataclass(frozen=True, slots=True)
class TimedOut:
    code: ClassVar = StopCode.TIMED_OUT
    command: str
    seconds: float

    @override
    def __str__(self) -> str:
        return f"{self.code} {self.command} after {self.seconds} s"


@dataclass(frozen=True, slots=True)
class Failed:
    code: ClassVar = StopCode.FAILED
    command: str
    message: str

    @override
    def __str__(self) -> str:
        return f"{self.code} {self.command}: {self.message}"


@dataclass(frozen=True, slots=True)
class Unfinished:
    """The host ended without an error before the script did, so its log proves nothing."""

    code: ClassVar = StopCode.UNFINISHED
    progress: Progress

    @override
    def __str__(self) -> str:
        return f"{self.code} {self.progress.value}"


@dataclass(frozen=True, slots=True)
class UnreadableLog:
    """A hook ran, and its line does not say which event of the model started it."""

    code: ClassVar = StopCode.UNREADABLE_LOG
    message: str

    @override
    def __str__(self) -> str:
        return f"{self.code} {self.message}"


type Stop = (
    BinaryMissing
    | WrongVersion
    | Refused
    | AccountNeeded
    | ForeignKey
    | TimedOut
    | Failed
    | Unfinished
    | UnreadableLog
)
"""Every end of a run that gives no observation."""
type Outcome = Ran | Stop
type ToolOutcome = ToolObservation | Stop
"""How a run of a tool-hook case ends."""


class Stopped(Exception):  # noqa: N818 - it carries an outcome and never leaves `run_host`.
    def __init__(self, outcome: Stop) -> None:
        super().__init__(str(outcome))
        self.outcome = outcome


@dataclass(frozen=True, slots=True)
class Setup:
    """What every run of one `bin/live` shares."""

    scratch: Path
    """The home of each run is made here and removed with everything that the host wrote."""
    path: str
    """`PATH` of the hosts and of their hooks: a shell, its basic tools, and Node."""
    seconds: float
    """The limit of each command."""


@dataclass(frozen=True, slots=True)
class Exited:
    code: int
    output: str
    """Standard output and standard error together."""


@dataclass(frozen=True, slots=True)
class Bench:
    """The directories and the environment of one run."""

    binary: Path
    work: Path
    log: Path
    environment: dict[str, str]
    seconds: float

    def call(self, *arguments: str) -> Exited:
        """Run the host once. Nothing in its process group outlives the call.

        The extension for Pi gives each hook a group of its own, and ends it when Pi exits. So a
        hook can go on when a signal ends Pi, such as the one after `seconds`.
        """
        shown = f"{self.binary.name} {' '.join(arguments)}"
        with subprocess.Popen(
            [str(self.binary), *arguments],
            cwd=self.work,
            env=self.environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as process:
            try:
                output, _ = process.communicate(timeout=self.seconds)
            except subprocess.TimeoutExpired:
                raise Stopped(TimedOut(shown, self.seconds)) from None
            finally:
                end(process)
        return Exited(process.returncode, output.decode(errors="replace").strip()[-_SHOWN:])


def end(process: subprocess.Popen[bytes]) -> None:
    """Kill the whole process group, also the children of a host that already exited.

    A group without a living process is an error: Linux finds none, and macOS denies the signal.
    """
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


class Driver[H: RunHost](Protocol):
    """What differs between the hosts. Every other step is in `run_host`."""

    @property
    def host(self) -> H: ...

    @property
    def dialect(self) -> Provider: ...

    @property
    def account_marks(self) -> tuple[str, ...]:
        """The texts with which the host asks for a login."""
        ...

    @property
    def natives(self) -> tuple[str, ...]:
        """What the launcher in `.bin` starts itself, as patterns below `node_modules`."""
        ...

    def environment(self, home: Path, provider: str) -> dict[str, str]:
        """The variables that the host needs besides `PATH`, `HOME`, and `TMPDIR`."""
        ...

    def configure(self, home: Path, provider: str) -> None:
        """Write the settings that the host takes only from a file."""
        ...

    def installs(self, tree: Directory) -> tuple[tuple[str, ...], ...]:
        """The arguments of each call that installs a part of the tree, in order."""
        ...

    def trust(self, bench: Bench) -> None:
        """Give the installed hooks the trust that a user gives them, where the host needs it."""
        ...

    def session(self, prompt: str) -> tuple[str, ...]:
        """The arguments of one session without a terminal."""
        ...


def run_host(
    driver: Driver[RunHost], release: Release, setup: Setup, tree: Directory, session: Session
) -> Outcome:
    def steps(bench: Bench, provider: FakeProvider) -> Outcome:
        return _checked(release.pin, bench) or _observed(driver, bench, tree, provider)

    return _on_bench(driver, release, setup, session, steps)


def run_tool_hook(
    driver: Driver[RunHost],
    release: Release,
    setup: Setup,
    tree: Directory,
    trial: Trial,
) -> ToolOutcome:
    """Run a session with one tool call, and see whether the hooks and the tool ran."""

    def steps(bench: Bench, provider: FakeProvider) -> ToolOutcome:
        stop = _checked(release.pin, bench) or _session(driver, bench, tree)
        if stop is not None:
            return stop
        hooks = _hooks(driver, bench)
        if isinstance(hooks, UnreadableLog):
            return hooks
        mark = Mark.PRESENT if (bench.work / mark_of(trial.tool)).exists() else Mark.ABSENT
        return judge(driver.host, trial, Evidence(hooks, provider.call(), mark))

    return _on_bench(driver, release, setup, session_of(trial.tool), steps)


def check_binary(driver: Driver[RunHost], release: Release, setup: Setup) -> Installed | Stop:
    """Ask an installed binary for its version, in the environment of a run."""

    def steps(bench: Bench, provider: FakeProvider) -> Installed | Stop:
        del provider  # It answers a binary that asks it in spite of `--version`.
        return _checked(release.pin, bench) or Installed(release.pin.version)

    return _on_bench(driver, release, setup, TextAnswer(), steps)


def _on_bench[Result](
    driver: Driver[RunHost],
    release: Release,
    setup: Setup,
    session: Session,
    steps: Callable[[Bench, FakeProvider], Result | Stop],
) -> Result | Stop:
    binary = release.binary(driver.host)
    if not binary.is_file():
        return BinaryMissing(binary)
    with (
        tempfile.TemporaryDirectory(dir=setup.scratch, prefix=f"{driver.host}-") as root,
        FakeProvider(driver.dialect, session, Path(root) / "work") as provider,
    ):
        bench = _bench(driver, binary, setup, Path(root), provider.origin)
        found: Result | Stop
        try:
            found = steps(bench, provider)
        except Stopped as stopped:
            found = stopped.outcome
        except Rejected as error:
            found = Failed(f"{driver.host} run", f"{error.code}: {error.message}")
        # Nothing that the host did after it sent a real credential counts.
        return ForeignKey() if provider.progress() is Progress.FOREIGN_KEY else found


def _bench(driver: Driver[RunHost], binary: Path, setup: Setup, root: Path, provider: str) -> Bench:
    """Build the environment from nothing, so no variable of the caller reaches the host."""
    home, work, tools, temporary = (root / name for name in ("home", "work", "tools", "tmp"))
    for folder in (home, work, tools, temporary):
        folder.mkdir()
    # Copilot asks `gh` for an account. This one has none.
    _ = (tools / "gh").write_text("#!/bin/sh\nexit 1\n")
    (tools / "gh").chmod(0o755)
    log = root / "hooks.log"
    log.touch()
    environment = {
        "PATH": f"{tools}:{setup.path}",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        LOG_VARIABLE: str(log),
        **driver.environment(home, provider),
    }
    driver.configure(home, provider)
    return Bench(binary, work, log, environment, setup.seconds)


def _checked(pin: Pin, bench: Bench) -> WrongVersion | Failed | None:
    """The binary must end without an error, and name one version: the one that the run asks for."""
    ended = bench.call("--version")
    if ended.code:
        return Failed(f"{bench.binary.name} --version", _shown(ended))
    if _VERSION.findall(ended.output) == [pin.version.text]:
        return None
    return WrongVersion(pin.version, ended.output)


def _observed(
    driver: Driver[RunHost], bench: Bench, tree: Directory, provider: FakeProvider
) -> Outcome:
    stop = _session(driver, bench, tree)
    if stop is not None:
        return stop
    progress = provider.progress()
    if progress is not Progress.FINISHED:
        return Unfinished(progress)
    match provider.session:
        case FileWrite() if not (bench.work / WRITTEN_FILE).is_file():
            return Failed(f"{driver.host} session", f"no {WRITTEN_FILE}: {provider.call()}")
        case FileWrite() | ShellCall() | TextAnswer():
            pass
    hooks = _hooks(driver, bench)
    return hooks if isinstance(hooks, UnreadableLog) else Ran(hooks)


def _session(
    driver: Driver[RunHost], bench: Bench, tree: Directory
) -> AccountNeeded | Failed | None:
    """Install the tree, trust its hooks, and run the scripted session to its end."""
    _install(driver, bench, tree)
    driver.trust(bench)
    # These commands may start hooks and servers too. Only those of the session count. A server of a
    # case keeps its own log beside that of the hooks.
    _ = bench.log.write_bytes(b"")
    for served in bench.log.parent.glob(f"{bench.log.name}.*"):
        served.unlink()
    ended = bench.call(*driver.session(PROMPT))
    if ended.code:
        return _account(driver, ended) or Failed(f"{driver.host} session", _shown(ended))
    return None


def _hooks(driver: Driver[RunHost], bench: Bench) -> Observation | UnreadableLog:
    try:
        return parse_log(driver.host, bench.log.read_bytes())
    except Rejected as error:
        return UnreadableLog(f"{error.code}: {error.message}")


def _install(driver: Driver[RunHost], bench: Bench, tree: Directory) -> None:
    for arguments in driver.installs(tree):
        ended = bench.call(*arguments)
        if ended.code:
            raise Stopped(_account(driver, ended) or Refused(_shown(ended)))


def _account(driver: Driver[RunHost], ended: Exited) -> AccountNeeded | None:
    if any(mark in ended.output for mark in driver.account_marks):
        return AccountNeeded(ended.output)
    return None


def _shown(ended: Exited) -> str:
    return f"exit {ended.code}: {ended.output or 'no output'}"
