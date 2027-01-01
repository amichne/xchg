"""What `bin/live --report` writes: what ran, and what each host did, for a later program.

`encode` and `decode` are the only codec. A report holds no path of this machine and no message
of a host. Both are in the output of the run.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from xchg.hookbinding import Event
from xchg.jsonvalue import Rejected, array, exact, member, obj, text
from xchglive.artifact import (
    Artifact,
    Executable,
    FileDigest,
    Gap,
    Identified,
    Integrity,
    NoIntegrity,
    Package,
    Unidentified,
    same_files,
)
from xchglive.compare import Missing, Unexpected
from xchglive.driver import StopCode
from xchglive.observation import LiveHost, Observation, Run
from xchglive.provider import Dialect
from xchglive.version import Version

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from xchg.jsonvalue import Json, JsonObject
    from xchglive.compare import ExpectationFailure

SCHEMA_VERSION = 1


class _Conclusion(StrEnum):
    MATCHED = "MATCHED"
    DIFFERED = "DIFFERED"
    INCONCLUSIVE = "INCONCLUSIVE"


class _Identity(StrEnum):
    IDENTIFIED = "IDENTIFIED"
    UNIDENTIFIED = "UNIDENTIFIED"


class _IntegrityType(StrEnum):
    RECORDED = "RECORDED"
    MISSING = "MISSING"


@dataclass(frozen=True, slots=True)
class Matched:
    """The host ran the hooks that the case expects, and no other one."""

    observed: Observation


@dataclass(frozen=True, slots=True)
class Differed:
    observed: Observation
    """Every hook that ran, also the expected ones."""
    missing: tuple[Run, ...]
    unexpected: tuple[Run, ...]

    def __post_init__(self) -> None:
        if not self.missing and not self.unexpected:
            raise Rejected("INVALID_REPORT", "A run that differs names a hook run")
        if set(self.missing) & set(self.unexpected):
            raise Rejected("INVALID_REPORT", "A hook run is either missing or unexpected")
        if not Counter(self.unexpected) <= Counter(self.observed.runs):
            raise Rejected("INVALID_REPORT", "An unexpected hook run is an observed one")


@dataclass(frozen=True, slots=True)
class Inconclusive:
    """The run says nothing about the hooks of the host."""

    stop: StopCode


type Conclusion = Matched | Differed | Inconclusive


@dataclass(frozen=True, slots=True)
class CaseRun:
    case: str
    conclusion: Conclusion


@dataclass(frozen=True, slots=True)
class HostReport:
    """One host at one version, and each case with a side of it."""

    host: LiveHost
    version: Version
    """What the run asked for. A run at another version is `INCONCLUSIVE`, `WRONG_VERSION`."""
    provider: Dialect
    """The protocol in which the fake provider answered."""
    artifact: Artifact
    runs: tuple[CaseRun, ...]

    def __post_init__(self) -> None:
        names = [run.case for run in self.runs]
        if not names or len(set(names)) != len(names):
            raise Rejected("INVALID_REPORT", f"{self.host} needs a case, and each case once")


@dataclass(frozen=True, slots=True)
class Report:
    hosts: tuple[HostReport, ...]

    def __post_init__(self) -> None:
        hosts = [entry.host for entry in self.hosts]
        if not hosts or len(set(hosts)) != len(hosts):
            raise Rejected("INVALID_REPORT", "A report needs a host, and each host once")


def same_artifact(left: HostReport, right: HostReport) -> bool:
    """Whether two entries are of one host with the same digests, whatever their versions say."""
    return left.host is right.host and same_files(left.artifact, right.artifact)


def conclude(observed: Observation, failures: Sequence[ExpectationFailure]) -> Conclusion:
    """State the result of `against_expected` without a second comparison."""
    if not failures:
        return Matched(observed)
    return Differed(
        observed,
        tuple(f.run for f in failures if isinstance(f, Missing)),
        tuple(f.run for f in failures if isinstance(f, Unexpected)),
    )


def encode(report: Report) -> JsonObject:
    return {"schemaVersion": SCHEMA_VERSION, "hosts": [_host_json(entry) for entry in report.hosts]}


def _host_json(entry: HostReport) -> JsonObject:
    return {
        "host": entry.host.value,
        "version": entry.version.text,
        "provider": entry.provider.value,
        "artifact": _artifact_json(entry.artifact),
        "runs": [{"case": r.case, "outcome": _conclusion_json(r.conclusion)} for r in entry.runs],
    }


def _artifact_json(artifact: Artifact) -> JsonObject:
    match artifact:
        case Identified(packages, executables):
            return {
                "type": _Identity.IDENTIFIED.value,
                "packages": [
                    {"name": p.name, "integrity": _integrity_json(p.integrity)} for p in packages
                ],
                "executables": [{"path": e.path, "digest": str(e.digest)} for e in executables],
            }
        case Unidentified(gap):
            return {"type": _Identity.UNIDENTIFIED.value, "gap": gap.value}


def _integrity_json(integrity: Integrity | NoIntegrity) -> JsonObject:
    match integrity:
        case Integrity():
            return {"type": _IntegrityType.RECORDED.value, "value": str(integrity)}
        case NoIntegrity():
            return {"type": _IntegrityType.MISSING.value}


def _conclusion_json(conclusion: Conclusion) -> JsonObject:
    match conclusion:
        case Matched(observed):
            return {"type": _Conclusion.MATCHED.value, "observed": _runs_json(observed.runs)}
        case Differed(observed, missing, unexpected):
            return {
                "type": _Conclusion.DIFFERED.value,
                "observed": _runs_json(observed.runs),
                "missing": _runs_json(missing),
                "unexpected": _runs_json(unexpected),
            }
        case Inconclusive(stop):
            return {"type": _Conclusion.INCONCLUSIVE.value, "stop": stop.value}


def _runs_json(runs: Iterable[Run]) -> list[Json]:
    return [{"event": run.event.value, "marker": run.marker} for run in runs]


def decode(value: Json) -> Report:
    raw = obj(value, "report")
    version = raw.get("schemaVersion")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise Rejected("SCHEMA_VERSION", f"report.schemaVersion must be {SCHEMA_VERSION}")
    _ = exact(raw, {"schemaVersion", "hosts"}, "report")
    return Report(
        tuple(_host(item, "report.hosts[]") for item in array(raw.get("hosts"), "report.hosts"))
    )


def _host(value: Json, where: str) -> HostReport:
    raw = exact(obj(value, where), {"host", "version", "provider", "artifact", "runs"}, where)
    return HostReport(
        member(LiveHost, raw.get("host"), f"{where}.host"),
        Version(text(raw.get("version"), f"{where}.version")),
        member(Dialect, raw.get("provider"), f"{where}.provider"),
        _artifact(obj(raw.get("artifact"), f"{where}.artifact"), f"{where}.artifact"),
        tuple(
            _case_run(item, f"{where}.runs[]") for item in array(raw.get("runs"), f"{where}.runs")
        ),
    )


def _artifact(raw: JsonObject, where: str) -> Artifact:
    match member(_Identity, raw.get("type"), f"{where}.type"):
        case _Identity.IDENTIFIED:
            _ = exact(raw, {"type", "packages", "executables"}, where)
            return Identified(
                tuple(
                    _package(item, f"{where}.packages[]")
                    for item in array(raw.get("packages"), f"{where}.packages")
                ),
                tuple(
                    _executable(item, f"{where}.executables[]")
                    for item in array(raw.get("executables"), f"{where}.executables")
                ),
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
            return Integrity.parse(text(raw.get("value"), f"{where}.value"))
        case _IntegrityType.MISSING:
            _ = exact(raw, {"type"}, where)
            return NoIntegrity()


def _executable(value: Json, where: str) -> Executable:
    raw = exact(obj(value, where), {"path", "digest"}, where)
    return Executable(
        text(raw.get("path"), f"{where}.path"),
        FileDigest.parse(text(raw.get("digest"), f"{where}.digest")),
    )


def _case_run(value: Json, where: str) -> CaseRun:
    raw = exact(obj(value, where), {"case", "outcome"}, where)
    at = f"{where}.outcome"
    return CaseRun(
        text(raw.get("case"), f"{where}.case"), _conclusion(obj(raw.get("outcome"), at), at)
    )


def _conclusion(raw: JsonObject, where: str) -> Conclusion:
    match member(_Conclusion, raw.get("type"), f"{where}.type"):
        case _Conclusion.MATCHED:
            _ = exact(raw, {"type", "observed"}, where)
            return Matched(Observation(_runs(raw, "observed", where)))
        case _Conclusion.DIFFERED:
            _ = exact(raw, {"type", "observed", "missing", "unexpected"}, where)
            return Differed(
                Observation(_runs(raw, "observed", where)),
                _runs(raw, "missing", where),
                _runs(raw, "unexpected", where),
            )
        case _Conclusion.INCONCLUSIVE:
            _ = exact(raw, {"type", "stop"}, where)
            return Inconclusive(member(StopCode, raw.get("stop"), f"{where}.stop"))


def _runs(raw: JsonObject, key: str, where: str) -> tuple[Run, ...]:
    at = f"{where}.{key}"
    found: list[Run] = []
    for item in array(raw.get(key), at):
        run = exact(obj(item, f"{at}[]"), {"event", "marker"}, f"{at}[]")
        found.append(
            Run(
                member(Event, run.get("event"), f"{at}[].event"),
                text(run.get("marker"), f"{at}[].marker"),
            )
        )
    return tuple(found)
