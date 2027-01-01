"""What a live case proves on a host, and which difference puts each of it in doubt."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xchg.hostrecord import PlaceFeature
from xchg.jsonvalue import Rejected, texts

if TYPE_CHECKING:
    from xchg.hostrecord import LiveHost, Observation
    from xchg.jsonvalue import Json


class PlaceKind(Enum):
    """Which step to a hook a place feature is about, and so which difference puts it in doubt."""

    FILE = "FILE"
    """How the host finds the hook file. A host that ran one hook of the file did find it."""
    EVENT_NAME = "EVENT_NAME"
    """How the host reads the name of one entry, so it can lose one hook and run the others."""


def kind_of(place: PlaceFeature) -> PlaceKind:
    match place:
        case (
            PlaceFeature.HOOKS_DEFAULT_PLACE
            | PlaceFeature.HOOKS_DEFAULT_PLACE_NAMED
            | PlaceFeature.HOOKS_DEFAULT_PLACE_REPLACED
            | PlaceFeature.HOOKS_MANIFEST_FILE
        ):
            return PlaceKind.FILE
        case PlaceFeature.HOOKS_SNAKE_CASE_EVENTS | PlaceFeature.HOOKS_CAMEL_CASE_EVENTS:
            return PlaceKind.EVENT_NAME


def read_places(value: Json, where: str) -> frozenset[PlaceFeature]:
    """The features that a case lists for one host: at least one, and each once."""
    names = texts(value, where)
    if not names:
        raise Rejected("NO_FEATURE", f"{where} names no feature, so the case proves nothing there")
    unknown = sorted(set(names) - set(PlaceFeature))
    if unknown:
        choices = ", ".join(PlaceFeature)
        raise Rejected("UNKNOWN_FEATURE", f"{where} has {unknown[0]!r}, not one of {choices}")
    places = frozenset(map(PlaceFeature, names))
    if len(places) != len(names):
        raise Rejected("REPEATED_FEATURE", f"{where} names a feature twice")
    return places


@dataclass(frozen=True, slots=True)
class Proof:
    """What a case proves on one of its hosts when the host runs the expected hooks."""

    host: LiveHost
    places: frozenset[PlaceFeature]
    """Never empty in a case that was read."""
    expected: Observation
    """Never empty in a case that was read."""

    def of_kind(self, kind: PlaceKind) -> frozenset[PlaceFeature]:
        return frozenset(place for place in self.places if kind_of(place) is kind)
