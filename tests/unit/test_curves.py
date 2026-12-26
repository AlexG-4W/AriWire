"""Curves are approximated by straight pieces within a tolerance."""

import math
from itertools import pairwise, product

import pytest

from ariwire.core.curves import TOLERANCE, ArcPart, Areas, Curve, ImageError, Matrix


def farthest(curve: Curve, radius: float) -> float:
    """Return the largest distance of the middles of the pieces from a circle around 0, 0."""
    [points] = curve.parts
    middles = [((a + c) / 2, (b + d) / 2) for (a, b), (c, d) in pairwise(points)]
    return max(abs(math.hypot(x, y) - radius) for x, y in middles)


@pytest.mark.parametrize("tolerance", [TOLERANCE, 0.005])
def test_pieces_of_an_arc_are_as_close_as_asked(tolerance: float) -> None:
    curve = Curve(1.0, tolerance)
    curve.move(10, 0)
    curve.arc_around((0, 0), (10, 10), 0, 0, 1.5 * math.pi)
    assert curve.here == pytest.approx((0, -10))
    assert farthest(curve, 10) <= tolerance
    assert curve.only_arc == ArcPart(0, 0, 10, 0, 1.5 * math.pi)


def test_scale_makes_the_pieces_shorter() -> None:
    small, large = Curve(1.0), Curve(100.0)
    for curve in (small, large):
        curve.ellipse(0, 0, 1, 1)
    assert len(large.parts[0]) > 5 * len(small.parts[0])


def test_arc_by_its_end_and_by_its_middle_are_the_same() -> None:
    ends, middle = Curve(1.0), Curve(1.0)
    ends.move(3, 0)
    ends.arc(3, 2, 0, large=False, clockwise=True, x=0, y=2)
    middle.move(3, 0)
    middle.arc_around((0, 0), (3, 2), 0, 0, math.pi / 2)
    for one, two in zip(ends.parts[0], middle.parts[0], strict=True):
        assert one == pytest.approx(two)


def test_matrices_are_applied_from_right_to_left() -> None:
    turn, move = Matrix(0, 1, -1, 0), Matrix(e=5)
    assert (move @ turn).at(1, 0) == (5, 1)
    assert (turn @ move).at(1, 0) == (0, 6)
    assert Matrix(a=2, d=-2).keeps_circles
    assert not Matrix(a=2, d=1).keeps_circles
    with pytest.raises(OverflowError):
        Matrix(a=math.inf).at(1, 1)


def test_holes_are_found_from_outside_to_inside() -> None:
    squares = [
        [(at, at), (10 - at, at), (10 - at, 10 - at), (at, 10 - at)] for at in (2.0, 0.0, 1.0)
    ]
    found = list(Areas().outer_first(squares, even_odd=True))
    assert [(points[0][0], is_hole) for points, is_hole in found] == [
        (0.0, False),
        (1.0, True),
        (2.0, False),
    ]
    assert not any(is_hole for _, is_hole in Areas().outer_first(squares, even_odd=False))


@pytest.mark.parametrize("start", range(4))
def test_first_point_of_an_outline_does_not_matter(start: int) -> None:
    body = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    for left, is_hole in ((0.0, True), (7.0, True), (10.0, False), (-3.0, False), (8.0, False)):
        tab = [(left, 2.0), (left + 3, 2.0), (left + 3, 5.0), (left, 5.0)]
        turned = [*tab[start:], *tab[:start]]
        areas = Areas().outer_first([body, turned], even_odd=True)
        found = {points[0]: hole for points, hole in areas}
        assert found == {body[0]: False, turned[0]: is_hole}, left


# --- splines -------------------------------------------------------------------------------

QUARTER = math.sqrt(0.5)  # weight of the control points at the corners of a square around a circle


def test_spline_with_weights_is_an_exact_circle() -> None:
    corners = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1), (1, 0)]
    points = [(10.0 * x, 10.0 * y) for x, y in corners]
    weights = [1 if place % 2 == 0 else QUARTER for place in range(9)]
    curve = Curve(1.0)
    curve.move(*points[0])
    curve.spline(points, weights, [0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 4], 2)
    assert farthest(curve, 10) <= TOLERANCE
    assert curve.here == points[-1]
    assert len(curve.parts[0]) < 200, "not more pieces than needed"


def test_spline_with_one_span_is_a_bezier_curve() -> None:
    points = [(0.0, 0.0), (0.0, 8.0), (10.0, -8.0), (10.0, 0.0)]  # the middle lies on the chord
    spline, bezier = Curve(1.0), Curve(1.0, 0.0005)
    for curve in (spline, bezier):
        curve.move(0, 0)
    spline.spline(points, [1] * 4, [0, 0, 0, 0, 1, 1, 1, 1], 3)
    bezier.bezier(*points[1:])
    assert len(spline.parts[0]) > 4
    for x, y in spline.parts[0]:
        assert min(math.dist((x, y), point) for point in bezier.parts[0]) < 0.1


def test_spline_goes_through_a_point_with_full_knots() -> None:
    points = [(0.0, 0.0), (1.0, 3.0), (2.0, 3.0), (3.0, 0.0), (4.0, -3.0), (5.0, -3.0), (6.0, 0.0)]
    curve = Curve(1.0)
    curve.move(0, 0)
    noise = 1 + 1e-13  # in files of Visio, equal knots may differ in the last digit
    curve.spline(points, [1] * 7, [0, 0, 0, 0, noise, 1, 1 - 1e-13, 2, 2, 2, 2], 3)
    assert min(math.dist((3, 0), point) for point in curve.parts[0]) < 1e-6
    assert curve.here == (6, 0)


def test_curve_with_a_limit_stops_in_time() -> None:
    curve = Curve(1.0, 1e-6, most=50)
    curve.move(0, 0)
    with pytest.raises(ImageError, match="too complex"):
        curve.spline([(0, 0), (0, 90), (90, 90), (90, 0)], [1] * 4, [0] * 4 + [1] * 4, 3)


@pytest.mark.parametrize("noise", list(product((-1e-13, 0, 1e-13), repeat=3)))
def test_noise_in_equal_knots_changes_nothing(noise: tuple[float, float, float]) -> None:
    points = [(0.0, 0.0), (1.0, 3.0), (2.0, 3.0), (3.0, 0.0), (4.0, -3.0), (5.0, -3.0), (6.0, 0.0)]
    clean, noisy = Curve(1.0), Curve(1.0)
    for curve, middle in ((clean, (1, 1, 1)), (noisy, tuple(1 + part for part in noise))):
        curve.move(0, 0)
        curve.spline(points, [1] * 7, [0, 0, 0, 0, *middle, 2, 2, 2, 2], 3)
    assert len(noisy.parts[0]) == len(clean.parts[0])
    for one, two in zip(noisy.parts[0], clean.parts[0], strict=True):
        assert one == pytest.approx(two, abs=1e-6)


def test_bend_that_is_symmetric_around_the_middle_of_a_piece_is_seen() -> None:
    # y = 1000 (u - 1/8)^3: the middle of the first quarter lies on its chord.
    c0, c1, c2, c3 = -1000 / 512, 3000 / 64, -3000 / 8, 1000.0
    heights = (c0, c0 + c1 / 3, c0 + 2 * c1 / 3 + c2 / 3, c0 + c1 + c2 + c3)
    points = [(100 * part / 3, height) for part, height in enumerate(heights)]
    curve = Curve(1.0)
    curve.move(*points[0])
    curve.spline(points, [1] * 4, [0] * 4 + [1] * 4, 3)
    for (x1, y1), (x2, y2) in pairwise(curve.parts[0]):
        for part in (0.25, 0.5, 0.75):
            x, y = x1 + (x2 - x1) * part, y1 + (y2 - y1) * part
            slope = 30 * (x / 100 - 1 / 8) ** 2  # of the curve, to get the distance
            assert abs(y - 1000 * (x / 100 - 1 / 8) ** 3) <= 1.5 * TOLERANCE * math.hypot(1, slope)


def test_spline_ends_at_its_last_point_even_if_the_knots_do_not_reach_it() -> None:
    points = [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (1.1, 0.0), (1.2, 0.0), (1.3, 0.0)]
    curve = Curve(1.0)
    curve.move(0, 0)
    curve.spline(points, [1] * 7, [0] * 4 + [1] * 7, 3)  # occurs in Visio stencils
    assert curve.here == (1.3, 0)
    assert min(math.dist((1, 0), point) for point in curve.parts[0]) < 1e-6


def test_spline_that_swings_around_its_chord() -> None:
    """It crosses the chord at every quarter, so samples at the quarters alone look straight."""
    # y = 100 t (1 - t) (t - 1/4) (t - 1/2) (t - 3/4), as control points of degree 5.
    powers = [0, -9.375, 78.125, -218.75, 250, -100]
    heights = [
        sum(math.comb(at, power) / math.comb(5, power) * powers[power] for power in range(at + 1))
        for at in range(6)
    ]
    curve = Curve(1, 0.001)
    curve.move(0, 0)
    points = [(at / 5, height) for at, height in enumerate(heights)]
    curve.spline(points, [1] * 6, [0] * 6 + [1] * 6, 5)
    [line] = curve.parts
    assert min(y for _, y in line) == pytest.approx(-0.36, abs=0.02)
    assert max(y for _, y in line) == pytest.approx(0.36, abs=0.02)
    for x, y in line:
        assert y == pytest.approx(100 * x * (1 - x) * (x - 0.25) * (x - 0.5) * (x - 0.75), abs=1e-6)
