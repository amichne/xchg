"""The one author of `conformance/live/bases.json`: the basis of each live case on each host.

The runtime holds the host record against this table, and it cannot run this package.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from xchg.hostverdict import (
    SCHEMA_VERSION,
    Bases,
    CaseBasis,
    Frame,
    NoFrame,
    frame_of,
    loaded_hooks,
)
from xchg.jsonvalue import Rejected, dumps
from xchglive.recording import read_sides

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xchg.hostrecord import Run
    from xchg.hostverdict import Hook, HookFile, LoadedHook
    from xchg.jsonvalue import Json, JsonObject
    from xchglive.livecase import Case
    from xchglive.recording import Side


def bases_of(cases: Iterable[Case]) -> Bases:
    """Convert each case as `bin/live` does. The order is by host, then by case."""
    table = (_basis(side) for case in cases for side in read_sides(case))
    return Bases(tuple(sorted(table, key=lambda each: (each.host, each.case))))


def _basis(side: Side) -> CaseBasis:
    """The place and the spelling behind a run come from the tree, because the run has neither."""
    host = side.proof.host
    loaded = loaded_hooks(host, side.files)
    hooks = frozenset(_hook_of(run, loaded, side) for run in side.proof.expected.runs)
    match frame_of(host, side.files):
        case NoFrame():
            raise Rejected(
                "UNCLEAR_PROOF", f"{side.case} does not have exactly one plugin of its own"
            )
        case Frame() as frame:
            return CaseBasis(host, side.case, side.basis, frame, hooks)


def _hook_of(run: Run, loaded: Iterable[LoadedHook], side: Side) -> Hook:
    found = {
        each.hook
        for each in loaded
        if each.hook.event is run.event and _passes(each.entries, run.marker)
    }
    if len(found) != 1:
        raise Rejected(
            "UNCLEAR_PROOF",
            f"{side.case}: {len(found)} kinds of hooks in the tree of {side.proof.host} can be "
            f"behind the expected run {run}, so the case does not say what it proves",
        )
    return found.pop()


def _passes(entry: Json, marker: str) -> bool:
    """Whether a command in the entries has the marker as its last word."""
    match entry:
        case str():
            return entry.split()[-1:] == [marker]
        case list():
            return any(_passes(item, marker) for item in entry)
        case dict():
            return any(_passes(item, marker) for item in entry.values())
        case None | bool() | int() | float():
            return False


def document(cases: Iterable[Case]) -> bytes:
    """The bytes of the file."""
    return dumps(
        {
            "schemaVersion": SCHEMA_VERSION,
            "cases": [
                {
                    "host": each.host.value,
                    "case": each.case,
                    "basis": each.basis.text,
                    "frame": {
                        "marketplace": each.frame.marketplace.text,
                        "entry": each.frame.entry.text,
                        "manifest": each.frame.manifest.text,
                        "hooks": each.frame.hooks.text,
                        "files": each.frame.files.text,
                    },
                    "proves": [_hook_json(hook) for hook in sorted(each.proves, key=_order)],
                }
                for each in bases_of(cases).cases
            ],
        }
    )


def _order(hook: Hook) -> tuple[str, list[str], str, tuple[HookFile, ...]]:
    return hook.event, sorted(hook.places), hook.layout.manifest, hook.layout.files


def _hook_json(hook: Hook) -> JsonObject:
    return {
        "event": hook.event.value,
        "places": [place.value for place in sorted(hook.places)],
        "manifest": hook.layout.manifest.value,
        "files": [
            {"place": file.place.value, "state": file.state.value} for file in hook.layout.files
        ],
        "form": hook.form.text,
    }


def check_current(data: bytes, cases: Iterable[Case]) -> None:
    """Reject a file that the generator would write in another way."""
    if data != document(cases):
        raise Rejected(
            "STALE_BASES",
            "conformance/live/bases.json is not the table of the live cases. A case, or the tree "
            "that xchg writes for it, changed, so the older rows of the host record no longer count "
            "for it. If that is intended, run `XCHG_UPDATE_GOLDENS=1 uv run pytest -k golden` and "
            "review the diff",
        )
