"""The view of nodes and segments."""

import re
from itertools import combinations

import pytest

from ariwire.core.bundles import FORMULA
from ariwire.core.drawing import Circle, Drawing, Layer, Polyline, Rect, Text
from ariwire.core.fonts import text_width
from ariwire.core.model import (
    Connection,
    Connector,
    DrawingOptions,
    Harness,
    Node,
    Segment,
    Splice,
    SpliceRef,
    Wire,
    WireRef,
)
from ariwire.core.parts import ConnectorType, Pin
from ariwire.render.build import build_drawing


def draw(harness: Harness, language: str = "en") -> Drawing:
    values = {"look": 2, "view": "topology", "language": language}
    options = DrawingOptions.model_validate(values)
    return build_drawing(harness.model_copy(update={"drawing": options}))


def tree(*segments: str, connectors: str = "") -> Harness:
    """Build a harness from pairs of nodes; every node in ``connectors`` has a connector."""
    kind = ConnectorType(part_number="TEST", pins=(Pin(number="1"),))
    nodes = sorted(set("".join(segments)) | set(connectors))
    return Harness(
        name="Tree",
        connector_types=(kind,),
        nodes=tuple(Node(id=name) for name in nodes),
        segments=tuple(
            Segment(id=pair, start=pair[0], end=pair[1], length_mm=100.0) for pair in segments
        ),
        connectors=tuple(
            Connector(id=f"X{name}", type="TEST", node=name, label="Long label")
            for name in connectors
        ),
    )


def labelled(harness: Harness) -> Harness:
    nodes = tuple(
        item.model_copy(update={"label": "A long name of the place"}) for item in harness.nodes
    )
    return harness.model_copy(update={"nodes": nodes})


def texts(drawing: Drawing) -> list[str]:
    return [shape.text for shape in drawing.shapes if isinstance(shape, Text)]


def nodes(drawing: Drawing) -> dict[str, tuple[float, float]]:
    return {
        shape.owner[1]: (shape.x, shape.y) for shape in drawing.shapes if isinstance(shape, Circle)
    }


def test_lengths_wires_and_the_formula_are_shown(branched: Harness) -> None:
    found = texts(draw(branched))
    assert "Topology · not to scale" in found
    assert "S1 · 300 mm" in found
    assert any(text.startswith("4 wires · D ≈ ") for text in found)
    assert any(FORMULA in text for text in found)
    assert "W1, L3" in found, "the content of S1"
    assert "Топология · не в масштабе" in texts(draw(branched, "ru"))


def test_given_diameter_is_told(branched: Harness) -> None:
    assert not any("as it is" in text for text in texts(draw(branched)))
    wires = tuple(item.model_copy(update={"outer_diameter_mm": 2.0}) for item in branched.wires)
    measured = branched.model_copy(update={"wires": wires})
    assert any(f"{FORMULA}; a given diameter d is used" in text for text in texts(draw(measured)))
    assert any("заданный диаметр d" in text for text in texts(draw(measured, "ru")))


def test_unknown_length_and_unknown_area(shielded: Harness) -> None:
    segments = (shielded.segments[0].model_copy(update={"length_mm": None}), shielded.segments[1])
    found = texts(draw(shielded.model_copy(update={"segments": segments})))
    assert "S1 · ? mm" in found
    assert any("D ≈ >" in text for text in found)


def test_longest_way_is_straight() -> None:
    places = nodes(draw(tree("AB", "BC", "CD", "DE", "CF", "CG", "BH")))
    heights = {places[name][1] for name in "ABCDE"}
    assert len(heights) == 1
    [main] = heights
    others = [places[name][1] for name in "FGH"]
    assert min(others) < main < max(others), "branches go to both sides"
    order = [places[name][0] for name in "ABCDE"]
    assert order in (sorted(order), sorted(order, reverse=True))


def box(shape: Text | Rect) -> tuple[float, float, float, float]:
    if isinstance(shape, Rect):
        return shape.x, shape.y, shape.x + shape.width, shape.y + shape.height
    right = shape.x + text_width(shape.text, shape.size)
    return shape.x, shape.y - shape.size * 0.75, right, shape.y


@pytest.mark.parametrize(
    "harness",
    [
        tree("AB", connectors="AB"),
        tree("AB", "BC", "BD", "BE", "BF", connectors="ABCDEF"),
        tree("AB", "BC", "CD", "DE", "CF", "FG", "FH", "CI", "BJ", "JK", connectors="ACDEFGHIK"),
        tree("AB", "CD", connectors="ABCDE"),
        tree(connectors="A"),
        tree("AB", "BC", "CD", "DE", "EF", "FA", connectors="ABCDEF"),
        tree("AB", "BA", "AA", "BB", "BC", connectors="ABC"),
        tree("AB", "BC", "CD", "DA", "AC", "BD"),
        labelled(tree("AB", "BC", "BD")),
    ],
    ids=["line", "star", "tree", "apart", "alone", "ring", "parallel", "mesh", "long names"],
)
def test_nothing_lies_on_anything_else(harness: Harness) -> None:
    drawing = draw(harness)
    circles = [shape for shape in drawing.shapes if isinstance(shape, Circle)]
    assert {shape.owner[1] for shape in circles} == {node.id for node in harness.nodes}
    assert len({(shape.x, shape.y) for shape in circles}) == len(circles)
    shapes = [shape for shape in drawing.shapes if isinstance(shape, Text)]
    for first, second in combinations(shapes, 2):
        a, b = box(first), box(second)
        apart = a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
        assert apart, (first.text, second.text)
    for shape in shapes:
        left, top, right, bottom = box(shape)
        assert 0 < left < right < drawing.width, shape.text
        assert 0 < top < bottom < drawing.height, shape.text
    boxes = [
        shape
        for shape in drawing.shapes
        if isinstance(shape, Rect) and shape.owner[:1] == ("connectors",)
    ]
    lines = [
        shape
        for shape in drawing.shapes
        if isinstance(shape, Polyline) and shape.owner[:1] == ("segments",)
    ]
    for frame in boxes:
        left, top, right, bottom = box(frame)
        for line in lines:
            for (x1, y1), (x2, y2) in zip(line.points, line.points[1:], strict=False):
                outside = (
                    max(x1, x2) <= left
                    or min(x1, x2) >= right
                    or max(y1, y2) <= top
                    or min(y1, y2) >= bottom
                )
                assert outside, (frame, line)
        assert 0 < left < right < drawing.width
        assert 0 < top < bottom < drawing.height


def test_ring_is_cut_open_and_names_the_node_where_it_closes() -> None:
    drawing = draw(tree("AB", "BC", "CA", connectors="A"))
    [closing] = [
        shape
        for shape in drawing.shapes
        if isinstance(shape, Polyline) and shape.stroke.dash and shape.owner[0] == "segments"
    ]
    [copy] = [shape for shape in drawing.shapes if isinstance(shape, Circle) and shape.stroke.dash]
    [name] = [text for text in texts(drawing) if text.startswith("→")]
    assert closing.points[-1] == (copy.x, copy.y), "it leads to the copy of the node"
    assert closing.points[0] in [
        (shape.x, shape.y)
        for shape in drawing.shapes
        if isinstance(shape, Circle) and shape is not copy
    ]
    ends = set(closing.owner[1])
    assert {copy.owner[1]} < ends
    assert name == f"→ {copy.owner[1]}"
    assert len([text for text in texts(drawing) if text.endswith("· 100 mm")]) == 3


def test_segment_from_a_node_to_itself_and_an_empty_harness() -> None:
    assert "AA · 100 mm" in texts(draw(tree("AA")))
    assert draw(Harness(name="Empty")).width > 0


def test_every_node_and_the_revision_are_named(branched: Harness) -> None:
    found = texts(draw(branched))
    assert {"N1", "N3", "N4"} <= {text.split()[0] for text in found if text}
    assert "AW-0001 · Тестовый жгут RS-232 · rev. A" in found


def test_long_list_of_wires_is_shown_whole() -> None:
    ends = (SpliceRef(splice="SP1"), SpliceRef(splice="SP2"))
    numbers = range(1, 31)
    harness = tree("AB").model_copy(
        update={
            "splices": (Splice(id="SP1", node="A"), Splice(id="SP2", node="B")),
            "wires": tuple(Wire(id=f"L{number}") for number in numbers),
            "connections": tuple(
                Connection(
                    id=f"C{number}",
                    conductor=WireRef(wire=f"L{number}"),
                    start=ends[0],
                    end=ends[1],
                )
                for number in numbers
            ),
        }
    )
    found = " ".join(texts(draw(harness)))
    for number in numbers:
        assert re.search(rf"\bL{number}\b", found), number
    assert "…" not in found


def test_dimensions_have_their_own_layer(branched: Harness) -> None:
    shapes = [shape for shape in draw(branched).shapes if shape.layer is Layer.DIMENSION]
    assert len(shapes) > 10
