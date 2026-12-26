"""Creates the Visio stencils for the tests: ``uv run python tools/make_test_stencil.py``.

Real stencils must not be in the repository, so all content here is invented. The files follow
the public description of the format, [MS-VSDX]. ``builtin/visio`` is based on the same reading
of it, so these files cannot prove that the reading is right; only files made by Visio can.
"""

import argparse
import base64
import io
import math
import struct
import sys
import zipfile
import zlib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

FOLDER = Path(__file__).resolve().parent.parent / "tests/fixtures/stencils"
MAIN = "http://schemas.microsoft.com/office/visio/2012/main"
RELATIONS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
VISIO = "http://schemas.microsoft.com/visio/2010/relationships"
MM = 1 / 25.4  # Visio stores inches
DATE = (2026, 12, 25, 0, 0, 0)  # fixed, so that the bytes are always the same
OLD_FORMAT = bytes.fromhex("d0cf11e0a1b11ae1") + bytes(504)  # signature of a binary .vss
# 16 × 16 pixels, white with a red upper left and a blue lower right quarter. Stored as data,
# because another version of an encoder would write other bytes.
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZG"
    "NywtQFdBRkxOUlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09P"
    "T09PT09PT09PT09PT09PT09PT09PT09PT0//wAARCAAQABADAREAAhEBAxEB/8QAFgABAQEAAAAAAAAAAAAAAAAA"
    "BwAF/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/EABcBAAMBAAAAAAAAAAAAAAAAAAAFBgT/xAAUEQEAAAAAAAAAAAAA"
    "AAAAAAAA/9oADAMBAAIRAxEAPwDCLliazFHIAFqtgf/Z"
)

Value = str | float


@dataclass(frozen=True)
class Row:
    """One row of a section: its kind or name and its cells."""

    cells: Mapping[str, Value]
    kind: str = ""  # MoveTo, LineTo, ...
    name: str = ""  # name of a field


@dataclass(frozen=True)
class Shape:
    """A shape; lengths in inches, angles in radians, y goes up."""

    cells: Mapping[str, Value]
    paths: Sequence[tuple[Mapping[str, Value], Sequence[Row]]] = ()
    data: Sequence[Row] = ()
    points: Sequence[Row] = ()
    letters: Mapping[str, Value] = field(default_factory=dict)
    paragraph: Mapping[str, Value] = field(default_factory=dict)
    text: str = ""  # XML, because it may contain fields and formats
    children: Sequence["Shape"] = ()
    kind: str = ""
    image: str = ""  # ForeignType of an embedded image
    photo: bytes = b""  # file content of an embedded image
    attributes: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Master:
    """One symbol of the stencil."""

    name: str
    shapes: Sequence[Shape]
    page: Mapping[str, Value] = field(default_factory=dict)
    layers: Sequence[Mapping[str, Value]] = ()
    is_hidden: bool = False


STYLES = (
    '<StyleSheet ID="0" NameU="No Style" IsCustomName="1">'
    '<Cell N="LineWeight" V="0.01"/><Cell N="LineColor" V="0"/><Cell N="LinePattern" V="1"/>'
    '<Cell N="FillForegnd" V="1"/><Cell N="FillPattern" V="1"/><Cell N="VerticalAlign" V="1"/>'
    '<Section N="Character"><Row IX="0"><Cell N="Color" V="0"/>'
    '<Cell N="Size" V="0.1111111111111111"/></Row></Section>'
    '<Section N="Paragraph"><Row IX="0"><Cell N="HorzAlign" V="1"/></Row></Section>'
    "</StyleSheet>"
    '<StyleSheet ID="3" NameU="Red" LineStyle="0" FillStyle="0" TextStyle="0">'
    '<Cell N="LineColor" V="24"/></StyleSheet>'
    '<StyleSheet ID="6" NameU="Theme" LineStyle="0" FillStyle="0" TextStyle="0">'
    '<Cell N="LineColor" V="Themed" F="THEMEVAL()"/><Cell N="FillForegnd" V="Themed"/>'
    "</StyleSheet>"
)


def _cells(cells: Mapping[str, Value]) -> str:
    parts = []
    for name, value in cells.items():
        text, _, formula = str(value).partition("|")  # "value|formula"
        given = f" F={quoteattr(formula)}" if formula else ""
        parts.append(f"<Cell N={quoteattr(name)} V={quoteattr(text)}{given}/>")
    return "".join(parts)


def _section(name: str, rows: Iterable[Row], head: Mapping[str, Value], place: int | None) -> str:
    inner = []
    for number, row in enumerate(rows, 1 if name == "Geometry" else 0):
        kind = f' T="{row.kind}"' if row.kind else ""
        named = f" N={quoteattr(row.name)}" if row.name else ""
        index = "" if name == "Property" else f' IX="{number}"'
        inner.append(f"<Row{kind}{named}{index}>{_cells(row.cells)}</Row>")
    index = "" if place is None else f' IX="{place}"'
    return f'<Section N="{name}"{index}>{_cells(head)}{"".join(inner)}</Section>'


def _shape(shape: Shape, counter: list[int], photos: list[bytes]) -> str:
    counter[0] += 1
    kind = shape.kind or (
        "Group" if shape.children else "Foreign" if shape.image or shape.photo else "Shape"
    )
    given = {"LineStyle": "0", "FillStyle": "0", "TextStyle": "0", **shape.attributes}
    marks = "".join(f" {name}={quoteattr(value)}" for name, value in given.items())
    parts = [f'<Shape ID="{counter[0]}" Type="{kind}"{marks}>', _cells(shape.cells)]
    if shape.data:
        parts.append(_section("Property", shape.data, {}, None))
    if shape.points:
        parts.append(_section("Connection", shape.points, {}, None))
    if shape.letters:
        parts.append(_section("Character", [Row(shape.letters)], {}, None))
    if shape.paragraph:
        parts.append(_section("Paragraph", [Row(shape.paragraph)], {}, None))
    for place, (head, rows) in enumerate(shape.paths):
        parts.append(_section("Geometry", rows, head, place))
    if shape.text:
        parts.append(f"<Text>{shape.text}</Text>")
    if shape.photo:
        photos.append(shape.photo)
        reference = f'<Rel r:id="rId{len(photos)}"/>'
        parts.append(
            f'<ForeignData ForeignType="{shape.image or "Bitmap"}">{reference}</ForeignData>'
        )
    elif shape.image:
        parts.append(f'<ForeignData ForeignType="{shape.image}"/>')
    if shape.children:
        inner = "".join(_shape(child, counter, photos) for child in shape.children)
        parts.append(f"<Shapes>{inner}</Shapes>")
    return "".join([*parts, "</Shape>"])


def _document(name: str, inner: str) -> str:
    head = '<?xml version="1.0" encoding="utf-8" ?>\n'
    return f'{head}<{name} xmlns="{MAIN}" xmlns:r="{RELATIONS}">{inner}</{name}>'


def _relations(targets: Mapping[str, tuple[str, str]]) -> str:
    inner = "".join(
        f'<Relationship Id="{name}" Type="{VISIO}/{kind}" Target="{target}"/>'
        for name, (kind, target) in targets.items()
    )
    head = '<?xml version="1.0" encoding="utf-8" ?>\n'
    return f'{head}<Relationships xmlns="{PACKAGE}">{inner}</Relationships>'


def parts_of(masters: Sequence[Master]) -> dict[str, str]:
    """Return the files inside a stencil."""
    listed, files, relations = [], {}, {}
    for number, master in enumerate(masters, 1):
        layers = [Row(cells) for cells in master.layers]
        section = _section("Layer", layers, {}, None) if layers else ""
        hidden = ' Hidden="1"' if master.is_hidden else ""
        listed.append(
            f'<Master ID="{number}" NameU={quoteattr(master.name)} Name={quoteattr(master.name)}'
            f"{hidden}><PageSheet>{_cells(master.page)}{section}</PageSheet>"
            f'<Rel r:id="rId{number}"/></Master>'
        )
        counter = [0]  # the last ID in this master
        photos: list[bytes] = []
        inner = "".join(_shape(shape, counter, photos) for shape in master.shapes)
        files[f"visio/masters/master{number}.xml"] = _document(
            "MasterContents", f"<Shapes>{inner}</Shapes>"
        )
        relations[f"rId{number}"] = ("master", f"master{number}.xml")
        if photos:
            files[f"visio/masters/_rels/master{number}.xml.rels"] = _relations(
                {
                    f"rId{count}": ("image", f"../media/{_photo_name(number, count, photo)}")
                    for count, photo in enumerate(photos, 1)
                }
            )
    colors = '<Colors><ColorEntry IX="24" RGB="#D32F2F"/></Colors>'
    return {
        "[Content_Types].xml": '<?xml version="1.0" encoding="utf-8" ?>\n<Types '
        'xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="xml" ContentType="application/xml"/></Types>',
        "_rels/.rels": _relations({"rId1": ("document", "visio/document.xml")}),
        "visio/document.xml": _document(
            "VisioDocument", f"{colors}<StyleSheets>{STYLES}</StyleSheets>"
        ),
        "visio/_rels/document.xml.rels": _relations({"rId1": ("masters", "masters/masters.xml")}),
        "visio/masters/masters.xml": _document("Masters", "".join(listed)),
        "visio/masters/_rels/masters.xml.rels": _relations(relations),
        **files,
    }


def _photo_name(master: int, count: int, photo: bytes) -> str:
    kinds = {b"\x89P": "png", b"\xff\xd8": "jpg", b"BM": "bmp"}
    return f"image{master}-{count}.{kinds.get(photo[:2], 'bin')}"


def photos_of(masters: Sequence[Master]) -> dict[str, bytes]:
    """Return the images inside a stencil."""

    def every(shapes: Iterable[Shape]) -> Iterator[bytes]:
        for shape in shapes:
            if shape.photo:
                yield shape.photo
            yield from every(shape.children)

    return {
        f"visio/media/{_photo_name(number, count, photo)}": photo
        for number, master in enumerate(masters, 1)
        for count, photo in enumerate(every(master.shapes), 1)
    }


def packed(files: Mapping[str, str | bytes]) -> bytes:
    """Return a ZIP file with the same bytes every time."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            entry = zipfile.ZipInfo(name, DATE)
            archive.writestr(entry, text)  # not compressed: zlib versions differ
    return buffer.getvalue()


def stencil(masters: Sequence[Master]) -> bytes:
    """Return a stencil as the bytes of a file."""
    return packed({**parts_of(masters), **photos_of(masters)})


# --- shapes --------------------------------------------------------------------------------


def place(x: float, y: float, width: float, height: float, **more: Value) -> dict[str, Value]:
    """Return the cells of a box in millimetres; ``x`` and ``y`` are its centre."""
    box = {"PinX": x, "PinY": y, "Width": width, "Height": height}
    box |= {"LocPinX": width / 2, "LocPinY": height / 2}
    return {name: value * MM for name, value in box.items()} | more


def row(kind: str, *values: Value) -> Row:
    """Return a row of a path; the values are in the units of the file."""
    return Row(dict(zip("XYABCDE", values, strict=False)), kind)


def lines(*points: tuple[float, float]) -> list[Row]:
    """Return a path through points in millimetres."""
    kinds = ("MoveTo", *("LineTo",) * (len(points) - 1))
    return [row(kind, x * MM, y * MM) for kind, (x, y) in zip(kinds, points, strict=True)]


def box(width: float, height: float) -> list[Row]:
    """Return the outline of a box in millimetres."""
    return lines((0, 0), (width, 0), (width, height), (0, height), (0, 0))


def png(width: int, height: int, colors: str = "RWWB") -> bytes:
    """Return a PNG image of four areas: two above and two below.

    The letters stand for red, green, blue and white, a space for transparent. Nothing is
    compressed, so the bytes are the same everywhere.
    """
    pixels = {"R": "c81e1eff", "G": "1ea03cff", "B": "1e3cc8ff", "W": "ffffffff", " ": "00000000"}
    found = [bytes.fromhex(pixels[letter]) for letter in colors]
    half = width // 2
    above, below = (
        b"\0" + found[at] * half + found[at + 1] * (width - half) for at in (0, 2)
    )  # the zero before every line means "no filter"
    plain = above * (height // 2) + below * (height - height // 2)
    blocks = [plain[at : at + 0xFFFF] for at in range(0, len(plain), 0xFFFF)]
    stored = b"".join(
        struct.pack("<BHH", number == len(blocks), len(block), len(block) ^ 0xFFFF) + block
        for number, block in enumerate(blocks, 1)
    )
    packed_lines = b"\x78\x01" + stored + struct.pack(">I", zlib.adler32(plain))
    head = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    chunks = ((b"IHDR", head), (b"IDAT", packed_lines), (b"IEND", b""))
    return b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
        for name, body in chunks
    )


def photo(x: float, y: float, width: float, height: float, data: bytes, **more: Value) -> Shape:
    """Return a shape that is filled by an image; ``x`` and ``y`` are its centre."""
    cells: dict[str, Value] = {
        "ImgOffsetX": 0, "ImgOffsetY": 0, "ImgWidth": width * MM, "ImgHeight": height * MM,
    }  # fmt: skip
    return Shape(place(x, y, width, height, **(cells | more)), photo=data)


def data(name: str, value: Value, label: str = "", kind: int = 0) -> Row:
    """Return one field of the Shape Data."""
    cells: dict[str, Value] = {"Value": value, "Label": label or name, "Type": kind}
    return Row(cells, name=name)


def _contact(number: int) -> Shape:
    circle = {"X": 2 * MM, "Y": 2 * MM, "A": 4 * MM, "B": 2 * MM, "C": 2 * MM, "D": 4 * MM}
    return Shape(
        place(15 * number - 10, 10, 4, 4),
        [({}, [Row(circle, "Ellipse")])],
        points=[Row({"X": 2 * MM, "Y": 2 * MM}, "Connection")],
        text=str(number),
        letters={"Size": 2 * MM},
    )


def two_shapes() -> list[Master]:
    """A plug with Shape Data and a socket without."""
    fields = [
        data("PartNumber", "TEST-PLUG-3", "Part number"),
        data("Manufacturer", "Test maker"),
        data("Description", "Made up for tests"),
        data("Pins", 3, "Number of pins", 2),
        data("Price", "1.5", kind=7),
        data("Note", "0|No Formula"),
    ]
    contacts = [_contact(number) for number in (1, 2, 3)]
    body = place(20, 10, 40, 20, DisplayMode=1)
    plug = Shape(body, [({}, box(40, 20))], data=fields, children=contacts)
    socket = Shape(place(10, 10, 20, 20), [({}, box(20, 20))])
    return [Master("Test plug", [plug]), Master("Test socket", [socket])]


def geometry() -> list[Master]:
    """One master for every kind of line, transformation and text."""
    half = math.pi / 2
    quarter = 10 * (1 - math.cos(math.pi / 4))  # bow of a quarter of a circle, radius 10 mm
    plain = {"NoFill": 1}
    corner = lines((0, 0), (20, 0), (20, 5))
    arrow = Shape(place(10, 5, 20, 10), [(plain, corner)])

    def turned(**more: Value) -> list[Shape]:
        return [Shape(place(10, 5, 20, 10, **more), [(plain, corner)])]

    rounded = [
        *lines((10, 0), (30, 0)),
        row("ArcTo", 40 * MM, 10 * MM, quarter * MM),
        *lines((0, 0), (40, 30))[1:],
        row("ArcTo", 30 * MM, 40 * MM, quarter * MM),
        *lines((0, 0), (10, 40))[1:],
        row("ArcTo", 0, 30 * MM, quarter * MM),
        *lines((0, 0), (0, 10))[1:],
        row("ArcTo", 10 * MM, 0, quarter * MM),
    ]
    # The upper half of an ellipse with radii 20 and 10.
    ellipse = [*lines((0, 0)), row("EllipticalArcTo", 40 * MM, 0, 20 * MM, 10 * MM, 0, 2)]
    leaning = [*lines((0, 0)), row("EllipticalArcTo", 0, 40 * MM, -10 * MM, 20 * MM, half, 2)]
    relative = [
        row("RelMoveTo", 0, 0),
        row("RelLineTo", 1, 0),
        row("RelCubBezTo", 1, 1, 1.5, 0, 1.5, 1),
        row("RelQuadBezTo", 0, 1, 0.5, 1.5),
        row("RelEllipticalArcTo", 0, 0, -0.5, 0.5, 0, 1),
    ]
    polyline = [
        *lines((0, 0)),
        row("PolylineTo", 20 * MM, 0, f"0|POLYLINE(0, 1, 0, {10 * MM}, 0.5, {5 * MM})"),
    ]
    spline = [
        *lines((0, 0), (10, 0)),
        row("NURBSTo", 20 * MM, 10 * MM, 0, 1, 0, 1, "0|NURBS(1, 3, 0, 0)"),
        *lines((0, 0), (30, 10))[1:],
    ]
    ring: list[tuple[dict[str, Value], list[Row]]] = [
        ({}, box(20, 20)),
        ({}, lines((5, 5), (15, 5), (15, 15), (5, 15), (5, 5))),
    ]
    text = "<cp IX='0'/>First <fld IX='0'>line</fld>\nSecond"
    inner = Shape(place(5, 5, 10, 10), [(plain, lines((0, 0), (10, 0)))])
    nested = Shape(place(10, 10, 20, 20, Angle=half), children=[
        Shape(place(10, 10, 20, 20, FlipX=1), children=[inner]),
    ])  # fmt: skip
    red = {"LineStyle": "3"}
    half_seen: dict[str, Value] = {
        "FillForegnd": "#0000FF",
        "FillForegndTrans": 0.5,
        "LinePattern": 0,
    }
    return [
        Master("lines", [arrow]),
        Master("round corners", [Shape(place(20, 20, 40, 40), [({}, rounded)])]),
        Master("one arc", [Shape(place(10, 5, 20, 10), [
            (plain, [*lines((0, 0)), row("ArcTo", 20 * MM, 0, 10 * MM)])])]),
        Master("one arc back", [Shape(place(10, 5, 20, 10), [
            (plain, [*lines((0, 0)), row("ArcTo", 20 * MM, 0, -10 * MM)])])]),
        Master("half ellipse", [Shape(place(20, 5, 40, 10), [(plain, ellipse)])]),
        Master("leaning ellipse", [Shape(place(5, 20, 10, 40), [(plain, leaning)])]),
        Master("relative", [Shape(place(10, 10, 20, 20), [({}, relative)])]),
        Master("polyline", [Shape(place(10, 5, 20, 10), [(plain, polyline)])]),
        Master("spline", [Shape(place(15, 5, 30, 10), [({}, spline)])]),
        Master("ring", [Shape(place(10, 10, 20, 20), ring)]),
        Master("turned", turned(Angle=half)),
        Master("mirrored", turned(FlipX=1)),
        Master("upside down", turned(FlipY=1)),
        Master("mirrored and turned", turned(FlipX=1, Angle=half)),
        Master("group", [nested]),
        Master("scaled", [Shape(place(100, 50, 200, 100), [(plain, box(200, 100))])],
               {"PageScale": 1, "DrawingScale": 10}),
        Master("text", [Shape(place(20, 10, 40, 20), [({}, box(40, 20))], text=text,
                              letters={"Size": 3 * MM, "Color": "#0000ff"},
                              paragraph={"HorzAlign": 0})]),
        Master("turned text", [Shape(place(20, 10, 40, 20, Angle=half), [({}, box(40, 20))],
                                     text="Up")]),
        Master("layers", [
            Shape(place(5, 5, 10, 10, LayerMember="0"), [({}, box(10, 10))]),
            Shape(place(5, 5, 90, 90, LayerMember="1"), [({}, box(90, 90))]),
        ], layers=[{"Name": "Seen", "Visible": 1}, {"Name": "Notes", "Visible": 0}]),
        Master("colours", [
            Shape(place(5, 5, 10, 10), [({}, box(10, 10))], attributes=red),
            Shape(place(25, 5, 10, 10, **half_seen), [({}, box(10, 10))]),
            Shape(place(45, 5, 10, 10), [({}, box(10, 10))], attributes={"LineStyle": "6",
                                                                       "FillStyle": "6"}),
        ]),
        Master("image", [
            Shape(place(5, 5, 10, 10), image="EnhMetaFile"),
            Shape(place(5, 5, 10, 10), [({}, box(10, 10))]),
        ]),
        Master("nothing", []),
        Master("hidden", [arrow], is_hidden=True),
    ]  # fmt: skip


def photos() -> list[Master]:
    """Return masters with images; each is displayed as 20 × 10 mm."""
    plain = png(8, 4)
    # Twice as large as its window, which shows the red quarter at the upper left.
    window: dict[str, Value] = {
        "ImgOffsetY": -10 * MM, "ImgWidth": 40 * MM, "ImgHeight": 20 * MM,
    }  # fmt: skip
    outline = Shape(place(10, 5, 20, 10), [({"NoFill": 1}, box(20, 10))])
    return [
        Master("png", [photo(10, 5, 20, 10, plain)]),
        Master("jpeg", [photo(10, 5, 20, 10, JPEG)]),
        Master("cropped", [photo(10, 5, 20, 10, plain, **window)]),
        Master("turned", [photo(10, 5, 10, 20, plain, Angle=math.pi / 2)]),
        Master("mirrored", [photo(10, 5, 20, 10, plain, FlipX=1)]),
        Master("in a group", [
            Shape(place(10, 5, 20, 10), children=[outline, photo(10, 5, 20, 10, plain)]),
        ]),
        Master("damaged", [outline, photo(10, 5, 20, 10, plain[: len(plain) // 2])]),
        Master("metafile", [outline, Shape(place(10, 5, 20, 10), image="EnhMetaFile",
                                           photo=b"\1\0\0\0")]),
    ]  # fmt: skip


def fixtures() -> dict[str, bytes]:
    """Return all files for the tests: valid ones and one for every kind of error."""
    good = parts_of(two_shapes())
    entity = '<!DOCTYPE a [<!ENTITY e SYSTEM "file:///c:/windows/win.ini">]>'
    first = "visio/masters/master1.xml"
    outside = good[first].replace("?>\n", f"?>\n{entity}", 1).replace("<Text>1", "<Text>&e;")
    whole = packed(good)
    return {
        "synthetic-2-shapes.vssx": whole,
        "synthetic-geometry.vssx": stencil(geometry()),
        "synthetic-photos.vssx": stencil(photos()),
        "synthetic-broken-archive.vssx": whole[: len(whole) // 2],
        "synthetic-broken-entity.vssx": packed({**good, first: outside}),
        "synthetic-broken-xml.vssx": packed({**good, "visio/masters/masters.xml": "<Masters>"}),
        "synthetic-broken-no-masters.vssx": stencil([]),
        "synthetic-broken-other-file.vssx": packed({"a.txt": "This is no stencil."}),
        "synthetic-old-format.vss": OLD_FORMAT,
    }


def main() -> int:
    """Write the files, or list those that are out of date."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="only compare")
    is_check = parser.parse_args().check
    wrong = []
    for name, content in fixtures().items():
        path = FOLDER / name
        if is_check:
            wrong += [name] if not path.is_file() or path.read_bytes() != content else []
        else:
            FOLDER.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            print(path.relative_to(FOLDER.parents[2]).as_posix(), len(content))
    for name in wrong:
        print(f"{name}: out of date, run: uv run python tools/make_test_stencil.py")
    return int(bool(wrong))


# Also used by tests that build their own files.
__all__ = [
    "JPEG", "MM", "Master", "Row", "Shape", "box", "data", "escape", "fixtures", "geometry",
    "lines", "packed", "parts_of", "photo", "photos", "photos_of", "place", "png", "row",
    "stencil", "two_shapes",
]  # fmt: skip


if __name__ == "__main__":
    sys.exit(main())
