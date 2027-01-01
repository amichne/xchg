"""Which features a run puts in doubt, as a function of what a case proves and what ran."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xchg.hostrecord import event_feature
from xchglive.compare import Missing, Unexpected, against_expected
from xchglive.feature import PlaceKind

if TYPE_CHECKING:
    from xchg.hostrecord import Feature, Observation
    from xchglive.feature import Proof


def scope_of(proof: Proof, observed: Observation) -> frozenset[Feature]:
    """The features that the difference between the expected and the observed runs compromises.

    A missing hook beside others puts its event in doubt, and the spellings of event names that the
    case proves, but no place of a file, because the host did find the file. A run does not tell the
    spelling of the missing entry, so a case that proves two has both in doubt. When no hook ran, or
    one that nobody expects, the host may look for its hooks in another way.
    """
    differences = against_expected(proof.host, proof.expected, observed)
    scope: set[Feature] = set()
    if differences and not observed.runs:
        scope |= proof.places
    for difference in differences:
        match difference:
            case Missing(run=run):
                scope |= {event_feature(run.event), *proof.of_kind(PlaceKind.EVENT_NAME)}
            case Unexpected(run=run):
                scope |= {event_feature(run.event), *proof.places}
    return frozenset(scope)
