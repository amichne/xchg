"""The codec of the two documents in `hostrecord.py`. `HostRecord.pkl` accepts the same ones."""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

from xchg.hookbinding import Event
from xchg.hostrecord import (
    ActionsRun,
    Basis,
    CaseOutput,
    Commit,
    Confirmed,
    EvidenceKind,
    Executable,
    Feature,
    FileDigest,
    Gap,
    HookRun,
    Identified,
    Inconclusive,
    Instant,
    Integrity,
    NoIntegrity,
    NoOutput,
    NoPrior,
    Package,
    PriorVersion,
    Provider,
    Ran,
    Record,
    Regressed,
    Row,
    SameArtifact,
    StopCode,
    StoredOutput,
    Subject,
    Unidentified,
    Version,
    output_path,
)
from xchg.jsonvalue import Rejected, array, exact, member, obj, text, texts
from xchg.nativehooks import HookHost

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xchg.hostrecord import Artifact, Evidence, Outcome, Prior
    from xchg.jsonvalue import Json, JsonObject

SCHEMA_VERSION = 1

_ROW = {
    "host",
    "version",
    "case",
    "basis",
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
    INCONCLUSIVE = "INCONCLUSIVE"


def encode_record(record: Record) -> JsonObject:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "sequence": record.sequence,
        "rows": [_row_json(row) for row in record.rows],
    }


def encode_output(output: StoredOutput) -> JsonObject:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "host": output.host.value,
        "version": output.version.text,
        "basis": output.basis.text,
        "cases": [
            {"case": entry.case, "observed": _runs_json(entry.observed)} for entry in output.cases
        ],
    }


def _row_json(row: Row) -> JsonObject:
    return {
        "host": row.subject.host.value,
        "version": row.subject.version.text,
        "case": row.subject.case,
        "basis": row.subject.basis.text,
        "artifact": _artifact_json(row.artifact),
        "xchgCommit": row.commit.text,
        "provider": row.provider.value,
        "ranAt": row.ran_at.text,
        "run": row.run.url,
        "prior": _prior_json(row.prior),
        "outcome": _outcome_json(row.outcome),
        "evidence": _evidence_json(row.evidence, row.subject),
    }


def _artifact_json(artifact: Artifact) -> JsonObject:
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


def _outcome_json(outcome: Outcome) -> JsonObject:
    match outcome:
        case Confirmed():
            return {"type": _OutcomeType.CONFIRMED.value}
        case Regressed(missing, unexpected, scope):
            return {
                "type": _OutcomeType.REGRESSED.value,
                "missing": _runs_json(missing),
                "unexpected": _runs_json(unexpected),
                "scope": [feature.value for feature in sorted(scope)],
            }
        case Inconclusive(stop):
            return {"type": _OutcomeType.INCONCLUSIVE.value, "stop": stop.value}


def _evidence_json(evidence: Evidence, subject: Subject) -> JsonObject:
    match evidence:
        case Ran():
            return {"type": EvidenceKind.RAN.value, "output": _output_name(subject)}
        case SameArtifact(version):
            return {"type": EvidenceKind.SAME_ARTIFACT.value, "version": version.text}
        case NoOutput():
            return {"type": EvidenceKind.NO_OUTPUT.value}


def _output_name(subject: Subject) -> str:
    return output_path(subject.host, subject.version, subject.basis).as_posix()


def _runs_json(runs: Iterable[HookRun]) -> list[Json]:
    return [{"event": run.event.value, "marker": run.marker} for run in runs]


def decode_record(value: Json) -> Record:
    raw = _document(value, {"sequence", "rows"}, "record")
    sequence = raw.get("sequence")
    if type(sequence) is not int:
        raise Rejected("INVALID_SEQUENCE", "record.sequence must be an integer")
    rows = tuple(_row(item, "record.rows[]") for item in array(raw.get("rows"), "record.rows"))
    return Record(sequence, rows)


def decode_output(value: Json) -> StoredOutput:
    raw = _document(value, {"host", "version", "basis", "cases"}, "output")
    cases: list[CaseOutput] = []
    for item in array(raw.get("cases"), "output.cases"):
        entry = exact(obj(item, "output.cases[]"), {"case", "observed"}, "output.cases[]")
        cases.append(
            CaseOutput(
                text(entry.get("case"), "output.cases[].case"),
                _runs(entry, "observed", "output.cases[]"),
            )
        )
    return StoredOutput(
        member(HookHost, raw.get("host"), "output.host"),
        Version(text(raw.get("version"), "output.version")),
        Basis(text(raw.get("basis"), "output.basis")),
        tuple(cases),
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

    subject = Subject(
        member(HookHost, raw.get("host"), f"{where}.host"),
        Version(word("version")),
        word("case"),
        Basis(word("basis")),
    )
    return Row(
        subject,
        _artifact(*part("artifact")),
        Commit(word("xchgCommit")),
        member(Provider, raw.get("provider"), f"{where}.provider"),
        Instant(word("ranAt")),
        ActionsRun(word("run")),
        _prior(*part("prior")),
        _outcome(*part("outcome")),
        _evidence(*part("evidence"), subject),
    )


def _artifact(raw: JsonObject, where: str) -> Artifact:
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


def _outcome(raw: JsonObject, where: str) -> Outcome:
    match _known(_OutcomeType, raw.get("type"), f"{where}.type", "UNKNOWN_OUTCOME"):
        case _OutcomeType.CONFIRMED:
            _ = exact(raw, {"type"}, where)
            return Confirmed()
        case _OutcomeType.REGRESSED:
            _ = exact(raw, {"type", "missing", "unexpected", "scope"}, where)
            names = texts(raw.get("scope"), f"{where}.scope")
            scope = frozenset(
                _known(Feature, name, f"{where}.scope[]", "UNKNOWN_FEATURE") for name in names
            )
            if len(scope) != len(names):
                raise Rejected("REPEATED_FEATURE", f"{where}.scope names a feature twice")
            return Regressed(_runs(raw, "missing", where), _runs(raw, "unexpected", where), scope)
        case _OutcomeType.INCONCLUSIVE:
            _ = exact(raw, {"type", "stop"}, where)
            return Inconclusive(member(StopCode, raw.get("stop"), f"{where}.stop"))


def _known[E: StrEnum](kinds: type[E], value: Json, where: str, code: str) -> E:
    """A newer xchg can add a name here, so a reader tells it from a broken document."""
    name = text(value, where)
    if name not in set(kinds):
        raise Rejected(code, f"{where} is {name!r}, not one of {', '.join(kinds)}")
    return kinds(name)


def _evidence(raw: JsonObject, where: str, subject: Subject) -> Evidence:
    match member(EvidenceKind, raw.get("type"), f"{where}.type"):
        case EvidenceKind.RAN:
            _ = exact(raw, {"type", "output"}, where)
            if raw.get("output") != _output_name(subject):
                raise Rejected("OUTPUT_PATH", f"{where}.output is not {_output_name(subject)}")
            return Ran()
        case EvidenceKind.SAME_ARTIFACT:
            _ = exact(raw, {"type", "version"}, where)
            return SameArtifact(Version(text(raw.get("version"), f"{where}.version")))
        case EvidenceKind.NO_OUTPUT:
            _ = exact(raw, {"type"}, where)
            return NoOutput()


def _runs(raw: JsonObject, key: str, where: str) -> tuple[HookRun, ...]:
    at = f"{where}.{key}"
    found: list[HookRun] = []
    for item in array(raw.get(key), at):
        run = exact(obj(item, f"{at}[]"), {"event", "marker"}, f"{at}[]")
        found.append(
            HookRun(
                member(Event, run.get("event"), f"{at}[].event"),
                text(run.get("marker"), f"{at}[].marker"),
            )
        )
    return tuple(found)
