"""Electrical nets: pins connected through wires, shields and splices."""

from collections import defaultdict, deque
from dataclasses import dataclass, field

from ariwire.core.index import HarnessIndex, label_of
from ariwire.core.model import Connection, EndPoint, FreeEnd, Harness, PinRef, ShieldRef, SpliceRef
from ariwire.core.tables import end_name


@dataclass(slots=True)
class Net:
    """Electrically connected pins; all lists are in project order."""

    pins: list[PinRef] = field(default_factory=list)
    splices: list[str] = field(default_factory=list)
    connections: list[Connection] = field(default_factory=list)

    _start: PinRef | None = field(default=None, repr=False, compare=False)
    _came: dict[EndPoint, tuple[EndPoint, Connection] | None] = field(
        default_factory=dict, repr=False, compare=False
    )

    def way(self, start: PinRef, end: PinRef) -> list[str]:
        """Return the wires and splices on the shortest path between two pins."""
        if start != self._start:  # one search covers all paths from the same start
            self._start, self._came = start, self._search(start)
        names: list[str] = []
        place: EndPoint = end
        step = self._came.get(end)
        while step is not None:
            before, item = step
            if place != end:
                names.append(end_name(place))
            names.append(label_of(item.conductor))
            place, step = before, self._came[before]
        return names[::-1]

    def _search(self, start: PinRef) -> dict[EndPoint, tuple[EndPoint, Connection] | None]:
        """Return the previous end point and connection on the shortest path to every end point."""
        around: dict[EndPoint, list[tuple[EndPoint, Connection]]] = defaultdict(list)
        for item in self.connections:
            around[item.start].append((item.end, item))
            around[item.end].append((item.start, item))
        came: dict[EndPoint, tuple[EndPoint, Connection] | None] = {start: None}
        queue: deque[EndPoint] = deque([start])
        while queue:
            place = queue.popleft()
            for other, item in around[place]:
                if other not in came and not isinstance(other, FreeEnd):
                    came[other] = (place, item)
                    queue.append(other)
        return came


def nets(harness: Harness) -> list[Net]:
    """Return all nets, including single unconnected pins."""
    index = HarnessIndex(harness)
    pins = [
        PinRef(connector=connector.id, pin=pin.number)
        for connector in harness.connectors
        for pin in index.type_of(connector).pins
    ]
    splices = [SpliceRef(splice=item.id) for item in harness.splices]
    groups = _Groups([*pins, *splices])
    for connection in harness.connections:
        # A free end is unconnected, even if there is another one at the same node.
        if not isinstance(connection.start, FreeEnd) and not isinstance(connection.end, FreeEnd):
            groups.join(connection.start, connection.end)
    found: dict[EndPoint, Net] = {}
    for pin in pins:
        found.setdefault(groups.first(pin), Net()).pins.append(pin)
    for splice in splices:
        found.setdefault(groups.first(splice), Net()).splices.append(splice.splice)
    for connection in harness.connections:
        ends = (connection.start, connection.end)
        place = next((end for end in ends if not isinstance(end, FreeEnd)), None)
        if place is not None:
            found[groups.first(place)].connections.append(connection)
    return list(found.values())


def loose_shields(harness: Harness) -> list[tuple[str, ...]]:
    """Return the cables whose shield has no path to a pin, not even through a splice.

    Shields that are connected to each other form one entry, because they are one net.
    """
    together: dict[str, tuple[str, ...]] = {}
    for net in nets(harness):
        shields = tuple(
            item.conductor.shield
            for item in net.connections
            if isinstance(item.conductor, ShieldRef)
        )
        together |= dict.fromkeys(shields, () if net.pins else shields)
    types = {item.part_number: item for item in harness.cable_types}
    found = (
        together.get(item.id, (item.id,)) for item in harness.cables if types[item.type].shielded
    )
    return [shields for shields in dict.fromkeys(found) if shields]


class _Groups:
    """Groups end points with a union-find structure."""

    def __init__(self, ends: list[EndPoint]) -> None:
        self._parent = {end: end for end in ends}

    def first(self, end: EndPoint) -> EndPoint:
        """Return the representative of a group."""
        # Every group has one representative object, so identity is sufficient and faster than
        # comparing models.
        place = self._parent[end]
        while (parent := self._parent[place]) is not place:
            place = parent
        self._parent[end] = place
        return place

    def join(self, first: EndPoint, second: EndPoint) -> None:
        self._parent[self.first(second)] = self.first(first)
