"""Fast lookups in a validated harness."""

from collections import defaultdict
from dataclasses import dataclass

from ariwire.core.model import (
    ConductorRef,
    Connection,
    Connector,
    CoreRef,
    EndPoint,
    FreeEnd,
    Harness,
    PinRef,
    PinSignal,
    ShieldRef,
    SpliceRef,
    WireRef,
)
from ariwire.core.parts import ConnectorType
from ariwire.core.topology import Routes


@dataclass(frozen=True, slots=True)
class Conductor:
    """Common properties of a core, a wire or a shield for drawings and tables."""

    label: str
    color: str
    area_mm2: float | None
    is_shield: bool = False


def label_of(ref: ConductorRef) -> str:
    """Return the name of a conductor in drawings, tables and messages."""
    match ref:
        case CoreRef():
            return f"{ref.cable}:{ref.core}"
        case WireRef():
            return ref.wire
        case ShieldRef():
            return f"{ref.shield}:shield"


class HarnessIndex:
    """Resolves references. Unknown references raise KeyError, so validate first."""

    def __init__(self, harness: Harness) -> None:
        self.harness = harness
        self.nodes = {item.id: item for item in harness.nodes}
        self.connector_types = {item.part_number: item for item in harness.connector_types}
        self.cable_types = {item.part_number: item for item in harness.cable_types}
        self.connectors = {item.id: item for item in harness.connectors}
        self.splices = {item.id: item for item in harness.splices}
        self.cables = {item.id: item for item in harness.cables}
        self.wires = {item.id: item for item in harness.wires}
        self.routes = Routes(harness)
        self._connections: dict[str, dict[str, Connection]] | None = None
        self._cores = {
            (item.part_number, core.id): core for item in harness.cable_types for core in item.cores
        }

    def type_of(self, connector: Connector) -> ConnectorType:
        """Return the catalogue type of a connector."""
        return self.connector_types[connector.type]

    def pinout(self, connector: Connector) -> list[PinSignal]:
        """Return all pins in catalogue order, with the signals of the harness applied."""
        signals = {signal.pin: signal for signal in connector.signals}
        return [
            signals.get(pin.number)
            or PinSignal(pin=pin.number, name=pin.name, role=pin.role, description=pin.description)
            for pin in self.type_of(connector).pins
        ]

    def connections_of(self, name: str) -> list[Connection]:
        """Return the connections that start or end at a connector or a splice."""
        if self._connections is None:
            self._connections = defaultdict(dict)
            for item in self.harness.connections:
                for end in (item.start, item.end):
                    if not isinstance(end, FreeEnd):
                        key = end.connector if isinstance(end, PinRef) else end.splice
                        self._connections[key][item.id] = item
        return list(self._connections[name].values()) if name in self._connections else []

    def node_of(self, end: EndPoint) -> str:
        """Return the id of the node of an end point."""
        match end:
            case PinRef():
                return self.connectors[end.connector].node
            case SpliceRef():
                return self.splices[end.splice].node
            case FreeEnd():
                return end.node

    def conductor(self, ref: ConductorRef) -> Conductor:
        """Return label, colour and cross-section of a conductor."""
        match ref:
            case CoreRef():
                core = self._cores[self.cables[ref.cable].type, ref.core]
                return Conductor(label_of(ref), core.color, core.area_mm2)
            case WireRef():
                wire = self.wires[ref.wire]
                return Conductor(wire.id, wire.color, wire.area_mm2)
            case ShieldRef():
                return Conductor(label_of(ref), "", None, is_shield=True)
