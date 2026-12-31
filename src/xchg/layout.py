"""Where each host keeps a marketplace: its own files, and its conventional plugin directories.

`Ir.pkl` holds the same table of files. A test compares the two.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Layout:
    """One host's places. `{name}` stands for the marketplace name."""

    plugins: str
    """The directory that conventionally holds each plugin under the plugin's name."""
    catalog: str
    lock: str
    """Projection writes the lock beside the catalog."""
    others: tuple[str, ...] = ()
    """Files that projection writes besides the catalog and the lock."""
    confined: bool = False
    """The catalog names a plugin by its path below `plugins`, so it cannot name another place."""

    def tree(self, marketplace: str) -> str:
        return self.plugins.replace("{name}", marketplace)

    def lock_path(self, marketplace: str) -> str:
        return self.lock.replace("{name}", marketplace)

    def files(self, marketplace: str) -> tuple[str, ...]:
        return tuple(
            path.replace("{name}", marketplace) for path in (self.catalog, self.lock, *self.others)
        )


LAYOUTS = {
    "claude": Layout("plugins", ".claude-plugin/marketplace.json", ".claude-plugin/xchg-lock.json"),
    "codex": Layout(
        ".agents/plugins", ".agents/plugins/marketplace.json", ".agents/plugins/xchg-lock.json"
    ),
    "copilot": Layout(
        ".github/plugin", ".github/plugin/marketplace.json", ".github/plugin/xchg-lock.json"
    ),
    "amp": Layout(
        ".amp/plugins",
        ".amp/plugins/marketplace.json",
        ".amp/plugins/xchg-lock.json",
        confined=True,
    ),
    "pi": Layout(
        ".pi/{name}",
        ".pi/{name}/marketplace.json",
        ".pi/{name}/xchg-lock.json",
        (".pi/{name}/package.json",),
        confined=True,
    ),
}
