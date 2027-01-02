"""An ingest gives a registered hook file in normal form to the IR as the hooks that it states."""

from __future__ import annotations

import json
from dataclasses import replace
from itertools import product
from typing import TYPE_CHECKING

import pytest
from support import ALL_CASES, INGEST_CASES, ROOT, case_spec, market
from test_project_hook_bindings import rendered, stop
from test_used_features import PLACES, SKILL, flat, hooks, tree

from xchg.discovery import HostName
from xchg.hosts import HOSTS
from xchg.hostverdict import used_features
from xchg.ir import HookBindings, Hooks, Marketplace, Plugin
from xchg.jsonvalue import Rejected, dumps
from xchg.nativehooks import HookHost, NotNormal, Rendered, normal_form, render
from xchg.paths import File, Memory
from xchg.publish import publish
from xchglive.directory import Directory
from xchglive.livecase import load_cases

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject
    from xchg.paths import Root

CLAUDE, CODEX, COPILOT = HostName.CLAUDE, HostName.CODEX, HostName.COPILOT
AGENT_PLUGINS = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
DEFAULT = "hooks/hooks.json"
OWN = "hooks/own.json"
FIXED = "com.github.copilot/hooks/hooks.json"
FILE, BINDINGS = "HOOKS", "HOOK_BINDINGS"


def normal(host: HostName, command: str = "true") -> bytes:
    """A hook file as xchg writes it for the host."""
    return rendered(HookHost(host.value), stop(command))


def placed(files: dict[str, File], host: HostName) -> dict[str, File]:
    """The files of the plugin `kit`, by their path in it."""
    return Memory(files).below(PLACES[host][1])


def only(source: Marketplace) -> Plugin:
    (plugin,) = source.plugins
    return plugin


def kinds(plugin: Plugin) -> dict[str, str]:
    """The kind of each component with hooks, by its path."""
    return {
        component.path: component.kind.value
        for component in plugin.components
        if isinstance(component, Hooks | HookBindings)
    }


def as_files(source: Marketplace) -> Marketplace:
    """The marketplace as an ingest gave it when every hook file was a `HOOKS` component."""
    return replace(
        source,
        plugins=tuple(
            replace(
                plugin,
                components=tuple(
                    Hooks(component.name, component.path)
                    if isinstance(component, HookBindings)
                    else component
                    for component in plugin.components
                ),
            )
            for plugin in source.plugins
        ),
    )


NATIVE = [case for case in INGEST_CASES if case_spec(case)[0] in {host.value for host in HookHost}]
STAYS = {
    "claude-hooks-to-pi": NotNormal.NOT_EXACT,
    "claude-edit-guard": NotNormal.NOT_EXACT,
    "codex-unread-hooks": NotNormal.NOT_EXACT,
    "copilot-basic": NotNormal.NOT_EXACT,
}
"""Each accepted case with a registered file that is not in normal form, and why it is not."""
SHARED = {"copilot-hooks-in-agents"}
"""The case in which an agent of Copilot names the hook file too."""


def test_each_case_with_a_hook_file_in_normal_form_ingests_as_bindings() -> None:
    found = {
        case.name: {kind for plugin in market(case).plugins for kind in kinds(plugin).values()}
        for case in NATIVE
    }
    with_hooks = {name: held for name, held in found.items() if held}
    bound = {name for name, held in with_hooks.items() if held == {BINDINGS}}
    assert bound == {
        "claude-basic",
        "codex-authored-directory",
        "codex-basic",
        "codex-edit-guard",
        "codex-locked",
        "codex-stored-components",
        "copilot-agent-plugin",
    }
    mixed = {name for name, held in with_hooks.items() if len(held) > 1}
    assert mixed == {"codex-refused-hook-file"}  # Codex starts the hooks of one of its two files
    assert with_hooks.keys() - bound - mixed == STAYS.keys() | SHARED


@pytest.mark.parametrize("name", STAYS)
def test_a_case_stays_a_file_for_its_stated_reason(name: str) -> None:
    case = next(case for case in NATIVE if case.name == name)
    source = market(case)
    for plugin in source.plugins:
        for path, kind in kinds(plugin).items():
            place = getattr(plugin.source, "path", "")
            data = (case / "input" / place / path).read_bytes()
            assert kind == FILE
            assert normal_form(HookHost(source.origin), data) is STAYS[name]


LIVE = load_cases(Directory(ROOT / "conformance/live"))


def test_the_live_cases_run_bindings_and_a_file_that_xchg_would_write_in_another_way() -> None:
    """Each `Edit|Write` and `^apply_patch$` is a spelling that xchg reads and does not write."""
    found = {
        case.name: set(kinds(only(HOSTS[case.origin].ingest(case.input.path))).values())
        for case in LIVE
    }
    files = {name for name, held in found.items() if held == {FILE}}
    assert files == {"copilot-basic", "claude-file-edit", "codex-file-edit"}
    assert all(held == {BINDINGS} for name, held in found.items() if name not in files)


HOOK_FILES = [
    path
    for path in sorted((ROOT / "conformance").rglob("*.json"))
    if "hooks" in path.name or path.parent.name == "hooks"
]


@pytest.mark.parametrize("host", HookHost)
def test_every_conformance_hook_file_is_not_normal_or_comes_back(host: HookHost) -> None:
    normalized = 0
    for path in HOOK_FILES:
        data = path.read_bytes()
        match normal_form(host, data):
            case NotNormal():
                continue
            case tuple() as bindings:
                normalized += 1
                written = render(host, bindings)
                assert isinstance(written, Rendered)
                assert written.data == data, path
    assert normalized


type Files = dict[str, JsonObject | bytes]

BOUND: list[tuple[str, HostName, Files, JsonObject, JsonObject, set[str]]] = [
    ("claude default", CLAUDE, {DEFAULT: normal(CLAUDE)}, {}, {}, {DEFAULT}),
    ("claude named", CLAUDE, {OWN: normal(CLAUDE)}, {"hooks": f"./{OWN}"}, {}, {OWN}),
    (
        "claude entry hooks",
        CLAUDE,
        {DEFAULT: normal(CLAUDE)},
        {},
        {"hooks": hooks("Stop")["hooks"]},
        {DEFAULT},
    ),
    (
        "claude two files",
        CLAUDE,
        {DEFAULT: normal(CLAUDE, "a"), OWN: normal(CLAUDE, "b")},
        {"hooks": f"./{OWN}"},
        {},
        {DEFAULT, OWN},
    ),
    ("codex default", CODEX, {DEFAULT: normal(CODEX)}, {}, {}, {DEFAULT}),
    ("codex path", CODEX, {OWN: normal(CODEX)}, {"hooks": f"./{OWN}"}, {}, {OWN}),
    (
        "codex list",
        CODEX,
        {DEFAULT: normal(CODEX, "a"), OWN: normal(CODEX, "b")},
        {"hooks": [f"./{OWN}", f"./{DEFAULT}"]},
        {},
        {DEFAULT, OWN},
    ),
    ("copilot root", COPILOT, {"hooks.json": normal(COPILOT)}, {}, {}, {"hooks.json"}),
    ("copilot second place", COPILOT, {DEFAULT: normal(COPILOT)}, {}, {}, {DEFAULT}),
    ("copilot bare path", COPILOT, {OWN: normal(COPILOT)}, {"hooks": OWN}, {}, {OWN}),
    ("copilot fixed", COPILOT, {FIXED: normal(COPILOT)}, {"$schema": AGENT_PLUGINS}, {}, {FIXED}),
]


def ids(value: object) -> str | None:
    return value if isinstance(value, str) and value.isprintable() else None


@pytest.mark.parametrize(
    ("host", "files", "manifest", "entry", "paths"),
    [row[1:] for row in BOUND],
    ids=[row[0] for row in BOUND],
)
def test_a_file_in_normal_form_is_bindings(
    host: HostName, files: Files, manifest: JsonObject, entry: JsonObject, paths: set[str]
) -> None:
    source = tree(host, files, manifest, entry)
    ingested = HOSTS[host].ingest(Memory(source))
    assert kinds(only(ingested)) == dict.fromkeys(paths, BINDINGS)
    for component in only(ingested).of(HookBindings):
        assert component.bindings == normal_form(
            HookHost(host.value), placed(source, host)[component.path].data
        )
        assert component.name == component.path.rpartition("/")[2].removesuffix(".json")


def two_entries(host: HostName) -> bytes:
    """A file in normal form but for one entry, for which the host has no row."""
    document = json.loads(normal(host))
    extra = flat("unknownEvent") if host is COPILOT else hooks("UnknownEvent")
    return dumps({**document, "hooks": {**document["hooks"], **json.loads(dumps(extra))["hooks"]}})


def reversed_keys(value: Json) -> Json:
    match value:
        case dict():
            return {key: reversed_keys(value[key]) for key in reversed(value)}
        case list():
            return [reversed_keys(item) for item in value]
        case None | bool() | int() | float() | str():
            return value


def other_order(host: HostName) -> bytes:
    data = dumps(reversed_keys(json.loads(normal(host))))
    assert data != normal(host)
    return data


PLACE = {CLAUDE: DEFAULT, CODEX: DEFAULT, COPILOT: "hooks.json"}


def not_bound(host: HostName) -> dict[str, bytes]:
    """Files that the host registers and that bindings would not give back."""
    empty: JsonObject = {"version": 1, "hooks": {}} if host is COPILOT else {"hooks": {}}
    return {
        "one entry without a binding": two_entries(host),
        "other white space": normal(host) + b"\n",
        "another order of the keys": other_order(host),
        "no hook": dumps(empty),
        "a file that parse rejects": b'{"hooks": []}',
        "no JSON": b"{",
        "a byte order mark": b"\xef\xbb\xbf" + normal(host),
    }


def stays(host: HostName, files: dict[str, File], *paths: str) -> None:
    """The ingest gives only files, and no projection asks the rules for bindings."""
    ingested = HOSTS[host].ingest(Memory(files))
    assert kinds(only(ingested)) == dict.fromkeys(paths, FILE)
    assert as_files(ingested) == ingested


@pytest.mark.parametrize("why", not_bound(CLAUDE))
@pytest.mark.parametrize("host", PLACE)
def test_a_file_that_is_not_in_normal_form_stays_a_file(host: HostName, why: str) -> None:
    stays(host, tree(host, {PLACE[host]: not_bound(host)[why]}), PLACE[host])


@pytest.mark.parametrize("mode", [0o600, 0o640, 0o664])
@pytest.mark.parametrize("host", PLACE)
def test_the_umask_of_a_checkout_does_not_change_the_ir(host: HostName, mode: int) -> None:
    """Git keeps the executable bit alone, so two checkouts of a commit can differ in the others."""
    files = tree(host, {PLACE[host]: normal(host)})
    checked_out = {path: replace(file, mode=mode) for path, file in files.items()}
    ingested = HOSTS[host].ingest(Memory(checked_out))
    assert kinds(only(ingested)) == {PLACE[host]: BINDINGS}
    assert ingested == HOSTS[host].ingest(Memory(files))


@pytest.mark.parametrize("mode", [0o755, 0o744, 0o654])
@pytest.mark.parametrize("host", PLACE)
def test_an_executable_file_stays_a_file(host: HostName, mode: int, tmp_path: Path) -> None:
    """A projection writes no executable hook file, so bindings would lose the bit."""
    files = tree(host, {PLACE[host]: normal(host)})
    path = f"{PLACES[host][1]}/{PLACE[host]}"
    files[path] = replace(files[path], mode=mode)
    stays(host, files, PLACE[host])
    publish(files, tmp_path / "in")
    (tmp_path / "in" / path).chmod(mode)
    source = HOSTS[host].ingest(tmp_path / "in")
    assert HOSTS[host].project(source, tmp_path / "in").files[path].mode == mode


@pytest.mark.parametrize("host", [CLAUDE, CODEX])
def test_a_file_that_another_component_names_stays_a_file(host: HostName) -> None:
    named: JsonObject = {"hooks": f"./{OWN}", "mcpServers": f"./{OWN}"}
    stays(host, tree(host, {OWN: normal(host)}, named), OWN)


def test_a_file_that_codex_lists_twice_stays_a_file() -> None:
    files = tree(CODEX, {OWN: normal(CODEX)}, {"hooks": [f"./{OWN}", f"./{OWN}"]})
    stays(CODEX, files, OWN)


@pytest.mark.parametrize("host", PLACE)
def test_a_file_in_the_directory_of_a_skill_stays_a_file(host: HostName) -> None:
    path = "skills/read/hooks.json"
    manifest: JsonObject = {"hooks": f"./{path}", "skills": "./skills/"}
    files = tree(host, {path: normal(host), "skills/read/SKILL.md": SKILL}, manifest)
    stays(host, files, path)


def test_an_absent_file_stays_a_component_without_one() -> None:
    stays(CODEX, tree(CODEX, {"notes.md": b"Notes."}, {"hooks": f"./{OWN}"}), OWN)


CLAUDE_VALUES: dict[str, Json] = {
    "an inline object": hooks("Stop")["hooks"],
    "a list": [f"./{OWN}"],
    "a list with an inline object": [hooks("Stop")],
}


@pytest.mark.parametrize("why", CLAUDE_VALUES)
def test_no_file_beside_another_hooks_value_of_claude_becomes_bindings(why: str) -> None:
    """The admission of bindings refuses each of these values, or xchg does not know its meaning."""
    value = CLAUDE_VALUES[why]
    files = tree(CLAUDE, {DEFAULT: normal(CLAUDE, "a"), OWN: normal(CLAUDE, "b")}, {"hooks": value})
    stays(CLAUDE, files, DEFAULT)


def test_only_a_path_of_claude_with_a_dot_becomes_bindings() -> None:
    """Claude installs no plugin that names the file in the other spelling."""
    refused = tree(CLAUDE, {OWN: normal(CLAUDE)}, {"hooks": OWN})
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[CLAUDE].ingest(Memory(refused))
    assert outcome.value.code == "UNSUPPORTED_HOOKS"
    dotted = tree(CLAUDE, {OWN: normal(CLAUDE)}, {"hooks": f"./{OWN}"})
    assert kinds(only(HOSTS[CLAUDE].ingest(Memory(dotted)))) == {OWN: BINDINGS}


LISTS: tuple[list[Json], ...] = (
    [f"./{DEFAULT}"],
    [f"./{OWN}"],
    [f"./{DEFAULT}", f"./{OWN}"],
    [f"./{OWN}", hooks("Stop")],
)


@pytest.mark.parametrize("value", LISTS)
def test_a_list_of_claude_beside_the_default_file_comes_back(
    value: list[Json], tmp_path: Path
) -> None:
    """Ingest does not model a list, so its other files are no components and no bindings."""
    held: Files = {DEFAULT: normal(CLAUDE, "a"), OWN: normal(CLAUDE, "b")}
    files = tree(CLAUDE, held, {"hooks": value})
    publish(files, tmp_path / "in")
    source = HOSTS[CLAUDE].ingest(tmp_path / "in")
    only_default = value == [f"./{DEFAULT}"]
    assert kinds(only(source)) == {DEFAULT: BINDINGS if only_default else FILE}
    projection = HOSTS[CLAUDE].project(source, tmp_path / "in")
    assert projection.findings == ()
    written, before = placed(dict(projection.files), CLAUDE), placed(files, CLAUDE)
    manifest = PLACES[CLAUDE][2]
    assert written.keys() == before.keys()
    assert all(written[path] == before[path] for path in before if path != manifest)
    assert json.loads(written[manifest].data) == json.loads(before[manifest].data)


def rejected(source: Marketplace, root: Path, target: str) -> str | None:
    try:
        _ = HOSTS[target].project(source, root)
    except Rejected as error:
        return error.code
    return None


LOST = {"amp": "amp registers no hook from a bundle, so no file there has this hook"}


@pytest.mark.parametrize("host", PLACE)
def test_ingested_bindings_leave_no_copy_where_no_host_registers_them(
    host: HostName, tmp_path: Path
) -> None:
    """Every other target translates the hooks, or says that it drops them."""
    publish(tree(host, {PLACE[host]: normal(host)}), tmp_path / "in")
    source = HOSTS[host].ingest(tmp_path / "in")
    for target in {*HOSTS} - {host.value}:
        projection = HOSTS[target].project(source, tmp_path / "in")
        held = {path for path in projection.files if path.endswith("hooks.json")}
        about = [
            (finding.code.value, finding.detail)
            for finding in projection.findings
            if finding.subject.startswith(PLACE[host])
        ]
        if target in LOST:
            assert held == set()
            assert about == [("DROPPED", LOST[target])]
        else:
            assert len(held) == (0 if target == "pi" else 1)
            assert about == []


@pytest.mark.parametrize("target", HOSTS)
def test_no_projection_of_a_case_starts_to_reject(target: str) -> None:
    for case in ALL_CASES:
        try:
            source = market(case)
        except Rejected:
            continue
        if source == as_files(source) or (case / "case.json").read_text().find('"ir"') >= 0:
            continue
        before = rejected(as_files(source), case / "input", target)
        assert rejected(source, case / "input", target) in {None, before}, case.name


PATHS = (
    DEFAULT,
    "hooks.json",
    OWN,
    FIXED,
    "skills/x/SKILL.md",
    "commands/run.md",
    "agents/a.md",
    "agents/a.toml",
    ".mcp.json",
    "index.js",
    "native.ts",
    "package.json",
    "plugin.json",
    ".plugin/plugin.json",
    ".claude-plugin/plugin.json",
    ".codex-plugin/plugin.json",
)
MANIFESTS: dict[HostName, tuple[JsonObject, ...]] = {
    CLAUDE: ({},),
    CODEX: ({},),
    COPILOT: ({}, {"$schema": AGENT_PLUGINS}, {"$schema": AGENT_PLUGINS.replace("1.0.0", "1.1.0")}),
}
ENTRIES: tuple[JsonObject, ...] = ({}, {"hooks": hooks("Stop")["hooks"]}, {"hooks": "./x.json"})


def spelled(path: str) -> tuple[Json, ...]:
    return (None, path, f"./{path}", [f"./{path}"], hooks("Stop"))


@pytest.mark.parametrize("host", PLACE)
def test_whatever_ingests_projects_to_each_host_to_which_its_files_do(
    host: HostName, tmp_path: Path
) -> None:
    """Bindings have more rules than a file. A tree that one of them refuses stays as it was."""
    bound = 0
    for number, (path, extra, base, entry) in enumerate(
        product(PATHS, (None, *PATHS[:4]), MANIFESTS[host], ENTRIES)
    ):
        for index, value in enumerate(spelled(path)):
            if path == PLACES[host][2]:
                continue
            manifest = base if value is None else {**base, "hooks": value}
            held: Files = {path: normal(host)}
            if extra is not None:
                _ = held.setdefault(extra, normal(host, "other"))
            files = tree(host, held, manifest, entry)
            try:
                source = HOSTS[host].ingest(Memory(files))
            except Rejected:
                continue
            if source == as_files(source):
                continue
            bound += 1
            root = tmp_path / f"{number}-{index}"
            publish(files, root)
            assert HOSTS[host].ingest(root) == source
            about = f"{path} {extra} {manifest} {entry}"
            given_back = HOSTS[host].project(source, root)
            assert given_back == HOSTS[host].project(as_files(source), root), about
            for where in kinds(only(source)):
                key = f"{PLACES[host][1]}/{where}"
                assert given_back.files[key] == files[key], about
            for target in HOSTS:
                before = rejected(as_files(source), root, target)
                assert rejected(source, root, target) in {None, before}, f"{about} to {target}"
    assert bound


ORDERED: dict[str, tuple[HostName, JsonObject, JsonObject]] = {
    "claude entry": (CLAUDE, {}, {"hooks": hooks("Stop")["hooks"], "description": "x"}),
    "claude manifest": (CLAUDE, {"hooks": [f"./{DEFAULT}"], "outputStyles": "./x"}, {}),
}


@pytest.mark.parametrize("why", ORDERED)
def test_a_kept_hooks_value_keeps_its_place_among_the_keys(why: str, tmp_path: Path) -> None:
    host, manifest, entry = ORDERED[why]
    files = tree(host, {DEFAULT: normal(host)}, manifest, entry)
    publish(files, tmp_path / "in")
    source = HOSTS[host].ingest(tmp_path / "in")
    assert kinds(only(source)) == {DEFAULT: BINDINGS}
    given_back = HOSTS[host].project(source, tmp_path / "in")
    assert given_back == HOSTS[host].project(as_files(source), tmp_path / "in")


STOPS = {host: (stop("true"),) for host in (CLAUDE, CODEX)}
STATING = ((CLAUDE, "skill.json"), (CODEX, "skill.json"), (CODEX, "agents/openai.yaml"))
"""Claude installs no plugin whose hook file does not end in `.json`."""


@pytest.mark.parametrize(("host", "name"), STATING)
def test_a_file_that_states_the_facts_of_a_stored_skill_stays_a_file(
    host: HostName, name: str, tmp_path: Path
) -> None:
    """Another host can register that skill, and xchg reads its facts from this file."""
    path = f"stored/x/{name}"
    files = tree(host, {path: normal(host), "stored/x/SKILL.md": SKILL}, {"hooks": f"./{path}"})
    stays(host, files, path)
    publish(files, tmp_path / "in")
    source = HOSTS[host].ingest(tmp_path / "in")
    bare = only(source)
    stated = replace(
        source,
        plugins=(replace(bare, components=(HookBindings("x", path, STOPS[host]),)),),
    )
    (tmp_path / "in" / PLACES[host][1] / path).unlink()
    assert rejected(stated, tmp_path / "in", "claude") == "MISPLACED_HOOKS"


def test_a_hook_file_and_a_directory_cannot_share_a_path(tmp_path: Path) -> None:
    """Codex gets `agents/a.toml` for the agent, and the hook file is below a directory of that name."""
    path = "agents/a.toml/h.json"
    agent = b"---\nname: a\ndescription: An agent.\n---\n\nRead.\n"
    files = tree(CLAUDE, {path: normal(CLAUDE), "agents/a.md": agent}, {"hooks": f"./{path}"})
    publish(files, tmp_path / "in")
    source = HOSTS[CLAUDE].ingest(tmp_path / "in")
    assert rejected(source, tmp_path / "in", "codex") == "OUTPUT_CONFLICT"


@pytest.mark.parametrize("row", BOUND, ids=[row[0] for row in BOUND])
def test_bindings_give_the_origin_its_bytes_back(
    row: tuple[str, HostName, Files, JsonObject, JsonObject, set[str]], tmp_path: Path
) -> None:
    _, host, files, manifest, entry, paths = row
    source = tree(host, files, manifest, entry)
    publish(source, tmp_path / "in")
    ingested = HOSTS[host].ingest(tmp_path / "in")
    projection = HOSTS[host].project(ingested, tmp_path / "in")
    for path in paths:
        where = f"{PLACES[host][1]}/{path}"
        assert projection.files[where] == source[where]
    again = HOSTS[host].ingest(Memory(projection.files))
    assert only(again).components == only(ingested).components


def counted(files: dict[str, File], host: HostName, monkeypatch: pytest.MonkeyPatch) -> None:
    """Assert that the tree uses the same features as when its hook files were `HOOKS` components."""
    used = used_features(host, files)
    before = as_files(HOSTS[host].ingest(Memory(files)))

    def given(_host: object, _root: Root) -> Marketplace:
        return before

    with monkeypatch.context() as patch:
        patch.setattr(type(HOSTS[host]), "ingest", given)
        assert used_features(host, files) == used
    assert used.hooks


@pytest.mark.parametrize("row", BOUND, ids=[row[0] for row in BOUND])
def test_bindings_use_the_features_of_the_file_that_they_stand_for(
    row: tuple[str, HostName, Files, JsonObject, JsonObject, set[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, host, files, manifest, entry, _ = row
    counted(tree(host, files, manifest, entry), host, monkeypatch)
