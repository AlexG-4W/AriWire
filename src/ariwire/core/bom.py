"""Bill of materials: one row per part number."""

from collections.abc import Iterable
from dataclasses import dataclass, field

from ariwire.core.cutting import cable_length_mm, connections_by_cable, cut_length_mm
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness, WireRef
from ariwire.core.parts import Unit
from ariwire.core.search import natural_key
from ariwire.core.units import number_text


@dataclass(slots=True)
class BomRow:
    """A part with its quantity and the objects that use it."""

    kind: str  # connector, cable, wire or part
    part_number: str
    manufacturer: str
    description: str
    unit: Unit
    quantity: float = 0.0
    # Number of pieces of unknown length, which ``quantity`` does not include.
    unknown: int = 0
    names: list[str] = field(default_factory=list)


def bom_rows(harness: Harness) -> list[BomRow]:
    """Return connectors, cables, wires and accessories, each sorted by part number."""
    index = HarnessIndex(harness)
    rows = [*_connectors(index), *_cables(index), *_wires(index), *_accessories(harness)]
    for row in rows:
        row.names.sort(key=natural_key)
    return rows


def _connectors(index: HarnessIndex) -> list[BomRow]:
    rows: dict[str, BomRow] = {}
    for item in index.harness.connectors:
        part = index.type_of(item)
        row = rows.setdefault(
            item.type,
            BomRow("connector", item.type, part.manufacturer, part.description, Unit.PIECES),
        )
        row.quantity += 1
        row.names.append(item.id)
    return _sorted(rows.values())


def _cables(index: HarnessIndex) -> list[BomRow]:
    used = connections_by_cable(index.harness)
    rows: dict[str, BomRow] = {}
    for cable in index.harness.cables:
        part = index.cable_types[cable.type]
        row = rows.setdefault(
            cable.type,
            BomRow("cable", cable.type, part.manufacturer, part.description, Unit.MILLIMETRES),
        )
        _add_length(row, cable.id, cable_length_mm(index, used[cable.id]))
    return _sorted(rows.values())


def _wires(index: HarnessIndex) -> list[BomRow]:
    used = {
        item.conductor.wire: item
        for item in index.harness.connections
        if isinstance(item.conductor, WireRef)
    }
    rows: dict[tuple[str, str, float | None, float | None], BomRow] = {}
    for wire in index.harness.wires:
        area = f"{number_text(wire.area_mm2)} mm²" if wire.area_mm2 else ""
        outer = f"Ø{number_text(wire.outer_diameter_mm)} mm" if wire.outer_diameter_mm else ""
        about = " ".join(filter(None, (wire.color, area, outer)))
        row = rows.setdefault(
            (wire.part_number, wire.color, wire.area_mm2, wire.outer_diameter_mm),
            BomRow("wire", wire.part_number, "", about, Unit.MILLIMETRES),
        )
        connection = used.get(wire.id)
        _add_length(row, wire.id, cut_length_mm(index, connection) if connection else None)
    return _sorted(rows.values())


def _accessories(harness: Harness) -> list[BomRow]:
    rows: dict[tuple[str, str, Unit], BomRow] = {}
    for item in harness.accessories:
        row = rows.setdefault(
            (item.part_number, item.manufacturer, item.unit),
            BomRow("part", item.part_number, item.manufacturer, item.description, item.unit),
        )
        row.quantity = round(row.quantity + item.quantity, 6)
        row.names.append(item.id)
        if item.description and item.description not in row.description.split("; "):
            row.description = "; ".join(filter(None, (row.description, item.description)))
    return _sorted(rows.values())


def _add_length(row: BomRow, name: str, length: float | None) -> None:
    row.names.append(name)
    if length is None:
        row.unknown += 1
    else:
        row.quantity = round(row.quantity + length, 3)


def _sorted(rows: Iterable[BomRow]) -> list[BomRow]:
    def place(row: BomRow) -> tuple[object, ...]:
        return natural_key(row.part_number), natural_key(row.description)

    return sorted(rows, key=place)
