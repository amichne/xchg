"""The bench of `judge_all` that runs real hosts, each command in a sandbox of its own.

The download runs outside, because it needs the registry, and npm starts no script of a package. Every
other command of `bin/live` starts code of a host, so it runs through `src/sandbox.sh`. What such a
command leaves is foreign: its files, its output, and its report.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import IO, TYPE_CHECKING

from xchg.hostrecord import Inconclusive, StopCode, output_path
from xchg.hostrecordjson import decode_output
from xchg.jsonvalue import Rejected, load
from xchglive import report
from xchglive.artifact import read_artifact
from xchglive.hosts import driver_of
from xchglive.install import select
from xchglive.recording import check
from xchglive.transcript import MOST_REPORT_BYTES, HostRan, Refusal
from xchglive.version import Named

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from xchg.hostrecord import Artifact, LiveHost, StoredOutput, Subject, Version
    from xchglive.install import Pin
    from xchglive.recording import Side
    from xchglive.releases import Published

ROOT = Path(__file__).resolve().parents[2]
SECONDS = 600
"""The limit of one command in the sandbox. All cases of one host take about ten seconds."""
_RESULTS = (0, 1)
"""How `bin/live` ends when it ran every case. It is 1 for a difference, which is a result."""


class _Mode(StrEnum):
    """What the command in the sandbox may do with the hosts directory."""

    RUN = "run"
    PREPARE = "prepare"


class NoReport(StrEnum):
    """Why a run has no report, besides the codes of the codec and of the judgment."""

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
    """At most one byte over the limit of a report."""


@dataclass(frozen=True, slots=True)
class Expired:
    """The sandbox was killed at the limit."""


@dataclass(frozen=True, slots=True)
class Ready:
    """One installed version, in a directory that no other version shares."""

    host: LiveHost
    version: Version
    folder: Path
    artifact: Artifact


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


class HostBench:
    """One job with one host."""

    def __init__(
        self, places: Places, pins: Mapping[LiveHost, Pin], sides: tuple[Side, ...], log: IO[bytes]
    ) -> None:
        """`log` gets what every command says. It is foreign text, so it goes nowhere else."""
        self._places = places
        self._pins = pins
        self._sides = sides
        self._log = log
        self._ready: dict[Version, Ready] = {}
        self.lost: list[Lost] = []

    def check_sandbox(self) -> None:
        """Start a command without a host. If that fails, the runner is at fault and no version."""
        self._places.hosts.mkdir(parents=True, exist_ok=True)
        ended = self._sandboxed(_Mode.RUN, self._places.hosts, "--help")
        if not isinstance(ended, Ended) or ended.code:
            raise Rejected("SANDBOX_UNUSABLE", "The log says which check of the sandbox failed")

    def install(self, release: Published) -> Artifact:
        return self._installed(release.host, release.version).artifact

    def run(self, host: LiveHost, version: Version) -> report.HostReport:
        """Run every case. A run without a report that fits counts as one that gave no result."""
        ready = self._installed(host, version)
        named = ("--host", f"{host}={version}")
        ended = self._sandboxed(
            _Mode.RUN, ready.folder, "--skip-tool-hooks", *named, "--report", "-"
        )
        match ended:
            case Expired():
                return self._without(ready, NoReport.TIMED_OUT, StopCode.TIMED_OUT)
            case Ended(code, output):
                try:
                    return self._report(ready, code, output)
                except Rejected as error:
                    return self._without(ready, error.code, StopCode.FAILED)

    def read(self, subject: Subject) -> tuple[StoredOutput, ...]:
        path = self._places.record / output_path(subject)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return ()
        return (decode_output(load(data, path.name)),)

    def _installed(self, host: LiveHost, version: Version) -> Ready:
        if version not in self._ready:
            self._ready[version] = self._install(host, version)
        return self._ready[version]

    def _install(self, host: LiveHost, version: Version) -> Ready:
        folder = self._places.hosts / host.value / version.text
        try:
            folder.mkdir(parents=True)
        except FileExistsError as error:
            raise Rejected("HOSTS_NOT_EMPTY", f"{folder} is there already") from error
        named = ("--host", f"{host}={version}")
        live = (sys.executable, str(ROOT / "live.py"), "--hosts", str(folder))
        ended = subprocess.run(
            [*live, "--install", "download", *named],
            stdin=subprocess.DEVNULL,
            stdout=self._log,
            stderr=self._log,
            check=False,
        )
        if ended.returncode:
            raise Rejected("DOWNLOAD_FAILED", f"npm did not get {host} {version}")
        # If this fails, the run says why: the binary is missing, or it reports another version.
        _ = self._sandboxed(_Mode.PREPARE, folder, "--install", "prepare", *named)
        release = select(self._pins, Named({host: version}), folder)[host]
        return Ready(host, version, folder, read_artifact(driver_of(host), release))

    def _report(self, ready: Ready, code: int, output: bytes) -> report.HostReport:
        """Take nothing that `judge_all` would refuse, or one version would end the whole job."""
        if code not in _RESULTS:
            raise Rejected(NoReport.NO_REPORT, f"{ready.host} {ready.version}: exit {code}")
        if len(output) > MOST_REPORT_BYTES:
            raise Rejected(Refusal.REPORT_TOO_LARGE, f"{ready.host} {ready.version}")
        own = {side.case: side for side in self._own(ready.host)}
        expected = (ready.host, ready.version, driver_of(ready.host).dialect, ready.artifact)
        first, *others = report.decode(load(output, "report")).hosts
        found = (first.host, first.version, first.provider, first.artifact)
        if others or found != expected or {run.case for run in first.runs} != own.keys():
            raise Rejected("WRONG_REPORT", f"The report is not about {ready.host} {ready.version}")
        for run in first.runs:
            check(own[run.case], run.conclusion)
        return HostRan(first).report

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
        command: Sequence[str] = (
            *("sudo", "-n", "timeout", "--signal=KILL", str(SECONDS)),
            *("sh", str(ROOT / "src/sandbox.sh"), *places, self._places.user, mode.value),
            *("bin/live", *arguments),
        )
        began = time.monotonic()
        with subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if mode is _Mode.RUN else self._log,
            stderr=self._log,
        ) as process:
            # The pipe closes after this much, so a command that writes on gets an error.
            output = b"" if process.stdout is None else process.stdout.read(MOST_REPORT_BYTES + 1)
        late = process.returncode not in _RESULTS and time.monotonic() - began >= SECONDS
        return Expired() if late else Ended(process.returncode, output)
