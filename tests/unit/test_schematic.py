"""Look 2 of the drawing: hidden pins, order of blocks, cables, long texts."""

import math
from itertools import pairwise
from pathlib import Path

import pytest
from tests.samples import busy_harness

from ariwire.core import edit
from ariwire.core.colors import WIRE_COLORS
from ariwire.core.drawing import Circle, Drawing, Layer, Polyline, Rect, Text
from ariwire.core.fonts import text_width
from ariwire.core.model import (
    Cable,
    Connection,
    Connector,
    CoreRef,
    DrawingOptions,
    Harness,
    Node,
    PinRef,
    Position,
    Segment,
    Wire,
    WireRef,
)
from ariwire.core.parts import CableType, ConnectorType, Core, Pin
from ariwire.io import project_file
from ariwire.render import layout, styles
from ariwire.render.build import build_drawing
from ariwire.render.schematic import _crossings, _lanes
from ariwire.render.texts import Words

FIXTURES = Path(__file__).parents[1] / "fixtures"


def draw(harness: Harness, **options: object) -> Drawing:
    values = DrawingOptions.model_validate({"look": 2, **options})
    return build_drawing(harness.model_copy(update={"drawing": values}))


def texts(drawing: Drawing) -> list[str]:
    return [shape.text for shape in drawing.shapes if isinstance(shape, Text)]


def test_old_project_keeps_its_look(branched: Harness) -> None:
    assert build_drawing(branched) == layout.build_drawing(branched)
    assert draw(branched) != build_drawing(branched)


def test_unused_pins_are_hidden_and_counted(branched: Harness) -> None:
    everything = texts(draw(branched))
    assert "RTS" in everything
    assert not [text for text in everything if "not used" in text]
    short = texts(draw(branched, hide_unused_pins=True))
    assert short.count("5 more pins are not used") == 1, "X1 uses 4 of 9 pins"
    assert short.count("4 more pins are not used") == 1, "X2 uses 5 of 9 pins"
    assert "ещё контактов не используется: 5" in texts(
        draw(branched, hide_unused_pins=True, language="ru")
    )


def test_connector_with_160_pins_takes_little_room() -> None:
    kind = ConnectorType(part_number="BIG", pins=tuple(Pin(number=str(n)) for n in range(1, 161)))
    harness = Harness(
        name="Big",
        connector_types=(kind,),
        nodes=(Node(id="A"), Node(id="B")),
        segments=(Segment(id="S", start="A", end="B", length_mm=1.0),),
        connectors=(
            Connector(id="X1", type="BIG", node="A"),
            Connector(id="X2", type="BIG", node="B"),
        ),
        wires=tuple(Wire(id=f"L{n}", color="RD", area_mm2=1.0) for n in range(4)),
        connections=tuple(
            Connection(
                id=f"C{n}",
                conductor=WireRef(wire=f"L{n}"),
                start=PinRef(connector="X1", pin=str(n + 1)),
                end=PinRef(connector="X2", pin=str(160 - n)),
            )
            for n in range(4)
        ),
    )
    assert draw(harness).height > 700
    assert draw(harness, hide_unused_pins=True).height < 80


def test_empty_columns_are_left_out(minimal: Harness) -> None:
    kind = minimal.connector_types[0]
    plain = kind.model_copy(update={"pins": (Pin(number="1"), Pin(number="2"))})
    drawing = draw(minimal.model_copy(update={"connector_types": (plain,)}))
    cells = [shape for shape in drawing.shapes if shape.owner == ("connectors", "X1", "1")]
    assert len([shape for shape in cells if isinstance(shape, Rect)]) == 1


def test_connector_without_wires_shows_only_the_note(minimal: Harness) -> None:
    drawing = draw(minimal.model_copy(update={"connections": ()}), hide_unused_pins=True)
    assert texts(drawing).count("2 more pins are not used") == 2


def crossings(drawing: Drawing) -> int:
    """Count the crossings of wires in the crossing zones."""
    paths = {shape.points for shape in drawing.shapes if isinstance(shape, Polyline)}
    slanted = [
        (first, second)
        for path in paths
        for first, second in pairwise(path)
        if first[0] != second[0] and first[1] != second[1]
    ]
    straight = [(path[1], path[2]) for path in paths if len(path) == 4 and path[1][1] == path[2][1]]
    zones: dict[float, list[tuple[float, float]]] = {}
    for first, second in slanted + straight:
        zones.setdefault(first[0], []).append((first[1], second[1]))
    return sum(_crossings(pairs) for pairs in zones.values())


def test_blocks_stand_so_that_fewer_wires_cross(branched: Harness) -> None:
    # Only the crossed pair RXD-TXD is left; the order of the blocks avoids all other crossings.
    assert crossings(draw(branched)) == 1


def test_order_does_not_depend_on_the_order_in_the_file(branched: Harness) -> None:
    first, *others = branched.connectors
    turned = branched.model_copy(update={"connectors": (first, *reversed(others))})
    assert crossings(draw(turned)) == crossings(draw(branched)) == 1
    assert draw(branched) == draw(branched)


def test_crossings_are_counted() -> None:
    assert _crossings([]) == 0
    assert _crossings([(1, 1), (2, 2), (3, 3)]) == 0
    assert _crossings([(1, 3), (2, 2), (3, 1)]) == 3
    assert _crossings([(1, 2), (2, 1), (3, 3)]) == 1


def test_lanes_are_shared_by_pieces_that_do_not_meet() -> None:
    assert _lanes([(0, 10), (20, 30), (5, 25)]) == [0, 0, 1]
    assert _lanes([(0, 10), (10, 20)]) == [0, 1], "they would touch"
    assert _lanes([]) == []


def test_cable_is_one_thing_with_its_type(branched: Harness, shielded: Harness) -> None:
    drawing = draw(branched)
    cable = [shape for shape in drawing.shapes if shape.owner == ("cables", "W1")]
    [name] = [shape for shape in cable if isinstance(shape, Text)]
    [frame] = [shape for shape in cable if isinstance(shape, Polyline)]
    dots = [shape for shape in cable if isinstance(shape, Rect)]
    assert name.text == "W1 · CABLE-4X0.5-SHIELDED"
    assert len(dots) == 3, "one for every core in use"
    top, bottom = frame.points[0][1], frame.points[2][1]
    assert all(top < dot.y < bottom for dot in dots)
    assert frame.stroke.dash, "the cable has a shield"

    wires = [
        shape
        for shape in draw(shielded).shapes
        if isinstance(shape, Polyline) and shape.owner == ("connections", "C3")
    ]
    assert len(wires) == 1, "a shield has no colour of its own"
    assert wires[0].stroke.dash


def test_every_cable_is_named_wherever_it_starts() -> None:
    kind = ConnectorType(part_number="TEST", pins=(Pin(number="1"), Pin(number="2")))
    cable = CableType(part_number="TEST-1", cores=(Core(id="1"),))
    names = ("X1", "X2", "X3", "X4")
    harness = Harness(
        name="Chain",
        connector_types=(kind,),
        cable_types=(cable,),
        nodes=(Node(id="N1"),),
        connectors=tuple(Connector(id=name, type="TEST", node="N1") for name in names),
        cables=tuple(Cable(id=f"W{number}", type="TEST-1") for number in (1, 2, 3)),
        connections=tuple(
            Connection(
                id=f"C{number}",
                conductor=CoreRef(cable=f"W{number}", core="1"),
                start=PinRef(connector=start, pin="2"),
                end=PinRef(connector=end, pin="1"),
            )
            for number, (start, end) in enumerate(pairwise(names), 1)
        ),
    )
    marks = [
        shape.text
        for shape in draw(harness).shapes
        if isinstance(shape, Text) and shape.owner[:1] == ("cables",)
    ]
    assert sorted(marks) == ["W1 · TEST-1", "W2 · TEST-1", "W3 · TEST-1"]


def test_long_texts_are_cut_and_stay_inside(branched: Harness) -> None:
    first, *others = branched.connectors
    long = first.model_copy(update={"label": "Очень длинное название разъёма " * 10})
    kind = branched.connector_types[0]
    pins = (kind.pins[0].model_copy(update={"name": "SIGNAL " * 30}), *kind.pins[1:])
    harness = branched.model_copy(
        update={
            "name": "Name " * 200,
            "connectors": (long, *others),
            "connector_types": (
                kind.model_copy(update={"pins": pins}),
                *branched.connector_types[1:],
            ),
        }
    )
    drawing = draw(harness)
    assert drawing.width < 450
    assert [text for text in texts(drawing) if text.startswith("X1 Очень") and text.endswith("…")]
    for text in drawing.shapes:
        if not isinstance(text, Text) or text.owner[:1] != ("connectors",):
            continue
        boxes = [
            shape
            for shape in drawing.shapes
            if isinstance(shape, Rect)
            and shape.owner == text.owner
            and shape.x < text.x < shape.x + shape.width
            and shape.y < text.y < shape.y + shape.height
        ]
        assert boxes, text
        assert text.x + text_width(text.text, text.size) <= boxes[0].x + boxes[0].width


def test_picture_stands_between_the_header_and_the_contacts() -> None:
    harness = project_file.load(FIXTURES / "projects/pictured.ariwire")
    drawing = draw(harness)
    symbols = [shape for shape in drawing.shapes if shape.layer is Layer.SYMBOL]
    assert {shape.owner for shape in symbols} == {("connectors", "X1")}
    assert len(symbols) == 12
    boxes = [
        shape
        for shape in drawing.shapes
        if isinstance(shape, Rect) and shape.owner == ("connectors", "X1")
    ]
    header, field = boxes
    first = next(shape for shape in drawing.shapes if shape.owner == ("connectors", "X1", "1"))
    assert isinstance(first, Rect)
    assert field.y == header.y + header.height
    assert first.y == pytest.approx(field.y + field.height)
    for circle in symbols:
        if isinstance(circle, Circle):
            assert field.x < circle.x - circle.radius
            assert circle.x + circle.radius < field.x + field.width
            assert field.y < circle.y - circle.radius
            assert circle.y + circle.radius < field.y + field.height


def test_line_break_in_a_name_stays_in_one_line(minimal: Harness) -> None:
    assert "A B" in texts(draw(minimal.model_copy(update={"name": "A\r\nB"})))[0]


def test_every_shape_of_an_object_tells_whose_it_is(branched: Harness) -> None:
    owners = {shape.owner for shape in draw(branched).shapes}
    assert ("connectors", "X1") in owners
    assert ("connectors", "X1", "2") in owners
    assert ("splices", "SP1") in owners
    assert {("connections", item.id) for item in branched.connections} <= owners


def test_busy_harness_fits_a3() -> None:
    drawing = draw(busy_harness(), hide_unused_pins=True)
    scale = min(400 / drawing.width, 277 / drawing.height)  # A3 with margins of 10 mm
    smallest = min(shape.size for shape in drawing.shapes if isinstance(shape, Text))
    assert smallest * scale >= 1.8, f"{drawing.width:.0f} x {drawing.height:.0f}"


def test_unknown_look_is_refused() -> None:
    with pytest.raises(ValueError, match="look"):
        DrawingOptions.model_validate({"look": 3})


# --- steep wires and texts -----------------------------------------------------------------


def tall_harness(position: Position | None = None) -> Harness:
    """Return a harness with wires from one connector to the bottom of the next column."""
    kind = ConnectorType(part_number="T", pins=tuple(Pin(number=str(n)) for n in range(1, 38)))
    ends = [("1", "X2", "1"), ("2", "X3", "1")]
    ends += [(str(n), "X4", str(n + 24)) for n in range(4, 12)]
    connectors = tuple(
        Connector(id=name, type="T", node="A" if name == "X1" else "B")
        for name in ("X1", "X2", "X3", "X4")
    )
    if position is not None:
        connectors = (*connectors[:3], connectors[3].model_copy(update={"position": position}))
    return Harness(
        name="Tall",
        connector_types=(kind,),
        nodes=(Node(id="A"), Node(id="B")),
        segments=(Segment(id="S", start="A", end="B", length_mm=1.0),),
        connectors=connectors,
        wires=tuple(Wire(id=f"L{n}", color="BK", area_mm2=0.5) for n in range(len(ends))),
        connections=tuple(
            Connection(
                id=f"C{n}",
                conductor=WireRef(wire=f"L{n}"),
                start=PinRef(connector="X1", pin=first),
                end=PinRef(connector=other, pin=pin),
            )
            for n, (first, other, pin) in enumerate(ends)
        ),
    )


@pytest.mark.parametrize("position", [None, Position(column=1, y=600.0)])
def test_steep_wires_stay_apart(position: Position | None) -> None:
    paths = {
        shape.owner[1]: shape.points[1:3]
        for shape in draw(tall_harness(position)).shapes
        if isinstance(shape, Polyline) and shape.owner[:1] == ("connections",)
    }
    slanted = [paths[f"C{n}"] for n in range(2, 10)]
    for ((x, y), (right, low)), ((_, below), _) in pairwise(slanted):
        apart = (below - y) * (right - x) / math.hypot(right - x, low - y)
        assert apart > 1.3 * styles.WIRE_OUTLINE, "eight wires would be one black strip"


def test_whole_type_of_a_cable_is_on_the_drawing(branched: Harness) -> None:
    number = "TEST BUS CABLE 2x2x0.22 SHIELDED"
    harness = edit.rename(branched, "cable_types", branched.cable_types[0].part_number, number)
    assert f"W1 · {number}" in texts(draw(harness))


def test_unknown_length_is_not_zero_in_the_first_look(branched: Harness) -> None:
    harness = edit.change(branched, "connections", "C7", extra_length_mm=0.0)
    for look in (1, 2):
        assert not [text for text in texts(draw(harness, look=look)) if " 0 mm" in text]


def test_second_colour_and_roles_are_on_the_drawing(branched: Harness) -> None:
    drawing = draw(branched)
    [wire] = [item.id for item in branched.connections if item.conductor == WireRef(wire="L1")]
    colors = {
        shape.stroke.color
        for shape in drawing.shapes
        if isinstance(shape, Polyline) and shape.owner == ("connections", wire)
    }
    assert {WIRE_COLORS["GN"], WIRE_COLORS["YE"]} <= colors, "GNYE is not a green wire"
    assert {"in", "out", "gnd"} <= set(texts(drawing))
    assert {"вход", "выход", "земля"} <= set(texts(draw(branched, language="ru")))


@pytest.mark.parametrize(
    ("language", "count", "expected"),
    [
        ("en", 1, ("1 more pin is not used", "1 wire · D ≈ 2.4 mm")),
        ("en", 2, ("2 more pins are not used", "2 wires · D ≈ 2.4 mm")),
        ("ru", 1, ("ещё контактов не используется: 1", "проводов: 1 · D ≈ 2.4 мм")),
    ],
)
def test_number_of_one_is_singular(language: str, count: int, expected: tuple[str, str]) -> None:
    words = Words(language)
    assert (words("unused", count), words("bundle", count, "2.4")) == expected
