"""No projection puts a hook file where its target loads hooks by default, unless xchg registers it.

Claude, Codex, and Copilot each document such a place. docs/evaluation.md cites the pages and the runs of
each host. No host binary runs in these tests.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.hosts.base import hook_components
from xchg.ir import ComposedSource, FileRef, Hooks, Marketplace, Plugin
from xchg.jsonvalue import Rejected, dumps
from xchg.normal import check
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json, JsonObject

FILE = "hooks/hooks.json"
ROOT_FILE = "hooks.json"
OWN = "own/start.json"
TREES = {
    "claude": (".claude-plugin/marketplace.json", "plugins/kit", ".claude-plugin/plugin.json"),
    "codex": (
        ".agents/plugins/marketplace.json",
        ".agents/plugins/kit",
        ".codex-plugin/plugin.json",
    ),
    "copilot": (".github/plugin/marketplace.json", ".github/plugin/kit", "plugin.json"),
}
DEFAULTS = [("claude", FILE), ("codex", FILE), ("copilot", FILE), ("copilot", ROOT_FILE)]
WHY = {
    "claude": "no manifest keeps Claude from that",
    "codex": "the projection has no 'hooks' value for the manifest, which would replace the default",
    "copilot": "the projection has no 'hooks' value for the manifest, which would replace the default",
}


def event(*names: str) -> JsonObject:
    return {name: [{"hooks": [{"type": "command", "command": f"echo {name}"}]}] for name in names}


def composed(
    root: Path,
    *stored: str,
    hooks: tuple[str, ...] = (),
    origin: str = "pi",
    sections: JsonObject | None = None,
) -> Marketplace:
    """A plugin that stores a hook file as a plain file, and registers the one in `hooks`."""
    (root / "source").mkdir(exist_ok=True)
    _ = (root / "source/stored.json").write_bytes(dumps({"hooks": event("Stop")}))
    _ = (root / "source/own.json").write_bytes(dumps({"hooks": event("SessionStart")}))
    plugin = Plugin(
        "kit",
        ComposedSource(),
        components=tuple(Hooks(f"h{i}", p, "source/own.json") for i, p in enumerate(hooks)),
        files=tuple(FileRef(path, "source/stored.json") for path in stored),
        extensions=sections or {},
    )
    return Marketplace(origin, "tools", (plugin,))


def refused(target: str, source: Marketplace, root: Path, path: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(source, root)
    assert outcome.value.code == "STORED_HOOKS"
    assert outcome.value.message == (
        f"kit: {target} loads hooks from {path} by default, but xchg registers no hooks there for "
        f"the plugin, and {WHY[target]}"
    )


def tree(root: Path, host: str, manifest: JsonObject, entry: JsonObject, *files: str) -> Path:
    """A native tree whose hook files each have `Stop` and `SessionStart`."""
    catalog, place, own = TREES[host]
    source: Json = {"source": "local", "path": f"./{place}"} if host == "codex" else f"./{place}"
    form: JsonObject = {"hooks": event("Stop", "SessionStart")}
    if host == "copilot":
        flat: Json = [{"type": "command", "bash": "true"}]
        form = {"version": 1, "hooks": {"Stop": flat}}
    shown: JsonObject = {"interface": {"displayName": "Kit"}} if host == "codex" else {}
    written: dict[str, Json] = {
        catalog: {
            "name": "tools",
            "owner": {"name": "Tools"},
            "plugins": [{"name": "kit", "source": source, **entry}],
        },
        f"{place}/{own}": {"name": "kit", **shown, **manifest},
        **{f"{place}/{path}": form for path in files},
    }
    for name, value in written.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / name).write_bytes(dumps(value))
    return root


def hook_paths(market: Marketplace) -> list[str]:
    return [hooks.path for hooks in hook_components(market.plugins[0])]


@pytest.mark.parametrize(("target", "path"), DEFAULTS)
def test_a_stored_file_at_a_default_place_rejects(target: str, path: str, tmp_path: Path) -> None:
    refused(target, composed(tmp_path, path), tmp_path, path)


@pytest.mark.parametrize("target", ["amp", "pi"])
@pytest.mark.parametrize("path", [FILE, ROOT_FILE])
def test_a_host_without_hook_files_gets_the_stored_file(
    target: str, path: str, tmp_path: Path
) -> None:
    files = HOSTS[target].project(composed(tmp_path, path), tmp_path).files
    assert any(name.endswith("/" + path) for name in files)


@pytest.mark.parametrize("target", ["claude", "codex"])
def test_a_file_at_the_root_is_no_default_of_another_host(target: str, tmp_path: Path) -> None:
    files = HOSTS[target].project(composed(tmp_path, ROOT_FILE), tmp_path).files
    assert f"{TREES[target][1]}/{ROOT_FILE}" in files


@pytest.mark.parametrize("target", ["codex", "copilot"])
def test_a_file_that_a_claude_entry_hides_rejects(target: str, tmp_path: Path) -> None:
    _ = tree(tmp_path, "claude", {}, {"hooks": event("Stop")}, FILE)
    (tmp_path / "plugins/kit/.claude-plugin/plugin.json").unlink()
    refused(target, HOSTS["claude"].ingest(tmp_path), tmp_path, FILE)


@pytest.mark.parametrize(
    ("target", "listed"), [("codex", [f"./{OWN}"]), ("copilot", f"./{ROOT_FILE}")]
)
def test_the_manifest_replaces_the_default_when_a_component_is_registered(
    target: str, listed: Json, tmp_path: Path
) -> None:
    projection = HOSTS[target].project(composed(tmp_path, FILE, hooks=(OWN,)), tmp_path)
    _, place, manifest = TREES[target]
    assert json.loads(projection.files[f"{place}/{manifest}"].data)["hooks"] == listed
    stored = (tmp_path / "source/stored.json").read_bytes()
    assert projection.files[f"{place}/{FILE}"].data == stored
    read = HOSTS[target].ingest(Memory(projection.files))
    assert hook_paths(read) == [OWN if target == "codex" else ROOT_FILE]


def test_claude_loads_the_default_beside_a_registered_component(tmp_path: Path) -> None:
    refused("claude", composed(tmp_path, FILE, hooks=(OWN,)), tmp_path, FILE)


INLINE: Json = event("Stop")


@pytest.mark.parametrize(
    ("target", "value"),
    [
        ("codex", f"./{FILE}"),
        ("codex", [f"./{FILE}"]),
        ("copilot", INLINE),
        ("copilot", f"./{FILE}"),
    ],
)
def test_a_documented_value_that_the_ir_has_for_the_target_replaces_the_default(
    target: str, value: Json, tmp_path: Path
) -> None:
    source = composed(tmp_path, FILE, sections={target: {"manifest": {"hooks": value}}})
    files = HOSTS[target].project(source, tmp_path).files
    _, place, manifest = TREES[target]
    assert json.loads(files[f"{place}/{manifest}"].data)["hooks"] == value


UNDOCUMENTED: list[tuple[str, Json]] = [
    ("copilot", {}),
    ("copilot", [INLINE]),
    ("copilot", None),
]


@pytest.mark.parametrize(("target", "value"), UNDOCUMENTED)
def test_an_undocumented_value_replaces_nothing(target: str, value: Json, tmp_path: Path) -> None:
    source = composed(tmp_path, FILE, sections={target: {"manifest": {"hooks": value}}})
    refused(target, source, tmp_path, FILE)


@pytest.mark.parametrize(("host", "value"), UNDOCUMENTED)
def test_ingest_rejects_a_default_file_beside_an_undocumented_value(
    host: str, value: Json, tmp_path: Path
) -> None:
    """Nobody can say whether the host loads the file."""
    source = tree(tmp_path, host, {"hooks": value}, {}, FILE)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[host].ingest(source)
    assert outcome.value.code == "UNDECIDABLE_HOOKS"
    assert outcome.value.message == (
        f"kit: no page of {host} says whether this 'hooks' value of the manifest replaces {FILE}"
    )


@pytest.mark.parametrize(("host", "value"), [("copilot", {}), ("copilot", None)])
def test_an_undocumented_value_without_a_default_file_is_read(
    host: str, value: Json, tmp_path: Path
) -> None:
    source = tree(tmp_path, host, {"hooks": value}, {}, OWN)
    assert hook_paths(HOSTS[host].ingest(source)) == []


@pytest.mark.parametrize(("host", "path"), DEFAULTS)
def test_ingest_reads_the_file_that_the_host_loads_by_default(
    host: str, path: str, tmp_path: Path
) -> None:
    source = tree(tmp_path, host, {}, {}, path)
    assert hook_paths(HOSTS[host].ingest(source)) == [path]
    assert hook_paths(check(HOSTS[host], source).market) == [path]


@pytest.mark.parametrize(("host", "path"), [("codex", FILE), ("copilot", FILE)])
@pytest.mark.parametrize("stated", [True, False])
def test_the_same_host_gets_its_manifest_back(
    host: str, path: str, tmp_path: Path, *, stated: bool
) -> None:
    """A manifest that leaves the file to the default gets no `hooks`, and another one keeps it."""
    value: Json = [f"./{path}"] if host == "codex" else f"./{path}"
    source = tree(tmp_path, host, {"hooks": value} if stated else {}, {}, path)
    name = "/".join(TREES[host][1:])
    written = HOSTS[host].project(HOSTS[host].ingest(source), source).files[name].data
    assert json.loads(written) == json.loads((source / name).read_bytes())


MARK = {"hooks": "DEFAULT"}


def marked(root: Path, target: str, extension: JsonObject, *hooks: str) -> Marketplace:
    return composed(root, hooks=hooks, origin=target, sections={target: extension})


@pytest.mark.parametrize("target", ["codex", "copilot"])
def test_a_mark_that_agrees_keeps_the_manifest_without_hooks(target: str, tmp_path: Path) -> None:
    source = marked(tmp_path, target, {**MARK}, FILE)
    files = HOSTS[target].project(source, tmp_path).files
    assert "hooks" not in json.loads(files["/".join(TREES[target][1:])].data)


@pytest.mark.parametrize("target", ["codex", "copilot"])
@pytest.mark.parametrize(
    ("extension", "hooks"),
    [
        ({**MARK, "manifest": {"hooks": "./other.json"}}, (FILE,)),
        ({**MARK, "manifest": {"hooks": []}}, (FILE,)),
        ({**MARK}, (OWN,)),
        ({**MARK}, ()),
        ({"hooks": True}, (FILE,)),
        ({"hooks": "STATED"}, (FILE,)),
    ],
    ids=["a path", "an empty list", "another component", "no component", "no word", "another word"],
)
def test_a_mark_that_contradicts_the_document_rejects(
    extension: JsonObject, hooks: tuple[str, ...], target: str, tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(marked(tmp_path, target, extension, *hooks), tmp_path)
    assert outcome.value.code == "INVALID_EXTENSION"
    assert outcome.value.message.startswith(f"kit: extensions.{target}.")


@pytest.mark.parametrize("host", ["codex", "copilot"])
def test_ingest_leaves_the_default_file_that_the_manifest_replaces(
    host: str, tmp_path: Path
) -> None:
    source = tree(tmp_path, host, {"hooks": f"./{OWN}"}, {}, FILE, OWN)
    assert hook_paths(check(HOSTS[host], source).market) == [OWN]


@pytest.mark.parametrize("target", ["copilot", "codex"])
def test_two_default_files_of_copilot_reject(target: str, tmp_path: Path) -> None:
    """The page joins them with "or", so nobody can say which one Copilot loads."""
    source = tree(tmp_path, "copilot", {}, {}, FILE, ROOT_FILE)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(HOSTS["copilot"].ingest(source), source)
    assert outcome.value.code == "UNDECIDABLE_HOOKS"
    assert outcome.value.message == (
        "kit: copilot loads hooks.json or hooks/hooks.json by default, and xchg does not model a "
        "plugin that has both; Copilot CLI 1.0.129 ran only hooks.json"
    )


def test_a_source_file_whose_hooks_copilot_cannot_hold_rejects(tmp_path: Path) -> None:
    """The findings would say that its hooks are dropped, and Copilot would load them."""
    source = composed(tmp_path, hooks=(FILE,), origin="claude")
    _ = (tmp_path / "source/own.json").write_bytes(dumps({"hooks": event("TaskCompleted")}))
    refused("copilot", source, tmp_path, FILE)


SHARED = (
    "The catalog entry also has hooks for SessionStart, and beside a plugin.json Claude runs only "
    "those of the entry for such an event, so it does not run the ones of this file"
)
CARRIED = ", but xchg takes the whole file as hooks of the plugin and carries them"


@pytest.mark.parametrize("target", ["claude", "codex", "copilot", "amp", "pi"])
@pytest.mark.parametrize("path", [FILE, OWN])
def test_a_projection_names_the_events_that_an_entry_replaces(
    target: str, path: str, tmp_path: Path
) -> None:
    hooks: JsonObject = {**event("PreToolUse"), "SessionStart": []}
    manifest: JsonObject = {} if path == FILE else {"hooks": f"./{OWN}"}
    source = HOSTS["claude"].ingest(tree(tmp_path, "claude", manifest, {"hooks": hooks}, path))
    found = [
        f for f in HOSTS[target].project(source, tmp_path).findings if f.detail.startswith(SHARED)
    ]
    own = target == "claude"
    assert [(f.subject, f.code, f.detail) for f in found] == [
        (path, Code.REFERENCE_ONLY if own else Code.DERIVED, SHARED + ("" if own else CARRIED))
    ]


def test_check_names_the_events_that_an_entry_replaces(tmp_path: Path) -> None:
    source = tree(tmp_path, "claude", {}, {"hooks": event("SessionStart")}, FILE)
    findings = check(HOSTS["claude"], source).findings
    assert [(f.subject, f.code, f.detail) for f in findings] == [
        (FILE, Code.REFERENCE_ONLY, SHARED)
    ]


@pytest.mark.parametrize("hooks", [{}, event("PreToolUse"), f"./{OWN}"])
def test_an_entry_without_a_shared_event_replaces_none(hooks: Json, tmp_path: Path) -> None:
    source = tree(tmp_path, "claude", {}, {"hooks": hooks}, FILE)
    assert check(HOSTS["claude"], source).findings == ()


def test_a_projection_to_claude_names_the_events_that_its_entry_replaces(tmp_path: Path) -> None:
    source = composed(
        tmp_path,
        hooks=(OWN,),
        origin="codex",
        sections={"claude": {"entry": {"hooks": event("SessionStart")}}},
    )
    findings = HOSTS["claude"].project(source, tmp_path).findings
    assert (OWN, SHARED) in [(f.subject, f.detail) for f in findings]
    (plugin,) = source.plugins
    other = replace(source, plugins=(replace(plugin, extensions={}),))
    assert not [f for f in HOSTS["claude"].project(other, tmp_path).findings if f.subject == OWN]


def test_without_a_plugin_json_the_whole_file_is_replaced(tmp_path: Path) -> None:
    """The finding about the file says so, and one about a single event would be wrong."""
    claude: JsonObject = {"manifestless": True, "entry": {"hooks": event("SessionStart")}}
    source = composed(tmp_path, hooks=(FILE,), origin="codex", sections={"claude": claude})
    found = [f for f in HOSTS["claude"].project(source, tmp_path).findings if f.subject == FILE]
    assert [f.code for f in found] == [Code.REFERENCE_ONLY]
    assert "replace every hook file" in found[0].detail


AGENT_PLUGINS = "https://agent-plugins.org/schemas/{}/plugin.schema.json"
NAMESPACED = "com.github.copilot/hooks/hooks.json"
VERSIONS = ["1.0.0", "1.1.0"]


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize(
    "fields", [{}, {"hooks": f"./{OWN}"}, {"hooks": []}], ids=["no field", "a path", "a list"]
)
def test_an_agent_plugin_of_copilot_has_its_own_hook_file(
    fields: JsonObject, version: str, tmp_path: Path
) -> None:
    """The page says that Copilot ignores `hooks` in such a manifest, and the legacy places too."""
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format(version), **fields}
    unread = (ROOT_FILE,) if version == "1.0.0" else ()
    source = tree(tmp_path, "copilot", manifest, {}, *unread, FILE, OWN, NAMESPACED)
    checked = check(HOSTS["copilot"], source)
    assert hook_paths(checked.market) == [NAMESPACED]
    name = "/".join(TREES["copilot"][1:])
    written = HOSTS["copilot"].project(checked.market, source).files[name].data
    assert json.loads(written) == json.loads((source / name).read_bytes())
    files = HOSTS["codex"].project(checked.market, source).files
    codex = json.loads(files["/".join(TREES["codex"][1:])].data)
    assert codex["hooks"] == [f"./{NAMESPACED}"]


def test_an_agent_plugin_without_its_own_hook_file_has_no_hook(tmp_path: Path) -> None:
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format("1.0.0"), "hooks": f"./{OWN}"}
    source = tree(tmp_path, "copilot", manifest, {}, ROOT_FILE, OWN)
    market = check(HOSTS["copilot"], source).market
    assert hook_paths(market) == []
    dropped = [f.subject for f in HOSTS["codex"].project(market, source).findings]
    assert "copilot.manifest.hooks" in dropped


@pytest.mark.parametrize("schema", ["https://example.com/plugin.json", 1, None])
def test_another_schema_is_legacy(schema: Json, tmp_path: Path) -> None:
    source = tree(tmp_path, "copilot", {"$schema": schema}, {}, FILE, NAMESPACED)
    assert hook_paths(check(HOSTS["copilot"], source).market) == [FILE]


UNSUPPORTED = (
    "kit: copilot supports versions 1.0.0 and 1.1.0 of Agent Plugins and rejects a plugin with "
    "another one, and its manifest has the '$schema' " + repr(AGENT_PLUGINS.format("2.0.0"))
)


def test_an_unsupported_version_of_agent_plugins_rejects(tmp_path: Path) -> None:
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format("2.0.0")}
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(tree(tmp_path, "copilot", manifest, {}, FILE))
    assert (outcome.value.code, outcome.value.message) == ("UNSUPPORTED_MANIFEST", UNSUPPORTED)
    source = composed(tmp_path, hooks=(OWN,), sections={"copilot": {"manifest": manifest}})
    with pytest.raises(Rejected) as written:
        _ = HOSTS["copilot"].project(source, tmp_path)
    assert (written.value.code, written.value.message) == ("UNSUPPORTED_MANIFEST", UNSUPPORTED)


def agent_plugin(root: Path, *stored: str, hooks: tuple[str, ...], origin: str) -> Marketplace:
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format("1.0.0")}
    return composed(
        root, *stored, hooks=hooks, origin=origin, sections={"copilot": {"manifest": manifest}}
    )


def test_a_hook_file_that_an_agent_plugin_cannot_name_rejects(tmp_path: Path) -> None:
    """xchg writes `hooks.json` for another origin, and no field of such a manifest names it."""
    for origin in ("codex", "copilot"):
        with pytest.raises(Rejected) as outcome:
            _ = HOSTS["copilot"].project(
                agent_plugin(tmp_path, hooks=(OWN,), origin=origin), tmp_path
            )
        assert outcome.value.code == "UNSUPPORTED_MANIFEST"
        written = ROOT_FILE if origin == "codex" else OWN
        assert outcome.value.message == (
            f"kit: an Agent Plugins manifest of copilot cannot name {written}, and copilot loads "
            f"the hooks that xchg can write only from {NAMESPACED}"
        )


def test_a_stored_file_at_the_place_of_an_agent_plugin_rejects(tmp_path: Path) -> None:
    source = agent_plugin(tmp_path, NAMESPACED, hooks=(), origin="pi")
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].project(source, tmp_path)
    assert outcome.value.code == "STORED_HOOKS"
    assert outcome.value.message == (
        f"kit: copilot loads hooks from {NAMESPACED} by default, but xchg registers no hooks there "
        "for the plugin, and no field of an Agent Plugins manifest replaces the default"
    )
    legacy = composed(tmp_path, NAMESPACED)
    assert HOSTS["copilot"].project(legacy, tmp_path).files
    source = agent_plugin(tmp_path, FILE, ROOT_FILE, hooks=(), origin="pi")
    assert HOSTS["copilot"].project(source, tmp_path).files


SCHEMAS = [AGENT_PLUGINS.format(version) for version in (*VERSIONS, "2.0.0")]
KEPT: dict[str, Json] = {"codex": [f"./{OWN}"], "claude": f"./{OWN}"}


@pytest.mark.parametrize("schema", SCHEMAS)
@pytest.mark.parametrize("host", ["codex", "claude"])
def test_the_schema_of_another_host_says_nothing_about_its_hooks(
    host: str, schema: str, tmp_path: Path
) -> None:
    """Only Copilot reads the format of a manifest from `$schema`."""
    manifest: JsonObject = {"$schema": schema, "hooks": KEPT[host]}
    source = tree(tmp_path, host, manifest, {}, OWN)
    checked = check(HOSTS[host], source)
    assert hook_paths(checked.market) == [OWN]
    name = "/".join(TREES[host][1:])
    written = json.loads(HOSTS[host].project(checked.market, source).files[name].data)
    assert (written["$schema"], written["hooks"]) == (schema, KEPT[host])


@pytest.mark.parametrize("schema", SCHEMAS)
def test_the_schema_of_codex_keeps_the_value_that_replaces_the_default(
    schema: str, tmp_path: Path
) -> None:
    manifest: JsonObject = {"$schema": schema, "hooks": [f"./{OWN}"]}
    source = tree(tmp_path, "codex", manifest, {}, OWN, FILE)
    assert hook_paths(check(HOSTS["codex"], source).market) == [OWN]


@pytest.mark.parametrize("schema", SCHEMAS)
def test_the_schema_of_codex_keeps_the_default_file(schema: str, tmp_path: Path) -> None:
    source = tree(tmp_path, "codex", {"$schema": schema}, {}, FILE)
    market = check(HOSTS["codex"], source).market
    assert hook_paths(market) == [FILE]
    name = "/".join(TREES["codex"][1:])
    written = json.loads(HOSTS["codex"].project(market, source).files[name].data)
    assert written == json.loads((source / name).read_bytes())


@pytest.mark.parametrize("schema", SCHEMAS)
@pytest.mark.parametrize("host", ["codex", "claude"])
def test_the_schema_in_an_ir_of_another_origin_keeps_its_hooks(
    host: str, schema: str, tmp_path: Path
) -> None:
    sections: JsonObject = {host: {"manifest": {"$schema": schema}}}
    source = composed(tmp_path, hooks=(OWN,), sections=sections)
    plain = composed(tmp_path, hooks=(OWN,), sections={host: {"manifest": {}}})
    name = next(
        path
        for path in HOSTS[host].project(source, tmp_path).files
        if path.endswith(TREES[host][2])
    )
    written = json.loads(HOSTS[host].project(source, tmp_path).files[name].data)
    assert written.pop("$schema") == schema
    assert written["hooks"]
    assert written == json.loads(HOSTS[host].project(plain, tmp_path).files[name].data)


PREFERRED = ".plugin/plugin.json"
OVERRIDDEN = (
    f"kit: copilot reads {PREFERRED} before a legacy plugin.json at the root, so {PREFERRED} says what "
    "copilot loads, and xchg reads only the one at the root"
)


def with_preferred(source: Path) -> Path:
    path = source / TREES["copilot"][1] / PREFERRED
    path.parent.mkdir()
    _ = path.write_bytes(dumps({"name": "kit", "hooks": f"./{OWN}"}))
    return source


@pytest.mark.parametrize("fields", [{}, {"hooks": f"./{ROOT_FILE}"}], ids=["no field", "a path"])
def test_a_manifest_that_copilot_reads_first_rejects(fields: JsonObject, tmp_path: Path) -> None:
    source = with_preferred(tree(tmp_path, "copilot", fields, {}, ROOT_FILE, OWN))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(source)
    assert (outcome.value.code, outcome.value.message) == ("UNSUPPORTED_MANIFEST", OVERRIDDEN)


@pytest.mark.parametrize("version", VERSIONS)
def test_an_agent_plugin_manifest_at_the_root_is_read_first(version: str, tmp_path: Path) -> None:
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format(version)}
    source = with_preferred(tree(tmp_path, "copilot", manifest, {}, OWN, NAMESPACED))
    assert hook_paths(check(HOSTS["copilot"], source).market) == [NAMESPACED]


@pytest.mark.parametrize("later", [".github/plugin/plugin.json", ".claude-plugin/plugin.json"])
def test_a_manifest_that_copilot_reads_later_says_nothing(later: str, tmp_path: Path) -> None:
    source = tree(tmp_path, "copilot", {}, {}, ROOT_FILE, later)
    assert hook_paths(HOSTS["copilot"].ingest(source)) == [ROOT_FILE]


def test_a_stored_manifest_that_copilot_reads_first_rejects(tmp_path: Path) -> None:
    """Copilot would read it in place of the one that the projection writes."""
    source = composed(tmp_path, PREFERRED, hooks=(OWN,))
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].project(source, tmp_path)
    assert (outcome.value.code, outcome.value.message) == ("UNSUPPORTED_MANIFEST", OVERRIDDEN)
    assert HOSTS["codex"].project(source, tmp_path).files
    agent = agent_plugin(tmp_path, PREFERRED, hooks=(), origin="pi")
    assert HOSTS["copilot"].project(agent, tmp_path).files


ENTRY_HOOKS: list[Json] = [f"./{OWN}", event("Stop"), {}, None]


def unranked(path: str) -> str:
    return (
        "kit: the page of copilot documents a 'hooks' value in the catalog entry, and xchg does not "
        f"model one beside {path}; Copilot CLI 1.0.129 ignored the value"
    )


@pytest.mark.parametrize("value", ENTRY_HOOKS)
@pytest.mark.parametrize("path", [FILE, ROOT_FILE])
def test_ingest_rejects_a_default_file_beside_the_hooks_of_a_copilot_entry(
    path: str, value: Json, tmp_path: Path
) -> None:
    source = tree(tmp_path, "copilot", {}, {"hooks": value}, path, OWN)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(source)
    assert (outcome.value.code, outcome.value.message) == ("UNDECIDABLE_HOOKS", unranked(path))


def test_ingest_rejects_the_file_of_an_agent_plugin_beside_the_hooks_of_its_entry(
    tmp_path: Path,
) -> None:
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format("1.0.0")}
    source = tree(tmp_path, "copilot", manifest, {"hooks": f"./{OWN}"}, NAMESPACED, OWN)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(source)
    assert outcome.value.message == unranked(NAMESPACED)


@pytest.mark.parametrize("value", ENTRY_HOOKS)
def test_the_hooks_of_a_copilot_entry_without_a_default_file_are_kept(
    value: Json, tmp_path: Path
) -> None:
    source = tree(tmp_path, "copilot", {}, {"hooks": value}, OWN)
    market = check(HOSTS["copilot"], source).market
    assert hook_paths(market) == []
    dropped = [f.subject for f in HOSTS["codex"].project(market, source).findings]
    assert "copilot.entry.hooks" in dropped


def test_an_ir_with_a_default_file_beside_the_hooks_of_a_copilot_entry_rejects(
    tmp_path: Path,
) -> None:
    section: JsonObject = {**MARK, "entry": {"hooks": f"./{OWN}"}}
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].project(marked(tmp_path, "copilot", section, FILE), tmp_path)
    assert (outcome.value.code, outcome.value.message) == ("UNDECIDABLE_HOOKS", unranked(FILE))


IGNORED = "ignores it and runs hooks/hooks.json by default"
ITEMS = "ignores each item that does not start with './'"
NOTHING = "runs no hook of the plugin"
INLINE_RUNS = "runs the hooks that stand in the value"
NOT_RUN = "was not tested with such a value"
WRAPPED: JsonObject = {"hooks": event("Stop")}
UNMODELED: list[tuple[Json, str]] = [
    (OWN, IGNORED),
    ("", IGNORED),
    (event("Stop"), IGNORED),
    ([OWN], ITEMS),
    ([f"./{OWN}", OWN], ITEMS),
    ({}, NOTHING),
    ([{}], NOTHING),
    ([None], NOTHING),
    ([f"./{OWN}", WRAPPED], NOTHING),
    (WRAPPED, INLINE_RUNS),
    ([WRAPPED], INLINE_RUNS),
    (1, NOT_RUN),
    ([1], NOT_RUN),
    ([event("Stop")], NOT_RUN),
    ([None, {}], NOT_RUN),
    ([f"./{OWN}", None], NOT_RUN),
    ({"hooks": 1}, NOT_RUN),
]
"""Each form of `hooks` that xchg does not model, and what Codex 0.180.0 did with it."""


@pytest.mark.parametrize("files", [(OWN,), (OWN, FILE)], ids=["no default file", "a default file"])
@pytest.mark.parametrize(("value", "does"), UNMODELED)
def test_ingest_rejects_hooks_of_codex_that_xchg_does_not_model(
    value: Json, does: str, files: tuple[str, ...], tmp_path: Path
) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["codex"].ingest(tree(tmp_path, "codex", {"hooks": value}, {}, *files))
    assert (outcome.value.code, outcome.value.message) == (
        "UNSUPPORTED_HOOKS",
        "kit: the 'hooks' value of .codex-plugin/plugin.json must be a path that starts with './' or "
        f"a list of such paths; Codex 0.180.0 {does}",
    )


@pytest.mark.parametrize("origin", ["codex", "pi"])
@pytest.mark.parametrize("stored", [(), (FILE,)], ids=["no default file", "a default file"])
@pytest.mark.parametrize(("value", "does"), UNMODELED)
def test_a_projection_rejects_hooks_of_codex_that_xchg_does_not_model(
    value: Json, does: str, stored: tuple[str, ...], origin: str, tmp_path: Path
) -> None:
    sections: JsonObject = {"codex": {"manifest": {"hooks": value}}}
    for hooks in ((), (OWN,)):
        source = composed(tmp_path, *stored, hooks=hooks, origin=origin, sections=sections)
        with pytest.raises(Rejected) as outcome:
            _ = HOSTS["codex"].project(source, tmp_path)
        assert (outcome.value.code, outcome.value.message) == (
            "INVALID_EXTENSION",
            "kit: extensions.codex.manifest.hooks must be a path that starts with './' or a list of "
            f"such paths; Codex 0.180.0 {does}",
        )


@pytest.mark.parametrize("value", [None, []])
def test_an_empty_value_of_codex_is_no_value_without_a_default_file(
    value: Json, tmp_path: Path
) -> None:
    """Codex 0.180.0 ran the default file beside such a value."""
    source = tree(tmp_path / "plain", "codex", {"hooks": value}, {}, OWN)
    checked = check(HOSTS["codex"], source)
    assert hook_paths(checked.market) == []
    name = "/".join(TREES["codex"][1:])
    written = json.loads(HOSTS["codex"].project(checked.market, source).files[name].data)
    assert "hooks" not in written
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["codex"].ingest(tree(tmp_path / "both", "codex", {"hooks": value}, {}, FILE))
    assert outcome.value.code == "UNSUPPORTED_HOOKS"
    assert outcome.value.message.endswith(f"Codex 0.180.0 {IGNORED}")
    kept: JsonObject = {"manifest": {"hooks": value}}
    refused("codex", composed(tmp_path, FILE, sections={"codex": kept}), tmp_path, FILE)
    contradiction = marked(tmp_path, "codex", {**MARK, **kept}, FILE)
    with pytest.raises(Rejected) as marked_too:
        _ = HOSTS["codex"].project(contradiction, tmp_path)
    assert marked_too.value.code == "INVALID_EXTENSION"


def test_a_path_of_codex_that_leaves_the_plugin_rejects(tmp_path: Path) -> None:
    value = "./../own.json"
    with pytest.raises(Rejected) as read:
        _ = HOSTS["codex"].ingest(tree(tmp_path, "codex", {"hooks": value}, {}))
    assert read.value.code == "UNSAFE_PATH"
    sections: JsonObject = {"codex": {"manifest": {"hooks": [value]}}}
    source = composed(tmp_path, FILE, origin="codex", sections=sections)
    with pytest.raises(Rejected) as written:
        _ = HOSTS["codex"].project(source, tmp_path)
    assert written.value.code == "INVALID_EXTENSION"
    assert written.value.message == (
        "kit: extensions.codex.manifest.hooks names no path in the plugin: "
        f"{value!r} is not a safe relative path"
    )


def test_codex_does_not_load_a_hook_file_at_the_root(tmp_path: Path) -> None:
    source = tree(tmp_path, "codex", {}, {}, ROOT_FILE)
    assert hook_paths(check(HOSTS["codex"], source).market) == []


PORTABLE = (
    "kit: with an Agent Plugins 1.1.0 manifest, copilot also loads a hooks.json at the root in the "
    "portable form, which xchg does not model"
)


@pytest.mark.parametrize("files", [(ROOT_FILE,), (ROOT_FILE, NAMESPACED)], ids=["alone", "both"])
def test_ingest_rejects_a_root_hook_file_of_agent_plugins_1_1(
    files: tuple[str, ...], tmp_path: Path
) -> None:
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format("1.1.0")}
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(tree(tmp_path, "copilot", manifest, {}, *files))
    assert (outcome.value.code, outcome.value.message) == ("UNSUPPORTED_HOOKS", PORTABLE)


@pytest.mark.parametrize("origin", ["copilot", "pi"])
def test_a_stored_root_hook_file_of_agent_plugins_1_1_rejects(origin: str, tmp_path: Path) -> None:
    def stored(version: str) -> Marketplace:
        manifest: JsonObject = {"$schema": AGENT_PLUGINS.format(version)}
        sections: JsonObject = {"copilot": {"manifest": manifest}}
        return composed(tmp_path, ROOT_FILE, origin=origin, sections=sections)

    assert HOSTS["copilot"].project(stored("1.0.0"), tmp_path).files
    later = stored("1.1.0")
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].project(later, tmp_path)
    assert (outcome.value.code, outcome.value.message) == ("UNSUPPORTED_HOOKS", PORTABLE)


@pytest.mark.parametrize("value", ["./absent.json", "absent.json"])
def test_a_kept_path_of_copilot_without_a_file_rejects(value: str, tmp_path: Path) -> None:
    """Copilot 1.0.129 then ran the default file, so the value does not replace it."""
    sections: JsonObject = {"copilot": {"manifest": {"hooks": value}}}
    source = composed(tmp_path, ROOT_FILE, origin="copilot", sections=sections)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].project(source, tmp_path)
    assert (outcome.value.code, outcome.value.message) == (
        "INVALID_EXTENSION",
        f"kit: extensions.copilot.manifest.hooks names {value!r}, where the output has no file, and "
        "Copilot CLI 1.0.129 then loads the default hook file",
    )
    alone = composed(tmp_path, origin="copilot", sections=sections)
    assert HOSTS["copilot"].project(alone, tmp_path).files
    foreign = composed(tmp_path, ROOT_FILE, sections=sections)
    refused("copilot", foreign, tmp_path, ROOT_FILE)


def test_an_agent_plugin_may_keep_a_path_without_a_file(tmp_path: Path) -> None:
    """Copilot ignores the field."""
    manifest: JsonObject = {"$schema": AGENT_PLUGINS.format("1.0.0"), "hooks": "./absent.json"}
    source = tree(tmp_path, "copilot", manifest, {}, NAMESPACED, ROOT_FILE)
    assert hook_paths(check(HOSTS["copilot"], source).market) == [NAMESPACED]


def test_a_named_file_of_copilot_that_is_absent_rejects(tmp_path: Path) -> None:
    source = tree(tmp_path, "copilot", {"hooks": f"./{OWN}"}, {}, ROOT_FILE)
    with pytest.raises(Rejected) as outcome:
        _ = check(HOSTS["copilot"], source)
    assert outcome.value.code == "MISSING_COMPONENT"


@pytest.mark.parametrize("place", [".github/plugin/plugin.json", ".claude-plugin/plugin.json"])
def test_a_copilot_plugin_without_a_root_manifest_rejects(place: str, tmp_path: Path) -> None:
    """Copilot reads the other place, and xchg says that it found no manifest."""
    source = tree(tmp_path, "copilot", {}, {}, ROOT_FILE)
    kit = source / TREES["copilot"][1]
    (kit / place).parent.mkdir(parents=True)
    _ = (kit / "plugin.json").rename(kit / place)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(source)
    assert "plugin.json" in outcome.value.message
    assert outcome.value.code == "MISSING_FILE"
