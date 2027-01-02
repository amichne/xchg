"""A live case: an input tree, a scripted session, and what each host must run.

One directory under `conformance/live` holds `case.json` and the tree `input`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, override

from xchg.findings import Code
from xchg.hookbinding import Event
from xchg.hostrecord import LiveHost, Observation, Run
from xchg.jsonvalue import Rejected, array, exact, load, member, obj, string, text
from xchglive.directory import Directory
from xchglive.feature import Proof, read_places
from xchglive.runhost import UnrecordedHost

if TYPE_CHECKING:
    from collections.abc import Mapping

    from xchg.jsonvalue import Json, JsonObject
    from xchglive.runhost import RunHost


@dataclass(frozen=True, slots=True)
class TextAnswer:
    """The model answers with one text."""


@dataclass(frozen=True, slots=True)
class ShellCall:
    """The model calls the shell tool of the host once, then answers with a text."""

    command: str


@dataclass(frozen=True, slots=True)
class FileWrite:
    """The model makes `WRITTEN_FILE` once with the file tool of the host, then answers with a text."""


WRITTEN_FILE = "written.txt"
"""A new file in the directory of the session."""

type Session = TextAnswer | ShellCall | FileWrite


class SessionType(StrEnum):
    TEXT = "TEXT"
    SHELL = "SHELL"
    FILE_WRITE = "FILE_WRITE"


class Side(StrEnum):
    """Which of two peers ran a hook that the other one did not run."""

    ORIGIN_ONLY = "ORIGIN_ONLY"
    TARGET_ONLY = "TARGET_ONLY"


@dataclass(frozen=True, slots=True)
class FindingName:
    """What identifies a finding in the report of a conversion. Its detail is prose."""

    plugin: str
    code: Code
    subject: str

    @override
    def __str__(self) -> str:
        return f"{self.code} {self.plugin} {self.subject}"


@dataclass(frozen=True, slots=True)
class Difference:
    """One hook run that only one peer has, and the finding that announces it."""

    target: LiveHost
    side: Side
    run: Run
    finding: FindingName

    @override
    def __str__(self) -> str:
        return f"{self.side} {self.run} ({self.finding})"


@dataclass(frozen=True, slots=True)
class Case:
    name: str
    input: Directory
    origin: LiveHost
    targets: tuple[LiveHost, ...]
    session: Session
    expected: Mapping[LiveHost, Observation]
    """An entry for the origin and for each target, and for no other host."""
    differences: tuple[Difference, ...]
    proves: Mapping[LiveHost, Proof]
    """An entry for the origin and for each target, and for no other host."""
    unrecorded: Mapping[UnrecordedHost, Observation]
    """What each target without a place in the host record must run. Here it equals the origin."""

    @property
    def all_targets(self) -> tuple[RunHost, ...]:
        return (*self.targets, *self.unrecorded)

    def expected_of(self, host: RunHost) -> Observation:
        match host:
            case LiveHost():
                return self.expected[host]
            case UnrecordedHost():
                return self.unrecorded[host]


def load_cases(root: Directory) -> tuple[Case, ...]:
    """Every case with a `case.json` below `root`, which may hold none."""
    return tuple(
        read_case(Directory(path))
        for path in sorted(root.path.iterdir())
        if (path / "case.json").is_file()
    )


def read_case(root: Directory) -> Case:
    name = root.path.name
    where = f"{name}/case.json"
    keys = {"origin", "targets", "session", "expected", "differences", "proves", "unrecorded"}
    raw = exact(obj(load((root.path / "case.json").read_bytes(), where), where), keys, where)
    origin = member(LiveHost, raw.get("origin"), f"{where}.origin")
    targets = tuple(
        member(LiveHost, item, f"{where}.targets[]")
        for item in array(raw.get("targets"), f"{where}.targets")
    )
    if len({origin, *targets}) != 1 + len(targets):
        raise Rejected("INVALID_CASE", f"{where}: each target is one other host than the origin")
    expected = _runs(LiveHost, raw.get("expected"), f"{where}.expected")
    unrecorded = _runs(UnrecordedHost, raw.get("unrecorded", {}), f"{where}.unrecorded")
    if expected.keys() != {origin, *targets}:
        raise Rejected("INVALID_CASE", f"{where}.expected must name the origin and each target")
    for host, observation in (*expected.items(), *unrecorded.items()):
        if not observation.runs:
            raise Rejected(
                "INVALID_CASE",
                f"{where}: {host} must run a hook, or a plugin that did not load passes too",
            )
    differences = tuple(
        _difference(item, f"{where}.differences[]")
        for item in array(raw.get("differences"), f"{where}.differences")
    )
    if not {difference.target for difference in differences} <= set(targets):
        raise Rejected("INVALID_CASE", f"{where}.differences names a host that is no target")
    session = _session(obj(raw.get("session"), f"{where}.session"), f"{where}.session")
    if "proves" not in raw:
        raise Rejected("MISSING_PROVES", f"{where} does not say what the case proves on each host")
    proves = _proves(obj(raw["proves"], f"{where}.proves"), expected, f"{where}.proves")
    tree = Directory(root.path / "input")
    return Case(name, tree, origin, targets, session, expected, differences, proves, unrecorded)


def _runs[H: StrEnum](hosts: type[H], value: Json, where: str) -> dict[H, Observation]:
    return {
        member(hosts, host, where): Observation(
            tuple(_run(item, f"{where}.{host}[]") for item in array(runs, where))
        )
        for host, runs in obj(value, where).items()
    }


def _proves(
    raw: JsonObject, expected: Mapping[LiveHost, Observation], where: str
) -> Mapping[LiveHost, Proof]:
    """The keys of `expected` are the hosts of the case."""
    other = sorted(raw.keys() - expected.keys())
    if other:
        raise Rejected("PROVES_OTHER_HOST", f"{where} names {other[0]!r}, no host of the case")
    missing = sorted(expected.keys() - raw.keys())
    if missing:
        raise Rejected("PROVES_MISSING_HOST", f"{where} does not name {missing[0]}")
    return {
        host: Proof(host, read_places(raw[host], f"{where}.{host}"), runs)
        for host, runs in expected.items()
    }


def _session(raw: JsonObject, where: str) -> Session:
    match member(SessionType, raw.get("type"), f"{where}.type"):
        case SessionType.TEXT:
            _ = exact(raw, {"type"}, where)
            return TextAnswer()
        case SessionType.SHELL:
            _ = exact(raw, {"type", "command"}, where)
            return ShellCall(text(raw.get("command"), f"{where}.command"))
        case SessionType.FILE_WRITE:
            _ = exact(raw, {"type"}, where)
            return FileWrite()


def _run(value: Json, where: str) -> Run:
    raw = exact(obj(value, where), {"event", "marker"}, where)
    return Run(
        member(Event, raw.get("event"), f"{where}.event"),
        text(raw.get("marker"), f"{where}.marker"),
    )


def _difference(value: Json, where: str) -> Difference:
    raw = exact(obj(value, where), {"target", "side", "run", "finding"}, where)
    at = f"{where}.finding"
    finding = exact(obj(raw.get("finding"), at), {"plugin", "code", "subject"}, at)
    return Difference(
        member(LiveHost, raw.get("target"), f"{where}.target"),
        member(Side, raw.get("side"), f"{where}.side"),
        _run(raw.get("run"), f"{where}.run"),
        FindingName(
            string(finding.get("plugin"), f"{at}.plugin"),
            member(Code, finding.get("code"), f"{at}.code"),
            text(finding.get("subject"), f"{at}.subject"),
        ),
    )
