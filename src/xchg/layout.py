"""The files that each host keeps in a marketplace tree, outside every plugin directory.

`Ir.pkl` holds the same table. A test compares the two.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Layout:
    """One host's own files. `{name}` stands for the marketplace name."""

    catalog: str
    lock: str
    """Projection writes the lock beside the catalog."""
    others: tuple[str, ...] = ()
    """Files that projection writes besides the catalog and the lock."""

    def lock_path(self, marketplace: str) -> str:
        return self.lock.replace("{name}", marketplace)

    def files(self, marketplace: str) -> tuple[str, ...]:
        return tuple(
            path.replace("{name}", marketplace) for path in (self.catalog, self.lock, *self.others)
        )


LAYOUTS = {
    "claude": Layout(".claude-plugin/marketplace.json", ".claude-plugin/xchg-lock.json"),
    "codex": Layout(".agents/plugins/marketplace.json", ".agents/plugins/xchg-lock.json"),
    "copilot": Layout(".github/plugin/marketplace.json", ".github/plugin/xchg-lock.json"),
    "amp": Layout(".amp/plugins/marketplace.json", ".amp/plugins/xchg-lock.json"),
    "pi": Layout(
        ".pi/{name}/marketplace.json", ".pi/{name}/xchg-lock.json", (".pi/{name}/package.json",)
    ),
}
