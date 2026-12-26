"""Blocks stand where the user has put them."""

from itertools import pairwise

import pytest

from ariwire.core import assemble
from ariwire.core.base import DataError
from ariwire.core.drawing import Polyline
from ariwire.core.edit import change_drawing, get
from ariwire.core.model import Harness, Position
from ariwire.core.topology import route_length_mm
from ariwire.core.validation import has_errors, validate
from ariwire.render.arrange import moved
from ariwire.render.build import build_drawing
from ariwire.render.schematic import ROW, TOP, Place, places


@pytest.fixture
def new(branched: Harness) -> Harness:
    return change_drawing(branched, look=2)


def move(harness: Harness, name: str, dx: float, dy: float) -> Harness:
    return assemble.set_positions(harness, moved(harness, name, dx, dy))


def test_nothing_jumps_when_a_block_is_touched(new: Harness) -> None:
    before, after = places(new), places(move(new, "X3", 0, 0))
    assert after.keys() == before.keys()
    for name, place in before.items():
        assert after[name].column == place.column
        assert after[name].y == pytest.approx(place.y, abs=0.1)
        assert after[name].x == pytest.approx(place.x, abs=0.1)


def test_block_moves_down_and_the_others_stay(new: Harness) -> None:
    before, after = places(new), places(move(new, "X3", 0, 40))
    assert after["X3"].y == pytest.approx(before["X3"].y + 40, abs=0.1)
    assert after["X1"] == before["X1"]
    assert after["X2"].y == pytest.approx(before["X2"].y, abs=0.1)


def test_block_over_a_column_goes_into_it(new: Harness) -> None:
    before = places(new)
    assert before["X1"].column == 0
    assert before["X3"].column == 1
    back = -(before["X3"].x - before["X1"].x)
    after = places(move(new, "X3", back, 0))
    assert after["X3"].column == 0
    assert after["X3"].x == after["X1"].x
    assert after["X3"].y >= after["X1"].y + after["X1"].height


@pytest.mark.parametrize(
    ("target", "columns"),
    [
        ("before", {"X3": 0, "X1": 1, "X2": 2, "SP1": 2}),
        ("between", {"X1": 0, "X3": 1, "X2": 2, "SP1": 2}),
        ("after", {"X1": 0, "X2": 1, "SP1": 1, "X3": 2}),
    ],
)
def test_block_between_columns_gets_its_own(
    new: Harness, target: str, columns: dict[str, int]
) -> None:
    now = places(new)
    first, block = now["X1"], now["X3"]
    middle = block.x + block.width / 2
    second = min(place.x for place in now.values() if place.column == 1)
    right = max(place.x + place.width for place in now.values())
    x = {
        "before": first.x - 30,
        "between": (first.x + first.width + second) / 2,
        "after": right + 60,
    }[target]
    after = places(move(new, "X3", x - middle, 0))
    assert {name: place.column for name, place in after.items()} == columns


def overlapping(found: dict[str, Place]) -> list[tuple[str, str]]:
    return [
        (one, two)
        for one, a in found.items()
        for two, b in found.items()
        if one < two and a.column == b.column and a.y < b.y + b.height and b.y < a.y + a.height
    ]


def test_blocks_give_way_to_each_other(new: Harness) -> None:
    now = places(new)
    changed = move(new, "X3", 0, now["X2"].y - now["X3"].y + 1)
    assert overlapping(places(changed)) == []


def test_wire_over_a_column_has_its_own_row(new: Harness) -> None:
    positions = {
        name: Position(column=column, y=0) for name, column in (("X1", 0), ("X2", 1), ("X3", 2))
    }
    harness = assemble.set_positions(new, positions)
    found = places(harness)
    drawing = build_drawing(harness)
    wire = next(
        shape
        for shape in drawing.shapes
        if isinstance(shape, Polyline) and shape.owner == ("connections", "C6")
    )
    block = found["X2"]
    top, bottom = TOP + block.y, TOP + block.y + block.height
    passed = [
        (y1, y2)
        for (x1, y1), (x2, y2) in pairwise(wire.points)
        if x1 < block.x + block.width and x2 > block.x
    ]
    assert passed
    for y1, y2 in passed:
        assert y1 == y2, "it goes straight past the block"
        assert not top < y1 < bottom


def test_new_connector_stands_next_to_its_neighbour(new: Harness) -> None:
    placed = move(new, "X1", 0, 60)
    harness, name = assemble.add_connector(placed, new.connector_types[0])
    start, end = (assemble.all_ends(harness)[text] for text in ("X1.1", f"{name}.1"))
    harness, _ = assemble.connect(harness, start, end)
    found = places(harness)
    assert found[name].column == found["X1"].column + 1
    assert abs(found[name].y - found["X1"].y) < 10 * ROW
    assert overlapping(found) == []


def test_automatic_order_forgets_the_places(new: Harness) -> None:
    assert assemble.set_positions(move(new, "X3", 0, 40), {}) == new


# --- topology ------------------------------------------------------------------------------


def test_connector_moves_to_another_node(branched: Harness) -> None:
    changed = assemble.move_to_node(branched, "X3", "N1")
    assert get(changed, "connectors", "X3").node == "N1"
    assert get(assemble.move_to_node(branched, "SP1", "N3"), "splices", "SP1").node == "N3"
    with pytest.raises(DataError, match="no node N9"):
        assemble.move_to_node(branched, "X3", "N9")


def test_nodes_are_joined_once(branched: Harness) -> None:
    changed, name = assemble.join_nodes(branched, "N1", "N3")
    assert get(changed, "segments", name).length_mm is None
    with pytest.raises(DataError, match="already joined by S1"):
        assemble.join_nodes(branched, "N2", "N1")
    with pytest.raises(DataError, match="N1 is only one"):
        assemble.join_nodes(branched, "N1", "N1")


def test_split_segment_keeps_the_length(branched: Harness) -> None:
    before = route_length_mm(branched, "N1", "N3")
    changed, node = assemble.split_segment(branched, "S1")
    assert route_length_mm(changed, "N1", "N3") == before
    assert len(changed.segments) == len(branched.segments) + 1
    assert not has_errors(validate(changed))
    assert {node} < {changed.segments[0].end, changed.segments[1].start, "other"}
    unknown = branched.model_copy(
        update={
            "segments": tuple(
                item.model_copy(update={"length_mm": None}) for item in branched.segments
            )
        }
    )
    changed, _ = assemble.split_segment(unknown, "S1")
    assert [item.length_mm for item in changed.segments] == [None] * 4
