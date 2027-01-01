"""Reads a verdict of `hostverdict.py` again. `HostVerdict.pkl` accepts the same documents.

`encode_verdict` writes each row of the record as the few things that a reader needs, so a document
gives these values and not the ones of `judge`, which hold the whole rows. Only tests call `decode_verdict` so far:
they hold `HostVerdict.pkl` and Python to the same documents.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from xchg.discovery import HostName
from xchg.hostrecord import (
    ActionsRun,
    Difference,
    EventFeature,
    LiveHost,
    NoOtherDifference,
    PlaceFeature,
    Version,
    WithheldReason,
)
from xchg.hostrecordjson import decode_runs
from xchg.hostverdict import Held, Reason, Unproven
from xchg.jsonvalue import Rejected, array, exact, identity, member, obj, text, texts

if TYPE_CHECKING:
    from collections.abc import Hashable, Iterable

    from xchg.hostrecord import Feature
    from xchg.jsonvalue import Json, JsonObject


@dataclass(frozen=True, slots=True)
class Source:
    """The version and the run of a row. The version can be another one with the same binary."""

    version: Version
    run: ActionsRun


@dataclass(frozen=True, slots=True)
class StatedRegression:
    case: str
    features: frozenset[Feature]
    difference: Difference
    other: Difference | NoOtherDifference
    source: Source


@dataclass(frozen=True, slots=True)
class StatedWithheld:
    case: str
    reason: WithheldReason
    source: Source


@dataclass(frozen=True, slots=True)
class StatedUnstable:
    case: str
    features: frozenset[Feature]
    difference: Difference
    source: Source


@dataclass(frozen=True, slots=True)
class StatedContradiction:
    case: str
    held: Held
    by: Source


type StatedDoubt = StatedWithheld | StatedUnstable | StatedContradiction


@dataclass(frozen=True, slots=True)
class StatedRegressed:
    host: LiveHost
    version: Version
    regressions: tuple[StatedRegression, ...]

    def __post_init__(self) -> None:
        if not self.regressions:
            raise Rejected("INVALID_VERDICT", "A regressed host has a case that says so")
        _once(((each.case, each.source.version) for each in self.regressions), "regressions")


@dataclass(frozen=True, slots=True)
class StatedValidated:
    host: LiveHost
    version: Version


@dataclass(frozen=True, slots=True)
class StatedUnverified:
    host: HostName
    version: Version
    reasons: tuple[Reason, ...]
    unproven: frozenset[Feature | Unproven]
    doubts: tuple[StatedDoubt, ...]

    def __post_init__(self) -> None:
        if not self.reasons or self.reasons != tuple(r for r in Reason if r in self.reasons):
            raise Rejected("INVALID_VERDICT", "The reasons are each there once, in their order")
        no_driver = self.host.value not in set(LiveHost)
        if (Reason.NO_DRIVER in self.reasons) != no_driver:
            raise Rejected("INVALID_VERDICT", f"NO_DRIVER does not fit {self.host}")
        if no_driver and {*self.reasons} - {Reason.NO_DRIVER, Reason.UNPROVEN_FEATURES}:
            raise Rejected("INVALID_VERDICT", "No reason about a run comes with NO_DRIVER")
        if (Reason.UNPROVEN_FEATURES in self.reasons) != bool(self.unproven):
            raise Rejected("INVALID_VERDICT", "UNPROVEN_FEATURES names what is unproven")
        of_doubts = {kind.value for kind in _DoubtType} & {*self.reasons}
        if {_key(doubt)[0] for doubt in self.doubts} != of_doubts:
            raise Rejected("INVALID_VERDICT", "Each reason about a doubt names the case")
        _once(map(_key, self.doubts), "doubts")


type StatedVerdict = StatedRegressed | StatedValidated | StatedUnverified


class _VerdictType(StrEnum):
    REGRESSED = "REGRESSED"
    VALIDATED = "VALIDATED"
    UNVERIFIED = "UNVERIFIED"


class _DoubtType(StrEnum):
    WITHHELD = "WITHHELD"
    UNSTABLE = "UNSTABLE"
    CONTRADICTED = "CONTRADICTED"


class _OtherType(StrEnum):
    NONE = "NONE"
    DIFFERENCE = "DIFFERENCE"


def _once(keys: Iterable[Hashable], where: str) -> None:
    listed = list(keys)
    if len({*listed}) != len(listed):
        raise Rejected("INVALID_VERDICT", f"{where} says one thing twice")


def _key(doubt: StatedDoubt) -> tuple[_DoubtType, str, Hashable]:
    """What no two doubts of a document share, as `doubtKey` in `HostVerdict.pkl`. Two binaries of one version
    can put one case in doubt in two ways."""
    match doubt:
        case StatedWithheld(case, reason, source):
            return _DoubtType.WITHHELD, case, (source.version, reason)
        case StatedUnstable(case=case, source=source):
            return _DoubtType.UNSTABLE, case, source.version
        case StatedContradiction(case, held, _):
            return _DoubtType.CONTRADICTED, case, held


def decode_verdict(value: Json) -> StatedVerdict:
    """Read what `encode_verdict` writes."""
    where = "verdict"
    raw = obj(value, where)
    about = {"host", "version", "type"}
    match member(_VerdictType, raw.get("type"), f"{where}.type"):
        case _VerdictType.REGRESSED:
            _ = exact(raw, {*about, "regressions"}, where)
            listed = array(raw.get("regressions"), f"{where}.regressions")
            return StatedRegressed(
                member(LiveHost, raw.get("host"), f"{where}.host"),
                _version(raw, where),
                tuple(_regression(each, f"{where}.regressions[]") for each in listed),
            )
        case _VerdictType.VALIDATED:
            _ = exact(raw, about, where)
            return StatedValidated(
                member(LiveHost, raw.get("host"), f"{where}.host"), _version(raw, where)
            )
        case _VerdictType.UNVERIFIED:
            _ = exact(raw, {*about, "reasons", "unproven", "doubts"}, where)
            reasons = array(raw.get("reasons"), f"{where}.reasons")
            doubts = array(raw.get("doubts"), f"{where}.doubts")
            return StatedUnverified(
                member(HostName, raw.get("host"), f"{where}.host"),
                _version(raw, where),
                tuple(member(Reason, each, f"{where}.reasons[]") for each in reasons),
                _names(raw, "unproven", where, (Unproven, PlaceFeature, EventFeature)),
                tuple(_doubt(each, f"{where}.doubts[]") for each in doubts),
            )


def _regression(value: Json, where: str) -> StatedRegression:
    keys = {"case", "features", "missing", "unexpected", "other", "version", "run"}
    raw = exact(obj(value, where), keys, where)
    return StatedRegression(
        identity(raw.get("case"), f"{where}.case"),
        _features(raw, where),
        _difference(raw, where),
        _other(raw.get("other"), f"{where}.other"),
        _source(raw, where),
    )


def _doubt(value: Json, where: str) -> StatedDoubt:
    raw = obj(value, where)
    match member(_DoubtType, raw.get("type"), f"{where}.type"):
        case _DoubtType.WITHHELD:
            _ = exact(raw, {"type", "case", "reason", "version", "run"}, where)
            return StatedWithheld(
                identity(raw.get("case"), f"{where}.case"),
                member(WithheldReason, raw.get("reason"), f"{where}.reason"),
                _source(raw, where),
            )
        case _DoubtType.UNSTABLE:
            keys = {"type", "case", "features", "missing", "unexpected", "version", "run"}
            _ = exact(raw, keys, where)
            return StatedUnstable(
                identity(raw.get("case"), f"{where}.case"),
                _features(raw, where),
                _difference(raw, where),
                _source(raw, where),
            )
        case _DoubtType.CONTRADICTED:
            _ = exact(raw, {"type", "case", "held", "by"}, where)
            by = f"{where}.by"
            return StatedContradiction(
                identity(raw.get("case"), f"{where}.case"),
                member(Held, raw.get("held"), f"{where}.held"),
                _source(exact(obj(raw.get("by"), by), {"version", "run"}, by), by),
            )


def _other(value: Json, where: str) -> Difference | NoOtherDifference:
    raw = obj(value, where)
    match member(_OtherType, raw.get("type"), f"{where}.type"):
        case _OtherType.NONE:
            _ = exact(raw, {"type"}, where)
            return NoOtherDifference()
        case _OtherType.DIFFERENCE:
            _ = exact(raw, {"type", "missing", "unexpected"}, where)
            return _difference(raw, where)


def _difference(raw: JsonObject, where: str) -> Difference:
    return Difference(decode_runs(raw, "missing", where), decode_runs(raw, "unexpected", where))


def _source(raw: JsonObject, where: str) -> Source:
    return Source(_version(raw, where), ActionsRun(text(raw.get("run"), f"{where}.run")))


def _version(raw: JsonObject, where: str) -> Version:
    return Version(text(raw.get("version"), f"{where}.version"))


def _features(raw: JsonObject, where: str) -> frozenset[Feature]:
    found = _names(raw, "features", where, (PlaceFeature, EventFeature))
    if not found:
        raise Rejected("INVALID_VERDICT", f"{where}.features names a feature")
    return found


def _names[E: StrEnum](
    raw: JsonObject, key: str, where: str, kinds: tuple[type[E], ...]
) -> frozenset[E]:
    """Names of more than one kind, which share one space."""
    at = f"{where}.{key}"
    known = {name.value: name for kind in kinds for name in kind}
    listed = texts(raw.get(key), at)
    for name in listed:
        if name not in known:
            raise Rejected("UNKNOWN_FEATURE", f"{at} has {name!r}")
    _once(listed, at)
    return frozenset(known[name] for name in listed)
