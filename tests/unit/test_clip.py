"""Lines and areas are clipped at the edges of a rectangle."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ariwire.core.drawing import Point
from ariwire.library.clip import clip_area, clip_line, is_inside

BOX = (0.0, 0.0, 10.0, 10.0)
numbers = st.integers(-20, 30).map(float)
points = st.lists(st.tuples(numbers, numbers), min_size=3, max_size=8)


@pytest.mark.parametrize(
    ("line", "pieces"),
    [
        ([(1, 1), (9, 9)], [[(1, 1), (9, 9)]]),
        ([(-5, 5), (15, 5)], [[(0, 5), (10, 5)]]),
        ([(-5, -5), (-1, 20)], []),
        ([(5, 5), (15, 5), (15, 8), (5, 8)], [[(5, 5), (10, 5)], [(10, 8), (5, 8)]]),
        ([(0, 0), (10, 0)], [[(0, 0), (10, 0)]]),
    ],
)
def test_line(line: list[Point], pieces: list[list[Point]]) -> None:
    assert clip_line(line, BOX) == pieces


def test_closed_line_that_begins_inside_stays_in_one_piece() -> None:
    line: list[Point] = [(5, 5), (5, 15), (-5, 15), (-5, 5), (5, 5)]
    assert clip_line(line, BOX) == [[(0, 5), (5, 5), (5, 10)]]


@given(points)
def test_nothing_is_outside_afterwards(line: list[Point]) -> None:
    for piece in (*clip_line(line, BOX), clip_area(line, BOX)):
        assert is_inside(piece, BOX)


@given(points)
def test_what_is_inside_stays(line: list[Point]) -> None:
    inner = [(x % 10, y % 10) for x, y in line]
    assert clip_area(inner, BOX) == inner
    pieces = clip_line(inner, BOX)
    assert [point for piece in pieces for point in piece]


def test_area_around_the_box_fills_it() -> None:
    area = clip_area([(-5, -5), (50, -5), (50, 50), (-5, 50)], BOX)
    assert set(area) == {(0, 0), (10, 0), (10, 10), (0, 10)}
