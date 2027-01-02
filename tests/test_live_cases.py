"""The format of a live case, and what the shipped cases hold without a host."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from support import ROOT

from xchg.findings import Code
from xchg.hookbinding import Event
from xchg.hostrecord import LiveHost, Observation, PlaceFeature, Run
from xchg.hosts import HOSTS
from xchg.jsonvalue import JsonObject, Rejected, dumps, load, obj, texts
from xchglive.compare import against_origin
from xchglive.directory import Directory
from xchglive.feature import Proof
from xchglive.livecase import Case, FileWrite, FindingName, ShellCall, load_cases, read_case
from xchglive.runhost import UnrecordedHost

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

CASES = load_cases(Directory(ROOT / "conformance/live"))
RUN: JsonObject = {"event": "STOP", "marker": "kit"}
STOP = Run(Event.STOP, "kit")
SPEC: JsonObject = {
    "origin": "codex",
    "targets": ["claude"],
    "session": {"type": "TEXT"},
    "expected": {"codex": [RUN], "claude": [RUN]},
    "differences": [],
    "proves": {"codex": ["HOOKS_DEFAULT_PLACE"], "claude": ["HOOKS_MANIFEST_FILE"]},
}
NAMED: JsonObject = {
    "target": "claude",
    "side": "ORIGIN_ONLY",
    "run": RUN,
    "finding": {"plugin": "kit", "code": "DROPPED", "subject": "hooks.json"},
}


def read(root: Path, change: JsonObject) -> Case:
    (root / "input").mkdir(exist_ok=True)
    _ = (root / "case.json").write_bytes(dumps({**SPEC, **change}))
    return read_case(Directory(root))


def test_a_case_reads_its_parts(tmp_path: Path) -> None:
    case = read(tmp_path, {"session": {"type": "SHELL", "command": "true"}, "differences": [NAMED]})
    assert (case.origin, case.targets) == (LiveHost.CODEX, (LiveHost.CLAUDE,))
    assert case.session == ShellCall("true")
    assert read(tmp_path, {"session": {"type": "FILE_WRITE"}}).session == FileWrite()
    assert case.differences[0].finding.subject == "hooks.json"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"origin": "amp"}, "INVALID_SHAPE"),
        ({"targets": ["claude", "claude"]}, "INVALID_CASE"),
        ({"targets": ["codex"]}, "INVALID_CASE"),
        ({"expected": {"codex": [RUN]}}, "INVALID_CASE"),
        ({"expected": {"codex": [RUN], "claude": [RUN], "copilot": [RUN]}}, "INVALID_CASE"),
        ({"expected": {"codex": [], "claude": []}}, "INVALID_CASE"),
        ({"expected": {"codex": [RUN], "claude": []}}, "INVALID_CASE"),
        ({"session": {"type": "EDIT"}}, "INVALID_SHAPE"),
        ({"session": {"type": "TEXT", "command": "true"}}, "UNKNOWN_FIELD"),
        ({"session": {"type": "FILE_WRITE", "path": "a"}}, "UNKNOWN_FIELD"),
        ({"differences": [{**NAMED, "target": "copilot"}]}, "INVALID_CASE"),
        ({"skip": True}, "UNKNOWN_FIELD"),
        ({"unrecorded": {"claude": [RUN]}}, "INVALID_SHAPE"),
        ({"unrecorded": {"pi": []}}, "INVALID_CASE"),
        ({"targets": ["claude", "pi"]}, "INVALID_SHAPE"),
    ],
)
def test_a_case_that_proves_nothing_or_contradicts_itself_rejects(
    change: JsonObject, code: str, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = read(tmp_path, change)
    assert outcome.value.code == code


def test_a_host_without_a_record_has_its_expected_runs_and_proves_nothing(tmp_path: Path) -> None:
    case = read(tmp_path, {"unrecorded": {"pi": [RUN]}})
    assert case.unrecorded == {UnrecordedHost.PI: Observation((STOP,))}
    assert case.expected_of(UnrecordedHost.PI) == Observation((STOP,))
    assert case.proves.keys() == case.expected.keys() == {LiveHost.CODEX, LiveHost.CLAUDE}


def test_a_case_without_proves_rejects(tmp_path: Path) -> None:
    (tmp_path / "input").mkdir()
    spec = {key: value for key, value in SPEC.items() if key != "proves"}
    _ = (tmp_path / "case.json").write_bytes(dumps(spec))
    with pytest.raises(Rejected) as outcome:
        _ = read_case(Directory(tmp_path))
    assert outcome.value.code == "MISSING_PROVES"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"claude": None}, "INVALID_SHAPE"),
        ({"claude": []}, "NO_FEATURE"),
        ({"claude": ["HOOKS_DEFAULT_PLAICE"]}, "UNKNOWN_FEATURE"),
        ({"claude": ["HOOK_EVENT_STOP"]}, "UNKNOWN_FEATURE"),
        ({"claude": ["HOOKS_MANIFEST_FILE"] * 2}, "REPEATED_FEATURE"),
        ({"copilot": ["HOOKS_DEFAULT_PLACE"]}, "PROVES_OTHER_HOST"),
        ({"amp": ["HOOKS_DEFAULT_PLACE"]}, "PROVES_OTHER_HOST"),
    ],
)
def test_proves_names_known_features_of_the_hosts_of_the_case(
    change: JsonObject, code: str, tmp_path: Path
) -> None:
    valid: JsonObject = {"codex": ["HOOKS_DEFAULT_PLACE"], "claude": ["HOOKS_MANIFEST_FILE"]}
    with pytest.raises(Rejected) as outcome:
        _ = read(tmp_path, {"proves": {**valid, **change}})
    assert outcome.value.code == code


@pytest.mark.parametrize("host", ["codex", "claude"])
def test_proves_without_a_host_of_the_case_rejects(host: str, tmp_path: Path) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = read(tmp_path, {"proves": {host: ["HOOKS_DEFAULT_PLACE"]}})
    assert outcome.value.code == "PROVES_MISSING_HOST"


def test_a_proof_has_the_features_and_the_expected_runs_of_its_host(tmp_path: Path) -> None:
    case = read(tmp_path, {})
    assert case.proves == {
        LiveHost.CODEX: Proof(
            LiveHost.CODEX, frozenset({PlaceFeature.HOOKS_DEFAULT_PLACE}), Observation((STOP,))
        ),
        LiveHost.CLAUDE: Proof(
            LiveHost.CLAUDE, frozenset({PlaceFeature.HOOKS_MANIFEST_FILE}), Observation((STOP,))
        ),
    }


def test_a_case_proves_each_place_feature_and_each_event() -> None:
    proofs = [proof for case in CASES for proof in case.proves.values()]
    assert {place for proof in proofs for place in proof.places} == set(PlaceFeature)
    assert {run.event for proof in proofs for run in proof.expected.runs} == set(Event)


DEFAULTS = {
    LiveHost.CLAUDE: {"hooks/hooks.json"},
    LiveHost.CODEX: {"hooks/hooks.json"},
    LiveHost.COPILOT: {"hooks.json", "hooks/hooks.json"},
}
MANIFESTS = {
    LiveHost.CLAUDE: ".claude-plugin/plugin.json",
    LiveHost.CODEX: ".codex-plugin/plugin.json",
    LiveHost.COPILOT: "plugin.json",
}


def places_in(host: LiveHost, files: Mapping[str, bytes]) -> set[PlaceFeature]:
    """What the installed tree of one plugin makes the host show, read from its files."""
    end = f"/{MANIFESTS[host]}"
    [root] = [path.removesuffix(end) for path in files if path.endswith(end)]
    value = obj(load(files[root + end], "manifest"), "manifest").get("hooks")
    defaults = {path for path in DEFAULTS[host] if f"{root}/{path}" in files}
    if value is None:
        [default] = defaults
        loaded = [default]
        found = {PlaceFeature.HOOKS_DEFAULT_PLACE}
    else:
        listed = [value] if isinstance(value, str) else texts(value, "hooks")
        loaded = [named.removeprefix("./") for named in listed]
        found = {
            PlaceFeature.HOOKS_DEFAULT_PLACE_NAMED
            if hooks in defaults
            else PlaceFeature.HOOKS_MANIFEST_FILE
            for hooks in loaded
        }
        assert loaded, "an empty list is in no case"
        assert len(loaded) == len(set(loaded)), "a file that is named twice is in no case"
        # Copilot loads the first file of its order, and its root file wins with no help of the value.
        replaces = host is not LiveHost.COPILOT or loaded != ["hooks.json"]
        if replaces and defaults - set(loaded):
            found.add(PlaceFeature.HOOKS_DEFAULT_PLACE_REPLACED)
    if host is LiveHost.COPILOT:
        [hooks] = loaded
        document = obj(load(files[f"{root}/{hooks}"], "hooks"), "hooks")
        for name in obj(document.get("hooks"), "hooks"):
            found.add(
                PlaceFeature.HOOKS_CAMEL_CASE_EVENTS
                if name[0].islower()
                else PlaceFeature.HOOKS_SNAKE_CASE_EVENTS
            )
    return found


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_the_features_of_a_case_are_the_ones_that_its_trees_use(case: Case) -> None:
    """`proves` is written by hand. This holds it to the tree that each host installs."""
    root = case.input.path
    market = HOSTS[case.origin].ingest(root)
    for host, proof in case.proves.items():
        if host is case.origin:
            authored = (path for path in root.rglob("*") if path.is_file())
            files = {path.relative_to(root).as_posix(): path.read_bytes() for path in authored}
        else:
            projected = HOSTS[host].project(market, root).files
            files = {str(path): file.data for path, file in projected.items()}
        assert proof.places == places_in(host, files), host


def test_a_directory_without_a_case_has_none(tmp_path: Path) -> None:
    """`bin/live` decides whether that is an error: the directory can hold tool-hook cases."""
    assert load_cases(Directory(tmp_path)) == ()


def test_each_live_host_is_an_origin_and_a_target_of_the_cases() -> None:
    assert {case.origin for case in CASES} == set(LiveHost)
    assert {target for case in CASES for target in case.targets} == set(LiveHost)


def test_a_case_runs_each_event_on_each_host_without_a_record() -> None:
    for host in UnrecordedHost:
        runs = [run for case in CASES for run in case.unrecorded.get(host, Observation(())).runs]
        assert {run.event for run in runs} == set(Event), host


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_the_findings_of_xchg_announce_each_expected_difference(case: Case) -> None:
    """`bin/live` compares what the hosts ran. This holds the written expectation to the same law."""
    market = HOSTS[case.origin].ingest(case.input.path)
    for target in case.targets:
        findings = HOSTS[target].project(market, case.input.path).findings
        pair = (case.expected[case.origin], case.expected[target])
        assert against_origin(target, *pair, case.differences, findings) == ()
        # A dropped hook that no session starts would else look like one that stayed silent. The
        # subject of a hook is its file, a colon, and its place.
        dropped = {
            FindingName(each.plugin, each.code, each.subject)
            for each in findings
            if each.code is Code.DROPPED and ":" in each.subject
        }
        named = {each.finding for each in case.differences if each.target is target}
        assert dropped <= named
    for target, expected in case.unrecorded.items():
        assert against_origin(target, case.expected[case.origin], expected, (), ()) == ()
