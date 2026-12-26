"""Harness model: electrical connections and physical routing.

It follows the structure of KBL: *types* describe catalogue parts, *occurrences* describe their use
in one harness, *nodes* and *segments* describe the physical routing. Lengths are in millimetres,
cross-sections in mm².

The classes only guarantee well-formed data. Rules that span several objects, such as "this pin
exists", are in ``ariwire.core.validation``.
"""

import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ariwire.core.base import Identifier, StrictModel
from ariwire.core.parts import (
    AccessoryKind,
    CableType,
    ConnectorType,
    NotNegativeNumber,
    PinRole,
    PositiveNumber,
    Unit,
)


class Node(StrictModel):
    """A point of the harness: a connector position or a branch."""

    id: Identifier
    label: str = ""


class Segment(StrictModel):
    """A section of the harness between two nodes; a length of ``None`` is unknown."""

    id: Identifier
    start: Identifier
    end: Identifier
    length_mm: PositiveNumber | None = None


class Position(StrictModel):
    """Position of a block on the schematic (docs/adr/0013-positions.md).

    Columns are counted from the left, ``y`` is the distance from the top in millimetres. A block is
    moved down if its place is occupied.
    """

    column: Annotated[int, Field(ge=0, le=10_000)]
    y: Annotated[float, Field(ge=0, le=100_000)]


class PinSignal(StrictModel):
    """The signal of one pin in this harness; overrides the name from the type."""

    pin: Identifier
    name: str
    role: PinRole | None = None
    description: str = ""


class Connector(StrictModel):
    """A connector used in the harness."""

    id: Identifier
    type: Identifier
    node: Identifier
    label: str = ""
    signals: tuple[PinSignal, ...] = ()
    position: Position | None = None


class Splice(StrictModel):
    """A permanent joint of several conductors."""

    id: Identifier
    node: Identifier
    label: str = ""
    position: Position | None = None


class Cable(StrictModel):
    """A multi-core cable used in the harness."""

    id: Identifier
    type: Identifier


class Wire(StrictModel):
    """A single loose wire."""

    id: Identifier
    color: str = ""
    area_mm2: PositiveNumber | None = None
    outer_diameter_mm: PositiveNumber | None = None
    part_number: str = ""


class PinRef(StrictModel):
    """End point of a connection: a pin of a connector."""

    connector: Identifier
    pin: Identifier


class SpliceRef(StrictModel):
    """End point of a connection: a splice."""

    splice: Identifier


class FreeEnd(StrictModel):
    """End point of a connection: an unconnected conductor end at a node."""

    node: Identifier


class CoreRef(StrictModel):
    """Conductor of a connection: one core of a cable."""

    cable: Identifier
    core: Identifier


class WireRef(StrictModel):
    """Conductor of a connection: a loose wire."""

    wire: Identifier


class ShieldRef(StrictModel):
    """Conductor of a connection: the shield of a cable.

    The field is not called ``cable``, because a core reference without its core would then silently
    be read as a shield.
    """

    shield: Identifier


EndPoint = PinRef | SpliceRef | FreeEnd
ConductorRef = CoreRef | WireRef | ShieldRef


class Connection(StrictModel):
    """One conductor between two end points."""

    id: Identifier
    conductor: ConductorRef
    start: EndPoint
    end: EndPoint
    extra_length_mm: NotNegativeNumber = 0.0


class ConnectorRef(StrictModel):
    """Owner of an accessory: a whole connector."""

    connector: Identifier


class SegmentRef(StrictModel):
    """Owner of an accessory: a segment."""

    segment: Identifier


class CableRef(StrictModel):
    """Owner of an accessory: a whole cable."""

    cable: Identifier


PartPlace = PinRef | ConnectorRef | SegmentRef | SpliceRef | CableRef


class Accessory(StrictModel):
    """A part without pins, such as a terminal, a seal, a conduit or a label.

    ``target`` is ``None`` for a part of the whole harness. The two areas are the range of wire
    cross-sections that a terminal accepts.
    """

    id: Identifier
    kind: AccessoryKind
    part_number: Identifier
    manufacturer: str = ""
    description: str = ""
    quantity: PositiveNumber = 1.0
    unit: Unit = Unit.PIECES
    target: PartPlace | None = None
    area_min_mm2: PositiveNumber | None = None
    area_max_mm2: PositiveNumber | None = None


class Revision(StrictModel):
    """One row of the revision table."""

    revision: Identifier
    date: datetime.date | None = None
    description: str = ""
    author: str = ""


class ExtraPlace(StrEnum):
    """The end of a conductor at which its extra length is needed."""

    CONNECTOR = "connector"
    SPLICE = "splice"
    BOTH = "both"  # half at each end


class Slack(StrictModel):
    """Length allowance that is added to every conductor when it is cut.

    ``extra_length_place`` refers to ``extra_length_mm`` of single connections. It matters only for
    a cable whose cores meet at a splice inside it: an extra length at the splice does not make the
    cable longer.
    """

    extra_mm: Annotated[float, Field(ge=0, le=100_000)] = 0.0
    percent: Annotated[float, Field(ge=0, le=100)] = 0.0
    extra_length_place: ExtraPlace = ExtraPlace.CONNECTOR


class DisabledCheck(StrictModel):
    """A rule whose warnings are disabled in this project, with the reason."""

    code: Identifier
    reason: Identifier


class DrawingOptions(StrictModel):
    """Options of the drawing (docs/adr/0010-looks.md)."""

    look: Literal[1, 2] = 2  # 1 is the layout of older project files
    view: Literal["schematic", "topology"] = "schematic"
    hide_unused_pins: bool = False
    language: Literal["en", "ru"] = "en"
    pinout_table: bool = False
    connection_table: bool = False
    style: str = ""  # id of a style plugin
    sheet: Literal["A4", "A3", "A2", "A1", "A0"] | None = None  # None: the smallest that fits


class Harness(StrictModel):
    """A complete harness.

    The types it uses are stored inside, so an old drawing does not change when a parts library is
    updated or missing (docs/adr/0005-parts-inside-project.md).
    """

    name: Identifier
    number: str = ""
    revision: str = ""
    description: str = ""
    customer: str = ""
    author: str = ""
    checked_by: str = ""
    date: datetime.date | None = None
    revisions: tuple[Revision, ...] = ()
    notes: tuple[str, ...] = ()
    connector_types: tuple[ConnectorType, ...] = ()
    cable_types: tuple[CableType, ...] = ()
    nodes: tuple[Node, ...] = ()
    segments: tuple[Segment, ...] = ()
    connectors: tuple[Connector, ...] = ()
    splices: tuple[Splice, ...] = ()
    cables: tuple[Cable, ...] = ()
    wires: tuple[Wire, ...] = ()
    connections: tuple[Connection, ...] = ()
    accessories: tuple[Accessory, ...] = ()
    drawing: DrawingOptions = DrawingOptions()
    disabled_checks: tuple[DisabledCheck, ...] = ()
    slack: Slack = Slack()
    label_template: str = ""  # of the labels at the wire ends; see core/cutting.py
