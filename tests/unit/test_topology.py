"""Lengths from nodes and segments."""

import pytest

from ariwire.core import edit
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness, Node, Segment
from ariwire.core.topology import NoRouteError, Routes, connection_length_mm, route_length_mm


def harness(*segments: tuple[str, str, float | None]) -> Harness:
    return Harness(
        name="Test",
        nodes=tuple(Node(id=name) for name in "ABCD"),
        segments=tuple(
            Segment(id=f"S{number}", start=start, end=end, length_mm=length)
            for number, (start, end, length) in enumerate(segments)
        ),
    )


def test_segments_add_up_in_both_directions() -> None:
    line = harness(("A", "B", 100), ("B", "C", 50))
    assert route_length_mm(line, "A", "C") == 150
    assert route_length_mm(line, "C", "A") == 150


def test_same_node_has_zero_length() -> None:
    assert route_length_mm(harness(), "A", "A") == 0


def test_shortest_route_wins() -> None:
    ring = harness(("A", "B", 100), ("B", "C", 100), ("A", "C", 250), ("C", "D", 1))
    assert route_length_mm(ring, "A", "C") == 200


def test_unknown_length_gives_none() -> None:
    assert route_length_mm(harness(("A", "B", 100), ("B", "C", None)), "A", "C") is None


def test_way_around_is_not_used_while_a_shorter_one_may_exist() -> None:
    # The unmeasured segment may be shorter than 140 mm.
    ring = harness(("A", "B", None), ("A", "C", 70), ("C", "B", 70))
    assert route_length_mm(ring, "A", "B") is None
    assert Routes(ring).segments("A", "B") == ("S0",)
    assert route_length_mm(ring, "A", "C") == 70, "no way over an unknown one is shorter"
    longer = harness(("A", "B", None), ("B", "D", 200), ("A", "C", 70), ("C", "D", 70))
    assert route_length_mm(longer, "A", "D") == 140, "it is shorter than a part of the other way"


def test_length_with_an_extra_has_no_tail_of_rounding(branched: Harness) -> None:
    changed = edit.change(branched, "segments", "S1", length_mm=1000.1)
    changed = edit.change(changed, "connections", "C3", extra_length_mm=0.2)
    index = HarnessIndex(changed)
    [core] = [item for item in changed.connections if item.id == "C3"]
    assert str(connection_length_mm(index, core)) == "1000.3"


def test_no_route() -> None:
    with pytest.raises(NoRouteError, match="A and node D"):
        route_length_mm(harness(("A", "B", 100)), "A", "D")


def test_length_to_a_free_end_and_of_a_shield(shielded: Harness) -> None:
    index = HarnessIndex(shielded)
    lengths = {item.id: connection_length_mm(index, item) for item in shielded.connections}
    # The free ends of C3 and C4 are at the branch node N2, 200 mm from X1.
    assert lengths == {"C1": 500, "C2": 500, "C3": 210, "C4": 200}


def test_connection_lengths(branched: Harness) -> None:
    index = HarnessIndex(branched)
    lengths = {item.id: connection_length_mm(index, item) for item in branched.connections}
    # C6 has 30 mm extra, C7 joins two contacts of one connector and has only extra length.
    expected = {"C1": 550, "C2": 550, "C3": 300, "C4": 250, "C5": 120, "C6": 450, "C7": 40}
    assert lengths == expected


@pytest.mark.parametrize("length", [100.0, None, 0.1])
def test_equal_ways_around_a_ring_are_chosen_the_same_way(length: float | None) -> None:
    ring = harness(*((start, end, length) for start, end in ("AB", "BC", "CD", "DA")))
    fresh = {
        frozenset((start, end)): set(Routes(ring).segments(start, end))
        for start in "ABCD"
        for end in "ABCD"
        if start != end
    }
    assert fresh[frozenset("AC")] == {"S0", "S1"}, "the earlier segments"
    for first in "ABCD":
        routes = Routes(ring)
        routes.length_mm(first, first)  # the search from this node is cached
        for start, end in ("AC", "CA", "BD", "DB"):
            assert set(routes.segments(start, end)) == fresh[frozenset((start, end))]


def test_lengths_add_up_without_errors_of_rounding() -> None:
    line = harness(("A", "B", 0.1), ("B", "C", 0.2), ("C", "D", 0.3))
    assert route_length_mm(line, "A", "D") == route_length_mm(line, "D", "A") == 0.6
