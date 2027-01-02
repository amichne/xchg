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
from xchglive.livecase import FileWrite, SessionType, ShellCall, TextAnswer
from xchglive.report import Differed, Matched, conclude
from xchglive.scope import scope_of

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from xchg.jsonvalue import JsonObject
    from xchg.paths import File
    from xchglive.feature import Proof
    from xchglive.livecase import Case, Session
    from xchglive.report import Conclusion, HostReport, Report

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
        case FileWrite():
            return {"type": SessionType.FILE_WRITE.value}


@dataclass(frozen=True, slots=True)
class Side:
    """One host of one case: what its run stands on, and what it proves."""

    case: str
    basis: record.Basis
    proof: Proof
    files: Mapping[str, File]
    """The tree that the host installs."""


def read_sides(case: Case) -> tuple[Side, ...]:
    """Read the input tree and convert it as `bin/live` does, for the basis of each host."""
    root = case.input.path

    def side(host: record.LiveHost, files: Mapping[str, File]) -> Side:
        proof = case.proves[host]
        return Side(case.name, basis_of(case.session, proof.expected, files), proof, files)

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
    """State each entry of the report as a row, and keep every hook run that it observed.

    It knows one run, so a difference is `REGRESSED` at once. The job takes its rows from `continuity`,
    which asks for a control and a repeat first.
    """
    known = {(side.case, side.proof.host): side for side in sides}
    made: list[Recorded] = []
    for entry in report.hosts:
        for run in entry.runs:
            if (run.case, entry.host) not in known:
                raise Rejected("UNKNOWN_CASE", f"No case {run.case} has a side of {entry.host}")
            side = known[run.case, entry.host]
            made.append(record_case(entry, side, run.conclusion, NotRepeated(), context))
    return Recorded(
        tuple(row for each in made for row in each.rows),
        tuple(output for each in made for output in each.outputs),
    )


@dataclass(frozen=True, slots=True)
class NotRepeated:
    """The version ran the case once."""


def record_case(
    entry: HostReport,
    side: Side,
    first: Conclusion,
    repeat: Conclusion | NotRepeated,
    context: Context,
) -> Recorded:
    """The row of one case, from one run of a version or from two. `entry` says what ran."""
    if entry.host not in context.priors:
        raise Rejected("PRIOR_NOT_STATED", f"Nothing says which version {entry.host} had before")
    subject = record.Subject(entry.host, entry.version, side.case, side.basis)
    outcome = outcome_of(side, first, repeat)
    match outcome:
        case record.Inconclusive():
            result, outputs = outcome, ()
        case record.Confirmed() | record.Regressed() | record.Unstable():
            result = record.Concluded(outcome, record.Ran())
            observed = tuple(
                each.observed for each in (first, repeat) if isinstance(each, Matched | Differed)
            )
            outputs = (record.StoredOutput(subject, observed),)
    row = record.Row(
        subject,
        entry.artifact,
        context.commit,
        entry.provider,
        context.ran_at,
        context.run,
        context.priors[entry.host],
        result,
    )
    return Recorded((row,), outputs)


def outcome_of(
    side: Side, first: Conclusion, repeat: Conclusion | NotRepeated
) -> record.Conclusive | record.Inconclusive:
    """What one run of a case says, or two runs together.

    A repeat can take back a match, and it can add a difference. A first run without a result stays
    one, and a repeat without a result leaves a difference unproven.
    """
    check(side, first)
    if not isinstance(repeat, NotRepeated):
        check(side, repeat)
    match first, repeat:
        case (record.Inconclusive() as stopped, _) | (Differed(), record.Inconclusive() as stopped):
            return stopped
        case Matched(), Matched() | record.Inconclusive() | NotRepeated():
            return record.Confirmed()
        case (Matched(), Differed() as lost) | (Differed() as lost, Matched()):
            return record.Unstable(lost.missing, lost.unexpected, _scope(side, lost))
        case Differed() as lost, NotRepeated():
            return record.Regressed(lost.missing, lost.unexpected, _scope(side, lost))
        case Differed() as lost, Differed() as again:
            other = record.Difference(again.missing, again.unexpected)
            return record.Regressed(
                lost.missing,
                lost.unexpected,
                _scope(side, lost) | _scope(side, again),
                record.NoOtherDifference() if again.observed == lost.observed else other,
            )


def _scope(side: Side, lost: Differed) -> frozenset[record.Feature]:
    return scope_of(side.proof, lost.observed)


def check(side: Side, conclusion: Conclusion) -> None:
    """The report comes from a job that ran a host, so its word alone confirms nothing."""
    match conclusion:
        case Matched(observed) | Differed(observed):
            proof = side.proof
            failures = against_expected(proof.host, proof.expected, observed)
            if conclude(observed, failures) != conclusion:
                raise Rejected(
                    "REPORT_MISMATCH",
                    f"{proof.host} {side.case}: the observed hooks do not lead to this conclusion",
                )
        case record.Inconclusive():
            pass
