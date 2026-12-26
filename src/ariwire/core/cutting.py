"""The cut list: every piece with its length, ends and terminals, and the wire labels."""

import math
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations, product

from ariwire.core.base import DataError
from ariwire.core.index import HarnessIndex
from ariwire.core.model import (
    Connection,
    ConnectorRef,
    CoreRef,
    EndPoint,
    ExtraPlace,
    Harness,
    PinRef,
    ShieldRef,
    SpliceRef,
    WireRef,
)
from ariwire.core.parts import AT_THE_END, AccessoryKind
from ariwire.core.search import natural_key
from ariwire.core.tables import end_name
from ariwire.core.topology import LENGTH_DIGITS, connection_length_mm
from ariwire.core.units import number_text

DEFAULT_LABEL = "{wire} {near}/{far}"
LABEL_FIELDS = (
    *("wire", "near", "far", "near_signal", "far_signal"),
    *("color", "length", "harness", "number", "revision"),
)
TOLERANCE = 10**-LENGTH_DIGITS * 10  # mm; for sums of a few lengths
_FIELD = re.compile(r"\{([^{}]*)\}")


@dataclass(frozen=True, slots=True)
class CutEnd:
    """One end of a piece."""

    place: str
    signal: str = ""
    terminals: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CutRow:
    """One piece: a cable, one of its cores or a loose wire."""

    kind: str  # cable, core, shield or wire
    name: str
    part_number: str
    color: str
    area_mm2: float | None
    length_mm: float | None
    start: CutEnd
    end: CutEnd


def cut_length_mm(index: HarnessIndex, connection: Connection) -> float | None:
    """Return the cutting length of a conductor, or None if it is unknown.

    Both ends at the same node without an extra length give 0 mm. This also counts as unknown;
    validation reports it as ``zero-length``.
    """
    return _with_slack(index, connection_length_mm(index, connection))


def _with_slack(index: HarnessIndex, length: float | None) -> float | None:
    if not length:
        return None
    slack = index.harness.slack
    if not (slack.percent or slack.extra_mm):
        return length
    return round(length * (1 + slack.percent / 100) + slack.extra_mm, 1)


def cable_length_mm(index: HarnessIndex, connections: Sequence[Connection]) -> float | None:
    """Return the cutting length of a cable with the given connections, or None if it is unknown.

    A cable is as long as its longest core. If one core ends where another one starts, no single
    core has the full length, and the cable must reach the outer ends of both.
    ``Slack.extra_length_place`` determines which extra lengths apply to these ends.
    """
    if not connections or not all(connection_length_mm(index, item) for item in connections):
        return None

    def distance(start: str, end: str) -> float:
        # Both nodes lie on known routes of the cores, but not necessarily on the same one.
        length = index.routes.length_mm(start, end)
        return math.inf if length is None else length

    longest = max(length for length, _, _ in _spans(index, connections, distance))
    return None if math.isinf(longest) else _with_slack(index, round(longest, LENGTH_DIGITS))


Distance = Callable[[str, str], float]


def _spans(
    index: HarnessIndex, connections: Iterable[Connection], distance: Distance
) -> Iterator[tuple[float, str, str]]:
    """Yield the routes that a cable must cover: length including extras, and both nodes.

    These are the routes of its cores and of two consecutive cores, whose inner ends lie on the
    direct route between the outer ones. Cores to different branches run in parallel, so the cable
    does not have to reach from one branch to the other.
    """
    extras: dict[tuple[str, str], float] = defaultdict(float)
    outer: dict[tuple[str, str], float] = defaultdict(float)  # key: (this end, other end)
    for item in connections:
        start, end = index.node_of(item.start), index.node_of(item.end)
        way = min(start, end), max(start, end)
        extras[way] = max(extras[way], item.extra_length_mm)
        at_start, at_end = _shares(item, index.harness.slack.extra_length_place)
        outer[start, end] = max(outer[start, end], at_start)
        outer[end, start] = max(outer[end, start], at_end)
    for (start, end), extra in extras.items():
        yield distance(start, end) + extra, start, end
    for first, second in combinations(extras, 2):
        for (start, inner), (other, end) in product((first, first[::-1]), (second, second[::-1])):
            if (min(start, end), max(start, end)) in extras:
                continue  # a single core covers the whole route
            whole = distance(start, end)
            if all(
                math.isclose(distance(start, node) + distance(node, end), whole, abs_tol=TOLERANCE)
                for node in (inner, other)
            ):
                yield whole + outer[start, inner] + outer[end, other], start, end


def _shares(connection: Connection, place: ExtraPlace) -> tuple[float, float]:
    """Return the possible extra lengths at the start and at the end.

    If both ends are of the same kind, the place is ambiguous. Each end then gets the full length,
    because a piece that is too long is better than one that is too short.
    """
    extra = connection.extra_length_mm
    if place is ExtraPlace.BOTH:
        return extra / 2, extra / 2
    here = [
        isinstance(end, SpliceRef) == (place is ExtraPlace.SPLICE)
        for end in (connection.start, connection.end)
    ]
    if here[0] == here[1]:
        return extra, extra
    return (extra, 0.0) if here[0] else (0.0, extra)


def connections_by_cable(harness: Harness) -> dict[str, list[Connection]]:
    """Return the connections that use the cores or the shield of every cable."""
    found: dict[str, list[Connection]] = {cable.id: [] for cable in harness.cables}
    for connection in harness.connections:
        match connection.conductor:
            case CoreRef(cable=name) | ShieldRef(shield=name):
                found[name].append(connection)
    return found


def cut_rows(harness: Harness, free: str = "free") -> list[CutRow]:
    """Return the cables, each followed by its cores, and then the loose wires."""
    index = HarnessIndex(harness)
    ends = _Ends(index, free)
    rows = []
    used = connections_by_cable(harness)
    for cable in harness.cables:
        found = used[cable.id]
        if not found:
            continue  # nothing to cut; reported by validation
        starts, stops = ends.sides(found)
        length = cable_length_mm(index, found)
        rows.append(CutRow("cable", cable.id, cable.type, "", None, length, starts, stops))
        rows += [_row(index, ends, item, "") for item in found]
    wires = {
        item.conductor.wire: item
        for item in harness.connections
        if isinstance(item.conductor, WireRef)
    }
    rows += [
        _row(index, ends, wires[wire.id], wire.part_number)
        for wire in sorted(harness.wires, key=lambda wire: natural_key(wire.id))
        if wire.id in wires
    ]
    return rows


def _row(index: HarnessIndex, ends: "_Ends", connection: Connection, number: str) -> CutRow:
    conductor = index.conductor(connection.conductor)
    kind = "wire" if isinstance(connection.conductor, WireRef) else "core"
    return CutRow(
        "shield" if conductor.is_shield else kind,
        conductor.label,
        number,
        conductor.color,
        conductor.area_mm2,
        cut_length_mm(index, connection),
        ends.of(connection.start),
        ends.of(connection.end),
    )


class _Ends:
    """Describes the ends of pieces and caches signals and terminals."""

    def __init__(self, index: HarnessIndex, free: str) -> None:
        self._free = free
        self._index = index
        self._routes = index.routes
        self._signals = {
            (connector.id, signal.pin): signal.name
            for connector in index.harness.connectors
            for signal in index.pinout(connector)
        }
        self._splices = {splice.id: splice.label for splice in index.harness.splices}
        self._parts: dict[tuple[AccessoryKind, str, str], list[str]] = {}
        for item in index.harness.accessories:
            match item.target:
                case PinRef(connector=name, pin=pin):
                    self._parts.setdefault((item.kind, name, pin), []).append(item.part_number)
                case ConnectorRef(connector=name):
                    self._parts.setdefault((item.kind, name, ""), []).append(item.part_number)

    def of(self, end: EndPoint) -> CutEnd:
        """Return the place with its signal and the parts crimped there."""
        place = end_name(end, self._free)
        match end:
            case PinRef(connector=name, pin=pin):
                # Parts of the whole connector apply only where a pin has none of the same kind: a
                # seal of a pin does not replace its terminal.
                parts = [
                    number
                    for kind in AT_THE_END
                    for number in self._parts.get((kind, name, pin))
                    or self._parts.get((kind, name, ""), [])
                ]
                return CutEnd(place, self._signals[name, pin], tuple(parts))
            case SpliceRef(splice=name):
                return CutEnd(place, self._splices[name])
        return CutEnd(place)

    def sides(self, connections: Iterable[Connection]) -> tuple[CutEnd, CutEnd]:
        """Return the descriptions of both ends of a cable; cores may be defined in either
        direction.

        What occurs at both ends, such as a splice of two consecutive cores, lies inside the cable.
        """

        def distance(start: str, end: str) -> float:  # lengths may be unknown
            return len(self._routes.segments(start, end))

        _, outer, _ = max(_spans(self._index, connections, distance))
        sides: tuple[dict[str, None], dict[str, None]] = ({}, {})
        for number, item in enumerate(connections):
            first, second = self._owner(item.start), self._owner(item.end)
            ahead = distance(outer, self._index.node_of(item.start))
            behind = distance(outer, self._index.node_of(item.end))
            if number == 0:
                is_turned = ahead > behind  # the cable starts where its first core does
            if ahead != behind:
                turn = (ahead > behind) != is_turned
            else:
                is_same_way = first in sides[0] or second in sides[1]
                turn = not is_same_way and (first in sides[1] or second in sides[0])
            if turn:
                first, second = second, first
            sides[0][first] = sides[1][second] = None
        inside = sides[0].keys() & sides[1].keys()
        if inside not in (sides[0].keys(), sides[1].keys()):
            for name in inside:
                del sides[0][name], sides[1][name]
        return CutEnd(", ".join(sides[0])), CutEnd(", ".join(sides[1]))

    def _owner(self, end: EndPoint) -> str:
        """Return the connector or the splice of an end, without the pin."""
        return end.connector if isinstance(end, PinRef) else end_name(end, self._free)


# --- labels --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Label:
    """The text of a label near one end of a piece."""

    piece: str
    place: str
    text: str


def labels(harness: Harness, free: str = "free") -> list[Label]:
    """Return a label for both ends of every piece."""
    template = harness.label_template.strip() or DEFAULT_LABEL
    check_label(template)
    found = []
    for row in cut_rows(harness, free):
        for near, far in ((row.start, row.end), (row.end, row.start)):
            values = {
                "wire": row.name,
                "near": near.place,
                "far": far.place,
                "near_signal": near.signal,
                "far_signal": far.signal,
                "color": row.color,
                "length": "?" if row.length_mm is None else number_text(row.length_mm),
                "harness": harness.name,
                "number": harness.number,
                "revision": harness.revision,
            }
            found.append(Label(row.name, near.place, _filled(template, values)))
    return found


def check_label(template: str) -> None:
    """Raise DataError if a template contains an unknown field."""
    for name in _FIELD.findall(template):
        if name not in LABEL_FIELDS:
            raise DataError(f"a label has no field {name} (use {', '.join(LABEL_FIELDS)})")


def _filled(template: str, values: Mapping[str, str]) -> str:
    # str.format is not used, because user templates could access object attributes.
    text = _FIELD.sub(lambda found: values[found[1]], template)
    return " ".join(text.split())
