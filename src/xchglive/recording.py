"""From one report of `bin/live` to the rows and the stored outputs of the host record."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xchg import hostrecord as record
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected
from xchg.paths import read_tree
from xchglive.compare import against_expected
from xchglive.livecase import SessionType, ShellCall, TextAnswer
from xchglive.report import Differed, Matched, conclude
from xchglive.scope import scope_of

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from xchg.jsonvalue import JsonObject
    from xchg.paths import File
    from xchglive.feature import Proof
    from xchglive.livecase import Case, Session
    from xchglive.report import Conclusion, Report

_FORM = "xchg-basis/1"
"""Change it when the bytes that `basis_of` hashes change, so no old basis means something else."""
_EXECUTABLE = 0o111


def basis_of(
    session: Session, expected: record.Observation, files: Mapping[str, File]
) -> record.Basis:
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

    def side(host: record.LiveHost, files: Mapping[str, File]) -> Side:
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
    priors: Mapping[record.LiveHost, record.Prior]


@dataclass(frozen=True, slots=True)
class Recorded:
    rows: tuple[record.Row, ...]
    outputs: tuple[record.StoredOutput, ...]
    """One for each row that ran."""


def record_report(report: Report, sides: Iterable[Side], context: Context) -> Recorded:
    """State each entry of the report as a row, and keep every hook run that it observed."""
    known = {(side.case, side.proof.host): side for side in sides}
    rows: list[record.Row] = []
    outputs: list[record.StoredOutput] = []
    for entry in report.hosts:
        if entry.host not in context.priors:
            raise Rejected(
                "PRIOR_NOT_STATED", f"Nothing says which version {entry.host} had before"
            )
        for run in entry.runs:
            if (run.case, entry.host) not in known:
                raise Rejected("UNKNOWN_CASE", f"No case {run.case} has a side of {entry.host}")
            side = known[run.case, entry.host]
            subject = record.Subject(entry.host, entry.version, run.case, side.basis)
            rows.append(
                record.Row(
                    subject,
                    entry.artifact,
                    context.commit,
                    entry.provider,
                    context.ran_at,
                    context.run,
                    context.priors[entry.host],
                    _result(run.conclusion, side),
                )
            )
            match run.conclusion:
                case Matched(observed) | Differed(observed):
                    outputs.append(record.StoredOutput(subject, observed))
                case record.Inconclusive():
                    pass
    return Recorded(tuple(rows), tuple(outputs))


def _result(conclusion: Conclusion, side: Side) -> record.Result:
    match conclusion:
        case Matched(observed):
            _check(conclusion, observed, side)
            return record.Concluded(record.Confirmed(), record.Ran())
        case Differed(observed, missing, unexpected):
            _check(conclusion, observed, side)
            scope = scope_of(side.proof, observed)
            return record.Concluded(record.Regressed(missing, unexpected, scope), record.Ran())
        case record.Inconclusive():
            return conclusion


def _check(conclusion: Matched | Differed, observed: record.Observation, side: Side) -> None:
    """The report comes from a job that ran a host, so its word alone confirms nothing."""
    proof = side.proof
    if conclude(observed, against_expected(proof.host, proof.expected, observed)) != conclusion:
        raise Rejected(
            "REPORT_MISMATCH",
            f"{proof.host} {side.case}: the observed hooks do not lead to this conclusion",
        )
