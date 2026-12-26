"""Large harnesses, built in code. All parts and names are invented."""

from ariwire.core.model import (
    Cable,
    Connection,
    Connector,
    CoreRef,
    Harness,
    Node,
    PinRef,
    Splice,
    SpliceRef,
    Wire,
    WireRef,
)
from ariwire.core.parts import CableType, ConnectorType, Core, Pin
from ariwire.core.validation import has_errors, validate


def busy_harness() -> Harness:
    """6 connectors, 3 splices, 3 cables and 60 conductors."""
    kind = ConnectorType(
        part_number="TEST-37", pins=tuple(Pin(number=str(n), name=f"SIG{n}") for n in range(1, 38))
    )
    cable = CableType(
        part_number="TEST-10",
        cores=tuple(Core(id=str(n), color="WH", area_mm2=0.25) for n in range(1, 11)),
    )
    connectors = tuple(Connector(id=f"X{n}", type="TEST-37", node="N") for n in range(1, 7))
    splices = tuple(Splice(id=f"SP{n}", node="N") for n in range(1, 4))
    connections = []
    for number in range(60):
        # 30 wires from X1 to X2, X3 and X4, 15 from X2 to X5, 9 from X3 to X6, 6 to splices.
        if number < 30:
            start, end = ("X1", number + 1), (f"X{2 + number % 3}", number // 3 + 1)
        elif number < 45:
            start, end = ("X2", number - 15), ("X5", number - 29)
        elif number < 54:
            start, end = ("X3", number - 25), ("X6", number - 44)
        else:
            start, end = (f"X{1 + number % 2}", 34 + number % 3), (f"SP{1 + number % 3}", 0)
        connections.append(
            Connection(
                id=f"C{number}",
                conductor=(
                    CoreRef(cable=f"W{number // 10}", core=str(number % 10 + 1))
                    if number < 30
                    else WireRef(wire=f"L{number}")
                ),
                start=PinRef(connector=start[0], pin=str(start[1])),
                end=(
                    SpliceRef(splice=end[0])
                    if end[0].startswith("SP")
                    else PinRef(connector=end[0], pin=str(end[1]))
                ),
            )
        )
    harness = Harness(
        name="Test harness for A3",
        connector_types=(kind,),
        cable_types=(cable,),
        nodes=(Node(id="N"),),
        connectors=connectors,
        splices=splices,
        cables=tuple(Cable(id=f"W{n}", type="TEST-10") for n in range(3)),
        wires=tuple(Wire(id=f"L{n}", color="RD", area_mm2=0.5) for n in range(30, 60)),
        connections=tuple(connections),
    )
    assert not has_errors(validate(harness))
    return harness
