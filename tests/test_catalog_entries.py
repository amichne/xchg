"""Every key of a native catalog entry comes back on its own host, or its ingest rejects by name.

The entry keys come from what the hosts do: the keys that a projection fills in a new entry, the
shared fields that `common` reads, and the keys that the host's convention models.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from xchg.hosts import HOSTS, claude
from xchg.hosts.base import common, manifest_fields
from xchg.ir import Invocation, LocalSource, Marketplace, Person, Plugin, Skill
from xchg.jsonvalue import JsonObject, Rejected, dumps, load, obj, without
from xchg.normal import check
from xchg.paths import File
from xchg.publish import publish

if TYPE_CHECKING:
    from pathlib import Path

UNKNOWN = "xUnknown"
SKILL = Skill("deploy", "skills/deploy", invocation=Invocation.IMPLICIT, governs=())
MANIFEST = Plugin(
    "kit",
    LocalSource("kit"),
    version="1.0.0",
    description="The manifest's words.",
    author=Person("Manifest Author"),
    homepage="https://example.com/manifest",
    repository="https://example.com/manifest.git",
    license="MIT",
    keywords=("manifest",),
    components=(SKILL,),
)
"""A plugin that states every shared field, so a projection fills every key that it can."""
ENTRY = manifest_fields(
    Plugin(
        "kit",
        LocalSource("kit"),
        version="2.0.0",
        description="The entry's words.",
        author=Person("Entry Author"),
        homepage="https://example.com/entry",
        repository="https://example.com/entry.git",
        license="Apache-2.0",
        keywords=("entry",),
    )
)
"""Another value for each shared field, so a value from the manifest shows in an entry."""


def fresh(host: str, root: Path) -> tuple[dict[str, File], str, JsonObject]:
    """A native tree of a host, the path of its catalog, and the catalog with one new entry."""
    file = root / "ir/kit/skills/deploy/SKILL.md"
    file.parent.mkdir(parents=True)
    _ = file.write_text("Deploy the change.\n")
    foreign = "codex" if host == "claude" else "claude"
    market = Marketplace(foreign, "tools", (MANIFEST,), owner=Person("Tools"))
    files = HOSTS[host].project(market, root / "ir").files
    layout = HOSTS[host].convention.layout
    del files[layout.lock_path("tools")]
    path = layout.files("tools")[0]
    return files, path, obj(load(files[path].data, path), path)


def the_entry(catalog: JsonObject) -> JsonObject:
    plugins = catalog["plugins"]
    assert isinstance(plugins, list)
    [entry] = plugins
    return obj(entry, "entry")


def variants(host: str, filled: JsonObject) -> dict[str, JsonObject]:
    """Entries that differ in their keys. The name and the location stay in front."""
    name, location, *_ = filled
    required: JsonObject = {name: filled[name], location: filled[location]}
    modeled = HOSTS[host].convention.entry_keys.entry
    optional: JsonObject = {
        key: ENTRY.get(key, filled.get(key, "stated"))
        for key in (*filled, *sorted(common(ENTRY).consumed | modeled))
        if key not in required
    }
    assert UNKNOWN not in {*required, *optional}
    unknown: JsonObject = {UNKNOWN: {"kept": [1, None]}}
    result: dict[str, JsonObject] = {
        "bare": required,
        "full": {**required, **optional},
        "unknown key": {**required, **unknown},
        "full and unknown key": {**required, **optional, **unknown},
    }
    for key, value in optional.items():
        result[f"only {key}"] = {**required, key: value}
        result[f"without {key}"] = {**required, **without(optional, {key})}
    place = f"./{HOSTS[host].convention.layout.tree('tools')}/kit"
    local: JsonObject = {"source": "local", "path": place}
    remote: JsonObject = {"source": "github", "repo": "example/kit"}
    for kind, spec in (("local", local), ("remote", remote)):
        result[f"{kind} object, plain"] = {**required, location: spec}
        result[f"{kind} object, unknown key"] = {**required, location: {**spec, **unknown}}
    result["remote object, full"] = {**required, location: remote, **optional}
    return result


def expected(host: str, variant: str) -> str | None:
    """An Amp or Pi catalog names a directory below its own place, so an object is no path."""
    return "kit.path" if host in {"amp", "pi"} and " object, " in variant else None


def fault(host: str, root: Path, catalog: str) -> str | None:
    """How a same-host projection breaks the rule, or None if it gives the catalog back."""
    try:
        checked = check(HOSTS[host], root)
    except Rejected as error:
        return f"{error.code}: {error.message}"
    if checked.findings:
        return f"findings: {[f.to_json() for f in checked.findings]}"
    output = HOSTS[host].project(checked.market, root).files[catalog].data
    before = (root / catalog).read_bytes()
    return None if output == before else f"changed: {json.loads(output)['plugins']}"


@pytest.mark.parametrize(
    ("host", "without_manifest"),
    [*((host, False) for host in HOSTS), ("claude", True)],
    ids=[*HOSTS, "claude without a manifest"],
)
def test_each_key_of_a_catalog_entry_comes_back_or_is_rejected_by_name(
    host: str, tmp_path: Path, *, without_manifest: bool
) -> None:
    """Only Claude reads a plugin without a manifest, and then it reads the entry instead."""
    files, path, catalog = fresh(host, tmp_path)
    if without_manifest:
        del files[f"plugins/kit/{claude.MANIFEST}"]
    faults: dict[str, str] = {}
    for i, (variant, entry) in enumerate(variants(host, the_entry(catalog)).items()):
        root = tmp_path / str(i)
        document = dumps({**catalog, "plugins": [entry]})
        publish(files | {path: File(document, 0o644)}, root)
        named = expected(host, variant)
        if named is None:
            found = fault(host, root, path)
            if found is not None:
                faults[variant] = found
        else:
            with pytest.raises(Rejected, match=named) as outcome:
                _ = HOSTS[host].ingest(root)
            assert outcome.value.code == "INVALID_SHAPE"
    assert faults == {}
