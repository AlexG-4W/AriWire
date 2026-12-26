"""Layout properties that must hold for any harness."""

from itertools import pairwise

import pytest

from ariwire.core.drawing import Drawing, Polyline, Rect, Text
from ariwire.core.model import Connection, Harness, PinRef, Wire, WireRef
from ariwire.render.layout import build_drawing
from ariwire.render.styles import UNKNOWN_COLOR, wire_colors


def horizontal_overlap(drawing: Drawing) -> bool:
    """Tell whether two different wires lie on top of each other."""
    pieces = {
        (y1, min(x1, x2), max(x1, x2))
        for shape in drawing.shapes
        if isinstance(shape, Polyline)
        for (x1, y1), (x2, y2) in pairwise(shape.points)
        if y1 == y2
    }
    return any(a[0] == b[0] and b[1] < a[2] for a, b in pairwise(sorted(pieces)))


def test_crossed_wires_do_not_overlap(branched: Harness) -> None:
    assert not horizontal_overlap(build_drawing(branched))


def test_wires_on_a_shared_pin_do_not_overlap(minimal: Harness) -> None:
    extra = Connection(
        id="C3",
        conductor=WireRef(wire="L1"),
        start=PinRef(connector="X1", pin="1"),
        end=PinRef(connector="X2", pin="1"),
    )
    harness = minimal.model_copy(
        update={
            "wires": (Wire(id="L1", color="BU", area_mm2=1.0),),
            "connections": (*minimal.connections, extra),
        }
    )
    assert not horizontal_overlap(build_drawing(harness))


@pytest.mark.parametrize("name", ["minimal", "branched"])
def test_everything_is_on_the_sheet(name: str, request: pytest.FixtureRequest) -> None:
    drawing = build_drawing(request.getfixturevalue(name))
    for shape in drawing.shapes:
        match shape:
            case Polyline():
                points = list(shape.points)
            case Rect():
                points = [(shape.x, shape.y), (shape.x + shape.width, shape.y + shape.height)]
            case Text():
                points = [(shape.x, shape.y)]
        assert all(0 <= x <= drawing.width and 0 <= y <= drawing.height for x, y in points)


def test_labels_and_pinout_are_drawn(branched: Harness) -> None:
    texts = {shape.text for shape in build_drawing(branched).shapes if isinstance(shape, Text)}
    assert {"X1 Стенд", "RXD", "in", "W1:1 WH 0.5 mm² 550 mm", "L3 RD 0.75 mm² 450 mm"} <= texts


def test_free_end_shield_and_unknown_area_are_drawn(shielded: Harness) -> None:
    texts = [shape.text for shape in build_drawing(shielded).shapes if isinstance(shape, Text)]
    assert texts.count("free") == 2
    assert "W1:1 WH 500 mm" in texts, "a core without a cross-section"
    assert "W1:shield 210 mm" in texts


def test_free_ends_do_not_share_a_place(shielded: Harness) -> None:
    drawing = build_drawing(shielded)
    free = [shape for shape in drawing.shapes if isinstance(shape, Text) and shape.text == "free"]
    assert len({(shape.x, shape.y) for shape in free}) == 2
    assert not horizontal_overlap(drawing)


def test_empty_harness_is_drawn() -> None:
    assert build_drawing(Harness(name="Empty")).title == "Empty"


def test_wire_colors() -> None:
    assert wire_colors("RD") == ("#d32f2f", None)
    assert wire_colors("GNYE") == ("#2e7d32", "#fdd835")
    assert wire_colors("??") == (UNKNOWN_COLOR, None)


@pytest.mark.parametrize("code", ["GD", "SR"])
def test_gold_and_silver_have_their_own_colors(code: str) -> None:
    base, stripe = wire_colors(code)
    assert base != UNKNOWN_COLOR
    assert stripe is None


def test_every_shape_tells_whose_it_is(branched: Harness) -> None:
    drawing = build_drawing(branched)
    owners = {shape.owner for shape in drawing.shapes}
    assert () not in owners
    assert ("harness",) in owners
    assert {("connectors", item.id) for item in branched.connectors} < owners
    assert {("connections", item.id) for item in branched.connections} < owners
    assert {("splices", "SP1"), ("connectors", "X1", "3")} < owners
