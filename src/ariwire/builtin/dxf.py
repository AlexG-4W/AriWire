"""DXF export for LibreCAD and other CAD programs.

Names and colours follow the behaviour of LibreCAD 2.2.1: it selects the font by the name of the
text *style*, draws a line dashed only if its line type has one of the standard names, and swaps
pure black and white depending on the background.
"""

import math
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

from ariwire.builtin.text import one_line, visual
from ariwire.core.colors import WIRE_COLORS
from ariwire.core.drawing import (
    Arc,
    Circle,
    Drawing,
    Image,
    Layer,
    Point,
    Polyline,
    Rect,
    Shape,
    Stroke,
    Text,
    crossed_frame,
    turned,
)
from ariwire.plugins.api import Registry

if TYPE_CHECKING:
    from ezdxf.document import Drawing as DxfDocument
    from ezdxf.entities import Hatch
    from ezdxf.layouts.layout import Modelspace

Lines = Polyline | Rect | Text | Circle | Arc
VERSION = "R2010"
MILLIMETRES = 4
FULL_TURN = 360
# The font size includes descenders, while DXF uses the height of capital letters.
CAPITAL = 0.716
# Style names are LibreCAD font names; the font files are for other programs. The first two are
# drawing fonts, narrower than Arial, so every text stays within its cell.
PLAIN, BOLD, OTHER = "lc_opengost-ar", "lc_opengost-br", "unicode"
FONTS = {PLAIN: "arial.ttf", BOLD: "arialbd.ttf", OTHER: "arial.ttf"}
# Characters available in the drawing fonts; all others, e.g. Hebrew and arrows, need OTHER.
DRAWING_LETTERS = re.compile(
    "[ -\u00ff\u0391-\u03c9\u0400-\u045f\u2010-\u2026\u2030-\u2034\u2070-\u208e"
    "\u20ac\u2116\u2122\u2126\u2212-\u221a\u2248\u2260-\u2265]*"
)
# Stroke width relative to the text height; the drawing fonts consist of single lines.
LETTER_WIDTH, BOLD_LETTER_WIDTH = 0.1, 0.16
OTHER_NARROWER = 0.8  # OTHER is wider than Arial, so long words would leave their cell
DARK, PAPER = 0x010101, 0xFEFEFE  # nearly black and white, so LibreCAD does not swap them
LIGHT = 0x80  # luminance from which an area counts as light and carries black text
TOUCH = 0.01
BAND = 20.0  # mm; light areas are indexed by horizontal bands of the sheet
# Names of dashed line types by the length in mm of a dash and its gap in LibreCAD.
DASHES = {
    1.55: ("DASHEDTINY",),
    4.67: ("DASHED2", "HIDDEN2"),
    9.3: ("DASHED", "HIDDEN"),
    18.6: ("DASHEDX2", "HIDDENX2"),
}
APP = "ARIWIRE"  # application id for the logical order of right-to-left texts
CODE_OF = {color: code for code, color in WIRE_COLORS.items()}
# Line widths allowed in DXF, in 1/100 mm.
WIDTHS = (
    0, 5, 9, 13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60, 70, 80, 90, 100, 106, 120, 140, 158, 200,
    211,
)  # fmt: skip


class DxfExporter:
    """DXF in millimetres with the y axis pointing up; the output is reproducible."""

    id = "dxf"
    title = "DXF"
    suffixes = (".dxf",)

    def export(self, drawing: Drawing, path: Path) -> None:
        """Write the drawing to a file."""
        # ezdxf takes about a second to import, and plugins are loaded at every program start.
        import ezdxf  # noqa: PLC0415 (slow import)

        fixed = ezdxf.options.write_fixed_meta_data_for_testing
        ezdxf.options.write_fixed_meta_data_for_testing = True  # no dates or random ids
        try:
            document = ezdxf.new(VERSION, units=MILLIMETRES)
            document.appids.add(APP)
            for style, font in FONTS.items():
                document.styles.add(style, font=font)
            _Writer(document, drawing).write()
            document.saveas(path, encoding="utf-8")
        finally:
            ezdxf.options.write_fixed_meta_data_for_testing = fixed


class DxfPlugin:
    """Registers the DXF exporter."""

    name = "DXF"
    requires_api = ">=0.1,<0.2"

    def register(self, registry: Registry) -> None:
        """Register the exporter; called once at program start."""
        registry.add_drawing_exporter(DxfExporter())


plugin = DxfPlugin()


def _without_images(shapes: Iterable[Shape]) -> Iterator[Lines]:
    """Replace images by a crossed frame, because DXF cannot embed image data."""
    for shape in shapes:
        if isinstance(shape, Image):
            yield from crossed_frame(shape)
        else:
            yield shape


def layer_name(shape: Shape) -> str:
    """Return the layer of a shape; every wire colour has its own layer."""
    if isinstance(shape, Polyline) and shape.layer is Layer.WIRE:
        color = shape.stroke.color
        return f"WIRE_{CODE_OF.get(color, 'OUTLINE' if color == Stroke().color else 'OTHER')}"
    return shape.layer.upper()


class _Writer:
    def __init__(self, document: "DxfDocument", drawing: Drawing) -> None:
        self.document = document
        self.space: Modelspace = document.modelspace()
        self.drawing = drawing
        self.light: dict[int, list[Rect | Circle | Polyline]] = defaultdict(list)
        self.dashes: dict[tuple[float, ...], str] = {}
        self.black = 0

    def write(self) -> None:
        for shape in _without_images(self.drawing.shapes):
            layer = layer_name(shape)
            if not isinstance(shape, Text | Arc) and _is_light(shape.fill):
                _, top, _, bottom = _bounds(shape)
                for band in range(int(top // BAND), int(bottom // BAND) + 1):
                    self.light[band].append(shape)
            self.black = DARK if self.is_on_light(shape) else 0
            if layer not in self.document.layers:
                self.document.layers.add(layer)
            match shape:
                case Polyline():
                    self.polyline(shape, layer)
                case Rect():
                    self.rect(shape, layer)
                case Text():
                    self.text(shape, layer)
                case Circle():
                    self.circle(shape, layer)
                case Arc():
                    self.arc(shape, layer)
        size = (self.drawing.width, self.drawing.height)
        self.document.set_modelspace_vport(size[1], center=(size[0] / 2, size[1] / 2))
        # Both are needed: on saving, ezdxf copies the extents of the modelspace to the header, but
        # not if a corner is zero.
        self.space.reset_extents((0, 0, 0), (*size, 0))
        self.document.header["$EXTMIN"] = (0, 0, 0)
        self.document.header["$EXTMAX"] = (*size, 0)

    def is_on_light(self, shape: Lines) -> bool:
        """Return True if a light area lies under the shape, so that black must stay black."""
        if shape.layer is Layer.WIRE:
            return False
        return all(
            any(_covers(area, x, y) for area in reversed(self.light.get(int(y // BAND), [])))
            for x, y in _places(shape)
        )

    def color(self, code: str) -> int:
        value = int(code.removeprefix("#"), 16)
        return {0: self.black, 0xFFFFFF: PAPER}.get(value, value)

    def up(self, point: tuple[float, float]) -> tuple[float, float]:
        """Convert to DXF coordinates: the y axis points up."""
        return round(point[0], 4), round(self.drawing.height - point[1], 4)

    def polyline(self, shape: Polyline, layer: str) -> None:
        points = [self.up(point) for point in shape.points]
        if shape.fill:
            self.hatch(shape.fill, layer).paths.add_polyline_path(points, is_closed=True)
        closed = shape.fill is not None
        self.space.add_lwpolyline(points, close=closed, dxfattribs=self.stroke(shape.stroke, layer))

    def circle(self, shape: Circle, layer: str) -> None:
        centre = self.up((shape.x, shape.y))
        if shape.fill:
            edges = self.hatch(shape.fill, layer).paths.add_edge_path()
            edges.add_arc(centre, shape.radius, 0, 360)
        self.space.add_circle(centre, shape.radius, dxfattribs=self.stroke(shape.stroke, layer))

    def arc(self, shape: Arc, layer: str) -> None:
        # Mirroring the y axis negates the angles and reverses the direction.
        centre = self.up((shape.x, shape.y))
        attributes = self.stroke(shape.stroke, layer)
        if shape.end - shape.start >= FULL_TURN:
            self.space.add_circle(centre, shape.radius, dxfattribs=attributes)
            return
        self.space.add_arc(centre, shape.radius, -shape.end, -shape.start, dxfattribs=attributes)

    def hatch(self, fill: str, layer: str) -> "Hatch":
        return self.space.add_hatch(dxfattribs={"layer": layer, "true_color": self.color(fill)})

    def rect(self, shape: Rect, layer: str) -> None:
        right, bottom = shape.x + shape.width, shape.y + shape.height
        corners = ((shape.x, shape.y), (right, shape.y), (right, bottom), (shape.x, bottom))
        points = [self.up(point) for point in corners]
        if shape.fill:
            self.hatch(shape.fill, layer).paths.add_polyline_path(points, is_closed=True)
        self.space.add_lwpolyline(points, close=True, dxfattribs=self.stroke(shape.stroke, layer))

    def text(self, shape: Text, layer: str) -> None:
        seen = visual(shape.text)
        height = shape.size * CAPITAL
        width = height * (BOLD_LETTER_WIDTH if shape.bold else LETTER_WIDTH)
        style = _style(seen, bold=shape.bold)
        entity = self.space.add_text(
            _escaped(seen),
            height=round(height, 4),
            dxfattribs={
                "layer": layer,
                "true_color": self.color(shape.color),
                "style": style,
                "width": OTHER_NARROWER if style == OTHER else 1,
                "lineweight": _line_weight(width),
                "insert": self.up((shape.x, shape.y)),
            },
        )
        if shape.angle:
            entity.dxf.rotation = -shape.angle % FULL_TURN  # the y axis points up
        if seen != one_line(shape.text):
            # Logical order of the text, for programs that search or edit it.
            entity.set_xdata(APP, [(1000, one_line(shape.text)[:255])])

    def stroke(self, stroke: Stroke, layer: str) -> dict[str, object]:
        attributes: dict[str, object] = {
            "layer": layer,
            "true_color": self.color(stroke.color),
            "lineweight": _line_weight(stroke.width),
        }
        if stroke.dash:
            attributes["linetype"] = self.linetype(stroke.dash)
        return attributes

    def linetype(self, dash: tuple[float, ...]) -> str:
        """Return the line type for a dash pattern; LibreCAD evaluates only the name."""
        if dash not in self.dashes:
            names: tuple[str, ...] = ()
            if len(dash) == len(("line", "gap")):
                near = min(DASHES, key=lambda length: abs(math.log(length / sum(dash))))
                names = DASHES[near]
            own = "DASH_" + "_".join(f"{length:g}" for length in dash)
            name = next((name for name in names if name not in self.document.linetypes), own)
            if name not in self.document.linetypes:
                signs = (length * (-1) ** number for number, length in enumerate(dash))
                self.document.linetypes.add(name, pattern=[sum(dash), *signs])
            self.dashes[dash] = name
        return self.dashes[dash]


def _line_weight(width: float) -> int:
    return min(WIDTHS, key=lambda allowed: abs(allowed - width * 100))


def _style(text: str, *, bold: bool) -> str:
    if not DRAWING_LETTERS.fullmatch(text):
        return OTHER
    return BOLD if bold else PLAIN


def _is_light(fill: str | None) -> bool:
    if fill is None:
        return False
    red, green, blue = bytes.fromhex(fill.removeprefix("#"))
    return 0.299 * red + 0.587 * green + 0.114 * blue >= LIGHT  # perceived luminance (ITU-R BT.601)


def _bounds(shape: Rect | Circle | Polyline | Arc) -> tuple[float, float, float, float]:
    """Return left, top, right and bottom."""
    if isinstance(shape, Rect):
        return shape.x, shape.y, shape.x + shape.width, shape.y + shape.height
    if isinstance(shape, Polyline):
        across, down = zip(*shape.points, strict=True)
        return min(across), min(down), max(across), max(down)
    x, y, radius = shape.x, shape.y, shape.radius
    return x - radius, y - radius, x + radius, y + radius


def _places(shape: Lines) -> tuple[Point, ...]:
    """Return the points that define the position of a shape."""
    if isinstance(shape, Text):
        middle = (shape.x, shape.y - shape.size * CAPITAL / 2)
        return (turned(middle, (shape.x, shape.y), shape.angle),)
    if isinstance(shape, Polyline):
        return shape.points
    left, top, right, bottom = _bounds(shape)
    if isinstance(shape, Rect):
        return (left, top), (right, top), (right, bottom), (left, bottom)
    return (left, shape.y), (right, shape.y), (shape.x, top), (shape.x, bottom)


def _covers(area: Rect | Circle | Polyline, x: float, y: float) -> bool:
    """Return True if a point lies inside an area or on its border."""
    left, top, right, bottom = _bounds(area)
    if not (left - TOUCH <= x <= right + TOUCH and top - TOUCH <= y <= bottom + TOUCH):
        return False
    if isinstance(area, Rect):
        return True
    if isinstance(area, Circle):
        return math.hypot(x - area.x, y - area.y) <= area.radius + TOUCH
    if (x, y) in area.points:
        return True
    is_inside = False
    for (x1, y1), (x2, y2) in pairwise((*area.points, area.points[0])):
        if (y1 > y) != (y2 > y) and x < x1 + (x2 - x1) * (y - y1) / (y2 - y1):
            is_inside = not is_inside
    return is_inside


def _escaped(text: str) -> str:
    """Escape the characters that start control codes in DXF texts."""
    return text.replace("^", "^ ").replace("%%", "%%%%%%")
