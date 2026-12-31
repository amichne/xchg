"""Where a plugin directory may be, and where a projection puts it."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from support import ROOT, pkl_eval

from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected
from xchg.layout import LAYOUTS

if TYPE_CHECKING:
    from pathlib import Path


def claude_market(root: Path, path: str) -> Path:
    """A tree whose one plugin, without a manifest, is at `path`."""
    entry = {"name": "kit", "source": "./" + path}
    catalog = {"name": "tools", "owner": {"name": "Tools"}, "plugins": [entry]}
    for name, text in (
        (".claude-plugin/marketplace.json", json.dumps(catalog)),
        (path + "/skills/deploy/SKILL.md", "Deploy the change.\n"),
    ):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        _ = file.write_text(text)
    return root


def test_ingest_rejects_a_plugin_that_git_does_not_store(tmp_path: Path) -> None:
    """A native case cannot show this, because the repository cannot hold a `.git` directory."""
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["claude"].ingest(claude_market(tmp_path, "vendor/.git/kit"))
    assert outcome.value.code == "UNSAFE_PATH"
    assert "kit" in outcome.value.message


def test_ingest_accepts_the_nearest_name(tmp_path: Path) -> None:
    market = HOSTS["claude"].ingest(claude_market(tmp_path, "vendor/.github/kit"))
    assert [plugin.name for plugin in market.plugins] == ["kit"]


@pytest.mark.parametrize("host", HOSTS)
def test_pkl_and_python_name_the_same_files_of_each_host(host: str) -> None:
    result = pkl_eval(ROOT / "schema/Ir.pkl", "-x", f'hostFiles("{host}", "tools").join(" ")')
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == list(LAYOUTS[host].files("tools"))
