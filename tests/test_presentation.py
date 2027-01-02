"""How a plugin looks in the list of a host: read from each host, and written where a host has it."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from xchg.hosts import HOSTS
from xchg.hosts.base import title
from xchg.ir import LocalSource, Marketplace, Person, Plugin, encode
from xchg.jsonvalue import JsonObject, array, dumps, load, obj
from xchg.normal import check
from xchg.presentation import Presentation

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection

EVERY = Presentation(
    display_name="Release Kit",
    category="Developer Tools",
    brand_color="#1f6Feb",
    default_prompts=("Draft the notes.", "Check the tag."),
    privacy_policy="https://example.com/privacy",
    terms_of_service="https://example.com/terms",
)
DISPLAYED: JsonObject = {
    "displayName": "Release Kit",
    "category": "Developer Tools",
    "privacyPolicyURL": "https://example.com/privacy",
    "termsOfServiceURL": "https://example.com/terms",
    "brandColor": "#1f6Feb",
    "defaultPrompt": ["Draft the notes.", "Check the tag."],
}
"""The same values in the `interface` of a Codex manifest."""
CATALOG = {
    "claude": ".claude-plugin/marketplace.json",
    "codex": ".agents/plugins/marketplace.json",
    "copilot": ".github/plugin/marketplace.json",
}
MANIFEST = {
    "claude": ".claude-plugin/plugin.json",
    "codex": ".codex-plugin/plugin.json",
    "copilot": "plugin.json",
}


def projected(host: str, root: Path, plugin: Plugin, origin: str = "pi") -> Projection:
    (root / "kit").mkdir(exist_ok=True)
    _ = (root / "kit/README.md").write_text("# Kit\n")
    market = Marketplace(origin, "tools", (plugin,), owner=Person("Tools"))
    return HOSTS[host].project(market, root)


def kit(presentation: Presentation | None, extensions: JsonObject | None = None) -> Plugin:
    return Plugin(
        "release-kit",
        LocalSource("kit"),
        version="1.0.0",
        description="Draft release notes.",
        presentation=presentation,
        extensions=extensions or {},
    )


def document(projection: Projection, suffix: str) -> JsonObject:
    [found] = [path for path in projection.files if path.endswith(suffix)]
    return obj(load(projection.files[found].data, found), found)


def entry(projection: Projection, host: str) -> JsonObject:
    [only] = array(document(projection, CATALOG[host])["plugins"], "plugins")
    return obj(only, "entry")


def noted(projection: Projection) -> dict[str, str]:
    return {f.subject: f.code.value for f in projection.findings if "presentation" in f.subject}


def native(host: str, root: Path, entry: JsonObject, manifest: JsonObject | None) -> Path:
    """A tree that the host itself reads, with one plugin and no component."""
    place = f"{HOSTS[host].convention.layout.tree('tools')}/release-kit"
    source: JsonObject = {"source": "local", "path": f"./{place}"}
    listed: JsonObject = {
        "name": "release-kit",
        "source": source if host == "codex" else f"./{place}",
        **entry,
    }
    shown: JsonObject = {"interface": {"displayName": "Tools"}}
    catalog: JsonObject = {"name": "tools", **shown, "plugins": [listed]}
    if host != "codex":
        catalog = {"name": "tools", "owner": {"name": "Tools"}, "plugins": [listed]}
    files = {CATALOG[host]: catalog}
    if manifest is not None:
        files[f"{place}/{MANIFEST[host]}"] = {"name": "release-kit", "version": "1.0.0", **manifest}
    for path, value in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (root / path).write_bytes(dumps(value))
    _ = (root / place).mkdir(parents=True, exist_ok=True)
    _ = (root / place / "README.md").write_text("# Kit\n")
    return root


def only(market: Marketplace) -> Plugin:
    [plugin] = market.plugins
    return plugin


def test_codex_shows_every_value(tmp_path: Path) -> None:
    result = projected("codex", tmp_path, kit(EVERY))
    interface = obj(document(result, MANIFEST["codex"])["interface"], "interface")
    assert {key: interface[key] for key in DISPLAYED} == DISPLAYED
    assert entry(result, "codex")["category"] == "Developer Tools"
    assert noted(result) == {}
    assert "entry.category" not in {finding.subject for finding in result.findings}


def test_codex_derives_only_what_is_not_stated(tmp_path: Path) -> None:
    result = projected("codex", tmp_path, kit(Presentation(brand_color="#000000")))
    interface = obj(document(result, MANIFEST["codex"])["interface"], "interface")
    assert interface["brandColor"] == "#000000"
    assert interface["displayName"] == title("release-kit")
    assert interface["category"] == "Productivity"
    assert "entry.category" in {finding.subject for finding in result.findings}


@pytest.mark.parametrize(
    ("host", "held"),
    [
        ("claude", {"displayName", "category"}),
        ("copilot", {"category"}),
        ("amp", set[str]()),
        ("pi", set[str]()),
    ],
)
def test_a_host_without_a_place_for_a_value_reports_it(
    host: str, held: set[str], tmp_path: Path
) -> None:
    result = projected(host, tmp_path, kit(EVERY), origin="codex")
    fields = {
        "displayName",
        "category",
        "brandColor",
        "defaultPrompts",
        "privacyPolicy",
        "termsOfService",
    }
    assert noted(result) == {f"presentation.{field}": "DROPPED" for field in fields - held}


def test_claude_gets_the_name_and_the_category(tmp_path: Path) -> None:
    result = projected("claude", tmp_path, kit(EVERY))
    assert document(result, MANIFEST["claude"])["displayName"] == "Release Kit"
    assert entry(result, "claude")["category"] == "Developer Tools"


def test_copilot_gets_the_category(tmp_path: Path) -> None:
    result = projected("copilot", tmp_path, kit(EVERY))
    assert entry(result, "copilot")["category"] == "Developer Tools"


def test_codex_ingest_reads_the_values_and_keeps_the_rest(tmp_path: Path) -> None:
    logo: JsonObject = {"logo": "./logo.png"}
    root = native(
        "codex", tmp_path, {"category": "Developer Tools"}, {"interface": {**DISPLAYED, **logo}}
    )
    market = HOSTS["codex"].ingest(root)
    assert only(market).presentation == EVERY
    assert only(market).extensions["codex"] == {
        "entry": {"category": "Developer Tools"},
        "manifest": {"interface": logo},
    }
    assert check(HOSTS["codex"], root).market == market


def test_an_interface_with_only_neutral_values_comes_back_without_derived_ones(
    tmp_path: Path,
) -> None:
    root = native("codex", tmp_path, {}, {"interface": {"displayName": "Release Kit"}})
    market = check(HOSTS["codex"], root).market
    assert only(market).presentation == Presentation(display_name="Release Kit")
    interface = document(HOSTS["codex"].project(market, root), MANIFEST["codex"])["interface"]
    assert interface == {"displayName": "Release Kit"}
    lost = [f.subject for f in HOSTS["claude"].project(market, root).findings if f.plugin]
    assert lost == []


@pytest.mark.parametrize(
    "interface",
    [
        {"displayName": ""},
        {"displayName": 5},
        {"brandColor": "green"},
        {"brandColor": "#FFF"},
        {"brandColor": "#123456\n"},
        {"defaultPrompt": "Draft the notes."},
        {"defaultPrompt": []},
        {"defaultPrompt": ["a", ""]},
        {"defaultPrompt": ["a", "b", "c", "d"]},
        {"category": "Other"},
        {"privacyPolicyURL": None},
    ],
)
def test_a_codex_value_in_another_form_stays_as_it_is(
    interface: JsonObject, tmp_path: Path
) -> None:
    root = native("codex", tmp_path, {"category": "Developer Tools"}, {"interface": interface})
    market = check(HOSTS["codex"], root).market
    assert only(market).presentation is None
    codex = obj(only(market).extensions["codex"], "codex")
    assert codex["manifest"] == {"interface": interface}


def test_a_codex_category_in_the_entry_alone_stays_as_it_is(tmp_path: Path) -> None:
    root = native("codex", tmp_path, {"category": "Developer Tools"}, {"interface": {}})
    assert only(check(HOSTS["codex"], root).market).presentation is None


def test_claude_ingest_reads_the_name_and_the_category(tmp_path: Path) -> None:
    root = native("claude", tmp_path, {"category": "Tools"}, {"displayName": "Release Kit"})
    market = check(HOSTS["claude"], root).market
    assert only(market).presentation == Presentation(display_name="Release Kit", category="Tools")
    assert only(market).extensions == {"claude": {"entry": {"category": "Tools"}}}


def test_claude_reads_the_name_of_an_entry_that_is_the_manifest(tmp_path: Path) -> None:
    root = native("claude", tmp_path, {"displayName": "Release Kit"}, None)
    market = check(HOSTS["claude"], root).market
    assert only(market).presentation == Presentation(display_name="Release Kit")
    result = HOSTS["codex"].project(market, root)
    interface = obj(document(result, MANIFEST["codex"])["interface"], "interface")
    assert interface["displayName"] == "Release Kit"
    assert not [f for f in result.findings if "displayName" in f.subject and f.plugin]


def test_an_entry_that_is_the_manifest_gets_the_name(tmp_path: Path) -> None:
    kept: JsonObject = {"claude": {"manifestless": True}}
    result = projected("claude", tmp_path, kit(EVERY, kept), origin="claude")
    assert entry(result, "claude")["displayName"] == "Release Kit"


@pytest.mark.parametrize("manifest", [{}, {"displayName": "Manifest"}, {"displayName": "Shown"}])
def test_the_name_in_the_entry_of_claude_wins_as_it_does_on_the_host(
    manifest: JsonObject, tmp_path: Path
) -> None:
    root = native("claude", tmp_path, {"displayName": "Shown"}, manifest)
    checked = check(HOSTS["claude"], root)
    assert checked.findings == ()
    assert only(checked.market).presentation == Presentation(display_name="Shown")
    written = HOSTS["claude"].project(checked.market, root)
    assert document(written, MANIFEST["claude"]).get("displayName") == manifest.get("displayName")
    codex = HOSTS["codex"].project(checked.market, root)
    lost = [f.subject for f in codex.findings if f.code == "DROPPED" and "displayName" in f.subject]
    other = manifest.get("displayName", "Shown") != "Shown"
    assert lost == (["claude.manifest.displayName"] if other else [])


@pytest.mark.parametrize(
    ("kept", "lost"),
    [
        ({"manifestless": True, "entry": {"displayName": "Old"}}, "presentation.displayName"),
        ({"entry": {"displayName": "Old"}}, "presentation.displayName"),
        ({"manifest": {"displayName": "Old"}}, "claude.manifest.displayName"),
        ({"manifestless": True, "entry": {"displayName": 5}}, "claude.entry.displayName"),
    ],
)
def test_a_kept_claude_name_that_the_ir_contradicts_is_reported(
    kept: JsonObject, lost: str, tmp_path: Path
) -> None:
    look = Presentation(display_name="New")
    result = projected("claude", tmp_path, kit(look, {"claude": kept}), origin="claude")
    assert [f.subject for f in result.findings if f.code == "DROPPED"] == [lost]


def test_a_kept_interface_that_says_the_same_is_no_loss(tmp_path: Path) -> None:
    kept: JsonObject = {"codex": {"manifest": {"interface": {"displayName": "Same"}}}}
    result = projected("claude", tmp_path, kit(Presentation(display_name="Same"), kept))
    assert [f.subject for f in result.findings if f.plugin] == []


@pytest.mark.parametrize("interface", [None, {"category": "Kept"}])
def test_codex_gets_one_category_when_a_kept_entry_contradicts_the_ir(
    interface: JsonObject | None, tmp_path: Path
) -> None:
    kept: JsonObject = {"entry": {"category": "Kept"}}
    if interface is not None:
        kept["manifest"] = {"interface": interface}
    look = Presentation(category="New")
    result = projected("codex", tmp_path, kit(look, {"codex": kept}))
    shown = obj(document(result, MANIFEST["codex"])["interface"], "interface")
    assert (entry(result, "codex")["category"], shown["category"]) == ("Kept", "Kept")
    lost = [f.subject for f in result.findings if f.code == "DROPPED" and f.plugin]
    assert lost == ["presentation.category"]


def test_copilot_ingest_reads_the_category(tmp_path: Path) -> None:
    root = native("copilot", tmp_path, {"category": "Tools"}, {"category": "Unread"})
    market = check(HOSTS["copilot"], root).market
    assert only(market).presentation == Presentation(category="Tools")


def test_a_kept_codex_value_that_the_ir_contradicts_is_reported(tmp_path: Path) -> None:
    kept: JsonObject = {"codex": {"manifest": {"interface": {"displayName": "Old", "logo": "x"}}}}
    result = projected("codex", tmp_path, kit(Presentation(display_name="New"), kept))
    interface = obj(document(result, MANIFEST["codex"])["interface"], "interface")
    assert interface == {"displayName": "New", "logo": "x"}
    lost = [f.subject for f in result.findings if f.code == "DROPPED" and f.plugin]
    assert lost == ["codex.manifest.interface.displayName"]


def test_a_kept_category_that_the_ir_contradicts_is_reported(tmp_path: Path) -> None:
    kept: JsonObject = {"claude": {"entry": {"category": "Kept"}}}
    result = projected("claude", tmp_path, kit(Presentation(category="New"), kept))
    assert entry(result, "claude")["category"] == "Kept"
    assert noted(result) == {"presentation.category": "DROPPED"}


def test_codex_gets_the_category_of_the_ir_when_the_kept_one_is_no_text(tmp_path: Path) -> None:
    kept: JsonObject = {"codex": {"entry": {"category": None}}}
    result = projected("codex", tmp_path, kit(Presentation(category="New"), kept))
    shown = obj(document(result, MANIFEST["codex"])["interface"], "interface")
    assert shown["category"] == "New"


def test_the_document_states_each_value_once() -> None:
    market = Marketplace("codex", "tools", (kit(EVERY),))
    [plugin] = array(encode(market)["plugins"], "plugins")
    assert obj(plugin, "plugin")["presentation"] == {
        "displayName": "Release Kit",
        "category": "Developer Tools",
        "brandColor": "#1f6Feb",
        "defaultPrompts": ["Draft the notes.", "Check the tag."],
        "privacyPolicy": "https://example.com/privacy",
        "termsOfService": "https://example.com/terms",
    }
