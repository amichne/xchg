"""Which features a run puts in doubt, as a function of what a case proves and what ran."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xchglive.compare import Missing, Unexpected, against_expected
from xchglive.feature import event_feature

if TYPE_CHECKING:
    from xchglive.feature import Feature, Proof
    from xchglive.observation import Observation


def scope_of(proof: Proof, observed: Observation) -> frozenset[Feature]:
    """The features that the difference between the expected and the observed runs compromises.

    A missing hook beside others puts only its event in doubt, because the host did find the file.
    When no hook ran, or one that nobody expects, the host may look for its hooks in another way.
    """
    differences = against_expected(proof.host, proof.expected, observed)
    scope: set[Feature] = set()
    if differences and not observed.runs:
        scope |= proof.places
    for difference in differences:
        match difference:
            case Missing(run=run):
                scope.add(event_feature(run.event))
            case Unexpected(run=run):
                scope |= {event_feature(run.event), *proof.places}
    return frozenset(scope)
