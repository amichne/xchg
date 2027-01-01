"""The host features that a live case proves: a closed set, so a typo matches nothing silently."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import TYPE_CHECKING

from xchg.hookbinding import Event
from xchg.jsonvalue import Rejected, texts

if TYPE_CHECKING:
    from xchg.jsonvalue import Json
    from xchglive.observation import LiveHost, Observation


class PlaceFeature(StrEnum):
    """How a host gets from a plugin to its hooks. `proves` in a `case.json` names these.

    A test fails for a feature that no case proves.
    """

    HOOKS_DEFAULT_PLACE = "HOOKS_DEFAULT_PLACE"
    """The host runs the file at its default place when the manifest names none."""
    HOOKS_DEFAULT_PLACE_NAMED = "HOOKS_DEFAULT_PLACE_NAMED"
    """The manifest names the file at a default place, and the host runs it once.

    It proves neither of the plain rules: a host that ignores the manifest, and one that has no
    default place, would both pass.
    """
    HOOKS_DEFAULT_PLACE_REPLACED = "HOOKS_DEFAULT_PLACE_REPLACED"
    """A file that the manifest names keeps the host from the one at the default place."""
    HOOKS_MANIFEST_FILE = "HOOKS_MANIFEST_FILE"
    """The host runs a file that only the manifest leads to."""
    HOOKS_SNAKE_CASE_EVENTS = "HOOKS_SNAKE_CASE_EVENTS"
    """Copilot runs an entry with the event name of its snake_case payloads, as `PreToolUse`."""
    HOOKS_CAMEL_CASE_EVENTS = "HOOKS_CAMEL_CASE_EVENTS"
    """Copilot runs an entry with the event name of its camelCase payloads, as `preToolUse`."""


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


class EventFeature(StrEnum):
    """The host runs hooks for one event. The expected runs of a case tell these."""

    HOOK_EVENT_SESSION_START = "HOOK_EVENT_SESSION_START"
    HOOK_EVENT_PROMPT_SUBMIT = "HOOK_EVENT_PROMPT_SUBMIT"
    HOOK_EVENT_PRE_TOOL = "HOOK_EVENT_PRE_TOOL"
    HOOK_EVENT_STOP = "HOOK_EVENT_STOP"


type Feature = PlaceFeature | EventFeature


def event_feature(event: Event) -> EventFeature:
    match event:
        case Event.SESSION_START:
            return EventFeature.HOOK_EVENT_SESSION_START
        case Event.PROMPT_SUBMIT:
            return EventFeature.HOOK_EVENT_PROMPT_SUBMIT
        case Event.PRE_TOOL:
            return EventFeature.HOOK_EVENT_PRE_TOOL
        case Event.STOP:
            return EventFeature.HOOK_EVENT_STOP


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
