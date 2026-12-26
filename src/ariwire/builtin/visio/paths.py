"""Conversion of geometry sections to lines, circles and arcs.

File coordinates are inches from the lower left corner of a shape with the y axis pointing up. A
matrix converts them to the picture: millimetres with the y axis pointing down.
"""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element

from ariwire.builtin.visio.sheet import cells_of, formulas_of, number, rows
from ariwire.core.curves import ArcPart, Budget, Curve, ImageError, Matrix
from ariwire.core.drawing import Point

TOLERANCE = 0.005  # mm between a curve and its segments; rounding adds less than 0.001
FLAT = 1e-9  # inches; below this the three points of an arc are collinear
LARGEST_RADIUS = 1e7
WITH_CONTROLS = {"ArcTo", "EllipticalArcTo", "CubBezTo", "QuadBezTo"}
FORMULA = re.compile(r"\s*(\w+)\s*\((.*)\)\s*", re.DOTALL)
MOST_DEGREE = 25


@dataclass(frozen=True, slots=True)
class Limits:
    """Remaining resources for the geometry of an untrusted file."""

    pieces: int  # line segments per master
    effort: Budget  # shared by all curves of the stencil


@dataclass(slots=True)
class Path:
    """One geometry section in picture coordinates."""

    parts: list[list[Point]] = field(default_factory=list)
    has_line: bool = True
    has_fill: bool = True
    circle: tuple[float, float, float] | None = None  # centre and radius
    arc: ArcPart | None = None  # in shape coordinates


def read_path(
    section: Element,
    place: Matrix,
    size: tuple[float, float],
    warn: Callable[[str], None],
    limits: Limits,
) -> Path | None:
    """Return a section, or None if it is hidden; ``warn`` receives unsupported elements."""
    head = cells_of(section)
    path = Path(has_line=not number(head.get("NoLine")), has_fill=not number(head.get("NoFill")))
    if number(head.get("NoShow")) or not (path.has_line or path.has_fill):
        return None
    curve = Curve(max(place.scale, 1e-9), TOLERANCE, limits.pieces, limits.effort)
    is_whole = True
    for row in rows(section):
        if row.get("T") == "Ellipse":
            _ellipse(path, row, place)
        elif not _row(curve, row, size):
            warn(f"geometry {row.get('T', '')[:30]}")
            is_whole = False
    path.arc = curve.only_arc if place.keeps_circles else None
    parts = [[place.at(*point) for point in part] for part in curve.parts]
    path.parts += [part for part in parts if len(part) >= len(("start", "end"))]
    if len(path.parts) != 1:  # only a circle on its own is kept as such
        path.circle = None
    # With a missing segment the closed outline would enclose a different area.
    path.has_fill = path.has_fill and is_whole
    return path


def _row(curve: Curve, row: Element, size: tuple[float, float]) -> bool:
    """Add one row; return False if its type is unsupported."""
    kind, cells = row.get("T", ""), cells_of(row)
    # Other cells may contain formulas, for example those of a polyline.
    names = "XYABCD" if kind.removeprefix("Rel") in WITH_CONTROLS else "XY"
    values = {name: number(cells.get(name)) for name in names}
    x, y, a, b, c, d = (values.get(name, 0.0) for name in "XYABCD")
    if kind.startswith("Rel"):
        kind, (width, height) = kind.removeprefix("Rel"), size
        x, y, a, b = x * width, y * height, a * width, b * height
        if kind == "CubBezTo":  # C and D of an elliptical arc are an angle and a ratio
            c, d = c * width, d * height
    if not curve.parts and kind != "MoveTo":
        curve.move(0.0, 0.0)
    match kind:
        case "MoveTo":
            curve.move(x, y)
        case "LineTo":
            curve.line(x, y)
        case "ArcTo":
            _arc(curve, (x, y), a)
        case "EllipticalArcTo":
            _elliptical_arc(curve, (a, b), (x, y), c, d)
        case "CubBezTo":
            curve.bezier((a, b), (c, d), (x, y))
        case "QuadBezTo":
            curve.bezier((a, b), (x, y))
        case "PolylineTo" | "NURBSTo" if _by_formula(curve, row, size, (x, y)):
            pass
        case _:
            curve.move(x, y)
            return False
    return True


def _by_formula(curve: Curve, row: Element, size: tuple[float, float], end: Point) -> bool:
    """Add a curve whose points are given by a formula; return False if it cannot be parsed."""
    if row.get("T") == "NURBSTo":
        spline = _spline(row, size, curve.here, end)
        if spline is not None:
            curve.spline(*spline)
        return spline is not None
    points = _polyline(row, size)
    for point in [*points, end] if points is not None else ():
        curve.line(*point)
    return points is not None


def _arc(curve: Curve, end: Point, bow: float) -> None:
    """Add a circular arc.

    ``bow`` is the distance from the chord to the arc. It is positive if the arc runs
    counterclockwise; the arc then lies to the right of the direction from start to end.
    """
    start = curve.here
    chord = math.dist(start, end)
    if abs(bow) <= curve.tolerance or chord <= FLAT:
        curve.line(*end)
        return
    right = ((end[1] - start[1]) / chord, (start[0] - end[0]) / chord)
    middle = ((start[0] + end[0]) / 2 + bow * right[0], (start[1] + end[1]) / 2 + bow * right[1])
    _through(curve, middle, end, 0.0, 1.0)


def _elliptical_arc(curve: Curve, over: Point, end: Point, turn: float, ratio: float) -> None:
    """Add an elliptical arc through a point; ``ratio`` is major axis / minor axis."""
    _through(curve, over, end, turn, ratio if ratio > 0 else 1.0)


def _through(curve: Curve, over: Point, end: Point, turn: float, ratio: float) -> None:
    """Add an arc through three points of an ellipse with known axes."""
    cos, sin = math.cos(turn), math.sin(turn)

    def flat(point: Point) -> Point:
        """Map the ellipse to a circle."""
        x, y = point
        return (cos * x + sin * y) / ratio, cos * y - sin * x

    (x1, y1), (x2, y2), (x3, y3) = map(flat, (curve.here, over, end))
    ax, ay, bx, by = x2 - x1, y2 - y1, x3 - x1, y3 - y1
    cross = ax * by - ay * bx  # positive for a counterclockwise arc
    if abs(cross) <= FLAT * max(math.hypot(ax, ay), math.hypot(bx, by)):
        curve.line(*end)
        return
    one, two = ax * ax + ay * ay, bx * bx + by * by
    u, v = (by * one - ay * two) / (2 * cross), (ax * two - bx * one) / (2 * cross)
    radius = math.hypot(u, v)
    if radius * max(1.0, ratio) > LARGEST_RADIUS:
        curve.line(*end)
        return
    start = math.atan2(-v, -u)
    sweep = math.atan2(by - v, bx - u) - start
    sweep = sweep % math.tau if cross > 0 else -(-sweep % math.tau)
    mx, my = (x1 + u) * ratio, y1 + v
    middle = (cos * mx - sin * my, sin * mx + cos * my)
    curve.arc_around(middle, (radius * ratio, radius), math.degrees(turn), start, sweep)
    curve.parts[-1][-1] = end  # exact end point without rounding error


def _ellipse(path: Path, row: Element, place: Matrix) -> None:
    """Add a full ellipse as the image of the unit circle."""
    cells = cells_of(row)
    x, y, a, b, c, d = (number(cells.get(name)) for name in "XYABCD")
    here = place @ Matrix(a - x, b - y, c - x, d - y, x, y)
    longest = max(math.hypot(here.a, here.b), math.hypot(here.c, here.d))
    if here.scale <= FLAT:
        return
    if here.keeps_circles:
        path.circle = (*here.at(0, 0), round(here.scale, 3))
    curve = Curve(longest, TOLERANCE)
    curve.ellipse(0, 0, 1, 1)
    path.parts += [[here.at(*point) for point in part] for part in curve.parts]


def _arguments(row: Element, cell: str, name: str) -> list[float] | None:
    """Return the numeric arguments of a formula such as POLYLINE(0, 0, 1, 1), or None.

    Visio stores the formula either as the value or as the formula of the cell.
    """
    for text in (cells_of(row).get(cell, ""), formulas_of(row).get(cell, "")):
        found = FORMULA.fullmatch(text)
        if found is not None and found[1].upper() == name:
            try:
                return [number(part.strip()) for part in found[2].split(",")]
            except ImageError:  # a nested formula
                return None
    return None


def _sides(values: list[float], size: tuple[float, float]) -> tuple[float, float]:
    """Return the coordinate factors: type 0 is relative to the size, type 1 is in inches."""
    return 1.0 if values[0] else size[0], 1.0 if values[1] else size[1]


def _polyline(row: Element, size: tuple[float, float]) -> list[Point] | None:
    """Return the points of a formula: POLYLINE(xType, yType, x1, y1, x2, y2, …)."""
    values = _arguments(row, "A", "POLYLINE")
    if values is None or len(values) < len(("xType", "yType")):
        return None
    wide, high = _sides(values, size)
    return [(x * wide, y * high) for x, y in zip(values[2::2], values[3::2], strict=False)]


def _spline(
    row: Element, size: tuple[float, float], start: Point, end: Point
) -> tuple[list[Point], list[float], list[float], int] | None:
    """Return points, weights, knots and degree of a NURBS curve, or None.

    The formula is NURBS(knotLast, degree, xType, yType, x1, y1, knot1, weight1, …). Other cells
    hold the rest: the second-to-last knot (A), the last weight (B), the first knot (C) and the
    first weight (D). The last knot is repeated ``degree + 1`` times.
    """
    values = _arguments(row, "E", "NURBS")
    group = len(("x", "y", "knot", "weight"))
    if values is None or len(values) < group or len(values) % group:
        return None
    last, degree = values[0], int(values[1])
    if degree != values[1] or not 1 <= degree <= MOST_DEGREE:
        return None
    cells = cells_of(row)
    before_last, last_weight, first, first_weight = (number(cells.get(name)) for name in "ABCD")
    wide, high = _sides(values[2:], size)
    inner = values[group:]
    points = [
        start,
        *((x * wide, y * high) for x, y in zip(inner[::4], inner[1::4], strict=True)),
        end,
    ]
    weights = [first_weight, *inner[3::group], last_weight]
    knots = [first, *inner[2::group], before_last, *[last] * (degree + 1)]
    if len(points) <= degree or min(weights) <= 0 or not first < last:
        return None
    return points, weights, knots, degree
