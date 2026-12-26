"""A finished drawing as plain shapes: the interface between layout and file formats.

``render`` produces a Drawing. The SVG, DXF and PDF plugins and the GUI canvas only translate it, so
none of them depends on the layout. Coordinates are millimetres; x points right, y points down.
"""

import math
from dataclasses import dataclass, field, replace
from enum import StrEnum

Point = tuple[float, float]
Box = tuple[float, float, float, float]  # left, top, right, bottom
# The object that a shape represents: kind, id and, for a pin, its number.
Owner = tuple[str, ...]


class Layer(StrEnum):
    """Category of a shape; exported as layers in DXF."""

    WIRE = "wire"
    TABLE = "table"
    TEXT = "text"
    FRAME = "frame"
    DIMENSION = "dimension"
    SYMBOL = "symbol"


@dataclass(frozen=True, slots=True)
class Stroke:
    """Line style. ``dash`` holds on/off lengths in mm; empty means a solid line."""

    color: str = "#000000"
    width: float = 0.25
    dash: tuple[float, ...] = ()


_THIN = Stroke(width=0.13)


@dataclass(frozen=True, slots=True)
class Polyline:
    """A line through two or more points; with ``fill`` it is a closed filled area."""

    points: tuple[Point, ...]
    stroke: Stroke = Stroke()
    layer: Layer = Layer.WIRE
    owner: Owner = ()
    fill: str | None = None


@dataclass(frozen=True, slots=True)
class Rect:
    """A rectangle given by its top left corner."""

    x: float
    y: float
    width: float
    height: float
    stroke: Stroke = Stroke()
    fill: str | None = None
    layer: Layer = Layer.TABLE
    owner: Owner = ()


@dataclass(frozen=True, slots=True)
class Text:
    """One line of text; ``y`` is the baseline, ``size`` is the font size in mm.

    ``angle`` rotates it clockwise about ``x`` and ``y``, in degrees: at 90 the text runs down.
    """

    x: float
    y: float
    text: str
    size: float = 2.5
    bold: bool = False
    color: str = "#000000"
    angle: float = 0.0
    layer: Layer = Layer.TEXT
    owner: Owner = ()


@dataclass(frozen=True, slots=True)
class Circle:
    """A circle given by its centre."""

    x: float
    y: float
    radius: float
    stroke: Stroke = Stroke()
    fill: str | None = None
    layer: Layer = Layer.SYMBOL
    owner: Owner = ()


@dataclass(frozen=True, slots=True)
class Arc:
    """A circular arc, clockwise from ``start`` to ``end`` in degrees.

    0 points right, 90 points down. ``end`` is larger than ``start``, by at most 360.
    """

    x: float
    y: float
    radius: float
    start: float
    end: float
    stroke: Stroke = Stroke()
    layer: Layer = Layer.SYMBOL
    owner: Owner = ()

    def point(self, angle: float) -> Point:
        """Return the point of the circle at an angle."""
        turn = math.radians(angle)
        return self.x + self.radius * math.cos(turn), self.y + self.radius * math.sin(turn)


@dataclass(frozen=True, slots=True)
class Image:
    """A PNG or JPEG file that fills a rectangle, given by its top left corner.

    ``angle`` rotates it clockwise about this corner, in degrees.
    """

    x: float
    y: float
    width: float
    height: float
    data: bytes = field(repr=False)
    angle: float = 0.0
    layer: Layer = Layer.SYMBOL
    owner: Owner = ()

    @property
    def kind(self) -> str:
        """Return ``png`` or ``jpeg``."""
        return "png" if self.data.startswith(b"\x89PNG") else "jpeg"

    def corners(self) -> tuple[Point, Point, Point, Point]:
        """Return the corners after rotation, starting with the top left one."""
        x, y, right, bottom = self.x, self.y, self.x + self.width, self.y + self.height
        return (
            (x, y),
            turned((right, y), (x, y), self.angle),
            turned((right, bottom), (x, y), self.angle),
            turned((x, bottom), (x, y), self.angle),
        )


Shape = Polyline | Rect | Text | Circle | Arc | Image


def crossed_frame(image: Image) -> tuple[Polyline, Polyline, Polyline]:
    """Return a placeholder for formats without images: a frame with diagonals."""
    one, two, three, four = image.corners()
    lines = ((one, two, three, four, one), (one, three), (two, four))
    frame, down, up = (Polyline(line, _THIN, image.layer, image.owner) for line in lines)
    return frame, down, up


def turned(point: Point, around: Point, angle: float) -> Point:
    """Return a point rotated clockwise about another one, in degrees."""
    if not angle:
        return point
    turn = math.radians(angle)
    x, y = point[0] - around[0], point[1] - around[1]
    cos, sin = math.cos(turn), math.sin(turn)
    return around[0] + x * cos - y * sin, around[1] + x * sin + y * cos


def turned_box(box: Box, around: Point, angle: float) -> Box:
    """Return the bounding box of a rotated box."""
    left, top, right, bottom = box
    corners = ((left, top), (right, top), (right, bottom), (left, bottom))
    xs, ys = zip(*(turned(corner, around, angle) for corner in corners), strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def moved(shape: Shape, scale: float, dx: float, dy: float) -> Shape:
    """Return a shape scaled about the origin and then moved."""
    if isinstance(shape, Text):
        x, y = shape.x * scale + dx, shape.y * scale + dy
        return replace(shape, x=x, y=y, size=shape.size * scale)
    if isinstance(shape, Image):
        x, y = shape.x * scale + dx, shape.y * scale + dy
        return replace(shape, x=x, y=y, width=shape.width * scale, height=shape.height * scale)
    pen = shape.stroke
    dash = tuple(length * scale for length in pen.dash)
    stroke = Stroke(pen.color, pen.width * scale, dash)
    if isinstance(shape, Polyline):
        points = tuple((x * scale + dx, y * scale + dy) for x, y in shape.points)
        return replace(shape, points=points, stroke=stroke)
    x, y = shape.x * scale + dx, shape.y * scale + dy
    if isinstance(shape, Rect):
        width, height = shape.width * scale, shape.height * scale
        return replace(shape, x=x, y=y, width=width, height=height, stroke=stroke)
    return replace(shape, x=x, y=y, radius=shape.radius * scale, stroke=stroke)


@dataclass(frozen=True, slots=True)
class Drawing:
    """Shapes in painting order on a sheet of the given size."""

    title: str
    width: float
    height: float
    shapes: tuple[Shape, ...]
