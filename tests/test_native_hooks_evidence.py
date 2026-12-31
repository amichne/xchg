"""The table in docs/evaluation.md says what each hook file of the cases reads as."""

from __future__ import annotations

from collections import Counter
from itertools import takewhile
from typing import TYPE_CHECKING

from support import ROOT, case_spec

from xchg.jsonvalue import Rejected, load
from xchg.nativehooks import HookHost, Unmodeled, parse

if TYPE_CHECKING:
    from pathlib import Path

CASES = ROOT / "conformance/cases"
HEADER = "| File | Entries | Bindings | Unmodeled |\n| --- | --- | --- | --- |\n"


def hook_files() -> list[Path]:
    """Every JSON file that states hooks, whatever its name is."""
    found: list[Path] = []
    for path in sorted(CASES.rglob("*.json")):
        document = load(path.read_bytes(), path.name)
        if isinstance(document, dict) and isinstance(document.get("hooks"), dict):
            found.append(path)
    return found


def host_of(path: Path) -> str:
    """The host whose tree holds a file. An input tree belongs to the origin of its case."""
    case, tree, *rest = path.relative_to(CASES).parts
    return rest[0] if tree == "expected" else case_spec(CASES / case)[0]


def row(path: Path, host: HookHost) -> str:
    name = f"`{path.relative_to(CASES).as_posix()}`"
    try:
        entries = parse(host, path.read_bytes())
    except Rejected as rejection:
        return f"| {name} | none | none | rejects with `{rejection.code}` |\n"
    features = Counter(e.feature.value for e in entries if isinstance(e, Unmodeled))
    shown = ", ".join(f"`{name}` {count}" for name, count in sorted(features.items()))
    bound = len(entries) - features.total()
    return f"| {name} | {len(entries)} | {bound} | {shown or 'none'} |\n"


def test_the_documented_table_has_the_outcome_of_every_hook_file() -> None:
    hosts = {host.value: host for host in HookHost}
    rows = [row(path, hosts[name]) for path in hook_files() if (name := host_of(path)) in hosts]
    _, header, rest = (ROOT / "docs/evaluation.md").read_text().partition(HEADER)
    assert header, "docs/evaluation.md has no table of hook files"
    table = takewhile(lambda line: line.startswith("|"), rest.splitlines(keepends=True))
    assert list(table) == rows


def test_the_document_counts_the_hook_files_of_the_hosts_outside_this_model() -> None:
    outside = Counter(map(host_of, hook_files()))
    document = (ROOT / "docs/evaluation.md").read_text()
    for host in ("Amp", "Pi"):
        assert f"{host}'s {outside[host.lower()]} hook files" in document
