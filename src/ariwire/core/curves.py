"""Curves, transformations and holes, shared by all picture importers.

A picture contains only straight lines, circles and circular arcs, so other curves are approximated
by line segments. Directions refer to a sheet with the y axis pointing down.
"""

import math
from bisect import bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise

from ariwire.core.drawing import Point

TOLERANCE = 0.02  # mm between a curve and its segments
SPLINE_DEPTH = 10  # maximum recursion depth when a spline is subdivided
MAX_WORK = 4_000_000  # limit for the hole detection, in points visited


class ImageError(Exception):
    """An error in the image; the caller adds the file name."""


@dataclass(frozen=True, slots=True)
class Matrix:
    """An affine transformation in SVG notation: x' = a x + c y + e, y' = b x + d y + f."""

    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 1.0
    e: float = 0.0
    f: float = 0.0

    def __matmul__(self, other: "Matrix") -> "Matrix":
        return Matrix(
            self.a * other.a + self.c * other.b,
            self.b * other.a + self.d * other.b,
            self.a * other.c + self.c * other.d,
            self.b * other.c + self.d * other.d,
            self.a * other.e + self.c * other.f + self.e,
            self.b * other.e + self.d * other.f + self.f,
        )

    def at(self, x: float, y: float) -> Point:
        place = (self.a * x + self.c * y + self.e, self.b * x + self.d * y + self.f)
        if not all(map(math.isfinite, place)):
            raise OverflowError
        return round(place[0], 3), round(place[1], 3)

    @property
    def scale(self) -> float:
        """Average scale factor for lengths."""
        return math.sqrt(abs(self.a * self.d - self.b * self.c))

    @property
    def keeps_circles(self) -> bool:
        """Return True if circles stay circles, i.e. the scaling is uniform."""
        small = 1e-6 * max(self.scale, 1e-9)
        same = abs(self.a - self.d) < small and abs(self.b + self.c) < small
        mirrored = abs(self.a + self.d) < small and abs(self.b - self.c) < small
        return same or mirrored


@dataclass(frozen=True, slots=True)
class ArcPart:
    """A circular arc; angles in radians, clockwise on the screen for a positive ``sweep``."""

    x: float
    y: float
    radius: float
    start: float
    sweep: float


class Budget:
    """Limits the work spent on one untrusted file."""

    def __init__(self, left: int, message: str = "the image is too complex") -> None:
        self._left = left
        self._message = message

    def spend(self, work: int) -> None:
        """Use up a part of the budget; raise ImageError if it is exceeded."""
        if work > self._left:
            raise ImageError(self._message)
        self._left -= work


class Curve:
    """Collects the segments of a path in image units."""

    def __init__(
        self,
        scale: float,
        tolerance: float = TOLERANCE,
        most: float = math.inf,
        effort: Budget | None = None,
    ) -> None:
        """More than ``most`` segments raise ImageError; ``effort`` is the budget for splines."""
        self.tolerance = tolerance / scale
        self._most = most
        self._effort = effort
        self.parts: list[list[Point]] = []
        self.only_arc: ArcPart | None = None
        self._pieces = 0

    @property
    def here(self) -> Point:
        return self.parts[-1][-1] if self.parts else (0.0, 0.0)

    def move(self, x: float, y: float) -> None:
        self.parts.append([(x, y)])

    def line(self, x: float, y: float) -> None:
        self._pieces += 1
        if self._pieces > self._most:
            raise ImageError("the image is too complex")
        self.only_arc = None
        self.parts[-1].append((x, y))

    def close(self) -> None:
        if self.parts and self.parts[-1][0] != self.here:
            self.line(*self.parts[-1][0])

    def rect(self, x: float, y: float, width: float, height: float, radius: float) -> None:
        if width <= 0 or height <= 0:
            return
        r = min(radius, width / 2, height / 2)
        right, bottom = x + width, y + height
        self.move(x + r, y)
        corners = (
            ((right - r, y), (right, y + r)),
            ((right, bottom - r), (right - r, bottom)),
            ((x + r, bottom), (x, bottom - r)),
            ((x, y + r), (x + r, y)),
        )
        for before, after in corners:
            self.line(*before)
            if r > 0:
                self.arc(r, r, 0, large=False, clockwise=True, x=after[0], y=after[1])
        self.close()

    def ellipse(self, x: float, y: float, rx: float, ry: float) -> None:
        self.move(x + rx, y)
        self.arc(rx, ry, 0, large=False, clockwise=True, x=x - rx, y=y)
        self.arc(rx, ry, 0, large=False, clockwise=True, x=x + rx, y=y)
        self.close()

    def bezier(self, *controls: Point) -> None:
        """Add a quadratic or cubic Bezier curve; the last point is its end."""
        points = [self.here, *controls]
        bends = [
            math.hypot(a[0] - 2 * b[0] + c[0], a[1] - 2 * b[1] + c[1])
            for a, b, c in zip(points, points[1:], points[2:], strict=False)
        ]
        degree = len(controls)
        # The distance between a curve and n chords is at most max|B''| / (8 n^2).
        needed = math.sqrt(degree * (degree - 1) * max(bends) / 8 / self.tolerance)
        steps = max(1, min(200, math.ceil(needed)))
        for step in range(1, steps + 1):
            level, part = points, step / steps
            while len(level) > 1:
                level = [
                    (a[0] + (b[0] - a[0]) * part, a[1] + (b[1] - a[1]) * part)
                    for a, b in pairwise(level)
                ]
            self.line(*level[0])

    def spline(
        self,
        points: Sequence[Point],
        weights: Sequence[float],
        knots: Sequence[float],
        degree: int,
    ) -> None:
        """Add a NURBS curve that ends at its last control point.

        It needs one weight per point and ``degree + 1`` more knots than points. Knots that differ
        only by rounding errors count as equal.
        """
        curve = _Spline(points, weights, knots, degree)
        curve.effort = self._effort
        for start, end in curve.spans():
            # Between two knots a curve has few inflections, so degree + 1 samples are sufficient.
            places = [start + (end - start) * part / (degree + 1) for part in range(degree + 2)]
            for low, high in pairwise(places):
                self._bend(curve, (low, curve.at(low)), (high, curve.at(high)), SPLINE_DEPTH)
        if self.here != points[-1]:
            self.line(*points[-1])

    def _bend(
        self, curve: "_Spline", low: tuple[float, Point], high: tuple[float, Point], depth: int
    ) -> None:
        """Add a part of a spline; it is bisected until it is flat within the tolerance."""
        (start, first), (end, last) = low, high
        inner = [start + (end - start) * part for part in (0.25, 0.5, 0.75)]
        seen = [curve.at(place) for place in inner]
        if depth and any(_distance(point, first, last) > self.tolerance for point in seen):
            middle = (inner[1], seen[1])
            self._bend(curve, low, middle, depth - 1)
            self._bend(curve, middle, high, depth - 1)
        else:
            self.line(*last)

    def arc(
        self, rx: float, ry: float, turn: float, *, large: bool, clockwise: bool, x: float, y: float
    ) -> None:
        """Add an elliptical arc in end point notation (SVG 1.1, F.6.5)."""
        x0, y0 = self.here
        rx, ry = abs(rx), abs(ry)
        if (x0, y0) == (x, y):
            return
        if not rx or not ry:
            self.line(x, y)
            return
        cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        dx, dy = (x0 - x) / 2, (y0 - y) / 2
        px, py = cos * dx + sin * dy, -sin * dx + cos * dy
        grow = math.sqrt((px / rx) ** 2 + (py / ry) ** 2)
        if grow > 1:  # radii too small to reach the end point are scaled up
            rx, ry = rx * grow, ry * grow
        rest = (rx * ry) ** 2 - (rx * py) ** 2 - (ry * px) ** 2
        factor = math.sqrt(max(0.0, rest / ((rx * py) ** 2 + (ry * px) ** 2)))
        if large == clockwise:
            factor = -factor
        cx, cy = factor * rx * py / ry, -factor * ry * px / rx
        start = math.atan2((py - cy) / ry, (px - cx) / rx)
        sweep = math.atan2((-py - cy) / ry, (-px - cx) / rx) - start
        if clockwise and sweep < 0:
            sweep += math.tau
        elif not clockwise and sweep > 0:
            sweep -= math.tau
        mx = cos * cx - sin * cy + (x0 + x) / 2
        my = sin * cx + cos * cy + (y0 + y) / 2
        self.arc_around((mx, my), (rx, ry), turn, start, sweep)
        self.parts[-1][-1] = (x, y)  # exact end point without rounding error

    def arc_around(
        self, middle: Point, radii: tuple[float, float], turn: float, start: float, sweep: float
    ) -> None:
        """Add an elliptical arc in centre notation, starting at the current point.

        ``turn`` is the angle of the first radius in degrees; ``start`` and ``sweep`` are in radians
        of the circle from which the ellipse is stretched.
        """
        (mx, my), (rx, ry) = middle, radii
        cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        # The distance between an arc and its chord is r (1 - cos(step / 2)).
        most = 2 * math.acos(max(0.0, 1 - self.tolerance / max(rx, ry)))
        steps = max(1, min(360, math.ceil(abs(sweep) / max(most, 1e-3))))
        first = not self._pieces and len(self.parts) == 1
        for step in range(1, steps + 1):
            angle = start + sweep * step / steps
            u, v = rx * math.cos(angle), ry * math.sin(angle)
            self.line(cos * u - sin * v + mx, sin * u + cos * v + my)
        if first and math.isclose(rx, ry):
            self.only_arc = ArcPart(mx, my, rx, start + math.radians(turn), sweep)


class _Spline:
    """Evaluates a NURBS curve with de Boor's algorithm."""

    def __init__(
        self,
        points: Sequence[Point],
        weights: Sequence[float],
        knots: Sequence[float],
        degree: int,
    ) -> None:
        self.effort: Budget | None = None
        self._degree = degree
        self._knots: list[float] = []
        noise = 1e-9 * max(abs(knots[-1] - knots[0]), abs(knots[-1]))
        for knot in knots:
            last = self._knots[-1] if self._knots else knot
            self._knots.append(knot if knot - last > noise else last)
        self._points = [
            (x * weight, y * weight, weight) for (x, y), weight in zip(points, weights, strict=True)
        ]

    def spans(self) -> Iterator[tuple[float, float]]:
        """Return the non-empty knot spans."""
        for start, end in pairwise(self._knots[self._degree : len(self._points) + 1]):
            if end > start:
                yield start, end

    def at(self, place: float) -> Point:
        """Return the point of the curve at a parameter value."""
        degree, knots = self._degree, self._knots
        if self.effort is not None:
            self.effort.spend(degree * degree)
        span = bisect_right(knots, place, degree, len(self._points)) - 1
        while knots[span] == knots[span + 1]:  # the end belongs to the last non-empty span
            span -= 1
        level = list(self._points[span - degree : span + 1])
        for step in range(1, degree + 1):
            for number in range(degree, step - 1, -1):
                left = knots[span - degree + number]
                right = knots[span + 1 + number - step]
                part = (place - left) / (right - left)
                before, after = level[number - 1], level[number]
                level[number] = (
                    before[0] + (after[0] - before[0]) * part,
                    before[1] + (after[1] - before[1]) * part,
                    before[2] + (after[2] - before[2]) * part,
                )
        x, y, weight = level[degree]
        return x / weight, y / weight


def _distance(point: Point, start: Point, end: Point) -> float:
    """Return the distance between a point and a line segment."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    x, y = point[0] - start[0], point[1] - start[1]
    length = dx * dx + dy * dy
    part = min(1.0, max(0.0, (x * dx + y * dy) / length)) if length else 0.0
    return math.hypot(x - part * dx, y - part * dy)


class Areas:
    """Detects holes in filled paths; the total work per picture is limited."""

    def __init__(self) -> None:
        self.work = 0

    def outer_first(
        self, parts: list[list[Point]], *, even_odd: bool
    ) -> Iterator[tuple[list[Point], bool]]:
        """Return the parts of a filled path from outer to inner ones, with a flag for holes."""
        boxes = [_box_of(points) for points in parts]
        turns = [_turn_of(points) for points in parts]
        found = []
        for own, points in enumerate(parts):
            place = _inner_point(points)
            depth, winding = 0, turns[own]
            for other, box in enumerate(boxes):
                # A part that only overlaps another area is not a hole in it.
                if other == own or not _is_within(boxes[own], box):
                    continue
                self.work += len(parts[other])
                if _inside(place, parts[other]):
                    depth += 1
                    winding += turns[other]
            self.work += len(parts)
            if self.work > MAX_WORK:
                raise ImageError("the image is too complex")
            found.append((depth, points, depth % 2 == 1 if even_odd else winding == 0))
        for _, points, is_hole in sorted(found, key=lambda item: item[0]):
            yield points, is_hole


def _inner_point(points: list[Point]) -> Point:
    """Return a point inside a closed line; vertices may lie on the edge of another one."""
    levels = sorted({y for _, y in points})
    if len(levels) == 1:
        return points[0]
    # The widest strip between two vertices contains no other vertices, so the cut is unambiguous.
    low, high = max(pairwise(levels), key=lambda pair: pair[1] - pair[0])
    y = (low + high) / 2
    cuts = sorted(
        (x2 - x1) * (y - y1) / (y2 - y1) + x1
        for (x1, y1), (x2, y2) in _sides(points)
        if (y1 > y) != (y2 > y)
    )
    if not cuts:  # thinner than the floating-point resolution
        return points[0]
    left, right = max(zip(cuts[::2], cuts[1::2], strict=True), key=lambda pair: pair[1] - pair[0])
    return (left + right) / 2, y


def _is_within(
    inner: tuple[float, float, float, float], outer: tuple[float, float, float, float]
) -> bool:
    return (
        outer[0] <= inner[0]
        and outer[1] <= inner[1]
        and inner[2] <= outer[2]
        and inner[3] <= outer[3]
    )


def _inside(point: Point, polygon: list[Point]) -> bool:
    """Return True if a point lies inside a closed line."""
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in _sides(polygon):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _sides(polygon: list[Point]) -> Iterator[tuple[Point, Point]]:
    return zip(polygon, [*polygon[1:], polygon[0]], strict=True)


def _turn_of(points: list[Point]) -> int:
    """Return 1 for a clockwise line and -1 for a counterclockwise one."""
    area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in _sides(points))
    return 1 if area >= 0 else -1


def _box_of(points: list[Point]) -> tuple[float, float, float, float]:
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)
