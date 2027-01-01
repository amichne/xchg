"""`bin/live`: install the pinned hosts, or run every live case on them."""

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
from xchg.jsonvalue import Rejected
from xchg.publish import publish
from xchglive.compare import against_expected, against_origin
from xchglive.directory import Directory
from xchglive.driver import Installed, Ran, Setup, check_binary, run_host
from xchglive.hosts import driver_of
from xchglive.install import install, read_versions
from xchglive.livecase import load_cases

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from xchglive.driver import Outcome
    from xchglive.install import Pin
    from xchglive.livecase import Case
    from xchglive.observation import LiveHost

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
        "--install", action="store_true", help="Install the pinned hosts into --hosts, run no case"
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
def _setup(hosts: Path) -> Iterator[Setup]:
    path = f"{Path(_tool('node')).parent}:/usr/bin:/bin"
    with tempfile.TemporaryDirectory(prefix="xchg-live-") as scratch:
        yield Setup(hosts, Path(scratch).resolve(), path, SECONDS)


class Report:
    """Prints each result when it is there, and counts the failures."""

    def __init__(self) -> None:
        self.runs = 0
        self.failures = 0

    def observed(self, host: LiveHost, outcome: Outcome) -> None:
        self.runs += 1
        if isinstance(outcome, Ran):
            print(f"  {host} ran {outcome.observation}", flush=True)
        else:
            self.failed(f"{host} {outcome}")

    def failed(self, *failures: object) -> None:
        for failure in failures:
            self.failures += 1
            print(f"  FAIL {failure}", flush=True)


def _run_case(case: Case, pins: Mapping[LiveHost, Pin], setup: Setup, report: Report) -> None:
    print(case.name, flush=True)

    def observe(host: LiveHost, tree: Directory) -> Outcome:
        outcome = run_host(driver_of(host), pins[host], setup, tree, case.session)
        report.observed(host, outcome)
        if isinstance(outcome, Ran):
            report.failed(*against_expected(host, case.expected[host], outcome.observation))
        return outcome

    origin = observe(case.origin, case.input)
    for target in case.targets:
        with tempfile.TemporaryDirectory(dir=setup.scratch, prefix="tree-") as folder:
            tree = Path(folder) / "market"
            try:
                market = HOSTS[case.origin].ingest(case.input.path)
                projection = HOSTS[target].project(market, case.input.path)
            except Rejected as error:
                report.failed(f"{target} CONVERSION_REJECTED {error.code}: {error.message}")
                continue
            publish(projection.files, tree)
            outcome = observe(target, Directory(tree))
        if isinstance(origin, Ran) and isinstance(outcome, Ran):
            peers = (origin.observation, outcome.observation)
            found = against_origin(target, *peers, case.differences, projection.findings)
            report.failed(*found)
            named = [d for d in case.differences if d.target is target]
            if not found:
                said = f"differs from {case.origin} as announced:" if named else "equals"
                print(f"  {target} {said} {'; '.join(map(str, named)) or case.origin}", flush=True)
        else:
            report.failed(f"{target} NOT_COMPARED with {case.origin}: one of them has no result")


def run(argv: Sequence[str]) -> int:
    args = _parser().parse_args(argv)
    hosts = _hosts(args.hosts)
    pins = read_versions(LIVE / "versions.json")
    if args.install:
        install(_tool("npm"), pins, hosts, os.environ)
        with _setup(hosts) as setup:
            for host, pin in pins.items():
                found = check_binary(driver_of(host), pin, setup)
                if not isinstance(found, Installed):
                    raise Rejected("INSTALL_UNVERIFIED", f"{host}: {found}")
                print(f"  {host} {found.version}")
        print(f"live: outcome=installed hosts={hosts}")
        return 0
    cases = load_cases(Directory.parse(args.cases))
    report = Report()
    with _setup(hosts) as setup:
        for case in cases:
            _run_case(case, pins, setup, report)
    outcome = "failed" if report.failures else "verified"
    print(
        f"live: outcome={outcome} cases={len(cases)} runs={report.runs} failures={report.failures}"
    )
    return 1 if report.failures else 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return run(sys.argv[1:] if argv is None else argv)
    except Rejected as rejection:
        print(f"live: outcome={rejection.code} {rejection.message}", file=sys.stderr)
        return 2
