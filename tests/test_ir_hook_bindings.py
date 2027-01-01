"""A component can state its hooks itself, and no projection loses them in silence."""

from __future__ import annotations

from dataclasses import fields, replace
from typing import TYPE_CHECKING, override

import pytest
from support import ROOT

from xchg import ir
from xchg.cli import main
from xchg.hookbinding import Command, Payload, Stop
from xchg.hosts import HOSTS
from xchg.hosts.codex import Codex
from xchg.ir import HookBindings, Hooks, Instruction, Kind, LocalSource, Marketplace, Plugin
from xchg.jsonvalue import Rejected, load
from xchg.normal import check

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.paths import Root

CASE = ROOT / "conformance/cases/ir-hook-bindings"
PATH = "hooks/guard.hooks.json"
STOP = Stop(payload=Payload.SNAKE_CASE, command=Command("true", "test"), timeout=None, status=None)
GUARD = HookBindings("guard", PATH, (STOP,))


def test_a_component_states_at_least_one_binding() -> None:
    """Also for a caller that goes around the type, such as `replace`."""
    with pytest.raises(Rejected) as rejection:
        _ = replace(GUARD, bindings=())
    assert rejection.value.code == "EMPTY_HOOKS"
    assert PATH in rejection.value.message


@pytest.mark.parametrize(
    "other",
    [
        HookBindings("other", PATH, (STOP,)),
        GUARD,
        Hooks("other", PATH),
        Instruction("other", PATH),
    ],
    ids=["bindings", "itself", "hooks", "instruction"],
)
def test_no_plugin_has_another_component_at_the_path(other: ir.Component) -> None:
    for components in ((GUARD, other), (other, GUARD)):
        with pytest.raises(Rejected) as rejection:
            _ = Plugin("kit", LocalSource("kit"), components=components)
        assert rejection.value.code == "DUPLICATE_HOOKS"
        assert PATH in rejection.value.message


def test_components_at_two_paths_are_legal_and_only_bindings_have_no_source() -> None:
    other = replace(GUARD, name="other", path="hooks/other.hooks.json")
    hooks = Hooks("native", "hooks/native.json")
    plugin = Plugin("kit", LocalSource("kit"), components=(hooks, GUARD, other))
    assert plugin.of(HookBindings) == (GUARD, other)
    assert plugin.of(Hooks) == plugin.placed == (hooks,)
    assert [field.name for field in fields(HookBindings)] == ["name", "path", "bindings"]


@pytest.mark.parametrize("target", HOSTS)
@pytest.mark.parametrize("origin", HOSTS)
def test_no_projection_writes_the_kind(origin: str, target: str) -> None:
    """Also the one to the origin host, and also when nothing else is in the plugin."""
    document = load((CASE / "market.ir.json").read_bytes(), "market")
    market = replace(ir.decode(document), origin=origin)
    (plugin,) = market.plugins
    alone = replace(market, plugins=(replace(plugin, components=(GUARD,)),))
    for source in (market, alone):
        with pytest.raises(Rejected) as rejection:
            _ = HOSTS[target].project(source, CASE / "input")
        assert rejection.value.code == "UNSUPPORTED_COMPONENT"
        assert Kind.HOOK_BINDINGS.value in rejection.value.message


@pytest.mark.parametrize("target", HOSTS)
def test_a_refused_projection_writes_nothing(target: str, tmp_path: Path) -> None:
    out = tmp_path / "out"
    arguments = ("--ir", str(CASE / "market.ir.json"), "--source", str(CASE / "input"))
    assert main(["project", "--to", target, *arguments, "--out", str(out)]) == 1
    assert list(tmp_path.iterdir()) == []


class Binding(Codex):
    """A host whose ingest states the hooks of a plugin as bindings, as no host does yet."""

    @override
    def ingest(self, root: Root) -> Marketplace:
        market = super().ingest(root)
        plugins = tuple(
            replace(p, components=(*(c for c in p.components if not isinstance(c, Hooks)), GUARD))
            for p in market.plugins
        )
        return replace(market, plugins=plugins)


def test_check_refuses_the_kind_with_the_code_of_the_projection() -> None:
    with pytest.raises(Rejected) as rejection:
        _ = check(Binding(), ROOT / "conformance/cases/codex-basic/input")
    assert rejection.value.code == "UNSUPPORTED_COMPONENT"
