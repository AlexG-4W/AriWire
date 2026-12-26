"""Validation rules that span several objects of a harness.

Each rule yields issues with a stable ``code``. The messages are in English; the user interface
translates them by patterns (``app/messages.py``).
"""

import math
from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum

from ariwire.core.base import DataError
from ariwire.core.colors import is_known
from ariwire.core.cutting import check_label
from ariwire.core.electrical import electrical_findings
from ariwire.core.index import Conductor, HarnessIndex, label_of
from ariwire.core.model import (
    Accessory,
    CableRef,
    Connection,
    ConnectorRef,
    CoreRef,
    FreeEnd,
    Harness,
    PinRef,
    SegmentRef,
    ShieldRef,
    SpliceRef,
    WireRef,
)
from ariwire.core.parts import AT_THE_END, Unit
from ariwire.core.search import natural_key
from ariwire.core.topology import NoRouteError
from ariwire.core.units import number_text


class Severity(StrEnum):
    """An error blocks drawing and export, a warning does not."""

    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class Issue:
    """One problem found in a harness."""

    severity: Severity
    code: str
    where: str
    message: str


def validate(harness: Harness) -> list[Issue]:
    """Run all built-in rules; rules that need valid references are skipped if any are broken."""
    broken = [*_duplicate_ids(harness), *_broken_references(harness)]
    issues = [*broken, *_names(harness)]
    if not broken:
        issues += [
            *_same_names(harness),
            *_self_connections(harness),
            *_repeated_conductors(harness),
            *_repeated_pins(harness),
            *_shields(harness),
            *_conductors(harness),
            *_terminals(harness),
            *_routing(harness),
            *_unused(harness),
        ]
    if not has_errors(issues):
        issues += [_warning(*finding) for finding in electrical_findings(harness)]
        issues += _label_template(harness)
        issues += [
            _warning(
                "no-reason",
                "",
                f"the rule {item.code} has no reason to be off, so it stays on",
            )
            for item in harness.disabled_checks
            if not item.reason.strip()
        ]
    return wanted(harness, issues)


def wanted(harness: Harness, issues: Iterable[Issue]) -> list[Issue]:
    """Remove the warnings of rules that are disabled in the project; errors are kept."""
    off = {item.code for item in harness.disabled_checks if item.reason.strip()}
    return [issue for issue in issues if issue.severity is Severity.ERROR or issue.code not in off]


def has_errors(issues: Iterable[Issue]) -> bool:
    """Return True if any issue blocks drawing and export."""
    return any(issue.severity is Severity.ERROR for issue in issues)


def _error(code: str, where: str, message: str) -> Issue:
    return Issue(Severity.ERROR, code, where, message)


def _warning(code: str, where: str, message: str) -> Issue:
    return Issue(Severity.WARNING, code, where, message)


def _repeated[T: Hashable](values: Iterable[T]) -> list[T]:
    return [value for value, count in Counter(values).items() if count > 1]


def _groups(harness: Harness) -> dict[str, list[str]]:
    """Return the identifiers by kind; they must be unique within a group."""
    groups: dict[str, list[str]] = {
        "connector type": [item.part_number for item in harness.connector_types],
        "cable type": [item.part_number for item in harness.cable_types],
        "node": [item.id for item in harness.nodes],
        "segment": [item.id for item in harness.segments],
        "connector or splice": [item.id for item in harness.connectors]
        + [item.id for item in harness.splices],
        "cable or wire": [cable.id for cable in harness.cables]
        + [wire.id for wire in harness.wires],
        "connection": [item.id for item in harness.connections],
    }
    groups["part"] = [item.id for item in harness.accessories]
    for connector_type in harness.connector_types:
        numbers = [pin.number for pin in connector_type.pins]
        groups[f"pin of {connector_type.part_number}"] = numbers
    for cable_type in harness.cable_types:
        groups[f"core of {cable_type.part_number}"] = [core.id for core in cable_type.cores]
    for connector in harness.connectors:
        groups[f"signal of {connector.id}"] = [signal.pin for signal in connector.signals]
    return groups


def _duplicate_ids(harness: Harness) -> Iterator[Issue]:
    for kind, ids in _groups(harness).items():
        for value in _repeated(ids):
            yield _error("duplicate-id", value, f"{kind} {value} is defined more than once")


def _names(harness: Harness) -> Iterator[Issue]:
    if not harness.name.strip():
        yield _error("blank-name", harness.name, "the harness has a blank name")
    for kind, ids in _groups(harness).items():
        for value in dict.fromkeys(ids):
            if not value.strip():
                yield _error("blank-name", value, f"a {kind} has a blank name")
            elif value != value.strip():
                message = f'{kind} "{value}" has spaces at the beginning or at the end'
                yield _warning("padded-id", value, message)


def _unused(harness: Harness) -> Iterator[Issue]:
    ends = [end for item in harness.connections for end in (item.start, item.end)]
    conductors = [item.conductor for item in harness.connections]
    spliced = {end.splice for end in ends if isinstance(end, SpliceRef)}
    wires = {conductor.wire for conductor in conductors if isinstance(conductor, WireRef)}
    cables = {conductor.cable for conductor in conductors if isinstance(conductor, CoreRef)}
    cables |= {conductor.shield for conductor in conductors if isinstance(conductor, ShieldRef)}
    nodes = {node for segment in harness.segments for node in (segment.start, segment.end)}
    nodes |= {connector.node for connector in harness.connectors}
    nodes |= {splice.node for splice in harness.splices}
    nodes |= {end.node for end in ends if isinstance(end, FreeEnd)}
    for splice in harness.splices:
        if splice.id not in spliced:
            yield _warning("unused-splice", splice.id, f"splice {splice.id} has no conductors")
    for kind, ids, used in (
        ("node", [item.id for item in harness.nodes], nodes),
        ("wire", [item.id for item in harness.wires], wires),
        ("cable", [item.id for item in harness.cables], cables),
    ):
        for value in ids:
            if value not in used:
                yield _warning(f"unused-{kind}", value, f"{kind} {value} is not used")


def _same_names(harness: Harness) -> Iterator[Issue]:
    # Pin 1.1 of A and pin 1 of A.1 are both displayed as A.1.1.
    pins = {item.part_number: item.pins for item in harness.connector_types}
    names = (f"{item.id}.{pin.number}" for item in harness.connectors for pin in pins[item.type])
    for name in _repeated(names):
        message = f"several contacts are called {name}, rename one of the connectors"
        yield _warning("same-name", name, message)


def _self_connections(harness: Harness) -> Iterator[Issue]:
    for connection in harness.connections:
        end = connection.start
        if end == connection.end and not isinstance(end, FreeEnd):
            name = f"{end.connector}.{end.pin}" if isinstance(end, PinRef) else end.splice
            message = f"{connection.id} starts and ends at {name}"
            yield _error("self-connection", connection.id, message)


def _broken_references(harness: Harness) -> Iterator[Issue]:
    found = (
        *_unknown_nodes(harness),
        *_unknown_parts(harness),
        *_unknown_ends(harness),
        *_unknown_targets(harness),
    )
    for where, kind, value in found:
        message = f"{where} refers to unknown {kind} {value}"
        yield _error("unknown-reference", where, message)


def _unknown_nodes(harness: Harness) -> Iterator[tuple[str, str, str]]:
    nodes = {node.id for node in harness.nodes}
    used = [(item.id, item.start) for item in harness.segments]
    used += [(item.id, item.end) for item in harness.segments]
    used += [(item.id, item.node) for item in harness.connectors]
    used += [(item.id, item.node) for item in harness.splices]
    for where, node in used:
        if node not in nodes:
            yield where, "node", node


def _unknown_parts(harness: Harness) -> Iterator[tuple[str, str, str]]:
    cable_types = {item.part_number for item in harness.cable_types}
    pins = {item.part_number: {pin.number for pin in item.pins} for item in harness.connector_types}
    for connector in harness.connectors:
        if connector.type not in pins:
            yield connector.id, "connector type", connector.type
            continue
        for signal in connector.signals:
            if signal.pin not in pins[connector.type]:
                yield connector.id, "pin", signal.pin
    for cable in harness.cables:
        if cable.type not in cable_types:
            yield cable.id, "cable type", cable.type


def _unknown_ends(harness: Harness) -> Iterator[tuple[str, str, str]]:
    index = HarnessIndex(harness)
    for connection in harness.connections:
        for kind, value in _unresolved(index, connection):
            yield connection.id, kind, value


def _unknown_targets(harness: Harness) -> Iterator[tuple[str, str, str]]:
    index = HarnessIndex(harness)
    segments = {segment.id for segment in harness.segments}
    for item in harness.accessories:
        match item.target:
            case PinRef() as pin:
                for kind, value in _unresolved_pin(index, pin):
                    yield item.id, kind, value
            case ConnectorRef(connector=name) if name not in index.connectors:
                yield item.id, "connector", name
            case SegmentRef(segment=name) if name not in segments:
                yield item.id, "segment", name
            case SpliceRef(splice=name) if name not in index.splices:
                yield item.id, "splice", name
            case CableRef(cable=name) if name not in index.cables:
                yield item.id, "cable", name


def _unresolved_pin(index: HarnessIndex, pin: PinRef) -> Iterator[tuple[str, str]]:
    connector = index.connectors.get(pin.connector)
    if connector is None:
        yield "connector", pin.connector
        return
    connector_type = index.connector_types.get(connector.type)
    if connector_type and pin.pin not in {item.number for item in connector_type.pins}:
        yield "pin", f"{pin.connector}.{pin.pin}"


def _unresolved(index: HarnessIndex, connection: Connection) -> Iterator[tuple[str, str]]:
    for end in (connection.start, connection.end):
        if isinstance(end, SpliceRef) and end.splice not in index.splices:
            yield "splice", end.splice
        if isinstance(end, FreeEnd) and end.node not in index.nodes:
            yield "node", end.node
        if isinstance(end, PinRef):
            yield from _unresolved_pin(index, end)
    conductor = connection.conductor
    if isinstance(conductor, WireRef) and conductor.wire not in index.wires:
        yield "wire", conductor.wire
    if isinstance(conductor, ShieldRef) and conductor.shield not in index.cables:
        yield "cable", conductor.shield
    if not isinstance(conductor, CoreRef):
        return
    cable = index.cables.get(conductor.cable)
    if cable is None:
        yield "cable", conductor.cable
        return
    cable_type = index.cable_types.get(cable.type)
    if cable_type and conductor.core not in {core.id for core in cable_type.cores}:
        yield "core", f"{conductor.cable}:{conductor.core}"


def _repeated_conductors(harness: Harness) -> Iterator[Issue]:
    # References are compared instead of labels: a wire may be called W1:1, like a core of W1.
    index = HarnessIndex(harness)
    for conductor in _repeated(item.conductor for item in harness.connections):
        label = index.conductor(conductor).label
        yield _error("conductor-reused", label, f"{label} is used by more than one connection")


def _repeated_pins(harness: Harness) -> Iterator[Issue]:
    pins = (
        end
        for connection in harness.connections
        # A self-connection is reported separately, so its pin counts once.
        for end in dict.fromkeys((connection.start, connection.end))
        if isinstance(end, PinRef)
    )
    for pin in _repeated(pins):
        name = f"{pin.connector}.{pin.pin}"
        yield _warning("pin-shared", name, f"pin {name} has more than one conductor")


def _shields(harness: Harness) -> Iterator[Issue]:
    index = HarnessIndex(harness)
    for connection in harness.connections:
        if isinstance(connection.conductor, ShieldRef):
            cable = index.cables[connection.conductor.shield]
            if not index.cable_types[cable.type].shielded:
                message = (
                    f"{connection.id} uses the shield of {cable.id}, "
                    f"but the cable type {cable.type} has none"
                )
                yield _error("no-shield", connection.id, message)


def _conductors(harness: Harness) -> Iterator[Issue]:
    index = HarnessIndex(harness)
    for connection in harness.connections:
        conductor = index.conductor(connection.conductor)
        if conductor.is_shield:
            continue
        if conductor.area_mm2 is None:
            yield _warning("no-area", conductor.label, f"{conductor.label} has no cross-section")
        if not conductor.color:
            yield _warning("no-color", conductor.label, f"{conductor.label} has no colour")
        elif not is_known(conductor.color):
            message = f"{conductor.label} has the unknown colour code {conductor.color}"
            yield _warning("unknown-color", conductor.label, message)


def _terminals(harness: Harness) -> Iterator[Issue]:
    index = HarnessIndex(harness)
    conductors: dict[PinRef, list[Conductor]] = defaultdict(list)
    for connection in harness.connections:
        for end in (connection.start, connection.end):
            if isinstance(end, PinRef):
                conductors[end].append(index.conductor(connection.conductor))
    own = {(item.kind, item.target) for item in harness.accessories}
    for item in harness.accessories:
        pins: list[PinRef] = []
        match item.target:
            case PinRef() as pin:
                pins = [pin]
            case ConnectorRef(connector=name) if item.kind in AT_THE_END:
                # The cut list assigns it to every pin without a part of its own.
                pins = [
                    pin
                    for pin in conductors
                    if pin.connector == name and (item.kind, pin) not in own
                ]
                if item.unit is Unit.PIECES and len(pins) > item.quantity:
                    message = (
                        f"{item.id}: {len(pins)} contacts of {name} need {item.part_number}, "
                        f"but the quantity is {number_text(item.quantity)}"
                    )
                    yield _warning("terminal-count", item.id, message)
        least, most = item.area_min_mm2 or 0.0, item.area_max_mm2 or math.inf
        if least > most:
            message = f"{item.id}: the smallest area is larger than the largest one"
            yield _error("area-range", item.id, message)
            continue
        for pin in pins:
            for conductor in conductors.get(pin, ()):
                area = conductor.area_mm2
                if area is not None and not least <= area <= most:
                    place = f"{pin.connector}.{pin.pin}"
                    message = (
                        f"{conductor.label} with {area:g} mm² does not fit {item.part_number} "
                        f"in {place} ({_area_range(item)})"
                    )
                    yield _warning("terminal-area", item.id, message)


def _area_range(item: Accessory) -> str:
    least = f"from {item.area_min_mm2:g} " if item.area_min_mm2 is not None else ""
    most = f"up to {item.area_max_mm2:g} " if item.area_max_mm2 is not None else ""
    return f"{least}{most}mm²"


def _label_template(harness: Harness) -> Iterator[Issue]:
    try:
        check_label(harness.label_template)
    except DataError as exc:  # reported here, because otherwise only the label export would fail
        yield _warning("label-field", "", str(exc))


def _routing(harness: Harness) -> Iterator[Issue]:
    index = HarnessIndex(harness)
    unmeasured = {segment.id for segment in harness.segments if segment.length_mm is None}
    parent = {node.id: node.id for node in harness.nodes}

    def root(node: str) -> str:
        while parent[node] != node:
            node = parent[node]
        return node

    for segment in harness.segments:
        first, second = root(segment.start), root(segment.end)
        if first == second:
            message = f"segment {segment.id} closes a loop, so the shortest route is used"
            yield _warning("route-loop", segment.id, message)
        parent[first] = second
    for connection in harness.connections:
        start, end = index.node_of(connection.start), index.node_of(connection.end)
        try:
            length = index.routes.length_mm(start, end)
        except NoRouteError as exc:
            yield _error("no-route", connection.id, f"{connection.id}: {exc}")
            continue
        if length is None:
            segments = index.routes.segments(start, end)
            unknown = ", ".join(sorted(unmeasured.intersection(segments), key=natural_key))
            label = label_of(connection.conductor)
            message = f"{connection.id} ({label}) has no length, because {unknown} has none"
            yield _warning("no-length", connection.id, message)
        elif connection.start != connection.end and not length + connection.extra_length_mm:
            message = f"{connection.id} has no length: both ends are at one node, add an extra"
            yield _warning("zero-length", connection.id, message)
