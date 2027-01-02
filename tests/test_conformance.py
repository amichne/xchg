"""Golden ingest and projection results, plus the origin round-trip law, for every case."""

from __future__ import annotations

import json
import shutil
from typing import TYPE_CHECKING

import pytest
from support import (
    ALL_CASES,
    CASES,
    CHECK_REJECTED_CASES,
    INGEST_CASES,
    PROJECTION_REJECTED_CASES,
    REFUSED,
    REJECTED_CASES,
    STORED_HOOKS,
    UNLOADED_HOOKS,
    case_spec,
    check_rejection,
    declared,
    ir_document,
    market,
    projection_rejection,
    rejection,
    tree,
)

from xchg import invocation, ir
from xchg.discovery import CLAUDE_HOOKS, COPILOT_HOOKS
from xchg.findings import Code, Finding
from xchg.hosts import HOSTS, amp, claude, codex, copilot, pi
from xchg.hosts.base import skill_at
from xchg.jsonvalue import Rejected, dumps
from xchg.normal import check
from xchg.paths import Memory, read_entry, read_tree
from xchg.publish import publish

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import JsonObject
    from xchg.paths import File

MANIFESTS = {"marketplace.json", "plugin.json", "package.json"}
"""The files that a host module writes itself. xchg formats them, so only their values stay."""
PROJECTIONS = [(case, target) for case in CASES for target in case_spec(case)[1]]


def _ids(value: object) -> str:
    return value if isinstance(value, str) else getattr(value, "name", str(value))


def _golden(path: Path, actual: bytes, *, update: bool) -> bytes:
    if update:
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_bytes(actual)
    return path.read_bytes()


@pytest.mark.parametrize("case", INGEST_CASES, ids=lambda c: c.name)
def test_ingest_matches_golden_ir(case: Path, *, update: bool) -> None:
    origin, _ = case_spec(case)
    actual = dumps(ir.encode(HOSTS[origin].ingest(case / "input")))
    assert actual == _golden(case / "expected/ir.json", actual, update=update)


@pytest.mark.parametrize("case", REJECTED_CASES, ids=lambda c: c.name)
def test_ingest_rejects_with_the_expected_code(case: Path) -> None:
    origin, _ = case_spec(case)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[origin].ingest(case / "input")
    assert outcome.value.code == rejection(case)


@pytest.mark.parametrize("case", INGEST_CASES, ids=lambda c: c.name)
def test_check_matches_golden_outcome(case: Path, *, update: bool) -> None:
    origin, _ = case_spec(case)
    actual = dumps(check(HOSTS[origin], case / "input").to_json())
    assert actual == _golden(case / "expected/check.json", actual, update=update)


@pytest.mark.parametrize("case", CHECK_REJECTED_CASES, ids=lambda c: c.name)
def test_check_rejects_with_the_expected_code(case: Path) -> None:
    origin, _ = case_spec(case)
    _ = HOSTS[origin].ingest(case / "input")
    with pytest.raises(Rejected) as outcome:
        _ = check(HOSTS[origin], case / "input")
    assert outcome.value.code == check_rejection(case)


@pytest.mark.parametrize(
    ("case", "target"),
    [(case, target) for case in PROJECTION_REJECTED_CASES for target in case_spec(case)[1]],
    ids=_ids,
)
def test_projection_rejects_with_the_expected_code(case: Path, target: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(market(case), case / "input")
    assert outcome.value.code == projection_rejection(case)


@pytest.mark.parametrize(("case", "target"), PROJECTIONS, ids=_ids)
def test_projection_matches_golden_tree(
    case: Path, target: str, tmp_path: Path, *, update: bool
) -> None:
    projection = HOSTS[target].project(market(case), case / "input")
    findings = dumps([f.to_json() for f in projection.findings])
    expected = case / "expected" / target
    if update:
        shutil.rmtree(expected, ignore_errors=True)
        expected.parent.mkdir(exist_ok=True)
        publish(projection.files, expected)
    publish(projection.files, tmp_path / "out")
    assert tree(tmp_path / "out") == tree(expected)
    assert findings == _golden(case / f"expected/{target}.findings.json", findings, update=update)


@pytest.mark.parametrize(("case", "target"), PROJECTIONS, ids=_ids)
def test_a_tree_in_memory_ingests_like_the_same_tree_on_disk(
    case: Path, target: str, tmp_path: Path
) -> None:
    projection = HOSTS[target].project(market(case), case / "input")
    publish(projection.files, tmp_path / "out")
    in_memory = HOSTS[target].ingest(Memory(projection.files))
    assert in_memory == HOSTS[target].ingest(tmp_path / "out")


def stored(root: Path, plugin: ir.Plugin) -> dict[str, File]:
    """The files that the producer wrote for a plugin, before any projection."""
    match plugin.source:
        case ir.LocalSource(path):
            return read_tree(root, path)
        case ir.ComposedSource():
            return {
                f"{placed.path}/{key}" if key else placed.path: file
                for placed in (*plugin.placed, *plugin.files)
                if placed.source is not None
                for key, file in read_entry(root, placed.source).items()
            }
        case ir.RemoteSource():
            return {}


def test_a_case_of_each_payload_source_stores_a_skill_that_only_a_target_registers() -> None:
    """Without such a case, the policy assertions of the next test would never run."""
    reached = {
        type(origin.source)
        for case, target in PROJECTIONS
        for origin, _ in unregistered_skills(case, target)
    }
    assert reached == {ir.LocalSource, ir.ComposedSource}


def unregistered_skills(case: Path, target: str) -> list[tuple[ir.Plugin, ir.Skill]]:
    """Each skill that the target registers and the source IR does not, with its plugin."""
    source = market(case)
    projection = HOSTS[target].project(source, case / "input")
    origins = {plugin.name: plugin for plugin in source.plugins}
    return [
        (origins[plugin.name], skill)
        for plugin in HOSTS[target].ingest(Memory(projection.files)).plugins
        for skill in plugin.of(ir.Skill)
        if skill.path not in {known.path for known in origins[plugin.name].of(ir.Skill)}
    ]


@pytest.mark.parametrize(("case", "target"), PROJECTIONS, ids=_ids)
def test_the_projection_ingests_on_its_target(case: Path, target: str) -> None:
    """A skill that only the target registers keeps the facts that its origin states."""
    source = market(case)
    findings = HOSTS[target].project(source, case / "input").findings
    encoding = HOSTS[target].convention.invocation
    for origin, skill in unregistered_skills(case, target):
        files = stored(case / "input", origin)
        stated = skill_at(files, skill.path, HOSTS[source.origin].convention, origin.name)
        # Only a sidecar can keep a policy that the target's own encoding cannot state.
        kept = f"{skill.path}/{invocation.SIDECAR_FILE}" in files
        policy = stated.invocation
        assert skill.invocation is (policy if kept else invocation.nearest(encoding, policy))
        assert skill.governs == stated.governs
        assert any(f.plugin == origin.name and f.subject.startswith(skill.path) for f in findings)


def unapplied(host: str, source: ir.Marketplace) -> tuple[Finding, ...]:
    """The one loss that a same-host projection can report: Codex cannot apply MODEL_ONLY."""
    return tuple(
        Finding(
            plugin.name,
            Code.UNSUPPORTED,
            skill.path,
            "MODEL_ONLY became IMPLICIT: the target cannot turn off user invocation",
        )
        for plugin in source.plugins
        for skill in plugin.of(ir.Skill)
        if host == "codex" and skill.invocation is ir.Invocation.MODEL_ONLY
    )


@pytest.mark.parametrize("case", INGEST_CASES, ids=lambda c: c.name)
def test_projecting_to_the_origin_host_round_trips(case: Path, tmp_path: Path) -> None:
    origin, _ = case_spec(case)
    host = HOSTS[origin]
    ingested = host.ingest(case / "input")
    projection = host.project(ingested, case / "input")
    publish(projection.files, tmp_path / "out")

    stated = [f for f in projection.findings if f.code is not Code.REFERENCE_ONLY]
    assert tuple(stated) == unapplied(origin, ingested)
    checked = json.loads((case / "expected/check.json").read_bytes())["findings"]
    assert [f.to_json() for f in projection.findings] == [
        finding for finding in checked if finding["code"] not in {"DUPLICATE_NAME", "UNREAD"}
    ]
    assert ir.encode(host.ingest(tmp_path / "out")) == ir.encode(ingested)
    source, output = tree(case / "input"), tree(tmp_path / "out")
    assert output.keys() == source.keys() | {host.convention.layout.lock_path(ingested.name)}
    for path, (data, executable) in source.items():
        assert output[path][1] == executable, path
        if path.rpartition("/")[2] in MANIFESTS:
            assert json.loads(output[path][0]) == json.loads(data), path
        else:
            assert output[path][0] == data, path


GENERATED = {
    "amp": (amp.CATALOG, amp.PACKAGE),
    "claude": (claude.CATALOG, claude.MANIFEST),
    "codex": (codex.CATALOG, codex.MANIFEST),
    "copilot": (copilot.CATALOG, copilot.MANIFEST),
    "pi": (pi.CATALOG, pi.PACKAGE),
}
"""The catalog, and the manifest inside each plugin, that a host projection writes anew."""

KNOWN_LOSSES = {
    "claude-without-owner": {
        ".claude-plugin/marketplace.json": "the catalog gets the owner that Claude requires",
    },
}
"""Input files that a same-host convert does not give back, each with its reason.

This baseline may only shrink: an entry that no longer names a loss fails the test.
"""


def lost_files(case: Path) -> set[str]:
    """The input files that a same-host convert neither gives back nor rejects.

    A rejection counts only if the case declares its code; any other one fails the test,
    because it hides whether a file is lost.

    A file comes back with equal bytes. The catalog, the lock, and a plugin manifest may
    come back in another form, if the output then ingests to an equal IR.
    """
    host = HOSTS[case_spec(case)[0]]
    try:
        ingested = host.ingest(case / "input")
        output = host.project(ingested, case / "input").files
    except Rejected as error:
        declared = (rejection(case), check_rejection(case), projection_rejection(case))
        if error.code not in declared:
            pytest.fail(f"{case.name}: the case does not declare {error.code}: {error}")
        return set()
    catalog, manifest = GENERATED[ingested.origin]
    generated = {catalog, host.convention.layout.lock_path(ingested.name)} | {
        f"{plugin.source.path}/{manifest}"
        for plugin in ingested.plugins
        if isinstance(plugin.source, ir.LocalSource)
    }
    if ir.encode(host.ingest(Memory(output))) != ir.encode(ingested):
        generated = set[str]()
    return {
        path
        for path, (data, _) in tree(case / "input").items()
        if path not in output or (output[path].data != data and path not in generated)
    }


@pytest.mark.parametrize(
    "case", [case for case in ALL_CASES if ir_document(case) is None], ids=lambda c: c.name
)
def test_a_same_host_convert_rejects_or_gives_back_every_input_file(case: Path) -> None:
    assert lost_files(case) == set(KNOWN_LOSSES.get(case.name, {}))


REJECTION_KEYS = ("rejects", "checkRejects", "projectRejects")
CLAUDE_CASE: JsonObject = {"origin": "claude", "targets": []}


@pytest.mark.parametrize(
    "spec",
    [CLAUDE_CASE, *({**CLAUDE_CASE, key: "NOT_NORMAL"} for key in REJECTION_KEYS)],
    ids=["no declaration", *REJECTION_KEYS],
)
def test_a_rejection_that_the_case_does_not_declare_fails(spec: JsonObject, tmp_path: Path) -> None:
    """A case without an input tree rejects, and it would otherwise lose no file."""
    case = tmp_path / "no-input"
    case.mkdir()
    _ = (case / "case.json").write_bytes(dumps(spec))
    with pytest.raises(pytest.fail.Exception, match=r"no-input: .*MISSING_FILE"):
        _ = lost_files(case)


@pytest.mark.parametrize("key", REJECTION_KEYS)
def test_a_rejection_that_the_case_declares_loses_no_file(key: str, tmp_path: Path) -> None:
    _ = (tmp_path / "case.json").write_bytes(dumps({**CLAUDE_CASE, key: "MISSING_FILE"}))
    assert lost_files(tmp_path) == set()


def test_only_the_owner_makes_the_case_without_an_owner_not_normal() -> None:
    """The reason in `KNOWN_LOSSES` is the whole reason."""
    root = next(case for case in ALL_CASES if case.name == "claude-without-owner") / "input"
    host = HOSTS["claude"]
    output = host.project(host.ingest(root), root).files[claude.CATALOG]
    catalog = json.loads(output.data)
    assert catalog.pop("owner") == {"name": "example-tools"}
    assert catalog == json.loads((root / claude.CATALOG).read_bytes())


def test_every_known_loss_belongs_to_a_case_with_an_input_tree() -> None:
    """A renamed or removed case must take its entries along."""
    assert KNOWN_LOSSES.keys() <= {case.name for case in ALL_CASES if ir_document(case) is None}


WRITTEN = {ir.Kind.HOOKS: "single hooks document", ir.Kind.COMMAND: "to a Pi prompt"}
"""How a `REWRITTEN` finding names the kind of a component file that xchg writes itself."""


def names(finding: Finding, component: ir.Component, *, stored: bool) -> bool:
    """Whether a finding tells the reader that the target registers this component."""
    kind, path = registers(component)
    if finding.code is Code.DERIVED:
        return finding.subject == (path if kind is ir.Kind.SKILL else f"{kind.value} {path}")
    written = finding.code is Code.REWRITTEN and finding.subject == path and not stored
    return written and kind in WRITTEN and WRITTEN[kind] in finding.detail


ONE_DOCUMENT = {"claude": CLAUDE_HOOKS, "copilot": COPILOT_HOOKS}
"""Where a host gets one hook file for several components, or for each component of another host."""


def states_bindings(origin: ir.Plugin, component: ir.Component, target: str) -> bool:
    """Whether a hook file of the target holds only bindings of the source.

    A document that also has the hooks of a file is no such one, so a finding must name it.
    `test_project_hook_bindings.py` accounts for every hook in such a file.
    """
    bindings = {hooks.path for hooks in origin.of(ir.HookBindings)}
    if not isinstance(component, ir.Hooks | ir.HookBindings) or not bindings:
        return False
    merged = component.path == ONE_DOCUMENT.get(target) and not origin.of(ir.Hooks)
    return merged or component.path in bindings


def is_served(
    origin: ir.Plugin, component: ir.Component, target: str, findings: list[Finding]
) -> bool:
    """Whether the extension for Pi has the hooks of the component of the source with this name.

    A finding must name a file whose hooks it has. `test_pi_entry.py` accounts for every binding.
    """
    if target != "pi" or not isinstance(component, ir.HookBindings):
        return False
    moved = {
        f.subject for f in findings if f.code is Code.REWRITTEN and "as bindings in" in f.detail
    }
    return any(
        isinstance(one, ir.HookBindings) or one.path in moved
        for one in origin.components
        if one.name == component.name and isinstance(one, ir.Hooks | ir.HookBindings)
    )


def registers(component: ir.Component) -> tuple[ir.Kind, str]:
    """What a host registers for a component. An ingest reads a hook file as one of two kinds."""
    hooks = component.kind is ir.Kind.HOOK_BINDINGS
    return ir.Kind.HOOKS if hooks else component.kind, component.path


def silent_activations(case: Path, target: str) -> set[str] | None:
    """The components that only the target registers and no finding names.

    None stands for a rejection whose code the case does not declare.
    """
    try:
        source = market(case)
        projection = HOSTS[target].project(source, case / "input")
    except Rejected as error:
        return set() if declared(case, target, error.code) else None
    origins = {plugin.name: plugin for plugin in source.plugins}
    silent: set[str] = set()
    for plugin in HOSTS[target].ingest(Memory(projection.files)).plugins:
        known = {registers(component) for component in origins[plugin.name].components}
        files = stored(case / "input", origins[plugin.name])
        findings = [f for f in projection.findings if f.plugin == plugin.name]
        silent |= {
            f"{plugin.name}: {component.kind.value} {component.path}"
            for component in plugin.components
            if registers(component) not in known
            and not states_bindings(origins[plugin.name], component, target)
            and not is_served(origins[plugin.name], component, target, findings)
            and not any(names(f, component, stored=component.path in files) for f in findings)
        }
    return silent


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("case", ALL_CASES, ids=lambda c: c.name)
def test_a_finding_names_each_component_that_only_the_target_registers(
    case: Path, target: str
) -> None:
    """Every case goes to every host, also to one that the case does not list."""
    expected = None if (case.name, target) in REFUSED else set[str]()
    assert silent_activations(case, target) == expected


@pytest.mark.parametrize(("name", "target"), sorted(STORED_HOOKS))
def test_each_pair_with_a_stored_hook_file_rejects(name: str, target: str) -> None:
    """A pair that no longer rejects leaves the table."""
    case = next(case for case in ALL_CASES if case.name == name)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(market(case), case / "input")
    assert outcome.value.code == "STORED_HOOKS"


@pytest.mark.parametrize(("name", "target"), sorted(UNLOADED_HOOKS))
def test_each_pair_with_a_hook_file_that_its_origin_does_not_load_rejects(
    name: str, target: str
) -> None:
    case = next(case for case in ALL_CASES if case.name == name)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(market(case), case / "input")
    assert outcome.value.code == "INVALID_EXTENSION"


def test_every_refused_projection_belongs_to_a_case_and_a_host() -> None:
    """A renamed or removed case must take its entries along."""
    assert REFUSED.keys() <= {(case.name, target) for case in ALL_CASES for target in HOSTS}


@pytest.mark.parametrize(("case", "target"), PROJECTIONS, ids=_ids)
def test_reprojecting_a_locked_projection_is_byte_identical(
    case: Path, target: str, tmp_path: Path
) -> None:
    first = HOSTS[target].project(market(case), case / "input")
    publish(first.files, tmp_path / "first")
    ingested = HOSTS[target].ingest(tmp_path / "first")
    again = HOSTS[target].project(ingested, tmp_path / "first")
    lock = HOSTS[target].convention.layout.lock_path(market(case).name)

    assert {k: v for k, v in again.files.items() if k != lock} == {
        k: v for k, v in first.files.items() if k != lock
    }
    assert _without_sources(again.files[lock].data) == _without_sources(first.files[lock].data)
    assert unregistered(again.findings) <= unregistered(first.findings)
    others = tuple(f for f in again.findings if f.code is not Code.REFERENCE_ONLY)
    assert others == unapplied(target, ingested)


def unregistered(findings: tuple[Finding, ...]) -> set[tuple[str, str]]:
    """What a projection reports as not registered, as plugin and subject."""
    return {(f.plugin, f.subject) for f in findings if f.code is Code.REFERENCE_ONLY}


def test_two_plugins_with_one_path_are_two_unregistered_components() -> None:
    """Without the plugin, a finding for one would allow a new one for the other."""
    path = "agents/critic.md"
    first, second = (Finding(name, Code.REFERENCE_ONLY, path, "") for name in ("kit", "more"))
    other = Finding("more", Code.DERIVED, path, "")
    assert unregistered((first, second, other)) == {("kit", path), ("more", path)}


def _without_sources(data: bytes) -> object:
    """Composed sources describe the original producer; a re-ingested tree is its own source."""
    document = json.loads(data)
    for plugin in document["plugins"]:
        plugin.pop("sources", None)
    return document
