"""The bench of `judge_all` that runs real hosts, each command in a sandbox of its own.

The download runs outside, because it needs the registry, and npm starts no script of a package. Every
other command of `bin/live` runs through `src/sandbox.sh`. What a host leaves is foreign: its files, its
output, and its report. So its files are read in a sandbox too, and this process takes from each command
only a limited number of bytes.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from threading import Thread
from typing import IO, TYPE_CHECKING

from xchg.hostrecord import Gap, Inconclusive, StopCode, Unidentified, output_path
from xchg.hostrecordjson import decode_artifact, decode_output
from xchg.jsonvalue import Rejected, load, obj
from xchglive import report
from xchglive.hosts import driver_of
from xchglive.install import check_npm, tool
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
"""Of a report or an artifact. A real one has about 3 kB. A transcript has room for a few dozen of these."""
MOST_LOG_BYTES = 1024 * 1024
"""Of one command. The rest is read and dropped."""
_RESULTS = (0, 1)
"""How `bin/live` ends when it ran every case. It is 1 for a difference, which is a result."""


@dataclass(frozen=True, slots=True)
class Room:
    """What the disk has left. Many small files can use up the second and not the first."""

    bytes: int
    files: int

    def halved(self, after: Room) -> bool:
        return after.bytes < self.bytes // 2 or after.files < self.files // 2


def room_at(folder: Path) -> Room:
    disk = os.statvfs(folder)
    return Room(disk.f_bavail * disk.f_frsize, disk.f_favail)


class _Mode(StrEnum):
    """What the command in the sandbox may do with the hosts directory."""

    RUN = "run"
    PREPARE = "prepare"


class NoReport(StrEnum):
    """Why a run has no report, besides the codes of the codec and of the judgment."""

    DOWNLOAD_FAILED = "DOWNLOAD_FAILED"
    """npm did not get the version. Its publisher can cause that too, so it counts as a run."""
    INSTALL_UNREADABLE = "INSTALL_UNREADABLE"
    """Nobody could say which files the version has, so no case of it runs."""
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
class NoInstall:
    """No case of the version may run."""

    gap: Gap
    code: NoReport


_NOT_DOWNLOADED = NoInstall(Gap.PACKAGE_MISSING, NoReport.DOWNLOAD_FAILED)
_UNREADABLE = NoInstall(Gap.LOCK_UNREADABLE, NoReport.INSTALL_UNREADABLE)
"""The version left files that no reader gets through, or it filled the disk."""


@dataclass(frozen=True, slots=True)
class Ready:
    """One installed version, in a directory that no other version shares."""

    host: LiveHost
    version: Version
    folder: Path
    files: Artifact | NoInstall

    @property
    def artifact(self) -> Artifact:
        match self.files:
            case NoInstall(gap):
                return Unidentified(gap)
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


def _unwritable(folder: Path, error: OSError) -> Rejected:
    return Rejected("HOSTS_UNWRITABLE", f"{folder}: {error.strerror}")


def _identified(output: bytes) -> Artifact | NoInstall:
    """Take what `bin/live --identify` printed after it read files of the host."""
    if len(output) > MOST_OUTPUT_BYTES:
        return _UNREADABLE
    try:
        return decode_artifact(obj(load(output, "artifact"), "artifact"), "artifact")
    except Rejected:
        return _UNREADABLE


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
        self._ready: dict[Version, Ready] = {}
        self.lost: list[Lost] = []

    def check_runner(self) -> None:
        """Find what is wrong with the runner before a version pays for it."""
        check_npm(tool("npm"), os.environ)
        self.check_sandbox()

    def check_sandbox(self) -> None:
        """Start a command without a host, where no file of a host is. So no version is at fault."""
        empty = self._places.hosts / "empty"
        try:
            empty.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise _unwritable(empty, error) from error
        ended = self._sandboxed(_Mode.RUN, empty, "--help")
        if not isinstance(ended, Ended) or ended.code:
            raise Rejected("SANDBOX_UNUSABLE", "The log says which check of the sandbox failed")

    def install(self, release: Published) -> Artifact:
        return self._installed(release.host, release.version).artifact

    def run(self, host: LiveHost, version: Version) -> report.HostReport:
        """Run every case. A run without a report that fits counts as one that gave no result."""
        ready = self._installed(host, version)
        if isinstance(ready.files, NoInstall):
            return self._inconclusive(ready, StopCode.FAILED)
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
                    self.check_sandbox()  # Its probe ends with 1 too.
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
            folder = self._places.hosts / host.value / version.text
            try:
                folder.mkdir(parents=True)
            except FileExistsError as error:
                raise Rejected("HOSTS_NOT_EMPTY", f"{folder} is there already") from error
            except OSError as error:
                raise _unwritable(folder, error) from error
            files = self._install(folder, f"{host}={version}")
            if isinstance(files, NoInstall):
                self.lost.append(Lost(version, files.code))
                self._remove(folder)
            self._ready[version] = Ready(host, version, folder, files)
        return self._ready[version]

    def _install(self, folder: Path, named: str) -> Artifact | NoInstall:
        """Get the packages, run the install script, and ask which files are there.

        The publisher decides how much a package unpacks to, and the script can write anything.
        """
        before = room_at(folder)
        # npm's cache is there too, so it goes away with the version when the command is killed.
        live = ("env", f"TMPDIR={folder}", sys.executable, str(ROOT / "live.py"))
        command = _limited(*live, "--hosts", str(folder), "--install", "download", "--host", named)
        if self._call(command, keep=False) != Ended(0, b""):
            return _NOT_DOWNLOADED
        if before.halved(room_at(folder)):
            return _UNREADABLE
        # If this fails, the run says why: the binary is missing, or it reports another version.
        _ = self._sandboxed(_Mode.PREPARE, folder, "--install", "prepare", "--host", named)
        if before.halved(room_at(folder)):
            return _UNREADABLE
        match self._sandboxed(_Mode.RUN, folder, "--identify", "--host", named):
            case Ended(0, output):
                return _identified(output)
            case Ended() | Expired():
                self.check_sandbox()
                return _UNREADABLE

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
        return self._inconclusive(ready, stop)

    def _inconclusive(self, ready: Ready, stop: StopCode) -> report.HostReport:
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
