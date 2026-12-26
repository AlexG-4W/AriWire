"""Random harnesses for property tests: valid ones and ones with broken references."""

from hypothesis import strategies as st

from ariwire.core.model import (
    Accessory,
    Cable,
    CableRef,
    ConductorRef,
    Connection,
    Connector,
    ConnectorRef,
    CoreRef,
    DrawingOptions,
    EndPoint,
    FreeEnd,
    Harness,
    Node,
    PartPlace,
    PinRef,
    PinSignal,
    Position,
    Revision,
    Segment,
    SegmentRef,
    ShieldRef,
    Splice,
    SpliceRef,
    Wire,
    WireRef,
)
from ariwire.core.parts import AccessoryKind, CableType, ConnectorType, Core, Pin, PinRole

# Letters of several scripts, markup, quotes, spaces, an emoji and control characters.
LETTERS = "aZ09 ЖщאשÄ漢😀<>&\"'/\\%{}№²\u00a0\u0001\u001f\t\n\r\uffff"
odd_text = st.text(LETTERS, max_size=6)
lengths = st.none() | st.integers(1, 99_999).map(lambda tenths: tenths / 10)
areas = st.sampled_from((None, 0.14, 0.25, 0.5, 0.75, 1.0, 2.5))
diameters = st.sampled_from((None, None, 1.1, 2.35, 7.0))
colors = st.sampled_from(("RD", "GNYE", "wh", "BU", "", "RED", "GN/YE", "<&>"))
positions = st.none() | st.builds(
    Position,
    column=st.integers(0, 4),
    y=st.integers(0, 400).map(lambda halves: halves / 2),
)
roles = st.none() | st.sampled_from(PinRole)


@st.composite
def harnesses(draw: st.DrawFn) -> Harness:
    """Return a harness without errors; warnings are possible."""

    def names(prefix: str, most: int, least: int = 0) -> list[str]:
        count = draw(st.integers(least, most))
        return [f"{prefix}{number}{draw(odd_text)}." for number in range(count)]

    with_places = draw(st.booleans())
    connector_types = tuple(
        ConnectorType(
            part_number=name,
            pins=tuple(
                Pin(number=pin, name=draw(odd_text), role=draw(roles)) for pin in names("", 9, 1)
            ),
        )
        for name in names("T", 3, 1)
    )
    cable_types = tuple(
        CableType(
            part_number=name,
            shielded=draw(st.booleans()),
            outer_diameter_mm=draw(diameters),
            cores=tuple(
                Core(id=core, color=draw(colors), area_mm2=draw(areas)) for core in names("", 4, 1)
            ),
        )
        for name in names("K", 2, 1)
    )
    nodes = names("N", 6, 1)
    # Every node is joined to a previous one, so there is always a route.
    pairs = [(draw(st.sampled_from(nodes[:end])), nodes[end]) for end in range(1, len(nodes))]
    pairs += draw(st.lists(st.tuples(st.sampled_from(nodes), st.sampled_from(nodes)), max_size=2))
    connectors = tuple(
        Connector(
            id=name,
            type=(kind := draw(st.sampled_from(connector_types))).part_number,
            node=draw(st.sampled_from(nodes)),
            label=draw(odd_text),
            position=draw(positions) if with_places else None,
            signals=tuple(
                PinSignal(pin=pin.number, name=draw(odd_text), role=draw(roles))
                for pin in kind.pins
                if draw(st.booleans())
            ),
        )
        for name in names(draw(st.sampled_from(("X", ""))), 5, 1)
    )
    splices = tuple(
        Splice(
            id=name,
            node=draw(st.sampled_from(nodes)),
            label=draw(odd_text),
            position=draw(positions) if with_places else None,
        )
        for name in names("SP", 3)
    )
    cables = tuple(
        Cable(id=name, type=draw(st.sampled_from(cable_types)).part_number)
        for name in names("W", 2)
    )
    wires = tuple(
        Wire(
            id=name,
            color=draw(colors),
            area_mm2=draw(areas),
            outer_diameter_mm=draw(diameters),
        )
        for name in names(draw(st.sampled_from(("L", ""))), 8, draw(st.integers(0, 4)))
    )
    pins_of = {item.part_number: item.pins for item in connector_types}
    cores_of = {item.part_number: item.cores for item in cable_types}
    ends: list[EndPoint] = [
        PinRef(connector=item.id, pin=pin.number)
        for item in connectors
        for pin in pins_of[item.type]
    ]
    ends += [SpliceRef(splice=item.id) for item in splices]
    ends += [FreeEnd(node=node) for node in nodes]
    conductors: list[ConductorRef] = [WireRef(wire=item.id) for item in wires] + [
        CoreRef(cable=item.id, core=core.id) for item in cables for core in cores_of[item.type]
    ]
    shielded = {item.part_number for item in cable_types if item.shielded}
    conductors += [ShieldRef(shield=item.id) for item in cables if item.type in shielded]
    connections = []
    for number, conductor in enumerate(draw(st.permutations(conductors))):
        start, end = draw(st.sampled_from(ends)), draw(st.sampled_from(ends))
        if start != end or isinstance(start, FreeEnd):
            extra = draw(st.integers(0, 500)) / 10
            connections.append(
                Connection(
                    id=f"C{number}",
                    conductor=conductor,
                    start=start,
                    end=end,
                    extra_length_mm=extra,
                )
            )
    targets: list[PartPlace] = [
        PinRef(connector=item.id, pin=pins_of[item.type][0].number) for item in connectors
    ]
    targets += [ConnectorRef(connector=item.id) for item in connectors]
    targets += [SpliceRef(splice=item.id) for item in splices]
    targets += [CableRef(cable=item.id) for item in cables]
    targets += [SegmentRef(segment=f"S{number}") for number in range(len(pairs))]
    accessories = tuple(
        Accessory(
            id=name,
            kind=draw(st.sampled_from(AccessoryKind)),
            part_number="TEST",
            quantity=draw(st.integers(1, 99)) / 10,
            target=draw(st.none() | st.sampled_from(targets)),
            area_max_mm2=draw(areas),
        )
        for name in names("P", 3)
    )
    return Harness(
        name=f"H{draw(odd_text)}.",
        accessories=accessories,
        customer=draw(odd_text),
        date=draw(st.none() | st.dates()),
        revisions=tuple(
            Revision(revision=f"R{number}", date=draw(st.none() | st.dates()))
            for number in range(draw(st.integers(0, 2)))
        ),
        notes=tuple(draw(st.lists(odd_text, max_size=2))),
        number=draw(odd_text),
        revision=draw(odd_text),
        drawing=DrawingOptions(
            look=draw(st.sampled_from((1, 2))),
            view=draw(st.sampled_from(("schematic", "schematic", "topology"))),
            hide_unused_pins=draw(st.booleans()),
            pinout_table=draw(st.booleans()),
            connection_table=draw(st.booleans()),
            language=draw(st.sampled_from(("en", "ru"))),
        ),
        connector_types=connector_types,
        cable_types=cable_types,
        nodes=tuple(Node(id=name, label=draw(odd_text)) for name in nodes),
        segments=tuple(
            Segment(id=f"S{number}", start=start, end=end, length_mm=draw(lengths))
            for number, (start, end) in enumerate(pairs)
        ),
        connectors=connectors,
        splices=splices,
        cables=cables,
        wires=wires,
        connections=tuple(connections),
    )


@st.composite
def damaged_harnesses(draw: st.DrawFn) -> Harness:
    """Return a harness with missing, repeated or badly named objects and odd wires."""
    harness = draw(harnesses())
    fields = [name for name, value in harness if isinstance(value, tuple) and value]
    changes = {}
    for field in draw(st.lists(st.sampled_from(fields), max_size=3, unique=True)):
        items = getattr(harness, field)
        chosen = draw(st.lists(st.sampled_from(items), max_size=len(items) + 1))
        if field == "connections" and draw(st.booleans()):  # wires from a pin to itself
            chosen = [item.model_copy(update={"end": item.start}) for item in chosen]
        elif hasattr(items[0], "id") and draw(st.booleans()):  # the same name for all of them
            name = draw(st.sampled_from((" ", "X1", " X1", "W1:1", "a.b")))
            chosen = [item.model_copy(update={"id": name}) for item in chosen]
        changes[field] = tuple(chosen)
    return harness.model_copy(update=changes)
