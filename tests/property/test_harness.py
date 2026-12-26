"""Properties that hold for any harness. A failure found here gets a regular test of its own."""

from collections import Counter
from itertools import combinations, pairwise
from random import Random
from xml.etree import ElementTree as ET

from hypothesis import given
from hypothesis import strategies as st
from tests.strategies import damaged_harnesses, harnesses

from ariwire.builtin.svg import FORBIDDEN, to_svg
from ariwire.core import edit
from ariwire.core.drawing import Drawing, Point, Polyline, Rect, Text
from ariwire.core.fonts import one_line
from ariwire.core.fonts import text_width as exact_width
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness
from ariwire.core.topology import connection_length_mm, route_length_mm
from ariwire.core.validation import has_errors, validate
from ariwire.io import project_file
from ariwire.render.build import build_drawing
from ariwire.render.styles import text_width

Box = tuple[float, float, float, float]
SMALL = 1e-6


@given(harness=damaged_harnesses())
def test_saved_project_reads_back_the_same(harness: Harness) -> None:
    assert project_file.loads(project_file.dumps(harness)) == harness


@given(harness=damaged_harnesses())
def test_any_harness_is_checked_and_a_good_one_is_drawn(harness: Harness) -> None:
    if not has_errors(validate(harness)):
        build_drawing(harness)


@given(harness=harnesses())
def test_generated_harness_is_good(harness: Harness) -> None:
    assert not has_errors(validate(harness))


def text_box(text: Text, look: int) -> Box:
    # The two looks estimate the width of a text differently; look 2 uses the exact width.
    width = (text_width if look == 1 else exact_width)(text.text, text.size)
    return text.x, text.y - text.size * 0.75, text.x + width, text.y


def overlap(first: Box, second: Box) -> bool:
    return (
        first[0] < second[2] - SMALL
        and second[0] < first[2] - SMALL
        and first[1] < second[3] - SMALL
        and second[1] < first[3] - SMALL
    )


@given(harness=harnesses())
def test_everything_is_on_the_sheet(harness: Harness) -> None:
    drawing = build_drawing(harness)
    for shape in drawing.shapes:
        match shape:
            case Polyline():
                points = list(shape.points)
            case Rect():
                points = [(shape.x, shape.y), (shape.x + shape.width, shape.y + shape.height)]
            case Text():
                left, top, right, bottom = text_box(shape, harness.drawing.look)
                points = [(left, top), (right, bottom)]
        for x, y in points:
            assert -SMALL <= x <= drawing.width + SMALL, shape
            assert -SMALL <= y <= drawing.height + SMALL, shape


def straight_parts(drawing: Drawing) -> list[tuple[int, Point, Point]]:
    """Return the horizontal and vertical parts of the wires, each with the number of its wire."""
    paths = list(
        dict.fromkeys(
            shape.points
            for shape in drawing.shapes
            if isinstance(shape, Polyline) and shape.owner[:1] != ("cables",)
        )
    )
    return [
        (number, min(first, second), max(first, second))
        for number, path in enumerate(paths)
        for first, second in pairwise(path)
        if first != second and (first[0] == second[0] or first[1] == second[1])
    ]


def schematic(harness: Harness, **options: object) -> Harness:
    drawing = harness.drawing.model_copy(update={"view": "schematic", **options})
    return harness.model_copy(update={"drawing": drawing})


@given(harness=harnesses())
def test_wires_do_not_lie_on_each_other(harness: Harness) -> None:
    drawing = build_drawing(schematic(harness))
    connections = len(harness.connections)
    paths = {
        shape.points
        for shape in drawing.shapes
        if isinstance(shape, Polyline) and shape.owner[:1] != ("cables",)
    }
    assert len(paths) == connections
    for (one, a1, a2), (two, b1, b2) in combinations(straight_parts(drawing), 2):
        for along, across in ((0, 1), (1, 0)):
            if one != two and a1[across] == a2[across] == b1[across] == b2[across]:
                assert min(a2[along], b2[along]) <= max(a1[along], b1[along]) + SMALL


@given(harness=harnesses())
def test_texts_do_not_cover_each_other(harness: Harness) -> None:
    texts = [shape for shape in build_drawing(harness).shapes if isinstance(shape, Text)]
    look = harness.drawing.look
    for first, second in combinations(texts, 2):
        assert not overlap(text_box(first, look), text_box(second, look)), (first, second)


def crosses(box: Box, first: Point, second: Point) -> bool:
    """Tell whether a line segment passes through the inside of a box."""
    enter, leave = 0.0, 1.0
    for axis in (0, 1):
        low, high = box[axis] + SMALL, box[axis + 2] - SMALL
        start, step = first[axis], second[axis] - first[axis]
        if abs(step) < SMALL:
            if not low < start < high:
                return False
            continue
        times = sorted(((low - start) / step, (high - start) / step))
        enter, leave = max(enter, times[0]), min(leave, times[1])
    return enter < leave


@given(harness=harnesses())
def test_wires_do_not_go_through_labels(harness: Harness) -> None:
    drawing = build_drawing(schematic(harness, look=2))
    wires = [
        shape
        for shape in drawing.shapes
        if isinstance(shape, Polyline) and shape.owner[0] == "connections"
    ]
    for text in drawing.shapes:
        if isinstance(text, Text) and text.owner[:1] in {("connections",), ("cables",)}:
            box = text_box(text, look=2)
            for wire in wires:
                for first, second in pairwise(wire.points):
                    assert not crosses(box, first, second), (text, wire)


@given(harness=harnesses(), data=st.data())
def test_route_length_does_not_depend_on_direction(harness: Harness, data: st.DataObject) -> None:
    nodes = st.sampled_from([node.id for node in harness.nodes])
    start, end = data.draw(nodes), data.draw(nodes)
    there, back = route_length_mm(harness, start, end), route_length_mm(harness, end, start)
    assert (there is None) == (back is None)
    if there is not None and back is not None:
        assert abs(there - back) < SMALL


@given(harness=harnesses())
def test_svg_is_xml_with_every_identifier(harness: Harness) -> None:
    root = ET.fromstring(to_svg(build_drawing(harness)))  # noqa: S314 (XML written by this test)
    texts = "\n".join(item.text or "" for item in root.iter())
    names = [connector.id for connector in harness.connectors]
    names += [splice.id for splice in harness.splices]
    index = HarnessIndex(harness)
    if harness.drawing.look == 1 or harness.drawing.view == "schematic":
        names += [index.conductor(item.conductor).label for item in harness.connections]
    for name in names:
        if harness.drawing.look == 2:
            # Look 2 keeps names on one line and translates the word "shield".
            name = one_line(name).removesuffix("shield")  # noqa: PLW2901 (clearer than a new name)
        # An XML parser returns every kind of line break as a line feed.
        lines = FORBIDDEN.sub("\ufffd", name).replace("\r\n", "\n").replace("\r", "\n")
        assert lines in texts


@given(harness=harnesses(), seed=st.integers(0, 1000))
def test_order_of_connections_does_not_matter(harness: Harness, seed: int) -> None:
    connections = list(harness.connections)
    Random(seed).shuffle(connections)  # noqa: S311 (not for security)
    shuffled = harness.model_copy(update={"connections": tuple(connections)})
    assert {
        item.id: connection_length_mm(HarnessIndex(harness), item) for item in harness.connections
    } == {item.id: connection_length_mm(HarnessIndex(shuffled), item) for item in connections}
    assert Counter(validate(harness)) == Counter(validate(shuffled))


def names_of(harness: Harness) -> list[tuple[edit.Kind, str]]:
    return [
        (kind, edit.id_of(kind, item)) for kind in edit.KINDS for item in edit.items(harness, kind)
    ]


@given(harness=harnesses(), data=st.data())
def test_rename_loses_nothing(harness: Harness, data: st.DataObject) -> None:
    kind, old = data.draw(st.sampled_from(names_of(harness)))
    renamed = edit.rename(harness, kind, old, "Новое имя")
    assert Counter(issue.code for issue in validate(renamed)) == Counter(
        issue.code for issue in validate(harness)
    )
    assert edit.rename(renamed, kind, "Новое имя", old) == harness


@given(harness=harnesses(), data=st.data())
def test_removing_everything_leaves_no_broken_references(
    harness: Harness, data: st.DataObject
) -> None:
    while names := names_of(harness):
        kind, name = data.draw(st.sampled_from(names))
        expected = Counter(names) - Counter([(kind, name), *edit.dependents(harness, kind, name)])
        harness = edit.remove(harness, kind, name)
        assert Counter(names_of(harness)) == expected
        assert "unknown-reference" not in {issue.code for issue in validate(harness)}
