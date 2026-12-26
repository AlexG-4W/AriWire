"""Block positions after one block was moved by the user."""

from collections.abc import Mapping

from ariwire.core.model import Harness, Position
from ariwire.render.schematic import LANE, Place, places


def moved(harness: Harness, name: str, dx: float, dy: float) -> dict[str, Position]:
    """Return the positions of all blocks after moving one by a distance in millimetres.

    The other blocks are fixed at their current places. If the block is dropped over a column, it
    joins that column; between two columns it gets a new one.
    """
    now = places(harness)
    block = now[name]
    column = _column_at(now, block.x + block.width / 2 + dx)
    found = {
        other: Position(
            column=2 * place.column + 2,  # odd numbers are left for new columns
            y=_height(place.y),
        )
        for other, place in now.items()
    }
    found[name] = Position(column=column, y=_height(block.y + dy))
    # Renumber the columns without gaps.
    used = sorted({position.column for position in found.values()})
    rank = {number: place for place, number in enumerate(used)}
    return {
        other: Position(column=rank[position.column], y=position.y)
        for other, position in found.items()
    }


def _height(y: float) -> float:
    return round(min(max(y, 0.0), 100_000.0), 1)


def _column_at(now: Mapping[str, Place], x: float) -> int:
    """Return the doubled number of the column at a position; odd numbers are new columns."""
    edges: dict[int, tuple[float, float]] = {}
    for place in now.values():
        left, right = edges.get(place.column, (place.x, place.x))
        edges[place.column] = (min(left, place.x), max(right, place.x + place.width))
    columns = sorted(edges)
    if x < edges[columns[0]][0] - LANE:
        return 1
    for column, after in zip(columns, [*columns[1:], None], strict=True):
        right = edges[column][1]
        gap = edges[after][0] - right if after is not None else 3 * LANE
        if x <= right + gap / 3:
            return 2 * column + 2
        if after is None or x < right + gap * 2 / 3:
            return 2 * column + 3
    raise AssertionError("the last column has no next one")
