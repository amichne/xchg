"""From one report of `bin/live` to the rows and the stored outputs of the host record."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xchg import hostrecord as record
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected
from xchg.nativehooks import HookHost
from xchg.paths import read_tree
from xchglive.artifact import Identified, Integrity, NoIntegrity, Unidentified
from xchglive.compare import against_expected
from xchglive.livecase import SessionType, ShellCall, TextAnswer
from xchglive.report import Differed, Inconclusive, Matched, conclude
from xchglive.scope import scope_of

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from xchg.jsonvalue import JsonObject
    from xchg.paths import File
    from xchglive.artifact import Artifact
    from xchglive.feature import Proof
    from xchglive.livecase import Case, Session
    from xchglive.observation import LiveHost, Observation, Run
    from xchglive.report import CaseRun, Conclusion, HostReport, Report

_FORM = "xchg-basis/1"
"""Change it when the bytes that `basis_of` hashes change, so no old basis means something else."""
_EXECUTABLE = 0o111


def basis_of(session: Session, expected: Observation, files: Mapping[str, File]) -> record.Basis:
    """Hash what a run stands on besides the host: the session, the expected runs, and the tree.

    `files` is the whole tree that the host installs. Each file counts with its path, its bytes, and
    whether it has an executable bit, which are the properties that Git keeps.

    Not in it: a time, an owner, another mode bit, and an empty directory, because a checkout sets
    them. The names of the case and the host, because a row has them. What the case proves, because
    it changes what a difference means and not what the host does. The driver, the prompt, the fake
    provider, and Node, because no value of the case holds them.
    """
    tree = [
        [path, hashlib.sha256(file.data).hexdigest(), bool(file.mode & _EXECUTABLE)]
        for path, file in sorted(files.items())
    ]
    runs = [[run.event.value, run.marker] for run in expected.runs]
    document = [_FORM, _session(session), runs, tree]
    data = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return record.Basis(f"sha256:{hashlib.sha256(data).hexdigest()}")


def _session(session: Session) -> JsonObject:
    match session:
        case TextAnswer():
            return {"type": SessionType.TEXT.value}
        case ShellCall(command):
            return {"type": SessionType.SHELL.value, "command": command}


@dataclass(frozen=True, slots=True)
class Side:
    """One host of one case: what its run stands on, and what it proves."""

    case: str
    basis: record.Basis
    proof: Proof


def read_sides(case: Case) -> tuple[Side, ...]:
    """Read the input tree and convert it as `bin/live` does, for the basis of each host."""
    root = case.input.path

    def side(host: LiveHost, files: Mapping[str, File]) -> Side:
        proof = case.proves[host]
        return Side(case.name, basis_of(case.session, proof.expected, files), proof)

    market = HOSTS[case.origin].ingest(root)
    return (
        side(case.origin, read_tree(root.parent, root.name)),
        *(side(target, HOSTS[target].project(market, root).files) for target in case.targets),
    )


@dataclass(frozen=True, slots=True)
class Context:
    """What the job knows and the report does not say."""

    commit: record.Commit
    """The xchg that ran the cases. The sides come from the same one."""
    ran_at: record.Instant
    run: record.ActionsRun
    priors: Mapping[HookHost, record.Prior]


@dataclass(frozen=True, slots=True)
class Recorded:
    rows: tuple[record.Row, ...]
    outputs: tuple[record.StoredOutput, ...]
    """One for each row that ran. Rows with one basis share one."""


def record_report(report: Report, sides: Iterable[Side], context: Context) -> Recorded:
    """State each entry of the report as a row, and keep every hook run that it observed."""
    known = {(side.case, side.proof.host): side for side in sides}
    rows: list[record.Row] = []
    outputs: dict[tuple[HookHost, record.Basis], list[record.CaseOutput]] = {}
    for entry in report.hosts:
        host = HookHost(entry.host.value)
        if host not in context.priors:
            raise Rejected("PRIOR_NOT_STATED", f"Nothing says which version {host} had before")
        for run in entry.runs:
            if (run.case, entry.host) not in known:
                raise Rejected("UNKNOWN_CASE", f"No case {run.case} has a side of {host}")
            side = known[run.case, entry.host]
            rows.append(_row(entry, run, side, context))
            match run.conclusion:
                case Matched(observed) | Differed(observed):
                    outputs.setdefault((host, side.basis), []).append(
                        record.CaseOutput(run.case, _runs(observed.runs))
                    )
                case Inconclusive():
                    pass
    versions = {HookHost(e.host.value): record.Version(e.version.text) for e in report.hosts}
    return Recorded(
        tuple(rows),
        tuple(
            record.StoredOutput(host, versions[host], basis, tuple(cases))
            for (host, basis), cases in outputs.items()
        ),
    )


def _row(entry: HostReport, run: CaseRun, side: Side, context: Context) -> record.Row:
    host = HookHost(entry.host.value)
    outcome = _outcome(run.conclusion, side)
    return record.Row(
        record.Subject(host, record.Version(entry.version.text), run.case, side.basis),
        _artifact(entry.artifact),
        context.commit,
        record.Provider(entry.provider.value),
        context.ran_at,
        context.run,
        context.priors[host],
        outcome,
        record.NoOutput() if isinstance(outcome, record.Inconclusive) else record.Ran(),
    )


def _outcome(conclusion: Conclusion, side: Side) -> record.Outcome:
    match conclusion:
        case Matched(observed):
            _check(conclusion, observed, side)
            return record.Confirmed()
        case Differed(observed, missing, unexpected):
            _check(conclusion, observed, side)
            scope = frozenset(record.Feature(f.value) for f in scope_of(side.proof, observed))
            return record.Regressed(_runs(missing), _runs(unexpected), scope)
        case Inconclusive(stop):
            return record.Inconclusive(record.StopCode(stop.value))


def _check(conclusion: Matched | Differed, observed: Observation, side: Side) -> None:
    """The report comes from a job that ran a host, so its word alone confirms nothing."""
    proof = side.proof
    if conclude(observed, against_expected(proof.host, proof.expected, observed)) != conclusion:
        raise Rejected(
            "REPORT_MISMATCH",
            f"{proof.host} {side.case}: the observed hooks do not lead to this conclusion",
        )


def _runs(runs: Iterable[Run]) -> tuple[record.HookRun, ...]:
    return tuple(record.HookRun(run.event, run.marker) for run in runs)


def _artifact(artifact: Artifact) -> record.Artifact:
    match artifact:
        case Identified(packages, executables):
            return record.Identified(
                tuple(record.Package(p.name, _integrity(p.integrity)) for p in packages),
                tuple(
                    record.Executable(e.path, record.FileDigest(str(e.digest))) for e in executables
                ),
            )
        case Unidentified(gap):
            return record.Unidentified(record.Gap(gap.value))


def _integrity(integrity: Integrity | NoIntegrity) -> record.Integrity | record.NoIntegrity:
    match integrity:
        case Integrity():
            return record.Integrity(str(integrity))
        case NoIntegrity():
            return record.NoIntegrity()
