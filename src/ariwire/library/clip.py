"""Clipping of lines and areas to a rectangle."""

from itertools import pairwise

from ariwire.core.drawing import Box, Point


def is_inside(points: list[Point], box: Box) -> bool:
    """Return True if no clipping is needed."""
    left, top, right, bottom = box
    return all(left <= x <= right and top <= y <= bottom for x, y in points)


def clip_line(points: list[Point], box: Box) -> list[list[Point]]:
    """Return the parts of a line inside the box."""
    pieces: list[list[Point]] = []
    for start, end in pairwise(points):
        part = _clip_piece(start, end, box)
        if part is None:
            continue
        if pieces and pieces[-1][-1] == part[0]:
            pieces[-1].append(part[1])
        else:
            pieces.append(list(part))
    if len(pieces) > 1 and pieces[-1][-1] == pieces[0][0]:
        pieces[0] = pieces.pop() + pieces[0][1:]  # closed line that starts inside
    return pieces


def clip_area(points: list[Point], box: Box) -> list[Point]:
    """Return the part of a closed area inside the box (Sutherland-Hodgman)."""
    left, top, right, bottom = box
    for axis, limit, sign in ((0, left, 1), (0, right, -1), (1, top, 1), (1, bottom, -1)):
        found: list[Point] = []
        for start, end in zip(points, [*points[1:], *points[:1]], strict=True):
            before, after = sign * (start[axis] - limit), sign * (end[axis] - limit)
            if before >= 0:
                found.append(start)
            if (before > 0 > after) or (before < 0 < after):
                found.append(_between(start, end, before / (before - after)))
        points = found
    return points


def _clip_piece(start: Point, end: Point, box: Box) -> tuple[Point, Point] | None:
    """Clip a line segment (Liang-Barsky)."""
    left, top, right, bottom = box
    dx, dy = end[0] - start[0], end[1] - start[1]
    first, last = 0.0, 1.0
    for step, room in (
        (-dx, start[0] - left),
        (dx, right - start[0]),
        (-dy, start[1] - top),
        (dy, bottom - start[1]),
    ):
        if step == 0:
            if room < 0:
                return None
        elif step < 0:
            first = max(first, room / step)
        else:
            last = min(last, room / step)
    if first >= last:
        return None
    return (
        start if first == 0 else _between(start, end, first),
        end if last == 1 else _between(start, end, last),
    )


def _between(start: Point, end: Point, part: float) -> Point:
    return (
        round(start[0] + (end[0] - start[0]) * part, 3),
        round(start[1] + (end[1] - start[1]) * part, 3),
    )
