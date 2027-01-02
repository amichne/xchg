"""The bench of `judge_all` that runs real hosts, each command in a sandbox of its own.

The download runs outside, because it needs the registry, and npm starts no script of a package. Every
other command of `bin/live` runs through `src/sandbox.sh`. What a host leaves is foreign: its files, its
output, and its report. So its files are read in a sandbox too, and this process takes from each command
only a limited number of bytes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from threading import Thread
from typing import IO, TYPE_CHECKING, ClassVar

from xchg.hostrecord import Gap, Inconclusive, StopCode, Unidentified, output_path
from xchg.hostrecordjson import decode_artifact, decode_output
from xchg.jsonvalue import Rejected, load, obj
from xchglive import report
from xchglive.hosts import driver_of
from xchglive.recording import check
from xchglive.transcript import HostRan, Refusal

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xchg.hostrecord import Artifact, LiveHost, StoredOutput, Subject, Version
    from xchglive.recording import Side
    from xchglive.releases import Published

ROOT = Path(__file__).resolve().parents[2]
SECONDS = 600
"""The limit of one command. All cases of one host take about ten seconds."""
MOST_OUTPUT_BYTES = 48 * 1024
"""Of a report or an artifact. A real one has about 3 kB. A full transcript has room for 80 of these."""
MOST_LOG_BYTES = 1024 * 1024
"""Of one command. The rest is read and dropped."""
_RESULTS = (0, 1)
"""How `bin/live` ends when it ran every case. It is 1 for a difference, which is a result."""


def free_bytes(folder: Path) -> int:
    return shutil.disk_usage(folder).free


class _Mode(StrEnum):
    """What the command in the sandbox may do with the hosts directory."""

    RUN = "run"
    PREPARE = "prepare"


class NoReport(StrEnum):
    """Why a run has no report, besides the codes of the codec and of the judgment."""

    INSTALL_UNREADABLE = "INSTALL_UNREADABLE"
    """Nobody could say which files the version has, so nothing of it starts."""
    NO_REPORT = "NO_REPORT"
    """The command ended in another way than `bin/live` does after its last case."""
    TIMED_OUT = "TIMED_OUT"


@dataclass(frozen=True, slots=True)
class Lost:
    """A run that gave no report. Its cases count as inconclusive, and the job fails."""

    version: Version
    code: str


@dataclass(frozen=True, slots=True)
class Ended:
    code: int
    output: bytes
    """At most one byte over the limit."""


@dataclass(frozen=True, slots=True)
class Expired:
    """The command was killed at the limit."""


@dataclass(frozen=True, slots=True)
class Downloaded:
    """The packages of one version, as npm unpacked them."""

    folder: Path


@dataclass(frozen=True, slots=True)
class NotDownloaded:
    """The registry or the network is at fault, so the version has no try."""

    code: ClassVar[str] = "DOWNLOAD_FAILED"
    version: Version


@dataclass(frozen=True, slots=True)
class Unreadable:
    """The install script left files that no reader gets through, or it filled the disk."""


@dataclass(frozen=True, slots=True)
class Ready:
    """One installed version, in a directory that no other version shares."""

    host: LiveHost
    version: Version
    folder: Path
    files: Artifact | Unreadable

    @property
    def artifact(self) -> Artifact:
        match self.files:
            case Unreadable():
                return Unidentified(Gap.LOCK_UNREADABLE)
            case files:
                return files


@dataclass(frozen=True, slots=True)
class Places:
    """Where the job works, and as whom the hosts run."""

    hosts: Path
    """It is the job's own. Each version gets a directory below it."""
    python: Path
    """The Pythons that uv installed, which the sandbox can only read."""
    user: str
    record: Path
    """The checkout of the record branch."""


def _identified(output: bytes) -> Artifact | Unreadable:
    """Take what `bin/live --identify` printed after it read files of the host."""
    if len(output) > MOST_OUTPUT_BYTES:
        return Unreadable()
    try:
        return decode_artifact(obj(load(output, "artifact"), "artifact"), "artifact")
    except Rejected:
        return Unreadable()


def _limited(*command: str) -> tuple[str, ...]:
    """Kill the command, and everything that it starts, after `SECONDS`."""
    return ("timeout", "--signal=KILL", str(SECONDS), *command)


def _copy(said: int, log: IO[bytes]) -> None:
    """Read to the end, so the writer never waits, and keep the first part."""
    room = MOST_LOG_BYTES
    with os.fdopen(said, "rb", buffering=0) as source:
        while data := source.read(MOST_OUTPUT_BYTES):
            _ = log.write(data[:room])
            room -= min(room, len(data))
    log.flush()


class HostBench:
    """One job with one host."""

    def __init__(self, places: Places, sides: tuple[Side, ...], log: IO[bytes]) -> None:
        """`log` gets what every command says. It is foreign text, so it goes nowhere else."""
        self._places = places
        self._sides = sides
        self._log = log
        self._folders: dict[Version, Path] = {}
        self._ready: dict[Version, Ready] = {}
        self.lost: list[Lost] = []

    def check_sandbox(self) -> None:
        """Start a command without a host. If that fails, the runner is at fault and no version."""
        self._places.hosts.mkdir(parents=True, exist_ok=True)
        ended = self._sandboxed(_Mode.RUN, self._places.hosts, "--help")
        if not isinstance(ended, Ended) or ended.code:
            raise Rejected("SANDBOX_UNUSABLE", "The log says which check of the sandbox failed")

    def download(self, host: LiveHost, version: Version) -> Downloaded | NotDownloaded:
        """Get the packages into a new directory. No code of them runs."""
        if version in self._folders:
            return Downloaded(self._folders[version])
        folder = self._places.hosts / host.value / version.text
        try:
            folder.mkdir(parents=True)
        except FileExistsError as error:
            raise Rejected("HOSTS_NOT_EMPTY", f"{folder} is there already") from error
        live = (sys.executable, str(ROOT / "live.py"), "--hosts", str(folder))
        named = ("--host", f"{host}={version}")
        match self._call(_limited(*live, "--install", "download", *named), keep=False):
            case Ended(0, _):
                self._folders[version] = folder
                return Downloaded(folder)
            case Ended() | Expired():
                return NotDownloaded(version)

    def install(self, release: Published) -> Artifact:
        return self._installed(release.host, release.version).artifact

    def run(self, host: LiveHost, version: Version) -> report.HostReport:
        """Run every case. A run without a report that fits counts as one that gave no result."""
        ready = self._installed(host, version)
        if isinstance(ready.files, Unreadable):
            return self._without(ready, NoReport.INSTALL_UNREADABLE, StopCode.FAILED)
        named = ("--host", f"{host}={version}")
        ended = self._sandboxed(
            _Mode.RUN, ready.folder, "--skip-tool-hooks", *named, "--report", "-"
        )
        match ended:
            case Expired():
                return self._without(ready, NoReport.TIMED_OUT, StopCode.TIMED_OUT)
            case Ended(code, output) if code in _RESULTS:
                try:
                    return self._report(ready, output)
                except Rejected as error:
                    return self._without(ready, error.code, StopCode.FAILED)
            case Ended():
                self.check_sandbox()
                return self._without(ready, NoReport.NO_REPORT, StopCode.FAILED)

    def read(self, subject: Subject) -> tuple[StoredOutput, ...]:
        path = self._places.record / output_path(subject)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return ()
        return (decode_output(load(data, path.name)),)

    def _installed(self, host: LiveHost, version: Version) -> Ready:
        if version not in self._ready:
            match self.download(host, version):
                case Downloaded(folder):
                    files = self._prepare(folder, f"{host}={version}")
                    self._ready[version] = Ready(host, version, folder, files)
                case NotDownloaded():
                    raise Rejected(NotDownloaded.code, f"npm did not get {host} {version}")
        return self._ready[version]

    def _prepare(self, folder: Path, named: str) -> Artifact | Unreadable:
        """Run the install script, which can write anything into the directory of its version."""
        before = free_bytes(folder)
        # If this fails, the run says why: the binary is missing, or it reports another version.
        _ = self._sandboxed(_Mode.PREPARE, folder, "--install", "prepare", "--host", named)
        if free_bytes(folder) < before // 2:
            self._remove(folder)
            return Unreadable()
        match self._sandboxed(_Mode.RUN, folder, "--identify", "--host", named):
            case Ended(0, output):
                return _identified(output)
            case Ended() | Expired():
                self.check_sandbox()
                return Unreadable()

    def _remove(self, folder: Path) -> None:
        """Give the disk back, or the next versions and the transcript have no place."""
        command = ("sudo", "-n", "rm", "-rf", "--", str(folder))
        if self._call(command, keep=False) != Ended(0, b""):
            raise Rejected("HOSTS_NOT_REMOVED", f"{folder} fills the disk and stays")

    def _report(self, ready: Ready, output: bytes) -> report.HostReport:
        """Take nothing that `judge_all` would refuse, or one version would end the whole job."""
        if len(output) > MOST_OUTPUT_BYTES:
            raise Rejected(Refusal.REPORT_TOO_LARGE, f"{ready.host} {ready.version}")
        own = {side.case: side for side in self._own(ready.host)}
        expected = (ready.host, ready.version, driver_of(ready.host).dialect, ready.artifact)
        first, *others = report.decode(load(output, "report")).hosts
        found = (first.host, first.version, first.provider, first.artifact)
        if others or found != expected or {run.case for run in first.runs} != own.keys():
            raise Rejected("WRONG_REPORT", f"The report is not about {ready.host} {ready.version}")
        for run in first.runs:
            check(own[run.case], run.conclusion)
        # The host chose the form of what it printed, and the same report can be longer in the transcript.
        if len(HostRan(first).document) > MOST_OUTPUT_BYTES:
            raise Rejected(Refusal.REPORT_TOO_LARGE, f"{ready.host} {ready.version}")
        return first

    def _own(self, host: LiveHost) -> tuple[Side, ...]:
        return tuple(side for side in self._sides if side.proof.host is host)

    def _without(self, ready: Ready, code: str, stop: StopCode) -> report.HostReport:
        self.lost.append(Lost(ready.version, code))
        runs = tuple(
            report.CaseRun(side.case, Inconclusive(stop)) for side in self._own(ready.host)
        )
        provider = driver_of(ready.host).dialect
        return report.HostReport(ready.host, ready.version, provider, ready.artifact, runs)

    def _sandboxed(self, mode: _Mode, hosts: Path, *arguments: str) -> Ended | Expired:
        places = (str(ROOT), str(hosts), str(self._places.python), os.environ["PATH"])
        script = ("sh", str(ROOT / "src/sandbox.sh"), *places, self._places.user, mode.value)
        command = ("sudo", "-n", *_limited(*script, "bin/live", *arguments))
        return self._call(command, keep=mode is _Mode.RUN)

    def _call(self, command: Sequence[str], *, keep: bool) -> Ended | Expired:
        """Run a command to its end. Its standard output is the result with `keep`, and else log."""
        began = time.monotonic()
        said, end = os.pipe()
        with subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if keep else end,
            stderr=end,
        ) as process:
            os.close(end)
            log = Thread(target=_copy, args=(said, self._log))
            log.start()
            # The pipe closes after this much, so a command that writes on gets an error.
            output = b"" if process.stdout is None else process.stdout.read(MOST_OUTPUT_BYTES + 1)
        log.join()
        late = process.returncode not in _RESULTS and time.monotonic() - began >= SECONDS
        return Expired() if late else Ended(process.returncode, output)
