"""DXF files read back with ezdxf: every part of the drawing is there."""

from pathlib import Path
from typing import Any

import ezdxf
import pytest
from ezdxf.document import Drawing as DxfDocument
from tools.make_test_stencil import JPEG

from ariwire.builtin.dxf import APP, CAPITAL, DARK, PAPER, DxfExporter
from ariwire.core.drawing import (
    Arc,
    Circle,
    Drawing,
    Image,
    Layer,
    Polyline,
    Rect,
    Stroke,
    Text,
    crossed_frame,
)
from ariwire.io import project_file
from ariwire.render.layout import build_drawing

FIXTURES = Path(__file__).parents[1] / "fixtures"
PROJECTS = sorted(FIXTURES.glob("projects*/*.ariwire"))


def exported(drawing: Drawing, folder: Path) -> DxfDocument:
    path = folder / "a.dxf"
    DxfExporter().export(drawing, path)
    document = ezdxf.readfile(path)
    auditor = document.audit()
    assert auditor.errors == []
    assert auditor.fixes == []
    return document


def shapes(document: DxfDocument) -> list[Any]:
    """Return the entities as Any: their common base class lacks the methods used here."""
    return list(document.modelspace())


def seen(color: str) -> set[int]:
    """Return the equivalent colours; LibreCAD swaps pure black and pure white."""
    return {"#000000": {0, DARK}, "#ffffff": {PAPER}}.get(color, {int(color[1:], 16)})


@pytest.mark.parametrize("path", PROJECTS, ids=lambda path: path.stem)
def test_every_shape_is_in_its_place(path: Path, tmp_path: Path) -> None:
    drawing = build_drawing(project_file.load(path))
    document = exported(drawing, tmp_path)
    assert document.units == ezdxf.units.MM
    entities = iter(shapes(document))

    def up(x: float, y: float) -> Any:
        return pytest.approx(x, abs=1e-3), pytest.approx(drawing.height - y, abs=1e-3)

    for shape in drawing.shapes:
        entity = next(entities)
        match shape:
            case Polyline():
                points = [tuple(point) for point in entity.get_points("xy")]
                assert points == [up(*point) for point in shape.points]
            case Rect():
                if shape.fill:
                    assert entity.dxftype() == "HATCH"
                    assert entity.dxf.true_color in seen(shape.fill)
                    [border] = entity.paths
                    assert len(border.vertices) == 4
                    entity = next(entities)
                assert entity.closed
                right, bottom = shape.x + shape.width, shape.y + shape.height
                points = [tuple(point) for point in entity.get_points("xy")]
                assert points[0] == up(shape.x, shape.y)
                assert points[2] == up(right, bottom)
            case Text():
                assert entity.plain_text() == shape.text
                assert (entity.dxf.insert.x, entity.dxf.insert.y) == up(shape.x, shape.y)
                assert entity.dxf.height == pytest.approx(shape.size * CAPITAL)
                font = document.styles.get(entity.dxf.style).dxf.font
                assert font == ("arialbd.ttf" if shape.bold else "arial.ttf")
        assert not isinstance(shape, Image), "no project of the tests has one"
        color = shape.color if isinstance(shape, Text) else shape.stroke.color
        assert entity.dxf.true_color in seen(color)
    assert next(entities, None) is None
    assert document.header["$EXTMAX"][:2] == pytest.approx((drawing.width, drawing.height))


def test_option_of_ezdxf_is_restored_after_a_failure(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        DxfExporter().export(Drawing("T", 1, 1, ()), tmp_path / "missing/a.dxf")
    assert not ezdxf.options.write_fixed_meta_data_for_testing


def test_layers_tell_what_a_shape_is(tmp_path: Path) -> None:
    drawing = Drawing(
        "Layers",
        100,
        100,
        (
            Rect(0, 0, 100, 100, layer=Layer.FRAME),
            Rect(1, 1, 10, 10),
            Polyline(((0, 0), (5, 0)), Stroke(width=1.0)),
            Polyline(((0, 0), (5, 0)), Stroke("#2e7d32", 0.7)),
            Polyline(((0, 0), (5, 0)), Stroke("#fdd835", 0.7, (2.0, 1.0))),
            Polyline(((0, 0), (5, 0)), Stroke("#9e9e9e", 0.7)),
            Polyline(((0, 0), (5, 0)), layer=Layer.DIMENSION),
            Text(1, 1, "text"),
        ),
    )
    document = exported(drawing, tmp_path)
    layers = [entity.dxf.layer for entity in shapes(document)]
    wires = ["WIRE_OUTLINE", "WIRE_GN", "WIRE_YE", "WIRE_OTHER"]
    assert layers == ["FRAME", "TABLE", *wires, "DIMENSION", "TEXT"]
    dashed = shapes(document)[4]
    assert dashed.dxf.true_color == 0xFDD835
    assert dashed.dxf.lineweight == 70
    pattern = document.linetypes.get(dashed.dxf.linetype).pattern_tags.tags
    assert [tag.value for tag in pattern if tag.code == 49] == [2.0, -1.0]


@pytest.mark.parametrize(
    "text", ["Жгут № 1", "0.5 mm² · 550 mm", "a^b %%d %%u 50%", "<&>", "漢字", "\\P{x}"]
)
def test_text_is_read_back_without_loss(text: str, tmp_path: Path) -> None:
    document = exported(Drawing("T", 10, 10, (Text(1, 1, text),)), tmp_path)
    [entity] = shapes(document)
    assert entity.plain_text() == text


def test_hebrew_is_written_as_it_is_seen_and_keeps_its_reading_order(tmp_path: Path) -> None:
    text = "X1 שלום 12"
    [entity] = shapes(exported(Drawing("T", 10, 10, (Text(1, 1, text),)), tmp_path))
    assert entity.plain_text() == "X1 12 םולש"
    assert [tag.value for tag in entity.get_xdata(APP) if tag.code == 1000] == [text]


def test_line_that_begins_in_hebrew_keeps_its_units(tmp_path: Path) -> None:
    [entity] = shapes(exported(Drawing("T", 10, 10, (Text(1, 1, "אספקה 24V"),)), tmp_path))
    assert entity.plain_text() == "24V הקפסא", "as in the window: 24V stands together, on the left"


def test_control_characters_do_not_break_the_file(tmp_path: Path) -> None:
    drawing = Drawing("T", 10, 10, (Text(1, 1, "a\r\nb\x01c\ud800"), Text(1, 2, "\n")))
    first, _ = shapes(exported(drawing, tmp_path))
    assert first.plain_text() == "a b\ufffdc\ufffd"


def test_same_drawing_gives_the_same_file(tmp_path: Path) -> None:
    drawing = build_drawing(project_file.load(PROJECTS[0]))
    for name in ("a.dxf", "b.dxf"):
        DxfExporter().export(drawing, tmp_path / name)
    assert (tmp_path / "a.dxf").read_bytes() == (tmp_path / "b.dxf").read_bytes()


def test_circle_arc_and_filled_area(tmp_path: Path) -> None:
    drawing = Drawing(
        "T",
        100,
        100,
        (
            Circle(50, 40, 10, fill="#ff0000"),
            Arc(50, 40, 10, 0, 90),
            Arc(50, 40, 10, 45, 405),
            Polyline(((0, 0), (10, 0), (10, 10)), fill="#00ff00"),
        ),
    )
    hatch, circle, arc, full, area, border = shapes(exported(drawing, tmp_path))
    assert hatch.dxf.true_color == 0xFF0000
    assert (circle.dxf.center.x, circle.dxf.center.y, circle.dxf.radius) == (50, 60, 10)
    # Clockwise from right to bottom equals counter-clockwise from bottom to right, as in DXF.
    assert arc.start_point.isclose((50, 50))
    assert arc.end_point.isclose((60, 60))
    assert full.dxftype() == "CIRCLE"
    assert area.dxftype() == "HATCH"
    assert border.closed


def test_drawing_is_readable_on_a_dark_and_on_a_white_screen(tmp_path: Path) -> None:
    # LibreCAD shows black as white on its dark screen, and white as black on paper.
    drawing = Drawing(
        "T",
        100,
        100,
        (
            Text(5, 5, "on the screen"),
            Rect(10, 10, 50, 20, fill="#ffffff"),
            Text(12, 15, "in the cell"),
            Polyline(((10, 20), (60, 20)), layer=Layer.TABLE),
            Polyline(((10, 20), (90, 20)), layer=Layer.TABLE),
            Polyline(((60, 15), (10, 15))),
            Polyline(((60, 15), (90, 15)), Stroke("#ffffff", 0.7)),
            Polyline(((70, 70), (90, 70), (70, 90)), layer=Layer.SYMBOL, fill="#fdd835"),
            Circle(75, 75, 2),
            Circle(88, 88, 2),
            Circle(20, 80, 10, fill="#ffffff"),
            Text(18, 80, "in the circle"),
            Rect(40, 80, 10, 10, fill="#000000"),
            Text(41, 85, "on black", color="#ffffff"),
        ),
    )
    document = exported(drawing, tmp_path)
    colors = [entity.dxf.true_color for entity in shapes(document)]
    assert colors == [
        *(0, PAPER, DARK, DARK, DARK),  # a text outside; an area, its border, a text, a line
        *(0, 0, PAPER),  # a line that leaves the area, the outline of a wire, a white wire
        *(0xFDD835, DARK, DARK, 0),  # a triangle, a circle in it and one beside it
        *(PAPER, DARK, DARK),
        *(0, 0, PAPER),  # a black area becomes white on a dark screen
    ]


@pytest.mark.parametrize(("angle", "is_inside"), [(0, False), (180, True), (90, True)])
def test_turned_text_is_black_where_its_letters_are(
    tmp_path: Path, angle: float, is_inside: bool
) -> None:
    """The text starts at the upper edge of a white area, so upright letters are above the area."""
    white = Rect(20, 60, 40, 20, fill="#ffffff")
    text = Text(40, 60.5, "X1", size=5, angle=angle)
    *_, found = shapes(exported(Drawing("T", 100, 100, (white, text)), tmp_path))
    assert found.dxf.true_color == (DARK if is_inside else 0)


@pytest.mark.parametrize(
    ("text", "bold", "style"),
    [
        ("Жгут № 1 – 0,5 мм² ≈ 3", False, "lc_opengost-ar"),
        ("Test 24V", True, "lc_opengost-br"),
        ("X1 שלום", False, "unicode"),
        ("→ N1", False, "unicode"),
        ("X1 שלום", True, "unicode"),
    ],
)
def test_style_has_the_name_of_a_font_that_librecad_brings(
    text: str, bold: bool, style: str, tmp_path: Path
) -> None:
    document = exported(Drawing("T", 9, 9, (Text(1, 1, text, bold=bold),)), tmp_path)
    [entity] = shapes(document)
    assert entity.dxf.style == style
    # LibreCAD draws letters as strokes, which are invisible on paper without a line weight.
    assert entity.dxf.lineweight == (30 if bold else 18)
    assert entity.dxf.width == (0.8 if style == "unicode" else 1), "that font is wider than Arial"
    assert document.styles.get(style).dxf.font.startswith("arial")


def test_dashes_have_names_that_librecad_knows(tmp_path: Path) -> None:
    dashes: tuple[tuple[float, ...], ...] = (
        *((1.5, 1.0), (2.0, 2.0), (3.0, 1.5), (3.1, 1.5), (6.0, 3.0), (12.0, 6.0)),
        *((2.0, 2.0), (4.0, 1.0, 1.0, 1.0)),
    )
    lines = [Polyline(((0, 0), (90, 0)), Stroke(dash=dash)) for dash in dashes]
    document = exported(Drawing("T", 99, 9, tuple(lines)), tmp_path)
    names = [entity.dxf.linetype for entity in shapes(document)]
    known = ["DASHEDTINY", "DASHED2", "HIDDEN2", "DASH_3.1_1.5", "DASHED", "DASHEDX2", "DASHED2"]
    assert names == [*known, "DASH_4_1_1_1"]
    for name, dash in zip(names, dashes, strict=True):
        tags = document.linetypes.get(name).pattern_tags.tags
        assert [abs(tag.value) for tag in tags if tag.code == 49] == list(dash)


def test_turned_text_goes_clockwise_around_its_start(tmp_path: Path) -> None:
    texts = (Text(5, 10, "A", angle=90), Text(5, 20, "B", angle=-22.5), Text(5, 30, "C"))
    found = list(shapes(exported(Drawing("T", 100, 50, texts), tmp_path)))
    # In DXF, y goes up and angles are counter-clockwise.
    assert [entity.dxf.rotation for entity in found] == [270, 22.5, 0]
    assert [(entity.dxf.insert.x, entity.dxf.insert.y) for entity in found] == [
        (5, 40),
        (5, 30),
        (5, 20),
    ]


def test_photo_is_a_crossed_frame(tmp_path: Path) -> None:
    image = Image(40, 30, 16, 9, JPEG, angle=30)
    document = exported(Drawing("T", 100, 80, (image, Circle(5, 5, 1))), tmp_path)
    frame, *cross, circle = shapes(document)
    assert circle.dxftype() == "CIRCLE"
    lines = [[tuple(point) for point in line.get_points("xy")] for line in (frame, *cross)]
    one, two, three, four = ((x, 80 - y) for x, y in image.corners())
    expected = [[one, two, three, four], [one, three], [two, four]]
    for line, places in zip(lines, expected, strict=True):
        assert line[: len(places)] == [pytest.approx(place, abs=1e-3) for place in places]
    layers = {entity.dxf.layer for entity in (frame, *cross)}
    assert layers == {
        shapes(exported(Drawing("T", 100, 80, crossed_frame(image)), tmp_path))[0].dxf.layer
    }
