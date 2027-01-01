"""The codec of the two documents in `hostrecord.py`. `HostRecord.pkl` accepts the same ones.

The report of `bin/live` spells an artifact and a hook run in the same way, so it uses the parts here.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from xchg.hookbinding import Event
from xchg.hostrecord import (
    ActionsRun,
    Basis,
    Commit,
    Concluded,
    Confirmed,
    Difference,
    EventFeature,
    Executable,
    FileDigest,
    Gap,
    Identified,
    Inconclusive,
    Instant,
    Integrity,
    LiveHost,
    NoIntegrity,
    NoOtherDifference,
    NoPrior,
    Observation,
    Package,
    PlaceFeature,
    PriorVersion,
    Provider,
    Ran,
    Record,
    Regressed,
    Row,
    Run,
    SameArtifact,
    StopCode,
    StoredOutput,
    Subject,
    Unidentified,
    Unstable,
    Version,
    Withheld,
    WithheldReason,
    output_path,
)
from xchg.jsonvalue import Rejected, array, exact, member, obj, text, texts

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xchg.hostrecord import Artifact, Conclusive, Evidence, Feature, Prior, Result
    from xchg.jsonvalue import Json, JsonObject

SCHEMA_VERSION = 1

_SUBJECT = {"host", "version", "case", "basis"}
_ROW = {
    *_SUBJECT,
    "artifact",
    "xchgCommit",
    "provider",
    "ranAt",
    "run",
    "prior",
    "outcome",
    "evidence",
}


class _Identity(StrEnum):
    IDENTIFIED = "IDENTIFIED"
    UNIDENTIFIED = "UNIDENTIFIED"


class _IntegrityType(StrEnum):
    RECORDED = "RECORDED"
    MISSING = "MISSING"


class _PriorType(StrEnum):
    VERSION = "VERSION"
    NONE = "NONE"


class _OutcomeType(StrEnum):
    CONFIRMED = "CONFIRMED"
    REGRESSED = "REGRESSED"
    UNSTABLE = "UNSTABLE"
    INCONCLUSIVE = "INCONCLUSIVE"
    WITHHELD = "WITHHELD"


class _OtherType(StrEnum):
    NONE = "NONE"
    DIFFERENCE = "DIFFERENCE"


class _EvidenceType(StrEnum):
    RAN = "RAN"
    SAME_ARTIFACT = "SAME_ARTIFACT"
    NO_OUTPUT = "NO_OUTPUT"


@dataclass(frozen=True, slots=True)
class _NoOutput:
    """What a document says in place of evidence when nothing was observed."""


def encode_record(record: Record) -> JsonObject:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "sequence": record.sequence,
        "rows": [_row_json(row) for row in record.rows],
    }


def encode_output(output: StoredOutput) -> JsonObject:
    return {
        "schemaVersion": SCHEMA_VERSION,
        **_subject_json(output.subject),
        "observed": [runs_json(each.runs) for each in output.observed],
    }


def _subject_json(subject: Subject) -> JsonObject:
    return {
        "host": subject.host.value,
        "version": subject.version.text,
        "case": subject.case,
        "basis": subject.basis.text,
    }


def _row_json(row: Row) -> JsonObject:
    match row.result:
        case Concluded(outcome, evidence):
            pass
        case (Inconclusive() | Withheld()) as outcome:
            evidence = _NoOutput()
    return {
        **_subject_json(row.subject),
        "artifact": artifact_json(row.artifact),
        "xchgCommit": row.commit.text,
        "provider": row.provider.value,
        "ranAt": row.ran_at.text,
        "run": row.run.url,
        "prior": _prior_json(row.prior),
        "outcome": _outcome_json(outcome),
        "evidence": _evidence_json(evidence, row.subject),
    }


def artifact_json(artifact: Artifact) -> JsonObject:
    match artifact:
        case Identified(packages, executables):
            return {
                "type": _Identity.IDENTIFIED.value,
                "packages": [
                    {"name": p.name, "integrity": _integrity_json(p.integrity)} for p in packages
                ],
                "executables": [{"path": e.path, "digest": e.digest.text} for e in executables],
            }
        case Unidentified(gap):
            return {"type": _Identity.UNIDENTIFIED.value, "gap": gap.value}


def _integrity_json(integrity: Integrity | NoIntegrity) -> JsonObject:
    match integrity:
        case Integrity(value):
            return {"type": _IntegrityType.RECORDED.value, "value": value}
        case NoIntegrity():
            return {"type": _IntegrityType.MISSING.value}


def _prior_json(prior: Prior) -> JsonObject:
    match prior:
        case PriorVersion(version):
            return {"type": _PriorType.VERSION.value, "version": version.text}
        case NoPrior():
            return {"type": _PriorType.NONE.value}


def _outcome_json(outcome: Conclusive | Inconclusive | Withheld) -> JsonObject:
    match outcome:
        case Confirmed():
            return {"type": _OutcomeType.CONFIRMED.value}
        case Regressed(missing, unexpected, scope, other):
            return {
                "type": _OutcomeType.REGRESSED.value,
                **_difference_json(missing, unexpected),
                "scope": [feature.value for feature in sorted(scope)],
                "other": _other_json(other),
            }
        case Unstable(missing, unexpected, scope):
            return {
                "type": _OutcomeType.UNSTABLE.value,
                **_difference_json(missing, unexpected),
                "scope": [feature.value for feature in sorted(scope)],
            }
        case Inconclusive(stop):
            return {"type": _OutcomeType.INCONCLUSIVE.value, "stop": stop.value}
        case Withheld(reason):
            return {"type": _OutcomeType.WITHHELD.value, "reason": reason.value}


def _difference_json(missing: tuple[Run, ...], unexpected: tuple[Run, ...]) -> JsonObject:
    return {"missing": runs_json(missing), "unexpected": runs_json(unexpected)}


def _other_json(other: Difference | NoOtherDifference) -> JsonObject:
    match other:
        case NoOtherDifference():
            return {"type": _OtherType.NONE.value}
        case Difference(missing, unexpected):
            return {"type": _OtherType.DIFFERENCE.value, **_difference_json(missing, unexpected)}


def _evidence_json(evidence: Evidence | _NoOutput, subject: Subject) -> JsonObject:
    match evidence:
        case Ran():
            return {"type": _EvidenceType.RAN.value, "output": _output_name(subject)}
        case SameArtifact(version):
            return {"type": _EvidenceType.SAME_ARTIFACT.value, "version": version.text}
        case _NoOutput():
            return {"type": _EvidenceType.NO_OUTPUT.value}


def _output_name(subject: Subject) -> str:
    return output_path(subject).as_posix()


def runs_json(runs: Iterable[Run]) -> list[Json]:
    return [{"event": run.event.value, "marker": run.marker} for run in runs]


def decode_record(value: Json) -> Record:
    raw = _document(value, {"sequence", "rows"}, "record")
    sequence = raw.get("sequence")
    if type(sequence) is not int:
        raise Rejected("INVALID_SEQUENCE", "record.sequence must be an integer")
    rows = tuple(_row(item, "record.rows[]") for item in array(raw.get("rows"), "record.rows"))
    return Record(sequence, rows)


def decode_output(value: Json) -> StoredOutput:
    raw = _document(value, {*_SUBJECT, "observed"}, "output")
    observed = array(raw.get("observed"), "output.observed")
    return StoredOutput(
        _subject(raw, "output"),
        tuple(Observation(_runs(each, "output.observed[]")) for each in observed),
    )


def _document(value: Json, fields: set[str], where: str) -> JsonObject:
    """The version comes first, because another one can have other fields."""
    raw = obj(value, where)
    version = raw.get("schemaVersion")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise Rejected("SCHEMA_VERSION", f"{where}.schemaVersion must be {SCHEMA_VERSION}")
    return exact(raw, {"schemaVersion", *fields}, where)


def _row(value: Json, where: str) -> Row:
    raw = exact(obj(value, where), _ROW, where)

    def part(key: str) -> tuple[JsonObject, str]:
        return obj(raw.get(key), f"{where}.{key}"), f"{where}.{key}"

    def word(key: str) -> str:
        return text(raw.get(key), f"{where}.{key}")

    subject = _subject(raw, where)
    return Row(
        subject,
        decode_artifact(*part("artifact")),
        Commit(word("xchgCommit")),
        member(Provider, raw.get("provider"), f"{where}.provider"),
        Instant(word("ranAt")),
        ActionsRun(word("run")),
        _prior(*part("prior")),
        _result(_outcome(*part("outcome")), _evidence(*part("evidence"), subject), where),
    )


def _subject(raw: JsonObject, where: str) -> Subject:
    return Subject(
        member(LiveHost, raw.get("host"), f"{where}.host"),
        Version(text(raw.get("version"), f"{where}.version")),
        text(raw.get("case"), f"{where}.case"),
        Basis(text(raw.get("basis"), f"{where}.basis")),
    )


def _result(
    outcome: Conclusive | Inconclusive | Withheld, evidence: Evidence | _NoOutput, where: str
) -> Result:
    match outcome, evidence:
        case ((Confirmed() | Regressed() | Unstable()), (Ran() | SameArtifact())):
            return Concluded(outcome, evidence)
        case ((Inconclusive() | Withheld()), _NoOutput()):
            return outcome
        case (Inconclusive() | Withheld(), Ran() | SameArtifact()) | (
            Confirmed() | Regressed() | Unstable(),
            _NoOutput(),
        ):
            raise Rejected(
                "INVALID_ROW", f"{where} has no output exactly when it is inconclusive or withheld"
            )


def decode_artifact(raw: JsonObject, where: str) -> Artifact:
    match member(_Identity, raw.get("type"), f"{where}.type"):
        case _Identity.IDENTIFIED:
            _ = exact(raw, {"type", "packages", "executables"}, where)
            packages = array(raw.get("packages"), f"{where}.packages")
            executables = array(raw.get("executables"), f"{where}.executables")
            return Identified(
                tuple(_package(item, f"{where}.packages[]") for item in packages),
                tuple(_executable(item, f"{where}.executables[]") for item in executables),
            )
        case _Identity.UNIDENTIFIED:
            _ = exact(raw, {"type", "gap"}, where)
            return Unidentified(member(Gap, raw.get("gap"), f"{where}.gap"))


def _package(value: Json, where: str) -> Package:
    raw = exact(obj(value, where), {"name", "integrity"}, where)
    at = f"{where}.integrity"
    return Package(
        text(raw.get("name"), f"{where}.name"), _integrity(obj(raw.get("integrity"), at), at)
    )


def _integrity(raw: JsonObject, where: str) -> Integrity | NoIntegrity:
    match member(_IntegrityType, raw.get("type"), f"{where}.type"):
        case _IntegrityType.RECORDED:
            _ = exact(raw, {"type", "value"}, where)
            return Integrity(text(raw.get("value"), f"{where}.value"))
        case _IntegrityType.MISSING:
            _ = exact(raw, {"type"}, where)
            return NoIntegrity()


def _executable(value: Json, where: str) -> Executable:
    raw = exact(obj(value, where), {"path", "digest"}, where)
    return Executable(
        text(raw.get("path"), f"{where}.path"),
        FileDigest(text(raw.get("digest"), f"{where}.digest")),
    )


def _prior(raw: JsonObject, where: str) -> Prior:
    match member(_PriorType, raw.get("type"), f"{where}.type"):
        case _PriorType.VERSION:
            _ = exact(raw, {"type", "version"}, where)
            return PriorVersion(Version(text(raw.get("version"), f"{where}.version")))
        case _PriorType.NONE:
            _ = exact(raw, {"type"}, where)
            return NoPrior()


def _outcome(raw: JsonObject, where: str) -> Conclusive | Inconclusive | Withheld:
    match _known(_OutcomeType, raw.get("type"), f"{where}.type", "UNKNOWN_OUTCOME"):
        case _OutcomeType.CONFIRMED:
            _ = exact(raw, {"type"}, where)
            return Confirmed()
        case _OutcomeType.REGRESSED:
            _ = exact(raw, {"type", "missing", "unexpected", "scope", "other"}, where)
            at = f"{where}.other"
            return Regressed(
                decode_runs(raw, "missing", where),
                decode_runs(raw, "unexpected", where),
                _scope(raw, where),
                _other(obj(raw.get("other"), at), at),
            )
        case _OutcomeType.UNSTABLE:
            _ = exact(raw, {"type", "missing", "unexpected", "scope"}, where)
            return Unstable(
                decode_runs(raw, "missing", where),
                decode_runs(raw, "unexpected", where),
                _scope(raw, where),
            )
        case _OutcomeType.INCONCLUSIVE:
            _ = exact(raw, {"type", "stop"}, where)
            return Inconclusive(member(StopCode, raw.get("stop"), f"{where}.stop"))
        case _OutcomeType.WITHHELD:
            _ = exact(raw, {"type", "reason"}, where)
            return Withheld(member(WithheldReason, raw.get("reason"), f"{where}.reason"))


def _scope(raw: JsonObject, where: str) -> frozenset[Feature]:
    names = texts(raw.get("scope"), f"{where}.scope")
    scope = frozenset(_feature(name, f"{where}.scope[]") for name in names)
    if len(scope) != len(names):
        raise Rejected("REPEATED_FEATURE", f"{where}.scope names a feature twice")
    return scope


def _other(raw: JsonObject, where: str) -> Difference | NoOtherDifference:
    match member(_OtherType, raw.get("type"), f"{where}.type"):
        case _OtherType.NONE:
            _ = exact(raw, {"type"}, where)
            return NoOtherDifference()
        case _OtherType.DIFFERENCE:
            _ = exact(raw, {"type", "missing", "unexpected"}, where)
            return Difference(
                decode_runs(raw, "missing", where), decode_runs(raw, "unexpected", where)
            )


def _feature(name: str, where: str) -> Feature:
    """The two kinds of a feature share one space of names."""
    for kind in (PlaceFeature, EventFeature):
        if name in set(kind):
            return kind(name)
    raise Rejected("UNKNOWN_FEATURE", f"{where} has {name!r}, which no live case proves")


def _known[E: StrEnum](kinds: type[E], value: Json, where: str, code: str) -> E:
    """A newer xchg can add a name here, so a reader tells it from a broken document."""
    name = text(value, where)
    if name not in set(kinds):
        raise Rejected(code, f"{where} is {name!r}, not one of {', '.join(kinds)}")
    return kinds(name)


def _evidence(raw: JsonObject, where: str, subject: Subject) -> Evidence | _NoOutput:
    match member(_EvidenceType, raw.get("type"), f"{where}.type"):
        case _EvidenceType.RAN:
            _ = exact(raw, {"type", "output"}, where)
            if raw.get("output") != _output_name(subject):
                raise Rejected("OUTPUT_PATH", f"{where}.output is not {_output_name(subject)}")
            return Ran()
        case _EvidenceType.SAME_ARTIFACT:
            _ = exact(raw, {"type", "version"}, where)
            return SameArtifact(Version(text(raw.get("version"), f"{where}.version")))
        case _EvidenceType.NO_OUTPUT:
            _ = exact(raw, {"type"}, where)
            return _NoOutput()


def decode_runs(raw: JsonObject, key: str, where: str) -> tuple[Run, ...]:
    return _runs(raw.get(key), f"{where}.{key}")


def _runs(value: Json, at: str) -> tuple[Run, ...]:
    found: list[Run] = []
    for item in array(value, at):
        run = exact(obj(item, f"{at}[]"), {"event", "marker"}, f"{at}[]")
        found.append(
            Run(
                member(Event, run.get("event"), f"{at}[].event"),
                text(run.get("marker"), f"{at}[].marker"),
            )
        )
    return tuple(found)
