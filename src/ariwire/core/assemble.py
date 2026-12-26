"""Composite editing operations: add a part, connect two pins, delete with dependents.

Each one is a pure function built on ``ariwire.core.edit``, so that one command of the user
interface is one undoable step.
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence

from ariwire.core import edit
from ariwire.core.base import DataError, StrictModel
from ariwire.core.edit import Kind, get, id_of, items
from ariwire.core.index import HarnessIndex, label_of
from ariwire.core.model import (
    Accessory,
    Cable,
    CableRef,
    ConductorRef,
    Connection,
    Connector,
    ConnectorRef,
    CoreRef,
    EndPoint,
    FreeEnd,
    Harness,
    Node,
    PartPlace,
    PinRef,
    Position,
    Segment,
    SegmentRef,
    ShieldRef,
    Splice,
    SpliceRef,
    Wire,
    WireRef,
)
from ariwire.core.parts import AccessoryKind, CableType, ConnectorType
from ariwire.core.tables import end_name

# Connections are not copied: two between the same pins make no sense.
PLACED: tuple[Kind, ...] = ("connectors", "splices")
COPIED: tuple[Kind, ...] = ("connectors", "splices", "cables", "wires", "accessories")


# --- names of ends and conductors ----------------------------------------------------------


def all_ends(harness: Harness, free: str = "free") -> dict[str, EndPoint]:
    """Return all possible end points of a conductor by display name."""
    types = {item.part_number: item for item in harness.connector_types}
    pins = [
        PinRef(connector=connector.id, pin=pin.number)
        for connector in harness.connectors
        if connector.type in types
        for pin in types[connector.type].pins
    ]
    splices = [SpliceRef(splice=item.id) for item in harness.splices]
    nodes = [FreeEnd(node=item.id) for item in harness.nodes]
    ends: list[EndPoint] = [*pins, *splices, *nodes]
    found: dict[str, EndPoint] = {}
    for end in ends:
        found.setdefault(end_name(end, free), end)
    return found


def all_conductors(harness: Harness) -> dict[str, ConductorRef]:
    """Return every loose wire, core and shield by display name."""
    types = {item.part_number: item for item in harness.cable_types}
    found: dict[str, ConductorRef] = {}
    for wire in harness.wires:
        found.setdefault(wire.id, WireRef(wire=wire.id))
    for cable in harness.cables:
        if cable.type not in types:
            continue
        for core in types[cable.type].cores:
            reference = CoreRef(cable=cable.id, core=core.id)
            found.setdefault(label_of(reference), reference)
        if types[cable.type].shielded:
            shield = ShieldRef(shield=cable.id)
            found.setdefault(label_of(shield), shield)
    return found


def users_of_conductors(harness: Harness) -> dict[ConductorRef, str]:
    """Return the id of the connection that uses each conductor; free conductors are missing."""
    return {item.conductor: item.id for item in harness.connections}


def pick[T](choices: dict[str, T], text: str, what: str) -> T:
    """Return the choice with the given name; case is ignored if the result is unambiguous."""
    text = text.strip()
    if text in choices:
        return choices[text]
    close = [name for name in choices if name.casefold() == text.casefold()]
    if len(close) == 1:
        return choices[close[0]]
    raise DataError(f"there is no {what} {text}" if text else f"{what}: nothing is chosen")


# --- adding --------------------------------------------------------------------------------


def adopt_type(harness: Harness, part: ConnectorType | CableType) -> Harness:
    """Copy a type into the project, unless it contains the part number already.

    An existing type is kept even if its contents differ, because other objects use it.
    """
    kind: Kind = "connector_types" if isinstance(part, ConnectorType) else "cable_types"
    if any(item.part_number == part.part_number for item in items(harness, kind)):
        return harness
    return edit.add(harness, part)


def add_connector(
    harness: Harness, part: ConnectorType, label: str = "", node: str = ""
) -> tuple[Harness, str]:
    """Add a connector; without ``node`` it gets a new node connected to the existing ones."""
    harness = adopt_type(harness, part)
    if not node:
        harness, node = add_node(harness)
    name = edit.free_id(harness, "connectors")
    connector = Connector(id=name, type=part.part_number, node=node, label=label)
    return edit.add(harness, connector), name


def add_node(harness: Harness, neighbour: str = "") -> tuple[Harness, str]:
    """Add a node with a segment of unknown length to a neighbour, or to the first node."""
    name = edit.free_id(harness, "nodes")
    start = neighbour or (harness.nodes[0].id if harness.nodes else "")
    harness = edit.add(harness, Node(id=name))
    if start:
        segment = Segment(id=edit.free_id(harness, "segments"), start=start, end=name)
        harness = edit.add(harness, segment)
    return harness, name


def add_splice(harness: Harness, node: str = "", label: str = "") -> tuple[Harness, str]:
    """Add a splice at a node, or at the first one."""
    if not node:
        if harness.nodes:
            node = harness.nodes[0].id
        else:
            harness, node = add_node(harness)
    name = edit.free_id(harness, "splices")
    return edit.add(harness, Splice(id=name, node=node, label=label)), name


def add_cable(harness: Harness, part: CableType) -> tuple[Harness, str]:
    """Add a cable."""
    harness = adopt_type(harness, part)
    name = edit.free_id(harness, "cables")
    return edit.add(harness, Cable(id=name, type=part.part_number)), name


def add_wire(
    harness: Harness, color: str = "", area_mm2: float | None = None
) -> tuple[Harness, str]:
    """Add a loose wire."""
    name = edit.free_id(harness, "wires")
    return edit.add(harness, Wire(id=name, color=color, area_mm2=area_mm2)), name


def add_accessory(harness: Harness, owner: tuple[str, ...] = ()) -> tuple[Harness, str]:
    """Add an accessory to the given object, or to the whole harness."""
    target: PartPlace | None = None
    match owner:
        case ("connectors", name, pin):
            target = PinRef(connector=name, pin=pin)
        case ("connectors", name):
            target = ConnectorRef(connector=name)
        case ("segments", name):
            target = SegmentRef(segment=name)
        case ("splices", name):
            target = SpliceRef(splice=name)
        case ("cables", name):
            target = CableRef(cable=name)
    name = edit.free_id(harness, "accessories")
    part = Accessory(id=name, kind=AccessoryKind.OTHER, part_number="?", target=target)
    return edit.add(harness, part), name


def duplicate(harness: Harness, kind: Kind, name: str) -> tuple[Harness, str]:
    """Add a copy with a free id; a copied connector gets its own node."""
    if kind not in COPIED:
        raise DataError(f"{name} cannot be copied")
    copy: StrictModel = get(harness, kind, name)
    changes: dict[str, str] = {}
    if isinstance(copy, Connector):
        harness, changes["node"] = add_node(harness)
    changes["id"] = edit.free_id(harness, kind)
    present = [id_of(kind, item) for item in items(harness, kind)]
    place = present.index(name) + 1
    copied = copy.model_copy(update=changes)
    return edit.add(harness, copied, place), changes["id"]  # type: ignore[arg-type]


# --- connections ---------------------------------------------------------------------------


def free_core(harness: Harness, cable: str) -> CoreRef:
    """Return the first core of a cable that no connection uses."""
    part = get(harness, "cable_types", get(harness, "cables", cable).type)
    used = users_of_conductors(harness)
    for core in part.cores:
        reference = CoreRef(cable=cable, core=core.id)
        if reference not in used:
            return reference
    raise DataError(f"all cores of {cable} are used")


def connect(
    harness: Harness,
    start: EndPoint,
    end: EndPoint,
    conductor: ConductorRef | None = None,
    wire: Wire | None = None,
) -> tuple[Harness, str]:
    """Connect two ends; without a conductor a new loose wire is created, based on ``wire``."""
    if start == end:
        raise DataError(f"{end_name(start)} cannot be joined to itself")
    if conductor is None:
        pattern = wire or Wire(id="-")
        name = edit.free_id(harness, "wires")
        harness = edit.add(harness, pattern.model_copy(update={"id": name}))
        conductor = WireRef(wire=name)
    elif user := users_of_conductors(harness).get(conductor):
        raise DataError(f"{label_of(conductor)} is already used by {user}")
    name = edit.free_id(harness, "connections")
    item = Connection(id=name, conductor=conductor, start=start, end=end)
    return edit.add(harness, item), name


def connect_range(
    harness: Harness,
    pairs: Sequence[tuple[EndPoint, EndPoint]],
    cable: str = "",
    wire: Wire | None = None,
) -> tuple[Harness, tuple[str, ...]]:
    """Connect pairs of ends in order, with loose wires or with the free cores of a cable."""
    names = []
    for start, end in pairs:
        conductor = free_core(harness, cable) if cable else None
        harness, name = connect(harness, start, end, conductor, wire)
        names.append(name)
    return harness, tuple(names)


def row_of_pins(harness: Harness, connector: str, first: str, count: int) -> list[PinRef]:
    """Return ``count`` consecutive pins of a connector in the order of its type."""
    part = get(harness, "connector_types", get(harness, "connectors", connector).type)
    numbers = [pin.number for pin in part.pins]
    if first not in numbers:
        raise DataError(f"there is no pin {connector}.{first}")
    chosen = numbers[numbers.index(first) :][:count]
    if len(chosen) < count:
        raise DataError(f"{connector} has only {len(chosen)} contacts from {first} on")
    return [PinRef(connector=connector, pin=number) for number in chosen]


# --- positions -----------------------------------------------------------------------------


def set_positions(harness: Harness, positions: Mapping[str, Position]) -> Harness:
    """Set the positions of connectors and splices; all others are reset."""
    for kind in PLACED:
        placed = tuple(
            item.model_copy(update={"position": positions.get(item.id)})
            for item in items(harness, kind)
        )
        if placed != items(harness, kind):
            harness = edit.replace_all(harness, kind, placed)
    return harness


def move_to_node(harness: Harness, name: str, node: str) -> Harness:
    """Move a connector or a splice to another node of the topology."""
    is_connector = any(item.id == name for item in harness.connectors)
    get(harness, "nodes", node)
    return edit.change(harness, "connectors" if is_connector else "splices", name, node=node)


def join_nodes(harness: Harness, start: str, end: str) -> tuple[Harness, str]:
    """Add a segment of unknown length between two nodes."""
    if start == end:
        raise DataError(f"a segment needs two nodes, {start} is only one")
    for item in harness.segments:
        if {item.start, item.end} == {start, end}:
            raise DataError(f"{start} and {end} are already joined by {item.id}")
    name = edit.free_id(harness, "segments")
    return edit.add(harness, Segment(id=name, start=start, end=end)), name


def split_segment(harness: Harness, name: str) -> tuple[Harness, str]:
    """Insert a node in the middle of a segment, e.g. as the start of a branch."""
    old = get(harness, "segments", name)
    node = edit.free_id(harness, "nodes")
    harness = edit.add(harness, Node(id=node))
    half = None if old.length_mm is None else old.length_mm / 2
    harness = edit.change(harness, "segments", name, end=node, length_mm=half)
    place = [item.id for item in harness.segments].index(name) + 1
    other = Segment(id=edit.free_id(harness, "segments"), start=node, end=old.end, length_mm=half)
    return edit.add(harness, other, place), node


# --- deleting ------------------------------------------------------------------------------


def losses(harness: Harness, kind: Kind, name: str) -> tuple[tuple[Kind, str], ...]:
    """Return everything that ``discard`` removes in addition to the object itself."""
    get(harness, kind, name)  # raises DataError if the object does not exist
    lost: dict[tuple[Kind, str], None] = {(kind, name): None}
    lost.update(dict.fromkeys(edit.dependents(harness, kind, name)))
    lost.update(dict.fromkeys(_idle_wires(harness, lost)))
    lost.update(dict.fromkeys(_idle_nodes(harness, lost)))
    return tuple(key for key in lost if key != (kind, name))


def discard(harness: Harness, kind: Kind, name: str) -> Harness:
    """Remove an object, everything that refers to it and what becomes unused."""
    lost: set[tuple[Kind, str]] = {(kind, name), *losses(harness, kind, name)}
    for other in {kind for kind, _ in lost}:
        kept = tuple(
            item for item in items(harness, other) if (other, id_of(other, item)) not in lost
        )
        harness = edit.replace_all(harness, other, kept)
    return harness


def _idle_wires(harness: Harness, lost: Iterable[tuple[Kind, str]]) -> list[tuple[Kind, str]]:
    """Return loose wires that were used only by the removed connections."""
    gone = {name for kind, name in lost if kind == "connections"}
    kept = {item.conductor for item in harness.connections if item.id not in gone}
    wires: list[tuple[Kind, str]] = [
        ("wires", item.conductor.wire)
        for item in harness.connections
        if item.id in gone and isinstance(item.conductor, WireRef) and item.conductor not in kept
    ]
    known = {wire.id for wire in harness.wires}
    return [key for key in wires if key[1] in known]


def _idle_nodes(harness: Harness, lost: Iterable[tuple[Kind, str]]) -> list[tuple[Kind, str]]:
    """Return end nodes used only by the removed objects, with segments of unknown length."""
    gone = set(lost)
    left = {
        node
        for kind in edit.KINDS
        for item in items(harness, kind)
        if (kind, id_of(kind, item)) not in gone and not isinstance(item, Segment | Node)
        for target, node in edit.references(item)
        if target == "nodes"
    }
    # Segments with accessories are kept.
    held = {
        name
        for item in harness.accessories
        if ("accessories", item.id) not in gone
        for target, name in edit.references(item)
        if target == "segments"
    }
    freed = {
        node
        for kind, name in gone
        for target, node in edit.references(get(harness, kind, name))
        if target == "nodes" and kind != "segments"
    }
    ends = Counter(node for item in harness.segments for node in (item.start, item.end))
    found: list[tuple[Kind, str]] = []
    for node in harness.nodes:
        if node.id not in freed - left or node.label or ("nodes", node.id) in gone:
            continue
        around = [item for item in harness.segments if node.id in (item.start, item.end)]
        if held & {item.id for item in around}:
            continue
        if ends[node.id] <= 1 and all(item.length_mm is None for item in around):
            found += [("nodes", node.id), *(("segments", item.id) for item in around)]
    return found


def free_pins(harness: Harness, connector: str) -> list[str]:
    """Return the pins of a connector without a conductor."""
    index = HarnessIndex(harness)
    used = {
        end.pin
        for item in index.connections_of(connector)
        for end in (item.start, item.end)
        if isinstance(end, PinRef) and end.connector == connector
    }
    return [
        pin.number
        for pin in index.type_of(index.connectors[connector]).pins
        if pin.number not in used
    ]
