"""PDF files read back with pypdf: shapes, texts, fonts and images."""

import io
import math
import struct
import zlib
from pathlib import Path
from typing import Any

import pytest
from PIL import Image as Pixels
from pypdf import PdfReader
from pypdf.generic import ContentStream
from tests.image_parts import chunk, with_chunk
from tools.make_test_stencil import JPEG, png

from ariwire.builtin import pdf
from ariwire.builtin.pdf import MM, PdfExporter
from ariwire.core.base import DataError
from ariwire.core.drawing import (
    Arc,
    Circle,
    Drawing,
    Image,
    Polyline,
    Rect,
    Stroke,
    Text,
    crossed_frame,
)
from ariwire.core.raster import is_kept
from ariwire.io import project_file
from ariwire.render.build import build_drawing

FIXTURES = Path(__file__).parents[1] / "fixtures"
PROJECTS = sorted(FIXTURES.glob("projects*/*.ariwire"))
Operation = tuple[str, list[Any]]


def exported(drawing: Drawing, folder: Path) -> PdfReader:
    path = folder / "a.pdf"
    PdfExporter().export(drawing, path)
    return PdfReader(path)


def operations(reader: PdfReader) -> list[Operation]:
    """Return the operators of the page and their operands."""
    contents = ContentStream(reader.pages[0].get_contents(), reader)
    # B* and f* use the even-odd rule, B and f the nonzero rule; simple shapes look the same.
    return [(name.decode().rstrip("*"), operands) for operands, name in contents.operations]


def points(reader: PdfReader) -> list[tuple[float, float]]:
    return [
        (float(numbers[0]), float(numbers[1]))
        for name, numbers in operations(reader)
        if name in {"m", "l"}
    ]


@pytest.mark.parametrize("path", PROJECTS, ids=lambda path: path.stem)
def test_every_line_and_every_text_is_there(path: Path, tmp_path: Path) -> None:
    drawing = build_drawing(project_file.load(path))
    reader = exported(drawing, tmp_path)
    page = reader.pages[0]
    assert float(page.mediabox.width) == pytest.approx(drawing.width * MM, abs=0.01)
    assert float(page.mediabox.height) == pytest.approx(drawing.height * MM, abs=0.01)
    moves: list[tuple[float, float]] = []
    for shape in drawing.shapes:
        if isinstance(shape, Polyline) and (shape.stroke.width or shape.fill):
            moves += shape.points
        elif isinstance(shape, Circle):  # its path starts on the right side
            moves.append((shape.x + shape.radius, shape.y))
    expected = [(x * MM, (drawing.height - y) * MM) for x, y in moves]
    found = points(reader)
    assert len([shape for shape in drawing.shapes if isinstance(shape, Arc)]) <= 1
    if not any(isinstance(shape, Arc) for shape in drawing.shapes):  # an arc also moves the pen
        assert len(found) == len(expected)
        for seen, wanted in zip(found, expected, strict=True):
            assert seen == pytest.approx(wanted, abs=0.01)
    rectangles = [numbers for name, numbers in operations(reader) if name == "re"]
    boxes = [shape for shape in drawing.shapes if isinstance(shape, Rect)]
    assert len(rectangles) == len(boxes)
    for numbers, box in zip(rectangles, boxes, strict=True):
        frame = (box.x, drawing.height - box.y - box.height, box.width, box.height)
        assert [float(number) / MM for number in numbers] == pytest.approx(frame, abs=0.01)
    text = page.extract_text()
    for shape in drawing.shapes:
        if isinstance(shape, Text):
            assert shape.text in text


def test_fonts_are_inside_the_file(tmp_path: Path) -> None:
    drawing = Drawing("T", 100, 50, (Text(5, 10, "Жгут"), Text(5, 20, "Жгут", bold=True)))
    page = exported(drawing, tmp_path).pages[0]
    fonts = [font.get_object() for font in page["/Resources"]["/Font"].values()]  # type: ignore[index]
    embedded = [font for font in fonts if "Arial" in font["/BaseFont"]]
    assert len(embedded) == 2
    assert all("/FontFile2" in font["/FontDescriptor"].get_object() for font in embedded)


@pytest.mark.parametrize(
    ("text", "read"), [("X1 שלום", "X1 שלום"), ("אספקה 24V", "24V אספקה"), ("X1 24V", "X1 24V")]
)
def test_hebrew_is_seen_from_right_to_left(tmp_path: Path, text: str, read: str) -> None:
    drawing = Drawing("T", 100, 50, (Text(5, 10, text),))
    # The file holds Hebrew in visual order, with the last letter first. pypdf reverses it back
    # into reading order; a text written in reading order would come out reversed.
    assert exported(drawing, tmp_path).pages[0].extract_text() == read


@pytest.mark.parametrize(("start", "end", "side"), [(0, 90, 1), (180, 270, -1)])
def test_arc_goes_clockwise_as_in_the_drawing(
    tmp_path: Path, start: float, end: float, side: int
) -> None:
    drawing = Drawing("T", 100, 100, (Arc(50, 40, 10, start, end),))
    points = [
        (float(numbers[-2]) / MM, 100 - float(numbers[-1]) / MM)
        for name, numbers in operations(exported(drawing, tmp_path))
        if name in {"m", "c"}
    ]
    assert len(points) >= 2
    # From 0 to 90 degrees clockwise is to the right of the centre and below it.
    for x, y in points:
        assert (x - 50) * side >= -0.01
        assert (y - 40) * side >= -0.01


def test_circle_arc_dash_and_colours(tmp_path: Path) -> None:
    drawing = Drawing(
        "T",
        100,
        100,
        (
            Circle(50, 40, 10, Stroke("#ff0000", 0.5), "#00ff00"),
            Arc(50, 40, 10, 0, 90),
            Polyline(((0, 0), (10, 0)), Stroke("#0000ff", 0.7, (2.0, 1.0))),
        ),
    )
    found = operations(exported(drawing, tmp_path))
    names = [name for name, _ in found]
    assert "B" in names, "filled and with a border"
    dashes = [
        [float(part) / MM for part in numbers[0]]
        for name, numbers in found
        if name == "d" and numbers[0]
    ]
    assert dashes == [pytest.approx([2, 1])]
    widths = {round(float(numbers[0]) / MM, 2) for name, numbers in found if name == "w"}
    assert {0.5, 0.25, 0.7} <= widths
    pens = [tuple(float(part) for part in numbers) for name, numbers in found if name == "RG"]
    assert (1, 0, 0) in pens
    # The arc goes from the right to the bottom, where y is smaller in PDF.
    start = names.index("B") + 1
    curves = [numbers for name, numbers in found[start:] if name == "c"]
    moves = [numbers for name, numbers in found[start:] if name == "m"]
    ends = [
        tuple(float(part) / MM for part in moves[0]),
        tuple(float(part) / MM for part in curves[-1][-2:]),
    ]
    assert sorted(ends) == [pytest.approx((50, 50), abs=0.01), pytest.approx((60, 60), abs=0.01)]


def test_shape_without_a_pen_has_no_line(tmp_path: Path) -> None:
    drawing = Drawing(
        "T",
        10,
        10,
        (Rect(1, 1, 5, 5, Stroke(width=0), "#ffffff"), Rect(1, 1, 5, 5, Stroke(width=0))),
    )
    names = [name for name, _ in operations(exported(drawing, tmp_path))]
    assert names.count("f") == 1
    assert names.count("re") == 1
    assert "S" not in names


def test_without_arial_the_error_is_clear(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf, "font_folders", lambda: [tmp_path])
    with pytest.raises(DataError, match=r"Arial .* is not installed"):
        PdfExporter().export(Drawing("T", 10, 10, ()), tmp_path / "a.pdf")


def test_same_drawing_gives_the_same_file(tmp_path: Path) -> None:
    drawing = build_drawing(project_file.load(PROJECTS[0]))
    for name in ("a.pdf", "b.pdf"):
        PdfExporter().export(drawing, tmp_path / name)
    assert (tmp_path / "a.pdf").read_bytes() == (tmp_path / "b.pdf").read_bytes()
    reader = PdfReader(tmp_path / "a.pdf")
    assert reader.metadata is not None
    assert reader.metadata.title == drawing.title


def test_circle_is_round(tmp_path: Path) -> None:
    drawing = Drawing("T", 100, 100, (Circle(50, 40, 10),))
    curves = [
        (float(numbers[4]) / MM, float(numbers[5]) / MM)
        for name, numbers in operations(exported(drawing, tmp_path))
        if name == "c"
    ]
    assert len(curves) == 4
    assert all(math.hypot(x - 50, y - 60) == pytest.approx(10, abs=0.01) for x, y in curves)


@pytest.mark.parametrize(
    ("angle", "along"), [(0, (1, 0)), (90, (0, -1)), (180, (-1, 0)), (270, (0, 1))]
)
def test_turned_text_goes_clockwise_around_its_start(
    tmp_path: Path, angle: float, along: tuple[float, float]
) -> None:
    """In PDF, y goes up, so a text turned by 90 degrees runs towards smaller y."""
    drawing = Drawing("T", 100, 50, (Text(20, 30, "X1", angle=angle), Text(1, 1, "after")))
    seen: dict[str, tuple[list[float], list[float]]] = {}

    def look(text: str, page: list[float], line: list[float], *_: object) -> None:
        if text.strip():
            seen[text.strip()] = (page, line)

    exported(drawing, tmp_path).pages[0].extract_text(visitor_text=look)
    page, line = seen["X1"]
    assert (page[0], page[1]) == pytest.approx(along, abs=1e-4)
    x, y = line[4] * page[0] + line[5] * page[2], line[4] * page[1] + line[5] * page[3]
    assert ((x + page[4]) / MM, (y + page[5]) / MM) == pytest.approx((20, 20), abs=0.01)
    assert (seen["after"][0][0], seen["after"][0][1]) == (1, 0), "the next text is not turned"


# --- images ----------------------------------------------------------------------------------


def corners(reader: PdfReader) -> list[list[tuple[float, float]]]:
    """Return the corners of every image in millimetres from the upper left corner of the page."""
    height = float(reader.pages[0].mediabox.height)
    found, saved = [], []
    now = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for name, operands in operations(reader):
        if name == "q":
            saved.append(now)
        elif name == "Q":
            now = saved.pop()
        elif name == "cm":
            a, b, c, d, e, f = map(float, operands)
            p, q, r, s, t, u = now
            now = (
                a * p + b * r, a * q + b * s, c * p + d * r, c * q + d * s,
                e * p + f * r + t, e * q + f * s + u,
            )  # fmt: skip
        elif name == "Do":
            a, b, c, d, e, f = now
            # In PDF, an image fills the unit square, and its upper left corner is at 0, 1.
            places = [(x * a + y * c + e, x * b + y * d + f)
                      for x, y in ((0, 1), (1, 1), (1, 0), (0, 0))]  # fmt: skip
            found.append([(x / MM, (height - y) / MM) for x, y in places])
    return found


@pytest.mark.parametrize("angle", [0, 30, 90, 200])
def test_photo_is_in_its_place(tmp_path: Path, angle: float) -> None:
    images = (Image(40, 30, 16, 9, png(8, 4), angle=angle), Image(60, 40, 8, 8, JPEG))
    reader = exported(Drawing("T", 100, 80, images), tmp_path)
    found = corners(reader)
    assert len(found) == 2
    for places, image in zip(found, images, strict=True):
        for one, two in zip(places, image.corners(), strict=True):
            assert one == pytest.approx(two, abs=0.01)


def test_photo_keeps_its_colours_and_what_is_seen_through(tmp_path: Path) -> None:
    images = (Image(0, 0, 8, 4, png(8, 4, "R WB")), Image(0, 10, 8, 4, png(8, 4, "R WB")))
    reader = exported(Drawing("T", 100, 80, images), tmp_path)
    resources: Any = reader.pages[0]["/Resources"]
    assert len(corners(reader)) == 2
    assert len(resources["/XObject"]) == 1, "one file is in the PDF once"
    image = reader.pages[0].images[0].image
    assert image is not None
    pixels = image.convert("RGBA")
    assert pixels.getpixel((0, 0)) == (200, 30, 30, 255)
    assert pixels.getpixel((7, 3)) == (30, 60, 200, 255)
    see_through = pixels.getpixel((7, 0))
    assert isinstance(see_through, tuple)
    assert see_through[3] == 0


def see_through(mode: str) -> bytes:
    """Return a PNG file whose right half is transparent, by alpha channel or by colour key."""
    left = (200, 30, 30, 255) if mode in {"RGBA", "RGB", "P"} else (90, 90, 90, 255)
    image = Pixels.new("RGBA", (40, 20), (0, 0, 0, 0))
    image.paste(left, (0, 0, 20, 20))
    stream = io.BytesIO()
    if mode in {"RGBA", "LA"}:
        image.convert(mode).save(stream, "PNG")
    else:  # one colour is marked as transparent
        plain = image.convert("RGB")
        plain = plain.quantize(4) if mode == "P" else plain.convert(mode)
        plain.save(stream, "PNG", transparency=plain.getpixel((30, 5)))
    return stream.getvalue()


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P", "RGB", "L"])
def test_every_kind_of_transparency_is_kept(tmp_path: Path, mode: str) -> None:
    data = see_through(mode)
    assert is_kept(data)
    reader = exported(Drawing("T", 100, 80, (Image(0, 0, 40, 20, data),)), tmp_path)
    image = reader.pages[0].images[0].image
    assert image is not None
    pixels: Any = image.convert("RGBA")
    assert pixels.getpixel((5, 5))[3] == 255
    assert pixels.getpixel((35, 5))[3] == 0


def test_damaged_photo_becomes_a_frame(tmp_path: Path) -> None:
    """A project from elsewhere may contain one, and its drawing must still be exported."""
    image = Image(10, 20, 8, 4, png(8, 4)[:99], angle=30)
    with pytest.raises(OSError, match="truncated"):
        Pixels.open(io.BytesIO(image.data)).load()
    drawing = Drawing("T", 100, 80, (image, Circle(50, 40, 10)))
    reader = exported(drawing, tmp_path)
    assert corners(reader) == []
    lines = Drawing("T", 100, 80, (*crossed_frame(image), Circle(50, 40, 10)))
    (tmp_path / "b").mkdir()
    assert operations(reader) == operations(exported(lines, tmp_path / "b"))


def test_grey_with_few_bits_that_means_nothing(tmp_path: Path) -> None:
    """tRNS gives the grey in 2 bits (1 of 0 to 3), the decoded pixels in 8 bits (85 of 255)."""
    head = chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 1, 2, 0, 0, 0, 0))
    data = b"\x89PNG\r\n\x1a\n" + head + chunk(b"tRNS", b"\0\1")
    data += chunk(b"IDAT", zlib.compress(b"\0\xaa\x55")) + chunk(b"IEND", b"")
    assert is_kept(data)
    reader = exported(Drawing("T", 100, 80, (Image(0, 0, 40, 20, data),)), tmp_path)
    image = reader.pages[0].images[0].image
    assert image is not None
    pixels: Any = image.convert("RGBA")
    assert pixels.getpixel((1, 0)) == (170, 170, 170, 255)
    assert pixels.getpixel((6, 0))[3] == 0


def test_photo_with_damaged_notes_is_drawn(tmp_path: Path) -> None:
    """A plugin may provide one, and Pillow refuses to open it because of the metadata."""
    data = with_chunk(png(8, 4), b"pHYs", b"\0")
    with pytest.raises(ValueError, match="Truncated pHYs"):
        Pixels.open(io.BytesIO(data))
    reader = exported(Drawing("T", 100, 80, (Image(10, 10, 8, 4, data),)), tmp_path)
    assert len(corners(reader)) == 1
