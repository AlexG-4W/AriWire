"""Rows of the harness tables, shared by the drawing, the user interface and the exports."""

from collections import defaultdict
from dataclasses import dataclass

from ariwire.core.index import HarnessIndex
from ariwire.core.model import (
    Connection,
    Connector,
    CoreRef,
    EndPoint,
    FreeEnd,
    PinRef,
    ShieldRef,
    SpliceRef,
    WireRef,
)
from ariwire.core.parts import PinRole
from ariwire.core.topology import connection_length_mm


@dataclass(frozen=True, slots=True)
class PinRow:
    """One pin of a connector and everything connected to it."""

    pin: str
    signal: str
    role: PinRole | None
    description: str
    # Connection id, other end and conductor name.
    joined: tuple[tuple[str, EndPoint, str], ...]


@dataclass(frozen=True, slots=True)
class ConnectionRow:
    """One conductor from end to end."""

    id: str
    start: EndPoint
    end: EndPoint
    conductor: str
    part: str  # type of the cable or part number of the wire
    color: str
    area_mm2: float | None
    length_mm: float | None
    is_shield: bool = False


def end_name(end: EndPoint, free: str = "free") -> str:
    """Return the display name of an end: ``X1.2``, ``SP1`` or ``free`` for a free end."""
    match end:
        case PinRef():
            return f"{end.connector}.{end.pin}"
        case SpliceRef():
            return end.splice
        case FreeEnd():
            return f"{free} ({end.node})"


def pin_rows(index: HarnessIndex, connector: Connector) -> list[PinRow]:
    """Return all pins of a connector in the order of its type."""
    joined: dict[str, list[tuple[str, EndPoint, str]]] = defaultdict(list)
    for connection in index.connections_of(connector.id):
        label = index.conductor(connection.conductor).label
        ends = (connection.start, connection.end)
        for near, far in (ends, ends[::-1]):
            if isinstance(near, PinRef) and near.connector == connector.id:
                joined[near.pin].append((connection.id, far, label))
    return [
        PinRow(
            pin=signal.pin,
            signal=signal.name,
            role=signal.role,
            description=signal.description,
            joined=tuple(joined[signal.pin]),
        )
        for signal in index.pinout(connector)
    ]


def connection_row(index: HarnessIndex, connection: Connection) -> ConnectionRow:
    """Return the table row of one conductor."""
    reference = connection.conductor
    conductor = index.conductor(reference)
    match reference:
        case CoreRef():
            part = index.cables[reference.cable].type
        case ShieldRef():
            part = index.cables[reference.shield].type
        case WireRef():
            part = index.wires[reference.wire].part_number
    return ConnectionRow(
        id=connection.id,
        start=connection.start,
        end=connection.end,
        conductor=conductor.label,
        part=part,
        color=conductor.color,
        area_mm2=conductor.area_mm2,
        # 0 mm is a wire inside one node whose length is not specified.
        length_mm=connection_length_mm(index, connection) or None,
        is_shield=conductor.is_shield,
    )


def connection_rows(index: HarnessIndex) -> list[ConnectionRow]:
    """Return all conductors in project order."""
    return [connection_row(index, connection) for connection in index.harness.connections]
