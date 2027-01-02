"""`bin/live`: install hosts, or run the live cases on them."""

from __future__ import annotations

import argparse
import os
import resource
import sys
import tempfile
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from typing import TYPE_CHECKING

from xchg.hostrecord import Inconclusive, LiveHost, StopCode
from xchg.hostrecordjson import artifact_json
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected, dumps
from xchg.publish import publish
from xchglive.artifact import read_artifact
from xchglive.compare import against_expected, against_origin
from xchglive.directory import Directory
from xchglive.driver import Installed, Ran, Setup, check_binary, run_host, run_tool_hook
from xchglive.hosts import driver_of
from xchglive.install import (
    Step,
    download,
    find_download,
    installs,
    prepare,
    read_versions,
    select,
    tool,
)
from xchglive.livecase import load_cases
from xchglive.report import CaseRun, HostReport, Report, conclude, encode
from xchglive.runhost import UnrecordedHost
from xchglive.toolhook import (
    Control,
    Trial,
    load_tool_hook_cases,
    tree_with,
)
from xchglive.toolverdict import AsExpected, ControlFailed, check_control, check_failure
from xchglive.version import EveryPin, Named, parse_hosts

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from xchg.findings import Finding
    from xchg.hostrecord import Artifact
    from xchglive.driver import Outcome, ToolOutcome
    from xchglive.install import Release
    from xchglive.livecase import Case
    from xchglive.report import Conclusion
    from xchglive.runhost import RunHost
    from xchglive.toolhook import FailureKind, ToolHookCase
    from xchglive.version import Asked

    type Keep = Callable[[bytes], int]

LIVE = Path(__file__).resolve().parents[2] / "conformance/live"
HOSTS_VARIABLE = "XCHG_LIVE_HOSTS"
SECONDS = 120.0
_IDENTIFY_BYTES = 1024**3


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
        "--report",
        metavar="FILE",
        help="Write what ran and what each host did as JSON. With `-` the report is alone on "
        "standard output, and everything else goes to standard error",
    )
    _ = parser.add_argument(
        "--skip-tool-hooks",
        action="store_true",
        help="Leave out the cases of a failed hook, which no report holds",
    )
    _ = parser.add_argument(
        "--identify",
        action="store_true",
        help="Print which files the one named host consists of, as `artifact` of a report has them. "
        "No host starts",
    )
    return parser


def _hosts(argument: str | None) -> Path:
    value = argument or os.environ.get(HOSTS_VARIABLE)
    if not value:
        raise Rejected("HOSTS_MISSING", f"Name a directory with --hosts or in {HOSTS_VARIABLE}")
    return Path(value).resolve()


@contextmanager
def make_setup() -> Iterator[Setup]:
    """The directory with Node on `PATH` has nothing else, so no host finds npm beside it."""
    node = tool("node")
    with tempfile.TemporaryDirectory(prefix="xchg-live-") as folder:
        scratch = Path(folder).resolve()
        tools = scratch / "node-only"
        tools.mkdir()
        (tools / "node").symlink_to(node)
        yield Setup(scratch, f"{tools}:/usr/bin:/bin", SECONDS)


class Results:
    """Prints each result when it is there, counts the failures, and keeps what a report needs."""

    def __init__(self) -> None:
        self.runs = 0
        self.failures = 0
        self.tool_runs = 0
        self.sides: dict[LiveHost, list[CaseRun]] = {}

    def observed(self, case: Case, host: RunHost, outcome: Outcome) -> None:
        self.runs += 1
        if isinstance(outcome, Ran):
            print(f"  {host} ran {outcome.observation}", flush=True)
            failures = against_expected(host, case.expected_of(host), outcome.observation)
            self.failed(*failures)
            self._keep(case, host, conclude(outcome.observation, failures))
        else:
            self.failed(f"{host} {outcome}")
            self._keep(case, host, Inconclusive(outcome.code))

    def tool_call(self, role: Control | FailureKind, outcome: ToolOutcome) -> None:
        """Print what the harness saw. The verdict follows when every run that it needs is there."""
        self.tool_runs += 1
        print(f"  {role}: {outcome}", flush=True)

    def not_converted(self, case: Case, host: RunHost, error: Rejected) -> None:
        code = StopCode.CONVERSION_REJECTED
        self.failed(f"{host} {code} {error.code}: {error.message}")
        self._keep(case, host, Inconclusive(code))

    def failed(self, *failures: object) -> None:
        for failure in failures:
            self.failures += 1
            print(f"  FAIL {failure}", flush=True)

    def _keep(self, case: Case, host: RunHost, conclusion: Conclusion) -> None:
        """A report feeds the host record, so a host without a record is only printed."""
        match host:
            case LiveHost():
                self.sides.setdefault(host, []).append(CaseRun(case.name, conclusion))
            case UnrecordedHost():
                pass


def _run_case(
    case: Case, releases: Mapping[RunHost, Release], setup: Setup, results: Results
) -> None:
    """Run the side of each host in `releases`. Two sides that both ran are compared too."""
    print(case.name, flush=True)

    def observe(host: RunHost, tree: Directory) -> Outcome:
        outcome = run_host(driver_of(host), releases[host], setup, tree, case.session)
        results.observed(case, host, outcome)
        return outcome

    ran = {case.origin: observe(case.origin, case.input)} if case.origin in releases else {}
    for target in case.all_targets:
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


def _run_tool_hook_case(
    case: ToolHookCase, release: Release, setup: Setup, results: Results
) -> None:
    """Run both controls, then each failure kind twice. Without both controls nothing else runs."""
    print(f"{case.name} on {case.input.host} {release.pin.version}", flush=True)

    def observe(role: Control | FailureKind, command: str) -> ToolOutcome:
        with tempfile.TemporaryDirectory(dir=setup.scratch, prefix="tree-") as folder:
            tree = Path(folder) / "market"
            publish(tree_with(case.input, command), tree)
            trial = Trial(case.tool, role)
            outcome = run_tool_hook(
                driver_of(case.input.host), release, setup, Directory(tree), trial
            )
        results.tool_call(role, outcome)
        return outcome

    controls = (
        check_control(Control.TOOL_RUNS, observe(Control.TOOL_RUNS, case.tool_runs)),
        check_control(Control.TOOL_IS_HELD, observe(Control.TOOL_IS_HELD, case.tool_is_held)),
    )
    broken = [control for control in controls if isinstance(control, ControlFailed)]
    if broken:
        results.failed(*(f"{case.input.host} {control}" for control in broken))
        return
    for failure in case.failures:
        runs = (observe(failure.kind, failure.command), observe(failure.kind, failure.command))
        verdict = check_failure(failure, *runs)
        if not isinstance(verdict, AsExpected):
            results.failed(f"{case.input.host} {verdict}")


def _compare(
    case: Case,
    target: RunHost,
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


def _install(step: Step, releases: Mapping[RunHost, Release], hosts: Path) -> None:
    npm = tool("npm")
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
    with make_setup() as setup:
        for host, release in releases.items():
            found = check_binary(driver_of(host), release, setup)
            if not isinstance(found, Installed):
                raise Rejected("INSTALL_UNVERIFIED", f"{host}: {found}")
            print(f"  {host} {found.version}")
    print(f"live: outcome=installed hosts={hosts}")


def _cases(
    root: Directory, asked: Asked, *, skip: bool
) -> tuple[tuple[Case, ...], tuple[ToolHookCase, ...]]:
    """Every case, or the ones with a side of a named host. Each named host needs one.

    One kind of case is enough. A directory with neither kind rejects, or a run of nothing passes.
    With `skip` there is no tool-hook case.
    """
    cases, tool_hooks = load_cases(root), () if skip else load_tool_hook_cases(root)
    if not cases and not tool_hooks:
        raise Rejected(
            "NO_CASES", f"{root.path} holds no directory with a case.json or a tool-hook.json"
        )
    match asked:
        case EveryPin():
            return cases, tool_hooks
        case Named(versions):
            there = {host for case in cases for host in _hosts_of(case)}
            for host in versions:
                if host not in there | {case.input.host for case in tool_hooks}:
                    raise Rejected("NO_CASES", f"{root.path} holds no case with {host}")
            return (
                tuple(case for case in cases if _hosts_of(case) & versions.keys()),
                tuple(case for case in tool_hooks if case.input.host in versions),
            )


def _hosts_of(case: Case) -> set[RunHost]:
    return {case.origin, *case.all_targets}


def _reported(
    cases: Sequence[Case], releases: Mapping[RunHost, Release]
) -> dict[LiveHost, Release]:
    """The hosts of a report: each one of the host record that runs. One without a case does not."""
    sides = {host for case in cases for host in case.expected}
    return {host: releases[host] for host in LiveHost if host in sides and host in releases}


def _claim(argument: str) -> Path:
    """Empty the file before anything can stop the run, so no older report stays in its place."""
    path = Path(argument).resolve()
    try:
        _ = path.write_bytes(b"")
    except OSError as error:
        raise Rejected("REPORT_NOT_WRITABLE", f"{path}: {error.strerror}") from error
    return path


def _artifacts(releases: Mapping[LiveHost, Release]) -> dict[LiveHost, Artifact]:
    return {host: read_artifact(driver_of(host), item) for host, item in releases.items()}


@contextmanager
def _little_memory() -> Iterator[None]:
    """The install script of a host can link its lock file to a device that never ends."""
    if sys.platform != "linux":  # The sandbox needs Linux too, and other systems refuse this limit.
        yield
        return
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    resource.setrlimit(resource.RLIMIT_AS, (_IDENTIFY_BYTES, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_AS, (soft, hard))


def _identify(releases: Mapping[RunHost, Release]) -> None:
    recorded = {host: releases[host] for host in LiveHost if host in releases}
    if len(releases) != 1 or len(recorded) != 1:
        raise Rejected("ONE_HOST_NEEDED", "--identify needs exactly one --host, of the host record")
    with _little_memory():
        for artifact in _artifacts(recorded).values():
            _ = sys.stdout.buffer.write(dumps(artifact_json(artifact)))


def _unchanged(
    before: Mapping[LiveHost, Artifact], after: Mapping[LiveHost, Artifact]
) -> Mapping[LiveHost, Artifact]:
    """The files that were there before the first case and after the last one."""
    for host, artifact in before.items():
        if after[host] != artifact:
            raise Rejected(
                "ARTIFACT_CHANGED", f"{host}: its installed files changed during the run"
            )
    return before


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
    match args.report:
        case None:
            return _run(args, None)
        case "-":
            output = sys.stdout.buffer
            with redirect_stdout(sys.stderr):
                return _run(args, output.write)
        case name:
            return _run(args, _claim(name).write_bytes)


def _run(args: argparse.Namespace, keep: Keep | None) -> int:
    """`keep` takes the bytes of the report, when every case ran."""
    hosts = _hosts(args.hosts)
    asked = parse_hosts(args.host)
    releases = select(read_versions(LIVE / "versions.json"), asked, hosts)
    if args.identify:
        _identify(releases)
        return 0
    if args.install is not None:
        if keep is not None:
            raise Rejected("REPORT_WITHOUT_RUN", "--install runs no case, so it has no report")
        _install(Step(args.install), releases, hosts)
        return 0
    cases, tool_hooks = _cases(Directory.parse(args.cases), asked, skip=args.skip_tool_hooks)
    reported = _reported(cases, releases)
    if keep is not None and not reported:
        raise Rejected("REPORT_WITHOUT_RUN", "No selected case has a side that a report holds")
    results = Results()
    with make_setup() as setup:
        before = {} if keep is None else _artifacts(reported)
        for case in cases:
            _run_case(case, releases, setup, results)
        for case in tool_hooks:
            _run_tool_hook_case(case, releases[case.input.host], setup, results)
    if keep is not None:
        # A host can write to its own files, and then nobody knows which ones ran.
        artifacts = _unchanged(before, _artifacts(reported))
        _ = keep(dumps(encode(_report(reported, artifacts, results))))
    outcome = "failed" if results.failures else "verified"
    print(f"tool hooks: cases={len(tool_hooks)} runs={results.tool_runs}")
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
