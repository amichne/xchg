"""`bin/live`: install hosts, or run the live cases on them."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected, dumps
from xchg.publish import publish
from xchglive.artifact import read_artifact
from xchglive.compare import against_expected, against_origin
from xchglive.directory import Directory
from xchglive.driver import Installed, Ran, Setup, StopCode, check_binary, run_host
from xchglive.hosts import driver_of
from xchglive.install import (
    Step,
    download,
    find_download,
    installs,
    prepare,
    read_versions,
    select,
)
from xchglive.livecase import load_cases
from xchglive.report import CaseRun, HostReport, Inconclusive, Report, conclude, encode
from xchglive.version import parse_hosts

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from xchg.findings import Finding
    from xchglive.artifact import Artifact
    from xchglive.driver import Outcome
    from xchglive.install import Release
    from xchglive.livecase import Case
    from xchglive.observation import LiveHost
    from xchglive.report import Conclusion

LIVE = Path(__file__).resolve().parents[2] / "conformance/live"
HOSTS_VARIABLE = "XCHG_LIVE_HOSTS"
SECONDS = 120.0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="live", description="Run conversions against the real host binaries."
    )
    _ = parser.add_argument(
        "--hosts", help=f"Directory of the host binaries (default: ${HOSTS_VARIABLE})"
    )
    _ = parser.add_argument("--cases", default=str(LIVE), help="Directory of the live cases")
    _ = parser.add_argument(
        "--host",
        action="append",
        default=[],
        metavar="HOST=VERSION",
        help="Use this exact version of a host, and run only the sides of the named hosts. Each "
        "side is compared with what its case expects, and with its origin if that host is named "
        "too. Repeat it for another host (default: every host at its pinned version)",
    )
    _ = parser.add_argument(
        "--install",
        nargs="?",
        const=Step.ALL.value,
        choices=[step.value for step in Step],
        help="Install the hosts into --hosts, run no case. `download` only gets the packages, and "
        "`prepare` does the rest without a network (default: all, which is both)",
    )
    _ = parser.add_argument(
        "--report", metavar="FILE", help="Write what ran and what each host did as JSON"
    )
    return parser


def _tool(name: str) -> str:
    found = shutil.which(name)
    if found is None:
        raise Rejected("TOOL_MISSING", f"{name} is not on PATH; install Node.js, which has it")
    return found


def _hosts(argument: str | None) -> Path:
    value = argument or os.environ.get(HOSTS_VARIABLE)
    if not value:
        raise Rejected("HOSTS_MISSING", f"Name a directory with --hosts or in {HOSTS_VARIABLE}")
    return Path(value).resolve()


@contextmanager
def _setup() -> Iterator[Setup]:
    path = f"{Path(_tool('node')).parent}:/usr/bin:/bin"
    with tempfile.TemporaryDirectory(prefix="xchg-live-") as scratch:
        yield Setup(Path(scratch).resolve(), path, SECONDS)


class Results:
    """Prints each result when it is there, counts the failures, and keeps what a report needs."""

    def __init__(self) -> None:
        self.runs = 0
        self.failures = 0
        self.sides: dict[LiveHost, list[CaseRun]] = {}

    def observed(self, case: Case, host: LiveHost, outcome: Outcome) -> None:
        self.runs += 1
        if isinstance(outcome, Ran):
            print(f"  {host} ran {outcome.observation}", flush=True)
            failures = against_expected(host, case.expected[host], outcome.observation)
            self.failed(*failures)
            self._keep(case, host, conclude(outcome.observation, failures))
        else:
            self.failed(f"{host} {outcome}")
            self._keep(case, host, Inconclusive(outcome.code))

    def not_converted(self, case: Case, host: LiveHost, error: Rejected) -> None:
        code = StopCode.CONVERSION_REJECTED
        self.failed(f"{host} {code} {error.code}: {error.message}")
        self._keep(case, host, Inconclusive(code))

    def failed(self, *failures: object) -> None:
        for failure in failures:
            self.failures += 1
            print(f"  FAIL {failure}", flush=True)

    def _keep(self, case: Case, host: LiveHost, conclusion: Conclusion) -> None:
        self.sides.setdefault(host, []).append(CaseRun(case.name, conclusion))


def _run_case(
    case: Case, releases: Mapping[LiveHost, Release], setup: Setup, results: Results
) -> None:
    """Run the side of each host in `releases`. Two sides that both ran are compared too."""
    print(case.name, flush=True)

    def observe(host: LiveHost, tree: Directory) -> Outcome:
        outcome = run_host(driver_of(host), releases[host], setup, tree, case.session)
        results.observed(case, host, outcome)
        return outcome

    ran = {case.origin: observe(case.origin, case.input)} if case.origin in releases else {}
    for target in case.targets:
        if target not in releases:
            continue
        with tempfile.TemporaryDirectory(dir=setup.scratch, prefix="tree-") as folder:
            tree = Path(folder) / "market"
            try:
                market = HOSTS[case.origin].ingest(case.input.path)
                projection = HOSTS[target].project(market, case.input.path)
            except Rejected as error:
                results.not_converted(case, target, error)
                continue
            publish(projection.files, tree)
            outcome = observe(target, Directory(tree))
        if case.origin in ran:
            _compare(case, target, (ran[case.origin], outcome), projection.findings, results)
        else:
            print(f"  {target} is not compared with {case.origin}, which did not run", flush=True)


def _compare(
    case: Case,
    target: LiveHost,
    outcomes: tuple[Outcome, Outcome],
    findings: Sequence[Finding],
    results: Results,
) -> None:
    origin, outcome = outcomes
    if isinstance(origin, Ran) and isinstance(outcome, Ran):
        peers = (origin.observation, outcome.observation)
        found = against_origin(target, *peers, case.differences, findings)
        results.failed(*found)
        named = [d for d in case.differences if d.target is target]
        if not found:
            said = f"differs from {case.origin} as announced:" if named else "equals"
            print(f"  {target} {said} {'; '.join(map(str, named)) or case.origin}", flush=True)
    else:
        results.failed(f"{target} NOT_COMPARED with {case.origin}: one of them has no result")


def _install(step: Step, releases: Mapping[LiveHost, Release], hosts: Path) -> None:
    npm = _tool("npm")
    wanted = installs(releases)
    match step:
        case Step.ALL | Step.DOWNLOAD:
            there = [download(npm, install, os.environ) for install in wanted]
        case Step.PREPARE:
            there = [find_download(install) for install in wanted]
    if step is Step.DOWNLOAD:
        print(f"live: outcome=downloaded hosts={hosts}")
        return
    for downloaded in there:
        prepare(npm, downloaded, os.environ)
    with _setup() as setup:
        for host, release in releases.items():
            found = check_binary(driver_of(host), release, setup)
            if not isinstance(found, Installed):
                raise Rejected("INSTALL_UNVERIFIED", f"{host}: {found}")
            print(f"  {host} {found.version}")
    print(f"live: outcome=installed hosts={hosts}")


def _cases(root: Directory, releases: Mapping[LiveHost, Release]) -> tuple[Case, ...]:
    """The cases with a side of a host that runs. A host without one would prove nothing."""
    cases = load_cases(root)
    for host in releases:
        if not any(host in case.expected for case in cases):
            raise Rejected("NO_CASES", f"{root.path} holds no case with {host}")
    return tuple(case for case in cases if case.expected.keys() & releases.keys())


def _claim(argument: str) -> Path:
    """Empty the file of the report first, so that no run leaves an older report in its place."""
    path = Path(argument).resolve()
    try:
        _ = path.write_bytes(b"")
    except OSError as error:
        raise Rejected("REPORT_NOT_WRITABLE", f"{path}: {error.strerror}") from error
    return path


def _artifacts(releases: Mapping[LiveHost, Release]) -> dict[LiveHost, Artifact]:
    return {host: read_artifact(driver_of(host), item) for host, item in releases.items()}


def _report(
    releases: Mapping[LiveHost, Release], artifacts: Mapping[LiveHost, Artifact], results: Results
) -> Report:
    return Report(
        tuple(
            HostReport(
                host,
                release.pin.version,
                driver_of(host).dialect,
                artifacts[host],
                tuple(results.sides[host]),
            )
            for host, release in releases.items()
        )
    )


def run(argv: Sequence[str]) -> int:
    args = _parser().parse_args(argv)
    hosts = _hosts(args.hosts)
    asked = parse_hosts(args.host)
    releases = select(read_versions(LIVE / "versions.json"), asked, hosts)
    if args.install is not None:
        if args.report is not None:
            raise Rejected("REPORT_WITHOUT_RUN", "--install runs no case, so it has no report")
        _install(Step(args.install), releases, hosts)
        return 0
    cases = _cases(Directory.parse(args.cases), releases)
    results = Results()
    with _setup() as setup:
        file = None if args.report is None else _claim(args.report)
        # Hash the files before a host runs, because a host could change them.
        artifacts = {} if file is None else _artifacts(releases)
        for case in cases:
            _run_case(case, releases, setup, results)
    if file is not None:
        _ = file.write_bytes(dumps(encode(_report(releases, artifacts, results))))
    outcome = "failed" if results.failures else "verified"
    print(
        f"live: outcome={outcome} cases={len(cases)} runs={results.runs} failures={results.failures}"
    )
    return 1 if results.failures else 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return run(sys.argv[1:] if argv is None else argv)
    except Rejected as rejection:
        print(f"live: outcome={rejection.code} {rejection.message}", file=sys.stderr)
        return 2
