"""Visio stencils become connector types. All files are made by tools/make_test_stencil.py."""

import io
import math
import struct
import time
from collections.abc import Callable, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from defusedxml.ElementTree import fromstring
from PIL import Image as Pixels
from tests.image_parts import with_chunk
from tests.photos import corner_colors
from tools.make_test_stencil import (
    JPEG,
    MM,
    Master,
    Row,
    Shape,
    box,
    data,
    fixtures,
    lines,
    packed,
    parts_of,
    photo,
    photos_of,
    place,
    png,
    row,
    stencil,
)

from ariwire.builtin import visio
from ariwire.builtin.visio import StencilInspector, StencilSource, package, symbol
from ariwire.builtin.visio.sheet import Styles
from ariwire.core import archive, raster
from ariwire.core.base import DataError
from ariwire.core.drawing import turned
from ariwire.core.fonts import text_width
from ariwire.core.parts import ConnectorType, ForeignLibrary
from ariwire.core.picture import (
    Picture,
    PictureArc,
    PictureCircle,
    PictureImage,
    PictureLine,
    PicturePoint,
    PictureText,
)

STENCILS = Path(__file__).parents[1] / "fixtures/stencils"
HALF_PEN = 0.127  # half of a line width of 0.01 inches: a picture begins this far outside
PLAIN = {"NoFill": 1}
Point = tuple[float, float]


def read(path: Path) -> tuple[ForeignLibrary, list[str]]:
    library, issues = StencilSource().read(path)
    return library, [issue.message for issue in issues]


def one(path: Path, *shapes: Shape, page: dict[str, str | float] | None = None) -> ConnectorType:
    """Read a stencil with one master made of these shapes."""
    path.write_bytes(stencil([Master("M", shapes, page or {})]))
    [connector] = read(path)[0].connectors
    return connector


def picture(path: Path, *shapes: Shape) -> Picture:
    found = one(path, *shapes).picture
    assert found is not None
    return found


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "a.vssx"


@pytest.fixture(scope="module")
def geometry() -> dict[str, ConnectorType]:
    library, _ = StencilSource().read(STENCILS / "synthetic-geometry.vssx")
    return {part.part_number: part for part in library.connectors}


def points_of(part: ConnectorType, number: int = 0) -> list[Point]:
    """Return the points of a line without the offset of half its width."""
    assert part.picture is not None
    line = part.picture.shapes[number]
    assert isinstance(line, PictureLine)
    return [(round(x - HALF_PEN, 3), round(y - HALF_PEN, 3)) for x, y in line.points]


# --- the file ------------------------------------------------------------------------------


def test_stencils_of_the_tests_are_up_to_date() -> None:
    assert {file.name for file in STENCILS.iterdir()} == set(fixtures())
    for name, content in fixtures().items():
        assert (STENCILS / name).read_bytes() == content, "run tools/make_test_stencil.py"


def test_every_master_becomes_a_type_with_a_picture() -> None:
    library, messages = read(STENCILS / "synthetic-2-shapes.vssx")
    plug, socket = library.connectors
    assert (plug.part_number, plug.manufacturer) == ("TEST-PLUG-3", "Test maker")
    assert plug.description == "Made up for tests"
    assert [pin.number for pin in plug.pins] == ["1", "2", "3"]
    assert plug.picture is not None
    kinds = [shape.kind for shape in plug.picture.shapes]
    assert kinds == ["line", *("circle", "text") * 3]
    assert plug.points == tuple(
        PicturePoint(x=x + HALF_PEN, y=10 + HALF_PEN) for x in (5.0, 20.0, 35.0)
    )
    assert (socket.part_number, socket.description) == ("Test socket", "")
    assert [pin.number for pin in socket.pins] == ["?"], "nobody knows the contacts"
    name = "synthetic-2-shapes.vssx"
    assert messages == [
        f"{name}: not imported, field Price: Test plug",
        f"{name}: no part number, the name of the master is used: Test socket",
        f"{name}: the contacts are not known, there is one called ?: Test socket",
        f"{name}: a guess that the file synthetic-2-shapes.vssx.toml can correct: part_number = "
        "PartNumber, manufacturer = Manufacturer, description = Description, contacts = Pins",
    ]
    assert library.id == "synthetic-2-shapes"
    assert library.source == name


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("synthetic-broken-archive.vssx", "not a ZIP file or a damaged one"),
        ("synthetic-broken-entity.vssx", "master1.xml: not readable XML: EntitiesForbidden"),
        ("synthetic-broken-xml.vssx", "masters.xml: not readable XML"),
        ("synthetic-broken-no-masters.vssx", "there are no masters in the stencil"),
        ("synthetic-broken-other-file.vssx", "it is not a Visio file"),
        ("synthetic-old-format.vss", "open it in Visio and save it as .vssx"),
    ],
)
def test_wrong_file_is_explained(name: str, message: str) -> None:
    with pytest.raises(DataError, match=message) as caught:
        StencilSource().read(STENCILS / name)
    assert str(caught.value).startswith(name)


@pytest.mark.parametrize("name", ["archive", "entity", "xml", "other-file"])
def test_wrong_file_cannot_be_described(name: str) -> None:
    with pytest.raises(DataError, match=f"^synthetic-broken-{name}"):
        StencilInspector().inspect(STENCILS / f"synthetic-broken-{name}.vssx", names=False)


def test_too_large_files_are_refused(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path.write_bytes((STENCILS / "synthetic-2-shapes.vssx").read_bytes())
    for module, limit, message in (
        (archive, "MAX_TOTAL_BYTES", "the file is too large"),
        (package, "MAX_MASTERS", "the file is too large"),
        (package, "MAX_XML", "the part _rels/.rels is too large"),
        (package, "MAX_ALL_XML", "the part _rels/.rels is too large"),
        (package, "MAX_SHAPES", "the part visio/masters/master1.xml is too large"),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(module, limit, 1)
            with pytest.raises(DataError, match=message):
                read(path)


def test_missing_part_is_named(path: Path) -> None:
    files = parts_of([Master("M", [Shape(place(5, 5, 10, 10), [({}, box(10, 10))])])])
    del files["visio/masters/master1.xml"]
    path.write_bytes(packed(files))
    with pytest.raises(DataError, match=r"the part visio/masters/master1\.xml is missing"):
        read(path)


def test_names_and_references_may_be_written_otherwise(path: Path) -> None:
    files = parts_of([Master("M", [Shape(place(5, 5, 10, 10), [({}, box(10, 10))])])])
    renamed = {name.replace("masters", "Masters"): text for name, text in files.items()}
    rels = "visio/_rels/document.xml.rels"
    renamed[rels] = files[rels].replace('"masters/', '"/visio/masters/')
    path.write_bytes(packed(renamed))
    [part] = read(path)[0].connectors
    assert part.picture is not None


def test_one_strange_master_does_not_stop_the_others(path: Path) -> None:
    good = Shape(place(5, 5, 10, 10), [({}, box(10, 10))])
    wrong = {
        "word": Shape({**good.cells, "PinX": "abc"}, good.paths),
        "huge": Shape({**good.cells, "PinX": "1e300"}, good.paths),
        "endless": Shape({**good.cells, "PinX": "1.#INF"}, good.paths),
    }
    masters = [Master(name, [shape]) for name, shape in wrong.items()]
    path.write_bytes(stencil([*masters, Master("good", [good])]))
    library, messages = read(path)
    assert [part.picture is not None for part in library.connectors] == [False] * 3 + [True]
    assert "a.vssx: without a picture, abc is not a number: word" in messages
    assert "a.vssx: without a picture, a number is too large: huge" in messages


def test_absurd_pictures_have_limits(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    deep = Shape(place(5, 5, 10, 10), [({}, box(10, 10))])
    for _ in range(symbol.MAX_DEPTH + 2):
        deep = Shape(place(5, 5, 10, 10), children=[deep])
    path.write_bytes(stencil([Master("deep", [deep])]))
    assert any("nested too deeply" in message for message in read(path)[1])
    monkeypatch.setattr(symbol, "MAX_POINTS", 3)
    path.write_bytes(stencil([Master("big", [Shape(place(5, 5, 10, 10), [({}, box(10, 10))])])]))
    assert any("too complex" in message for message in read(path)[1])


# --- geometry ------------------------------------------------------------------------------


def test_lines_have_the_right_size_and_direction(geometry: dict[str, ConnectorType]) -> None:
    # On a sheet, y goes down, so the end of the line is above the corner.
    assert points_of(geometry["lines"]) == [(0, 5), (20, 5), (20, 0)]
    assert points_of(geometry["scaled"])[:3] == [(0, 10), (20, 10), (20, 0)], "1:10"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("turned", [(5, 20), (5, 0), (0, 0)]),
        ("mirrored", [(20, 5), (0, 5), (0, 0)]),
        ("upside down", [(0, 0), (20, 0), (20, 5)]),
        # Mirrored first, then turned: the other order gives a different corner.
        ("mirrored and turned", [(5, 0), (5, 20), (0, 20)]),
        ("group", [(0, 0), (0, 10)]),
    ],
)
def test_shapes_are_mirrored_and_then_turned(
    geometry: dict[str, ConnectorType], name: str, expected: list[Point]
) -> None:
    assert points_of(geometry[name]) == expected


def distance(points: Sequence[Point], curve: Callable[[float, float], float]) -> float:
    """Return the largest deviation at and between the points; ``curve`` is 0 on the curve."""
    middles = [((a + c) / 2, (b + d) / 2) for (a, b), (c, d) in pairwise(points)]
    return max(abs(curve(x, y)) for x, y in [*points, *middles])


def test_positive_bow_goes_counterclockwise(geometry: dict[str, ConnectorType]) -> None:
    below, above = points_of(geometry["one arc"]), points_of(geometry["one arc back"])
    assert (below[0], below[-1]) == ((0, 0), (20, 0))
    assert max(y for _, y in below) == pytest.approx(10, abs=0.01), "it bends down"
    assert (above[0], above[-1]) == ((0, 10), (20, 10))
    assert min(y for _, y in above) == pytest.approx(0, abs=0.01)
    assert distance(below, lambda x, y: math.hypot(x - 10, y) - 10) < 0.01
    assert distance(above, lambda x, y: math.hypot(x - 10, y - 10) - 10) < 0.01


def test_round_corners_bend_outwards(geometry: dict[str, ConnectorType]) -> None:
    points = points_of(geometry["round corners"])
    assert points[0] == points[-1]
    corner = [(x, y) for x, y in points if x >= 30 and y >= 30]
    assert distance(corner, lambda x, y: math.hypot(x - 30, y - 30) - 10) < 0.01
    picture = geometry["round corners"].picture
    assert picture is not None
    assert (picture.width, picture.height) == (40.254, 40.254)


def test_elliptical_arcs_are_close_to_the_ellipse(geometry: dict[str, ConnectorType]) -> None:
    def off(x: float, y: float) -> float:
        """Return the approximate distance to an ellipse with radii 20 and 10."""
        value = (x / 20) ** 2 + (y / 10) ** 2 - 1
        return value / (2 * math.hypot(x / 400, y / 100))

    flat = points_of(geometry["half ellipse"])
    assert distance(flat, lambda x, y: off(x - 20, y - 10)) < 0.01
    assert [*flat[0], *flat[-1]] == pytest.approx([0, 10, 40, 10], abs=0.01)
    leaning = points_of(geometry["leaning ellipse"])
    assert distance(leaning, lambda x, y: off(y - 20, x - 10)) < 0.01
    assert [*leaning[0], *leaning[-1]] == pytest.approx([10, 40, 10, 0], abs=0.01)


def test_relative_rows_are_parts_of_the_size(geometry: dict[str, ConnectorType]) -> None:
    points = points_of(geometry["relative"])
    left, top = min(x for x, _ in points), min(y for _, y in points)
    assert points[0] == points[-1] == (10, 25)
    assert (30, 25) in points
    assert (30, 5) in points, "the end of the cubic curve"
    assert (10, 5) in points, "the end of the quadratic curve"
    assert (left, top) == pytest.approx((0, 0), abs=0.01), "the arc and the curve go farther"
    middle = [y for x, y in points if 19.5 < x < 20.5 and y < 15]
    assert min(middle) == pytest.approx(0, abs=0.01)


def test_relative_curve_in_a_wide_shape(path: Path) -> None:
    rows = [row("RelMoveTo", 0, 0), row("RelCubBezTo", 1, 1, 0, 0.8, 0.5, 1)]
    points = points_of(one(path, Shape(place(20, 5, 40, 10), [(PLAIN, rows)])))
    assert [*points[0], *points[-1]] == pytest.approx([0, 10, 40, 0], abs=0.01)
    # At a quarter of the curve, the two control points have different weights.
    x = (0 * 27 + 0 * 27 + 20 * 9 + 40) / 64
    y = (0 * 27 + 8 * 27 + 10 * 9 + 10) / 64
    quarter = (x, 10 - y)
    pieces = [math.dist(a, quarter) + math.dist(quarter, b) - math.dist(a, b)
              for a, b in pairwise(points)]  # fmt: skip
    assert min(pieces) < 0.01


def test_outline_with_a_gap_is_not_filled(path: Path) -> None:
    corners = lines((0, 0), (20, 0), (20, 10))
    rows = [*corners, row("NURBSTo", 10 * MM, 10 * MM), *lines((0, 0), (0, 10), (0, 0))[1:]]
    found = picture(path, Shape(place(10, 5, 20, 10), [({}, rows)]))
    assert [getattr(shape, "fill", "text") for shape in found.shapes] == [None, None]


def test_style_takes_the_rest_from_its_own_style() -> None:
    document = fromstring(
        '<D><StyleSheets><StyleSheet ID="0"><Cell N="LineWeight" V="0.05"/>'
        '<Cell N="LineColor" V="1"/></StyleSheet>'
        '<StyleSheet ID="1" LineStyle="0"><Cell N="LineColor" V="2"/></StyleSheet>'
        '<StyleSheet ID="2" LineStyle="2"/></StyleSheets></D>'
    )
    styles = Styles(document)
    shape = fromstring('<Shape LineStyle="1" FillStyle="9"><Cell N="LinePattern" V="3"/></Shape>')
    assert styles.cells(shape, "LineStyle") == {
        "LineWeight": "0.05",
        "LineColor": "2",
        "LinePattern": "3",
    }
    assert styles.cells(shape, "FillStyle") == {"LinePattern": "3"}, "there is no such style"
    assert styles.cells(fromstring('<Shape LineStyle="2"/>'), "LineStyle") == {}, "no loop"


def test_polyline_is_read_from_its_formula(geometry: dict[str, ConnectorType]) -> None:
    assert points_of(geometry["polyline"]) == [(0, 10), (0, 0), (10, 5), (20, 10)]


def test_unknown_row_leaves_a_gap_and_is_told(geometry: dict[str, ConnectorType]) -> None:
    part = geometry["spline"]
    assert points_of(part) == [(0, 10), (10, 10)]
    assert points_of(part, 1) == [(20, 0), (30, 0)]
    assert part.picture is not None
    assert all(getattr(shape, "fill", None) is None for shape in part.picture.shapes)
    _, messages = read(STENCILS / "synthetic-geometry.vssx")
    assert "synthetic-geometry.vssx: not imported, geometry NURBSTo: spline" in messages


def test_whole_circles_and_arcs_stay_round(path: Path) -> None:
    ring = Row({"X": 5 * MM, "Y": 5 * MM, "A": 9 * MM, "B": 5 * MM, "C": 5 * MM, "D": 9 * MM})
    circle = Row(ring.cells, "Ellipse")
    quarter = [row("MoveTo", 8 * MM, 5 * MM), row("ArcTo", 5 * MM, 8 * MM, 3 * MM * (1 - 0.5**0.5))]
    found = picture(path, Shape(place(5, 5, 10, 10), [(PLAIN, [circle]), (PLAIN, quarter)]))
    first, second = found.shapes
    assert isinstance(first, PictureCircle)
    assert (first.x, first.y, first.radius) == (4.127, 4.127, 4)
    assert isinstance(second, PictureArc)
    assert (second.x, second.y, second.radius) == (4.127, 4.127, 3)
    # From the top to the right, clockwise on the sheet.
    assert (second.start % 360, second.end % 360) == (270, 0)


@pytest.mark.parametrize("flip", [{}, {"FlipX": 1}, {"FlipY": 1}])
def test_arc_and_its_pieces_are_the_same_place(path: Path, flip: dict[str, str | float]) -> None:
    quarter = [row("MoveTo", 8 * MM, 5 * MM), row("ArcTo", 5 * MM, 8 * MM, 3 * MM * (1 - 0.5**0.5))]
    frame = (PLAIN, box(10, 10))
    round_one = picture(path, Shape(place(5, 5, 10, 10, **flip), [frame, (PLAIN, quarter)]))
    # With a line after it, the arc is converted into straight pieces.
    longer = [*quarter, row("LineTo", 5 * MM, 8 * MM)]
    pieces = picture(path, Shape(place(5, 5, 10, 10, **flip), [frame, (PLAIN, longer)]))
    arc, line = round_one.shapes[1], pieces.shapes[1]
    assert isinstance(arc, PictureArc)
    assert isinstance(line, PictureLine)
    middle = math.radians((arc.start + arc.end) / 2)
    x, y = arc.x + 3 * math.cos(middle), arc.y + 3 * math.sin(middle)
    assert min(math.dist((x, y), point) for point in line.points) < 0.2


@pytest.mark.parametrize("bow", [0.0, 1e-12, -1e-12])
def test_arc_without_a_bow_is_a_line(path: Path, bow: float) -> None:
    rows = [row("MoveTo", 0, 0), row("ArcTo", 20 * MM, 5 * MM, bow)]
    line = picture(path, Shape(place(10, 5, 20, 10), [(PLAIN, rows)])).shapes[0]
    assert isinstance(line, PictureLine)
    assert len(line.points) == 2


def test_inner_areas_are_holes(geometry: dict[str, ConnectorType]) -> None:
    ring = geometry["ring"].picture
    assert ring is not None
    assert [getattr(shape, "width", None) for shape in ring.shapes] == [0, 0, 0.254, 0.254]
    assert [getattr(shape, "fill", None) for shape in ring.shapes[:2]] == ["#ffffff", "#ffffff"]
    assert [getattr(shape, "fill", None) for shape in ring.shapes[2:]] == [None, None]


def test_hole_is_white_in_a_coloured_shape(path: Path) -> None:
    inner = lines((5, 5), (15, 5), (15, 15), (5, 15), (5, 5))
    cells = place(10, 10, 20, 20, FillForegnd="#FF0000")
    found = picture(path, Shape(cells, [({}, box(20, 20)), ({}, inner)]))
    assert [getattr(shape, "fill", None) for shape in found.shapes] == [
        "#ff0000",
        "#ffffff",
        None,
        None,
    ]


def test_hidden_paths_and_layers_are_not_drawn(
    path: Path, geometry: dict[str, ConnectorType]
) -> None:
    frames = [({"NoShow": 1}, box(90, 90)), ({"NoLine": 1, "NoFill": 1}, box(80, 80))]
    found = picture(path, Shape(place(5, 5, 10, 10), [*frames, ({}, box(10, 10))]))
    assert len([shape for shape in found.shapes if shape.kind == "line"]) == 1
    layers = geometry["layers"].picture
    assert layers is not None
    assert layers.width == 10.254


@pytest.mark.parametrize(("mode", "first"), [(1, 20), (2, 4), (None, 4), (0, 4)])
def test_group_is_behind_or_in_front_of_its_members(
    path: Path, mode: int | None, first: float
) -> None:
    cells = place(10, 10, 20, 20) | ({} if mode is None else {"DisplayMode": mode})
    member = Shape(place(5, 5, 4, 4), [({}, box(4, 4))])
    found = picture(path, Shape(cells, [({}, box(20, 20))], children=[member]))
    line = found.shapes[0]
    assert isinstance(line, PictureLine)
    width = max(x for x, _ in line.points) - min(x for x, _ in line.points)
    assert width == pytest.approx(first)
    assert len(found.shapes) == (1 if mode == 0 else 2)


# --- colours and texts ---------------------------------------------------------------------


def test_colours_come_from_the_shape_its_style_and_the_table(
    geometry: dict[str, ConnectorType],
) -> None:
    found = geometry["colours"].picture
    assert found is not None
    red, blue, themed = found.shapes
    assert isinstance(red, PictureLine)
    assert (red.color, red.fill, red.width) == ("#d32f2f", "#ffffff", 0.254)
    assert isinstance(blue, PictureLine)
    assert (blue.fill, blue.width) == ("#8080ff", 0), "half transparent, without a line"
    assert isinstance(themed, PictureLine)
    assert (themed.color, themed.fill) == ("#000000", "#ffffff")
    _, messages = read(STENCILS / "synthetic-geometry.vssx")
    assert "synthetic-geometry.vssx: not imported, look of the theme: colours" in messages


@pytest.mark.parametrize(
    ("cells", "note"),
    [
        ({"LinePattern": 2}, "dashed line"),
        ({"EndArrow": 4}, "arrow"),
        ({"Rounding": 0.1}, "rounded corners"),
        ({"FillPattern": 5}, "fill pattern"),
        ({"FillPattern": 30}, "fill pattern"),
        ({"FillGradientEnabled": 1}, "fill pattern"),
    ],
)
def test_what_a_picture_cannot_show_is_told(
    path: Path, cells: dict[str, str | float], note: str
) -> None:
    shape = Shape(place(5, 5, 10, 10, **cells), [({}, box(10, 10))])
    path.write_bytes(stencil([Master("M", [shape])]))
    library, messages = read(path)
    assert f"a.vssx: not imported, {note}: M" in messages
    assert library.connectors[0].picture is not None


def test_lines_of_a_text_stand_in_their_block(geometry: dict[str, ConnectorType]) -> None:
    found = geometry["text"].picture
    assert found is not None
    texts = [shape for shape in found.shapes if isinstance(shape, PictureText)]
    assert [shape.text for shape in texts] == ["First line", "Second"]
    assert {(shape.x, shape.size, shape.color) for shape in texts} == {(0.127, 3, "#0000ff")}
    first, second = (shape.y - HALF_PEN for shape in texts)
    assert second - first == pytest.approx(3.6)
    assert (first + second) / 2 == pytest.approx(11.05, abs=0.1), "around the middle at 10"


@pytest.mark.parametrize(("align", "x"), [(0, 0.0), (1, 0.5), (2, 1.0)])
@pytest.mark.parametrize(("down", "y"), [(0, 2.85), (1, 11.05), (2, 19.25)])
def test_text_is_aligned(path: Path, align: int, x: float, down: int, y: float) -> None:
    cells = place(20, 10, 40, 20, VerticalAlign=down)
    shape = Shape(cells, [({}, box(40, 20))], text="A" * 5,
                  letters={"Size": 3 * MM}, paragraph={"HorzAlign": align})  # fmt: skip
    [text] = [item for item in picture(path, shape).shapes if isinstance(item, PictureText)]
    free = 40 - text_width("A" * 5, 3)
    assert text.x - HALF_PEN == pytest.approx(free * x, abs=0.01)
    assert text.y - HALF_PEN == pytest.approx(y, abs=0.2)


def test_long_text_is_broken_as_in_visio(path: Path) -> None:
    shape = Shape(place(10, 10, 20, 20), [({}, box(20, 20))], text="one two three four five six")
    texts = [item for item in picture(path, shape).shapes if isinstance(item, PictureText)]
    assert len(texts) > 1
    assert " ".join(item.text for item in texts) == "one two three four five six"


def test_turned_and_mirrored_texts_are_told(path: Path) -> None:
    frame: list[tuple[dict[str, str | float], list[Row]]] = [({}, box(10, 10))]
    masters = [
        Master("turned", [Shape(place(5, 5, 10, 10, TxtAngle=1.0), frame, text="T")]),
        Master("half", [Shape(place(5, 5, 10, 10, Angle=math.pi), frame, text="T")]),
        Master("mirrored", [Shape(place(5, 5, 10, 10, FlipX=1), frame, text="T")]),
        Master("twice", [Shape(place(5, 5, 10, 10, FlipX=1, FlipY=1), frame, text="T")]),
        Master("hidden", [Shape(place(5, 5, 10, 10, HideText=1), frame, text="T")]),
    ]
    path.write_bytes(stencil(masters))
    library, messages = read(path)
    assert not any("turned text" in message for message in messages)
    mirrored = "a.vssx: not imported, text of a mirrored shape may stand elsewhere: mirrored, twice"
    assert mirrored in messages
    texts = [
        sum(shape.kind == "text" for shape in part.picture.shapes)
        for part in library.connectors
        if part.picture is not None
    ]
    assert texts == [1, 1, 1, 1, 0]


def test_picture_has_room_for_a_turned_text(path: Path) -> None:
    """The text is longer than its shape, so it extends above and below it."""
    shape = Shape(place(25, 25, 10, 4, TxtAngle=math.pi / 2), [({}, box(10, 4))],
                  text="LONG-NAME", letters={"Size": 5 * MM})  # fmt: skip
    found = picture(path, shape)
    [text] = [item for item in found.shapes if isinstance(item, PictureText)]
    length = text_width("LONG-NAME", 5)
    assert found.height == pytest.approx(length, abs=0.1)
    assert found.width < length / 2
    assert text.y == pytest.approx(length, abs=0.1), "it begins at the lower edge and goes up"


@pytest.mark.parametrize("name", ["Angle", "TxtAngle"])
@pytest.mark.parametrize("degrees", [30, 90, 180, -90])
def test_turned_text_turns_around_the_middle_of_its_shape(
    path: Path, name: str, degrees: float
) -> None:
    def start(turn: float) -> tuple[float, float, float]:
        # The large frame is not turned, so the picture always has the same corner.
        frame = Shape(place(25, 25, 50, 50), [({}, box(50, 50))])
        shape = Shape(place(25, 25, 20, 10, **{name: math.radians(turn)}), text="Up",
                      letters={"Size": 3 * MM}, paragraph={"HorzAlign": 0})  # fmt: skip
        found = picture(path, frame, shape)
        [text] = [item for item in found.shapes if isinstance(item, PictureText)]
        return text.x - HALF_PEN, text.y - HALF_PEN, text.angle

    x, y, angle = start(0)
    assert angle == 0
    # Visio counts angles counter-clockwise, a drawing clockwise.
    expected = turned((x, y), (25, 25), -degrees)
    assert start(degrees)[:2] == pytest.approx(expected, abs=0.01)
    assert start(degrees)[2] % 360 == pytest.approx(-degrees % 360)


# --- Shape Data ----------------------------------------------------------------------------


def with_data(*rows: Row, points: int = 0) -> Shape:
    joints = [Row({"X": 0, "Y": 0}, "Connection", f"P{number}") for number in range(points)]
    return Shape(place(5, 5, 10, 10), [({}, box(10, 10))], data=rows, points=joints)


@pytest.mark.parametrize(
    ("value", "numbers"),
    [
        ("3", ["1", "2", "3"]),
        ("3.0", ["1", "2", "3"]),
        ("1; 2;A1", ["1", "2", "A1"]),
        ("1,2", ["1", "2"]),
        ("0", ["?"]),
        ("-2", ["?"]),
        ("2.5", ["?"]),
        ("many", ["?"]),
        ("1;1", ["?"]),
        ("1e9", ["?"]),
        ("nan", ["?"]),
    ],
)
def test_contacts_are_a_number_or_a_list(path: Path, value: str, numbers: list[str]) -> None:
    path.write_bytes(stencil([Master("M", [with_data(data("Pins", value))])]))
    library, messages = read(path)
    assert [pin.number for pin in library.connectors[0].pins] == numbers
    told = any("the contacts are not understood" in message for message in messages)
    assert told == (numbers == ["?"])


def test_connection_points_are_only_a_hint(path: Path) -> None:
    part = one(path, with_data(points=2))
    assert [pin.number for pin in part.pins] == ["?"], "they may be anything"
    assert [(point.name, point.x) for point in part.points] == [("P0", 0.127), ("P1", 0.127)]
    path.with_name("a.vssx.toml").write_text("contacts_from_points = true", encoding="utf-8")
    part = one(path, with_data(points=2))
    assert [pin.number for pin in part.pins] == ["1", "2"]


def test_settings_tell_the_meaning_of_the_fields(path: Path) -> None:
    fields = with_data(data("Code", "A-1"), data("Row_2", "Maker", "Кто сделал"), data("PN", "X"))
    path.write_bytes(stencil([Master("M", [fields])]))
    settings = '[fields]\npart_number = ["code"]\nmanufacturer = ["кто сделал"]\n'
    path.with_name("a.vssx.toml").write_text(settings, encoding="utf-8")
    library, messages = read(path)
    [part] = library.connectors
    assert (part.part_number, part.manufacturer) == ("A-1", "Maker")
    assert "a.vssx: not imported, field PN: M" in messages
    assert not any("guess" in message for message in messages)


@pytest.mark.parametrize("text", ["[fields", 'fields = "PN"', "[fields]\nnumber = ['PN']", "\xff"])
def test_wrong_settings_are_explained(path: Path, text: str) -> None:
    path.write_bytes(stencil([Master("M", [with_data()])]))
    path.with_name("a.vssx.toml").write_bytes(text.encode("latin-1"))
    with pytest.raises(DataError, match=r"^a\.vssx\.toml: "):
        read(path)


def test_fields_of_members_are_used_after_those_of_the_group(path: Path) -> None:
    member = with_data(data("PartNumber", "INNER"), data("Description", "Inner text"))
    group = Shape(place(5, 5, 10, 10), children=[member], data=[data("PartNumber", "OUTER")])
    part = one(path, group)
    assert (part.part_number, part.description) == ("OUTER", "Inner text")


def test_repeated_part_numbers_stay_apart(path: Path) -> None:
    masters = [Master(name, [with_data(data("PN", "A-1"))]) for name in ("front", "side", "side")]
    path.write_bytes(stencil(masters))
    library, messages = read(path)
    assert [part.part_number for part in library.connectors] == [
        "A-1",
        "A-1 (side)",
        "A-1 (side, 2)",
    ]
    assert any("A-1 (side), A-1 (side, 2)" in message for message in messages)


# --- description without content -----------------------------------------------------------


def test_description_has_no_content() -> None:
    lines_ = list(StencilInspector().inspect(STENCILS / "synthetic-2-shapes.vssx", names=False))
    text = "\n".join(lines_)
    assert 'PartNumber "Part number" [text, filled]' in text
    assert "Note [text, empty]" in text
    assert "geometry: MoveTo 1, LineTo 4, Ellipse 3" in text
    assert "connection points: 3, with names: 0" in text
    for secret in ("TEST-PLUG-3", "Test maker", "Made up", "Test plug", "1.5", "synthetic"):
        assert secret not in text
    named = list(StencilInspector().inspect(STENCILS / "synthetic-2-shapes.vssx", names=True))
    assert "master 1 Test plug" in named


def test_description_names_everything_unusual() -> None:
    found = "\n".join(StencilInspector().inspect(STENCILS / "synthetic-geometry.vssx", names=True))
    for part in ("NURBSTo 1", "EnhMetaFile 1", "mirrored 1, turned 1", "on a layer 2", "(hidden)"):
        assert part in found
    assert "scale: not 1:1" in found


def test_plugin_offers_both() -> None:
    assert visio.plugin.name == "Visio"
    assert StencilSource.suffixes == StencilInspector.suffixes == (".vssx", ".vssm", ".vss")


# --- details of texts, paths, layers and attributes ----------------------------------------


def texts_in(path: Path, *shapes: Shape) -> list[PictureText]:
    return [item for item in picture(path, *shapes).shapes if isinstance(item, PictureText)]


def fills_in(path: Path, *shapes: Shape) -> list[str | None]:
    return [getattr(item, "fill", None) for item in picture(path, *shapes).shapes]


def notes_of(path: Path, *masters: Master) -> list[str]:
    path.write_bytes(stencil(masters))
    return read(path)[1]


@pytest.mark.parametrize(
    ("size", "text", "margin"), [(5, "12", 4 / 72), (3, "GND", 0), (12, "TEMPERATURE", 4 / 72)]
)
def test_word_wider_than_its_shape_is_whole(
    path: Path, size: float, text: str, margin: float
) -> None:
    cells = place(size / 2, size / 2, size, size, LeftMargin=margin, RightMargin=margin)
    [found] = texts_in(path, Shape(cells, [({}, box(size, size))], text=text))
    assert found.text == text, "a number of a contact must not become three points"


def test_margins_move_a_text(path: Path) -> None:
    def start(**cells: str | float) -> tuple[float, float]:
        shape = Shape(place(20, 10, 40, 20, VerticalAlign=0, **cells), [({}, box(40, 20))],
                      text="A", letters={"Size": 3 * MM}, paragraph={"HorzAlign": 0})  # fmt: skip
        [text] = texts_in(path, shape)
        return round(text.x - HALF_PEN, 2), round(text.y - HALF_PEN, 2)

    x, y = start()
    assert start(LeftMargin=10 * MM) == (x + 10, y)
    # The first line extends slightly above the box, so the picture begins higher.
    assert start(TopMargin=5 * MM)[1] == pytest.approx(y + 5, abs=0.03)
    assert start(BottomMargin=5 * MM) == (x, y)


def test_text_has_the_format_it_asks_for(path: Path) -> None:
    shape = Shape(place(20, 10, 40, 20), [({}, box(40, 20))], text="<cp IX='1'/>BIG",
                  letters={"Size": 2 * MM})  # fmt: skip
    files = parts_of([Master("M", [shape])])
    name = "visio/masters/master1.xml"
    big = f'<Row IX="1"><Cell N="Size" V="{6 * MM}"/><Cell N="Color" V="2"/></Row></Section>'
    head, _, rest = files[name].partition('N="Character"')
    files[name] = f'{head}N="Character"{rest.replace("</Section>", big, 1)}'
    path.write_bytes(packed(files))
    library, messages = read(path)
    found = library.connectors[0].picture
    assert found is not None
    [text] = [item for item in found.shapes if isinstance(item, PictureText)]
    assert (text.size, text.color) == (6, "#ff0000")
    assert not any("formats" in message for message in messages)
    files[name] = files[name].replace("BIG", "BIG<cp IX='0'/> small")
    path.write_bytes(packed(files))
    assert "a.vssx: not imported, several formats in one text: M" in read(path)[1]


def test_justified_text_is_on_the_left_and_vertical_text_is_told(path: Path) -> None:
    def shape(align: int, **cells: str | float) -> Shape:
        return Shape(place(20, 10, 40, 20, **cells), [({}, box(40, 20))], text="AB",
                     paragraph={"HorzAlign": align})  # fmt: skip

    assert texts_in(path, shape(3))[0].x == texts_in(path, shape(0))[0].x
    messages = notes_of(path, Master("M", [shape(0, TextDirection=1)]))
    assert "a.vssx: not imported, vertical text: M" in messages


def test_size_of_a_text_does_not_follow_the_scale_of_the_page(path: Path) -> None:
    shape = Shape(place(200, 100, 400, 200), [({}, box(400, 200))], text="A",
                  letters={"Size": 3 * MM})  # fmt: skip
    found = one(path, shape, page={"PageScale": 1, "DrawingScale": 10}).picture
    assert found is not None
    [text] = [item for item in found.shapes if isinstance(item, PictureText)]
    assert (text.size, found.width) == (3, 40.254)


@pytest.mark.parametrize("cell", ["value", "formula"])
def test_polyline_is_in_the_value_or_in_the_formula(path: Path, cell: str) -> None:
    text = f"POLYLINE(1, 1, 0, {10 * MM}, {10 * MM}, {5 * MM})"
    given = text if cell == "value" else f"0|{text}"
    rows = [*lines((0, 0)), row("PolylineTo", 20 * MM, 0, given)]
    part = one(path, Shape(place(10, 5, 20, 10), [(PLAIN, rows)]))
    assert points_of(part) == [(0, 10), (0, 0), (10, 5), (20, 10)]


@pytest.mark.parametrize(
    ("tab", "fills"),
    [
        # Outside the body, at its right and at its left side.
        (lines((20, 5), (25, 5), (25, 15), (20, 15), (20, 5)), ["#ff0000", "#ff0000"]),
        (lines((0, 5), (-5, 5), (-5, 15), (0, 15), (0, 5)), ["#ff0000", "#ff0000"]),
        # Inside, starting on the edge: a hole.
        (lines((20, 5), (15, 5), (15, 15), (20, 15), (20, 5)), ["#ff0000", "#ffffff"]),
        (lines((0, 5), (5, 5), (5, 15), (0, 15), (0, 5)), ["#ff0000", "#ffffff"]),
        # Partly over the body: not a hole.
        (lines((15, 5), (30, 5), (30, 15), (15, 15), (15, 5)), ["#ff0000", "#ff0000"]),
    ],
)
def test_hole_is_only_what_lies_inside(path: Path, tab: list[Row], fills: list[str | None]) -> None:
    cells = place(10, 10, 20, 20, FillForegnd="#ff0000", LinePattern=0)
    assert fills_in(path, Shape(cells, [({}, box(20, 20)), ({}, tab)])) == fills


def test_open_line_is_filled_but_not_closed(path: Path) -> None:
    corner = lines((0, 0), (20, 0), (20, 10))
    area, line = picture(path, Shape(place(10, 5, 20, 10), [({}, corner)])).shapes
    assert isinstance(area, PictureLine)
    assert isinstance(line, PictureLine)
    assert (area.width, area.fill) == (0, "#ffffff")
    assert (line.fill, len(line.points)) == (None, 3)


def test_two_ellipses_in_one_section_are_both_drawn(path: Path) -> None:
    def circle(x: float) -> Row:
        cells = {"X": x, "Y": 5, "A": x + 4, "B": 5, "C": x, "D": 9}
        return Row({name: value * MM for name, value in cells.items()}, "Ellipse")

    found = picture(path, Shape(place(10, 5, 20, 10), [(PLAIN, [circle(5), circle(15)])]))
    assert found.width == 18.254


@pytest.mark.parametrize(
    ("member", "is_seen"),
    [("0", True), ("1", False), ("0;1", True), ("1;2", False), ("", True), (" 1 ", False)],
)
def test_shape_is_hidden_with_all_its_layers(path: Path, member: str, is_seen: bool) -> None:
    frame = Shape(place(5, 5, 10, 10), [({}, box(10, 10))])
    other = Shape(place(25, 5, 10, 10, LayerMember=member), [({}, box(10, 10))])
    layers = [{"Visible": 1}, {"Visible": 0}, {"Visible": 0}]
    path.write_bytes(stencil([Master("M", [frame, other], layers=layers)]))
    library, messages = read(path)
    found = library.connectors[0].picture
    assert found is not None
    assert (len(found.shapes) == 2) == is_seen
    assert ("a.vssx: not imported, shape on a hidden layer: M" in messages) != is_seen


def test_master_with_an_image_only_keeps_the_number_of_points(path: Path) -> None:
    points = [Row({"X": 0, "Y": at}, "Connection") for at in range(2)]
    image = Shape(place(5, 5, 10, 10), image="EnhMetaFile", points=points)
    path.write_bytes(stencil([Master("M", [image])]))
    assert any("M (connection points: 2)" in message for message in read(path)[1])
    path.with_name("a.vssx.toml").write_text("contacts_from_points = true", encoding="utf-8")
    [part] = read(path)[0].connectors
    assert [pin.number for pin in part.pins] == ["1", "2"]
    assert part.points == (), "there is no picture for them"


def changed(path: Path, shapes: Sequence[Shape], *pairs: tuple[str, str]) -> ConnectorType:
    """Read a stencil after text replacements in the file of its only master."""
    files = parts_of([Master("M", shapes)])
    name = "visio/masters/master1.xml"
    for old, new in pairs:
        assert old in files[name]
        files[name] = files[name].replace(old, new, 1)
    path.write_bytes(packed(files))
    [part] = read(path)[0].connectors
    return part


def test_deleted_rows_sections_and_shapes_are_not_there(path: Path) -> None:
    corner = Shape(place(10, 5, 20, 10), [(PLAIN, lines((0, 0), (20, 0), (20, 10), (0, 10)))])
    part = changed(path, [corner], ('<Row T="LineTo" IX="4"', '<Row T="LineTo" Del="1" IX="4"'))
    assert points_of(part) == [(0, 10), (20, 10), (20, 0)]
    more = Shape(corner.cells, [*corner.paths, (PLAIN, box(20, 10))])
    part = changed(path, [more], ('N="Geometry" IX="1"', 'N="Geometry" Del="1" IX="1"'))
    assert part.picture is not None
    assert len(part.picture.shapes) == 1
    second = Shape(place(100, 5, 20, 10), [(PLAIN, box(20, 10))])
    for mark in ('ID="2" Del="1"', 'ID="2" Del="true"'):
        part = changed(path, [corner, second], ('ID="2"', mark))
        assert part.picture is not None
        assert len(part.picture.shapes) == 1
    part = changed(path, [corner, second], ('ID="2" Type="Shape"', 'ID="2" Type="Guide"'))
    assert part.picture is not None
    assert len(part.picture.shapes) == 1


def test_rows_and_sections_follow_their_numbers(path: Path) -> None:
    rows = lines((0, 0), (20, 0), (20, 10))
    shape = Shape(place(10, 5, 20, 10), [(PLAIN, rows), (PLAIN, lines((0, 0), (0, 10)))])
    swapped = (('IX="2"', 'IX="9"'), ('IX="3"', 'IX="2"'), ('IX="9"', 'IX="3"'))
    assert points_of(changed(path, [shape], *swapped)) == [(0, 10), (20, 0), (20, 10)]
    sections = (
        ('N="Geometry" IX="0"', 'N="Geometry" IX="7"'),
        ('N="Geometry" IX="1"', 'N="Geometry" IX="0"'),
    )
    assert points_of(changed(path, [shape], *sections)) == [(0, 10), (0, 0)]


def test_path_without_a_beginning_starts_at_the_corner(path: Path) -> None:
    rows = [row("LineTo", 20 * MM, 10 * MM)]
    assert points_of(one(path, Shape(place(10, 5, 20, 10), [(PLAIN, rows)]))) == [(0, 10), (20, 0)]


def test_relative_arc_keeps_its_angle_and_ratio(path: Path) -> None:
    size = (40.0, 20.0)
    plain = [*lines((0, 0)), row("EllipticalArcTo", 40 * MM, 0, 20 * MM, 10 * MM, 0.3, 2)]
    relative = [row("RelMoveTo", 0, 0), row("RelEllipticalArcTo", 1, 0, 0.5, 0.5, 0.3, 2)]
    found = [points_of(one(path, Shape(place(20, 10, *size), [(PLAIN, rows)])))
             for rows in (plain, relative)]  # fmt: skip
    assert found[0] == found[1]


def test_master_attributes_are_read_in_every_spelling(path: Path) -> None:
    frame = Shape(place(5, 5, 10, 10), [({}, box(10, 10))])
    files = parts_of([Master("One", [frame]), Master("Two", [frame], is_hidden=True)])
    name = "visio/masters/masters.xml"
    files[name] = files[name].replace('Hidden="1"', 'Hidden="true"').replace(' Name="One"', "")
    files[name] = files[name].replace("</Masters>", '<MasterShortcut Name="Far"/></Masters>')
    path.write_bytes(packed(files))
    library, messages = read(path)
    assert [part.part_number for part in library.connectors] == ["One"]
    assert "a.vssx: hidden, left out: Two" in messages
    assert "a.vssx: a reference to another stencil, left out: Far" in messages


def test_part_that_repeats_another_master_is_told(path: Path) -> None:
    shape = Shape(place(5, 5, 10, 10), [({}, box(10, 10))], attributes={"Master": "4"})
    messages = notes_of(path, Master("M", [shape]))
    assert "a.vssx: not imported, a part that repeats another master: M" in messages


def test_colours_and_widths_in_rare_forms(path: Path) -> None:
    def look(**cells: str | float) -> tuple[str | None, str, float]:
        [line] = picture(path, Shape(place(5, 5, 10, 10, **cells), [({}, box(10, 10))])).shapes
        assert isinstance(line, PictureLine)
        return line.fill, line.color, line.width

    assert look(FillPattern=5, FillForegnd=2, FillBkgnd=3)[0] == "#00ff00", "behind the lines"
    assert look(FillForegnd=2, FillForegndTrans=50)[0] == "#ff8080"
    assert look(LineColor=14)[1] == "#c0c0c0"
    assert look(LineWeight=0)[2] == 0.05
    assert look(LineColor=0, LineColorTrans=0.5)[1] == "#808080"
    assert look(LineColorTrans=1, FillForegnd=2) == ("#ff0000", "#ff0000", 0)
    for cells in ({"LineWeight": "Themed"}, {"FillForegnd": "Themed"}):
        shape = Shape(place(5, 5, 10, 10, **cells), [({}, box(10, 10))])
        messages = notes_of(path, Master("M", [shape]))
        assert "a.vssx: not imported, look of the theme: M" in messages
    shape = Shape(place(5, 5, 10, 10, ShdwPattern=1), [({}, box(10, 10))])
    assert "a.vssx: not imported, shadow: M" in notes_of(path, Master("M", [shape]))


@pytest.mark.parametrize("value", ["1,000", "1_0", "1e2", "٣", "+3"])
def test_doubtful_number_of_contacts_is_not_taken(path: Path, value: str) -> None:
    part = one(path, with_data(data("Pins", value)))
    assert [pin.number for pin in part.pins] == ["?"]


def test_every_guess_and_every_doubt_is_named(path: Path) -> None:
    masters = [
        Master("one", [with_data(data("PartNumber", "A"))]),
        Master("two", [with_data(data("Артикул", "B"))]),
        Master("three", [Shape(place(5, 5, 10, 10), children=[
            with_data(data("PartNumber", "C")), with_data(data("PartNumber", "D")),
        ])]),
    ]  # fmt: skip
    messages = notes_of(path, *masters)
    guess = "part_number = PartNumber, part_number = Артикул"
    assert any(message.endswith(guess) for message in messages)
    several = "a.vssx: several values of one field, the first one is used: three (PartNumber)"
    assert several in messages


def test_busy_file_is_not_a_mistake_of_the_plugin(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def busy(*_: object, **__: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "open", busy)
    with pytest.raises(DataError, match=r"a\.vssx: cannot be read: Permission denied"):
        StencilSource().read(path)


@pytest.mark.parametrize("kind", ["arcs", "styles", "spaces", "words", "lines", "splines"])
def test_small_hostile_file_does_not_take_long(path: Path, kind: str) -> None:
    frame: list[tuple[dict[str, str | float], list[Row]]] = [({}, box(10, 10))]
    cells = place(5, 5, 10, 10)
    big = [row("ArcTo", (at % 2) * 1e4, 0, 5e3) for at in range(20_000)]
    shapes = {
        "arcs": [Shape(cells, [(PLAIN, [row("MoveTo", 0, 0), *big])])],
        "styles": [Shape(cells, attributes={"LineStyle": "77"})] * 4_000,
        "spaces": [with_data(data("Pins", f"1{' ' * 80_000}1"))],
        "words": [Shape(cells, frame, text="word " * 20_000)],
        "lines": [Shape(cells, frame, text="A\n" * 200_000)],
    }
    if kind == "splines":  # the curve turns back at every point
        inner = ", ".join(f"{at % 2},{at % 3},{at},1" for at in range(200_000))
        formula = f"NURBS(200000, 3, 0, 0, {inner})"
        rows = [row("MoveTo", 0, 0), row("NURBSTo", 1, 1, 200_000, 1, 0, 1, formula)]
        shapes[kind] = [Shape(place(5e4, 5e4, 1e5, 1e5), [(PLAIN, rows)])]
    files = parts_of([Master("M", shapes[kind])])
    if kind == "styles":
        many = "".join(f'<Cell N="C{at}" V="1"/>' for at in range(8_000))
        style = f'<StyleSheet ID="77">{many}</StyleSheet></StyleSheets>'
        name = "visio/document.xml"
        files[name] = files[name].replace("</StyleSheets>", style)
    path.write_bytes(packed(files))
    start = time.perf_counter()
    _, messages = read(path)
    assert time.perf_counter() - start < 5
    if kind in {"words", "lines"}:
        assert "a.vssx: not imported, a very long text: M" in messages


# --- splines, labels and white areas -------------------------------------------------------


def spline_row(formula: str, cell: str = "value") -> Row:
    """Return a cubic spline from 0, 0 to 20, 0 with two inner control points."""
    text = formula if cell == "value" else f"0|{formula}"
    return row("NURBSTo", 20 * MM, 0, 0, 1, 0, 1, text)


@pytest.mark.parametrize("cell", ["value", "formula"])
@pytest.mark.parametrize("own", [False, True])
def test_spline_is_read_from_its_formula(path: Path, cell: str, own: bool) -> None:
    wide, high = (20 * MM, 10 * MM) if own else (1, 1)
    kinds = "1, 1" if own else "0, 0"
    inner = f"0,{high},0,1, {wide},{high},0,1"
    rows = [*lines((0, 0)), spline_row(f"NURBS(1, 3, {kinds}, {inner})", cell)]
    points = points_of(one(path, Shape(place(10, 5, 20, 10), [(PLAIN, rows)])))
    # Equals a Bezier curve: its top is at 3/4 of the height of the control points.
    left, top = points[0]
    assert [left, points[-1][0]] == pytest.approx([0, 20], abs=0.01)
    assert top == points[-1][1] == pytest.approx(7.5, abs=0.01)
    middle = min(points, key=lambda point: abs(point[0] - 10))
    assert middle == pytest.approx((10, 0), abs=0.05)


def test_spline_with_more_spans_has_its_knots_in_the_right_places(path: Path) -> None:
    # Two cubic curves that meet at 10, 5: the knot 1 has multiplicity 3.
    inner = "0,1,0,1, 0.25,1,0,1, 0.5,0.5,0,1, 0.75,0,1,1, 1,0,1,1"
    end = {"X": 20 * MM, "Y": 0, "A": 1, "B": 1, "C": 0, "D": 1}
    rows = [*lines((0, 0)), Row({**end, "E": f"NURBS(2, 3, 0, 0, {inner})"}, "NURBSTo")]
    points = points_of(one(path, Shape(place(10, 5, 20, 10), [(PLAIN, rows)])))
    bottom = points[0][1]
    assert min(math.dist((10, bottom - 5), point) for point in points) < 0.01
    assert points[-1] == pytest.approx((20, bottom), abs=0.01)


@pytest.mark.parametrize(
    "formula",
    [
        "NURBS(1, 3, 0, 0, 0,1,0,1)",  # too few points for the degree
        "NURBS(1, 3, 0, 0, 0,1,0,1, 1,1,0)",
        "NURBS(1, 3, 0, 0, 0,1,0,1, 1,1,0,0)",  # a weight of zero
        "NURBS(1, 0, 0, 0, 0,1,0,1, 1,1,0,1)",
        "NURBS(1, 2.5, 0, 0, 0,1,0,1, 1,1,0,1)",
        "NURBS(0, 3, 0, 0, 0,1,0,1, 1,1,0,1)",  # all knots are equal
        "NURBS(1, 3, 0, 0, 0,1,0,1, Width,1,0,1)",
        "NURBS()",
        "",
    ],
)
def test_wrong_spline_leaves_a_gap_and_is_told(path: Path, formula: str) -> None:
    rows = [*lines((0, 0), (5, 5)), spline_row(formula), *lines((0, 0), (20, 10))[1:]]
    path.write_bytes(stencil([Master("M", [Shape(place(10, 5, 20, 10), [({}, rows)])])]))
    library, messages = read(path)
    assert "a.vssx: not imported, geometry NURBSTo: M" in messages
    found = library.connectors[0].picture
    assert found is not None
    assert [getattr(shape, "fill", "text") for shape in found.shapes] == [None, None]


def test_weights_of_the_ends_are_not_exchanged(path: Path) -> None:
    def height(first: float, last: float) -> float:
        cells = {"X": 20 * MM, "Y": 0, "A": 0, "B": last, "C": 0, "D": first}
        rows = [
            *lines((0, 0)),
            Row({**cells, "E": "NURBS(1, 3, 0, 0, 0,1,0,1, 1,1,0,1)"}, "NURBSTo"),
        ]
        points = points_of(one(path, Shape(place(10, 5, 20, 10), [(PLAIN, rows)])))
        bottom = points[0][1]
        return min(points, key=lambda point: abs(point[0] - 2))[1] - bottom

    # A large weight of an end point pulls the curve down near it and changes little elsewhere.
    assert height(9, 1) > height(1, 9) + 1


@pytest.mark.parametrize("formula", ["SUM(0, 0, 1, 1)", "NURBS(0, 0, 1, 1)", "POLYLINE()", "5"])
def test_other_formula_is_no_polyline(path: Path, formula: str) -> None:
    rows = [*lines((0, 0), (5, 5)), row("PolylineTo", 20 * MM, 0, formula)]
    messages = notes_of(path, Master("M", [Shape(place(10, 5, 20, 10), [(PLAIN, rows)])]))
    assert "a.vssx: not imported, geometry PolylineTo: M" in messages


def test_field_without_a_name_is_called_by_its_label(path: Path) -> None:
    fields = [data("Row_1", "A-1", "Part Number"), data("Row_2", "5 lb", "Weight\nof all")]
    path.write_bytes(stencil([Master("M", [with_data(*fields, data("Row_3", "x"))])]))
    library, messages = read(path)
    assert library.connectors[0].part_number == "A-1"
    assert any(message.endswith("part_number = Part Number") for message in messages)
    assert "a.vssx: not imported, field Weight of all: M" in messages
    assert "a.vssx: not imported, field Row_3: M" in messages, "it has no other name"


def test_white_areas_alone_are_no_picture(path: Path) -> None:
    white = Shape(place(5, 5, 10, 10, LinePattern=0), [({}, box(10, 10))])
    image = Shape(place(5, 5, 10, 10), image="EnhMetaFile")
    path.write_bytes(stencil([Master("M", [white, image])]))
    library, messages = read(path)
    assert library.connectors[0].picture is None
    assert "a.vssx: not imported, there is nothing to draw: M" in messages
    seen = Shape(place(5, 5, 10, 10, LinePattern=0, FillForegnd=2), [({}, box(10, 10))])
    assert len(picture(path, white, seen).shapes) == 2
    lettered = Shape(place(5, 5, 10, 10, LinePattern=0), [({}, box(10, 10))], text="1")
    assert len(picture(path, lettered).shapes) == 2
    pale = Shape(place(5, 5, 10, 10, LinePattern=0), [({}, box(10, 10))], text="1",
                 letters={"Color": 1})  # fmt: skip
    assert one(path, pale).picture is None


# --- images ----------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def photographed() -> dict[str, ConnectorType]:
    library, _ = read(STENCILS / "synthetic-photos.vssx")
    return {part.part_number: part for part in library.connectors}


def photo_in(part: ConnectorType) -> PictureImage:
    assert part.picture is not None
    [found] = [shape for shape in part.picture.shapes if isinstance(shape, PictureImage)]
    return found


@pytest.mark.parametrize(
    ("name", "corners"),
    [  # upper left, upper right, lower left and lower right corner
        ("png", "RWWB"),
        ("jpeg", "RWWB"),
        ("cropped", "RRRR"),
        ("turned", "WBRW"),  # counter-clockwise: the red corner goes down
        ("mirrored", "WRBW"),
    ],
)
def test_photo_is_seen_as_in_visio(
    photographed: dict[str, ConnectorType], name: str, corners: str
) -> None:
    found = photographed[name].picture
    assert found is not None
    assert (found.width, found.height) == (20, 10)
    places = ((0, 0), (20, 0), (0, 10), (20, 10))
    assert corner_colors(photo_in(photographed[name])) == dict(zip(places, corners, strict=True))


def test_photo_that_is_whole_keeps_its_bytes(photographed: dict[str, ConnectorType]) -> None:
    assert photo_in(photographed["jpeg"]).content() == JPEG
    assert photo_in(photographed["png"]).content() == png(8, 4)
    cut = photo_in(photographed["cropped"]).content()
    assert raster.look(cut) == ("png", 4, 2), "what is not seen is not in the project"


def test_photo_in_a_group_has_its_place_in_the_order(
    photographed: dict[str, ConnectorType],
) -> None:
    found = photographed["in a group"].picture
    assert found is not None
    assert [shape.kind for shape in found.shapes] == ["line", "image"]
    # The line extends beyond the photo by half of its width.
    assert corner_colors(photo_in(photographed["in a group"]))[HALF_PEN, HALF_PEN] == "R"


def test_photo_that_cannot_be_taken_over_is_told() -> None:
    library, messages = read(STENCILS / "synthetic-photos.vssx")
    parts = {part.part_number: part.picture for part in library.connectors}
    for name in ("damaged", "metafile"):
        found = parts[name]
        assert found is not None
        assert [shape.kind for shape in found.shapes] == ["line"], "the rest is there"
    file = "synthetic-photos.vssx: not imported, "
    assert f"{file}the image is damaged: damaged" in messages
    assert f"{file}image EnhMetaFile: metafile" in messages
    assert not [message for message in messages if "image Bitmap" in message]


def test_photo_with_a_gap_beside_it(path: Path) -> None:
    """The image is smaller than its window; the rest of the window is empty."""
    image = photo(10, 5, 20, 10, png(8, 4), ImgOffsetX=5 * MM, ImgOffsetY=-5 * MM,
                  ImgWidth=10 * MM, ImgHeight=10 * MM)  # fmt: skip
    outline = Shape(place(10, 5, 20, 10), [({"NoFill": 1, "NoLine": 1}, box(20, 10))])
    found = picture(path, outline, image)
    [shape] = found.shapes
    assert isinstance(shape, PictureImage)
    # The upper half of the image is in the lower half of the window.
    assert (shape.width, shape.height) == pytest.approx((10, 5))
    assert sorted(corner_colors(shape).values()) == ["R", "R", "W", "W"]


def test_photo_outside_its_window_is_not_seen(path: Path) -> None:
    image = photo(10, 5, 20, 10, png(8, 4), ImgOffsetX=30 * MM)
    assert one(path, image).picture is None


def test_photo_is_missing_or_outside_the_file(path: Path) -> None:
    masters = [Master("M", [photo(5, 5, 10, 10, JPEG)])]
    path.write_bytes(packed(parts_of(masters)))  # without the images
    assert "a.vssx: not imported, the image is missing: M" in read(path)[1]
    relations = "visio/masters/_rels/master1.xml.rels"
    files = parts_of(masters)
    link = files[relations].replace("Target=", 'TargetMode="External" Target=')
    path.write_bytes(packed({**files, relations: link, **photos_of(masters)}))
    assert "a.vssx: not imported, image Bitmap: M" in read(path)[1]


def test_photos_have_limits(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Images over a limit are left out; the rest of the stencil is imported."""
    files = {"One": JPEG, "Two": png(8, 4)}
    path.write_bytes(
        stencil([Master(name, [photo(5, 5, 10, 10, file)]) for name, file in files.items()])
    )
    with monkeypatch.context() as patch:
        patch.setattr(package, "MOST_GIVEN_BYTES", len(JPEG) - 1)
        assert "a.vssx: not imported, the image is too large: One" in read(path)[1]
    for module, limit, value in (
        (package, "MAX_ALL_IMAGES", len(JPEG)),
        (raster, "MOST_WORK_TOGETHER", 16 * 16),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(module, limit, value)
            library, messages = read(path)
            assert "a.vssx: not imported, the images in the file are too large: Two" in messages
            assert [part.picture is None for part in library.connectors] == [False, True]
    assert all(part.picture for part in read(path)[0].connectors)


def bmp(width: int, height: int) -> bytes:
    """Return an RLE-compressed BMP file of one colour, small for its number of pixels."""
    lines = b"".join(b"\xff\1" * (width // 255) + b"\0\0" for _ in range(height))
    palette = b"\x1e\x1e\xc8\0" * 256
    start = 14 + 40 + len(palette)
    head = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 8, 1, len(lines), 0, 0, 256, 0)
    return b"BM" + struct.pack("<IHHI", start + len(lines), 0, 0, start) + head + palette + lines


def test_pixels_of_every_kind_of_file_are_counted(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An RLE-compressed BMP file of a few KB may have as many pixels as a large file."""
    monkeypatch.setattr(raster, "MOST_WORK_TOGETHER", 510 * 100)
    stream = io.BytesIO()
    Pixels.new("CMYK", (510, 100)).save(stream, "JPEG")
    for file in (bmp(510, 100), stream.getvalue()):
        assert len(file) < 510 * 100 / 4
        windows = [photo(5, 5, 10, 10, file, ImgWidth=size * MM) for size in (10, 20)]
        path.write_bytes(stencil([Master(f"M{at}", [item]) for at, item in enumerate(windows)]))
        library, messages = read(path)
        assert [part.picture is None for part in library.connectors] == [False, True]
        assert "a.vssx: not imported, the images in the file are too large: M1" in messages


def test_logo_in_every_symbol_is_prepared_once(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    real = raster.prepared

    def counted(*given: Any, **more: Any) -> bytes:
        calls.append(given)
        return real(*given, **more)

    monkeypatch.setattr(package, "prepared", counted)
    logo = "../media/logo.png"
    masters = [Master(f"M{at}", [photo(5, 5, 10, 10, JPEG)]) for at in range(30)]
    files = parts_of(masters)
    for number in range(1, 31):
        name = f"visio/masters/_rels/master{number}.xml.rels"
        files[name] = files[name].replace(f"../media/image{number}-1.jpg", logo)
    path.write_bytes(packed({**files, "visio/media/logo.png": JPEG}))
    pictures = [part.picture for part in read(path)[0].connectors]
    assert len(calls) == 1
    assert len(pictures) == 30
    assert all(picture == pictures[0] for picture in pictures)


@pytest.mark.parametrize(
    ("cell", "usual", "other"),
    [
        ("Transparency", 0, 0.9), ("Brightness", 0.5, 0.7), ("Contrast", 0.5, 0.2),
        ("Gamma", 1, 1.5), ("Blur", 0, 0.1), ("Sharpen", 0, 0.1), ("Denoise", 0, 0.1),
    ],
)  # fmt: skip
def test_effects_of_a_photo_are_told(path: Path, cell: str, usual: float, other: float) -> None:
    note = "a.vssx: not imported, effects of an image: M"
    for value, is_told in ((usual, False), (other, True)):
        image = photo(5, 5, 10, 10, JPEG, **{cell: value})
        path.write_bytes(stencil([Master("M", [image])]))
        library, messages = read(path)
        assert (note in messages) == is_told
        assert library.connectors[0].picture is not None


def test_photo_without_a_size_of_its_own_fills_its_window(path: Path) -> None:
    image = Shape(place(10, 5, 20, 10), photo=JPEG)
    [found] = picture(path, image).shapes
    assert isinstance(found, PictureImage)
    assert (found.x, found.y, found.width, found.height) == (0, 0, 20, 10)


def test_photo_with_damaged_notes_does_not_stop_the_import(path: Path) -> None:
    wrong = with_chunk(png(8, 4), b"eXIf", b"garbage")
    [found] = picture(path, photo(5, 5, 10, 10, wrong)).shapes
    assert isinstance(found, PictureImage)
    assert found.content() == png(8, 4)


def test_curves_of_a_stencil_have_a_limit_together(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [*lines((0, 0)), spline_row("NURBS(1, 3, 0, 0, 0,1,0,1, 1,1,0,1)")]
    curve = Shape(place(10, 5, 20, 10), [(PLAIN, rows)])
    path.write_bytes(stencil([Master(f"M{at}", [curve]) for at in range(3)]))
    assert all(part.picture for part in read(path)[0].connectors)
    monkeypatch.setattr(package, "MAX_EFFORT", 5000)  # one of these curves takes about 3000
    library, messages = read(path)
    drawn = [part.picture is not None for part in library.connectors]
    assert drawn[0], "one curve does not need so much"
    assert not drawn[-1]
    assert any("the image is too complex" in message for message in messages)


def test_curve_of_a_high_degree_does_not_take_long(path: Path) -> None:
    points = 1500
    inner = ",".join(f"{at % 2},{at % 3},{max(0, at - 25)},1" for at in range(points))
    formula = f"NURBS({points}, 25, 0, 0, {inner})"
    rows = [row("MoveTo", 0, 0), row("NURBSTo", 1, 1, points, 1, 0, 1, formula)]
    path.write_bytes(stencil([Master("M", [Shape(place(5e4, 5e4, 1e5, 1e5), [(PLAIN, rows)])])]))
    start = time.perf_counter()
    read(path)
    assert time.perf_counter() - start < 5


@pytest.mark.parametrize(("degree", "is_read"), [(25, True), (26, False)])
def test_degree_of_a_curve_has_a_limit(path: Path, degree: int, is_read: bool) -> None:
    inner = ",".join(f"{at % 2},{at % 3},0,1" for at in range(30))
    formula = f"NURBS(1, {degree}, 0, 0, {inner})"
    rows = [row("MoveTo", 0, 0), row("NURBSTo", 1, 1, 1, 1, 0, 1, formula)]
    path.write_bytes(stencil([Master("M", [Shape(place(5, 5, 10, 10), [(PLAIN, rows)])])]))
    assert ("a.vssx: not imported, geometry NURBSTo: M" in read(path)[1]) != is_read
