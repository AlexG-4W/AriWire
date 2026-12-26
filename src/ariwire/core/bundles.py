"""Contents and estimated diameter of the wire bundle in every segment."""

import math
from collections import defaultdict
from dataclasses import dataclass

from ariwire.core.index import HarnessIndex
from ariwire.core.model import CoreRef, Harness, Segment, ShieldRef, WireRef

# Empirical factors for wires and cables without a given outer diameter.
PACKING = 1.2
STRANDING, INSULATION = 1.3, 0.7
FORMULA = "D ≈ 1.2·√Σd², d ≈ 1.3·√S + 0.7"


@dataclass(frozen=True, slots=True)
class Bundle:
    """The conductors of one segment."""

    segment: Segment
    connections: tuple[str, ...]
    names: tuple[str, ...]  # loose wires and whole cables
    diameter_mm: float
    is_complete: bool  # False if a size is unknown, so the diameter may be too small


def wire_diameter_mm(area_mm2: float) -> float:
    """Estimate the outer diameter of a wire including its insulation."""
    return STRANDING * math.sqrt(area_mm2) + INSULATION


def bundles(index: HarnessIndex) -> list[Bundle]:
    """Return the contents of every segment in project order."""
    through: dict[str, list[str]] = defaultdict(list)
    names: dict[str, dict[str, None]] = defaultdict(dict)
    for connection in index.harness.connections:
        ends = (index.node_of(connection.start), index.node_of(connection.end))
        match connection.conductor:
            case WireRef(wire=name) | CoreRef(cable=name) | ShieldRef(shield=name):
                for segment in index.routes.segments(*ends):
                    through[segment].append(connection.id)
                    names[segment][name] = None
    result = []
    for item in index.harness.segments:
        sizes = [size for name in names[item.id] for size in _diameters(index, name)]
        known = [size for size in sizes if size is not None]
        result.append(
            Bundle(
                segment=item,
                connections=tuple(through[item.id]),
                names=tuple(names[item.id]),
                diameter_mm=_together(known),
                is_complete=len(known) == len(sizes),
            )
        )
    return result


def _together(diameters: list[float]) -> float:
    packing = PACKING if len(diameters) > 1 else 1.0  # a single conductor needs no packing factor
    return packing * math.sqrt(sum(diameter**2 for diameter in diameters))


def is_measured(harness: Harness) -> bool:
    """Return True if the harness specifies an outer diameter for any wire or used cable."""
    used = {item.type for item in harness.cables}
    return any(item.outer_diameter_mm for item in harness.wires) or any(
        item.outer_diameter_mm for item in harness.cable_types if item.part_number in used
    )


def _diameters(index: HarnessIndex, name: str) -> list[float | None]:
    """Return the given diameter of a wire or cable, or an estimate.

    A cable without a diameter counts with all its cores, because it is laid as a whole.
    """
    if name in index.wires:
        wire = index.wires[name]
        return [wire.outer_diameter_mm or _estimate(wire.area_mm2)]
    kind = index.cable_types[index.cables[name].type]
    if kind.outer_diameter_mm:
        return [kind.outer_diameter_mm]
    return [_estimate(core.area_mm2) for core in kind.cores]


def _estimate(area_mm2: float | None) -> float | None:
    return None if area_mm2 is None else wire_diameter_mm(area_mm2)
