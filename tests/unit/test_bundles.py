"""What runs through a segment and how thick it is."""

import math

import pytest

from ariwire.core.bundles import bundles, is_measured, wire_diameter_mm
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness


def test_every_segment_knows_its_wires(branched: Harness) -> None:
    found = {bundle.segment.id: bundle for bundle in bundles(HarnessIndex(branched))}
    assert found["S1"].connections == ("C1", "C2", "C3", "C6")
    assert found["S1"].names == ("W1", "L3")
    assert found["S2"].names == ("W1", "L1")
    assert found["S3"].names == ("L2", "L3")
    assert all(bundle.is_complete for bundle in found.values())


def test_cable_counts_as_a_whole(minimal: Harness) -> None:
    one = minimal.model_copy(update={"connections": minimal.connections[:1]})
    [bundle] = bundles(HarnessIndex(one))
    wire = 1.3 * math.sqrt(0.5) + 0.7
    assert bundle.diameter_mm == pytest.approx(1.2 * math.sqrt(2 * wire**2))


def test_one_wire_is_as_thick_as_itself(branched: Harness) -> None:
    only = tuple(item for item in branched.connections if item.id == "C5")
    found = bundles(HarnessIndex(branched.model_copy(update={"connections": only})))
    assert found[2].diameter_mm == pytest.approx(wire_diameter_mm(0.75))
    assert found[0].connections == ()
    assert found[0].diameter_mm == 0


def test_unknown_area_makes_the_estimate_incomplete(shielded: Harness) -> None:
    [first, _] = bundles(HarnessIndex(shielded))
    assert not first.is_complete
    assert first.diameter_mm > 0
    assert first.names == ("W1",)
    assert len(first.connections) == 4, "the shield and the free core end in the branch"


def test_given_diameter_is_better_than_an_estimate(minimal: Harness, branched: Harness) -> None:
    assert not is_measured(minimal)
    [cable] = minimal.cable_types
    thick = cable.model_copy(update={"outer_diameter_mm": 7.2})
    [bundle] = bundles(HarnessIndex(minimal.model_copy(update={"cable_types": (thick,)})))
    assert bundle.diameter_mm == pytest.approx(7.2), "the cable is one thing, not its cores"
    assert is_measured(minimal.model_copy(update={"cable_types": (thick,)}))

    wires = tuple(
        item.model_copy(update={"outer_diameter_mm": 4.0, "area_mm2": None})
        if item.id == "L2"
        else item
        for item in branched.wires
    )
    harness = branched.model_copy(update={"wires": wires})
    third = bundles(HarnessIndex(harness))[2]
    assert third.names == ("L2", "L3")
    other = wire_diameter_mm(0.75)
    assert third.diameter_mm == pytest.approx(1.2 * math.hypot(4.0, other))
    assert third.is_complete, "the diameter is given, so nobody needs the cross-section"
    assert is_measured(harness)


def test_diameter_of_a_type_that_is_not_used_does_not_count(minimal: Harness) -> None:
    [cable] = minimal.cable_types
    spare = cable.model_copy(update={"part_number": "TEST-SPARE", "outer_diameter_mm": 9.0})
    assert not is_measured(minimal.model_copy(update={"cable_types": (cable, spare)}))
