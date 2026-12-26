"""Wire lengths from nodes and segments."""

import heapq
from collections import defaultdict
from typing import TYPE_CHECKING, NamedTuple

from ariwire.core.model import Connection, Harness, Segment

if TYPE_CHECKING:
    from ariwire.core.index import HarnessIndex


class NoRouteError(ValueError):
    """Two nodes are not connected by segments."""


# Lengths are added and compared as integer nanometres, because float sums depend on their order.
UNITS_PER_MM = 1_000_000
LENGTH_DIGITS = 6


class Routes:
    """The lengths of all routes of one harness; the search from every node is cached.

    The shortest route wins, and among equal ones the one with the earlier segments, so that all
    cores of a cable take the same way around a ring. A segment without a length counts as 0, its
    minimum: a detour is used only if it is shorter in any case.
    """

    def __init__(self, harness: Harness) -> None:
        self._neighbours: dict[str, list[tuple[str, Segment]]] = defaultdict(list)
        self._marks: dict[str, int] = {}
        for number, segment in enumerate(harness.segments):
            self._neighbours[segment.start].append((segment.end, segment))
            self._neighbours[segment.end].append((segment.start, segment))
            # Sums of different powers of two are unique, so no two routes compare equal.
            self._marks[segment.id] = 1 << number
        self._found: dict[str, dict[str, _Step]] = {}

    def length_mm(self, start: str, end: str) -> float | None:
        """Return the length of the route, or None if a segment on it has no length.

        Raises NoRouteError if the nodes are not connected.
        """
        steps, other = self._steps(start, end)
        step = steps[other]
        return None if step.unknown else step.length / UNITS_PER_MM

    def segments(self, start: str, end: str) -> tuple[str, ...]:
        """Return the segments of the route in no particular order."""
        steps, node = self._steps(start, end)
        found = []
        while (segment := steps[node].segment) is not None:
            found.append(segment)
            node = steps[node].previous
        return tuple(found)

    def _steps(self, start: str, end: str) -> tuple[dict[str, "_Step"], str]:
        """Return the search from one of the two nodes, and the other node."""
        known, other = start, end
        if start not in self._found:
            # A search from the node with more segments is more likely to be reused.
            is_hub = len(self._neighbours.get(end, ())) > len(self._neighbours.get(start, ()))
            if end in self._found or is_hub:
                known, other = end, start
        if known not in self._found:
            self._found[known] = self._search(known)
        if other not in self._found[known]:
            raise NoRouteError(f"no segments join node {start} and node {end}")
        return self._found[known], other

    def _search(self, start: str) -> dict[str, "_Step"]:
        """Dijkstra's algorithm; the cost is (known length, number of unknown segments, marks)."""
        queue = [(0, 0, 0, start, _Step(0, 0, None, start))]
        done: dict[str, _Step] = {}
        while queue:
            length, unknown, marks, node, step = heapq.heappop(queue)
            if node in done:
                continue
            done[node] = step
            for neighbour, segment in self._neighbours.get(node, ()):
                if neighbour not in done:
                    own = segment.length_mm
                    cost = (length + round((own or 0.0) * UNITS_PER_MM), unknown + (own is None))
                    mark = marks + self._marks[segment.id]
                    step = _Step(*cost, segment.id, node)
                    heapq.heappush(queue, (*cost, mark, neighbour, step))
        return done


class _Step(NamedTuple):
    """The last step on the route to a node."""

    length: int
    unknown: int
    segment: str | None
    previous: str


def route_length_mm(harness: Harness, start: str, end: str) -> float | None:
    """Return the length of one route; use ``Routes`` for several routes of a harness."""
    return Routes(harness).length_mm(start, end)


def connection_length_mm(index: "HarnessIndex", connection: Connection) -> float | None:
    """Return the length of a conductor: the route plus its extra length."""
    route = index.routes.length_mm(index.node_of(connection.start), index.node_of(connection.end))
    return None if route is None else round(route + connection.extra_length_mm, LENGTH_DIGITS)
