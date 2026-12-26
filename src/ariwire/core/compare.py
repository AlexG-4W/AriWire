"""Comparison and replacement of types with the same part number."""

from collections.abc import Callable, Iterator

from ariwire.core.base import DataError
from ariwire.core.edit import Kind, get, items, replace_all
from ariwire.core.index import label_of
from ariwire.core.model import CoreRef, Harness, PinRef, ShieldRef
from ariwire.core.parts import CableType, ConnectorType, Core, Pin
from ariwire.core.pinout import drop_lost_signals
from ariwire.core.units import number_text

PartType = ConnectorType | CableType


def differences(old: PartType, new: PartType) -> list[str]:
    """Return one line per difference; an empty list means that the types are equal."""
    if type(old) is not type(new):
        raise DataError(f"{old.part_number} is a connector and a cable")
    found = [
        _changed(field, getattr(old, field), getattr(new, field))
        for field in ("manufacturer", "description", "shielded")
        if getattr(old, field, None) != getattr(new, field, None)
    ]
    match old, new:
        case ConnectorType(), ConnectorType():
            found += _items("pin", {pin.number: pin for pin in old.pins}, new.pins, _pin_text)
            if (old.picture, old.points) != (new.picture, new.points):
                found.append("the picture is another one")
        case CableType(), CableType():
            if old.outer_diameter_mm != new.outer_diameter_mm:
                sizes = map(number_text, (old.outer_diameter_mm, new.outer_diameter_mm))
                found.append(_changed("outer diameter, mm", *sizes))
            found += _items("core", {core.id: core for core in old.cores}, new.cores, _core_text)
    if not found and _names(old) != _names(new):
        found.append("the order is another one")
    return found


def lost_contacts(harness: Harness, new: PartType, only: str = "") -> list[str]:
    """Return connections and accessories whose pin or core is missing in the new type.

    The type applies to all objects with its part number, or only to the connector or cable ``only``
    that is about to get it.
    """
    is_connector = isinstance(new, ConnectorType)
    uses = harness.connectors if is_connector else harness.cables
    names = {only} if only else {item.id for item in uses if item.type == new.part_number}
    if isinstance(new, ConnectorType):
        pins = {pin.number for pin in new.pins}
        ends = [
            *((item.id, end) for item in harness.connections for end in (item.start, item.end)),
            *((item.id, item.target) for item in harness.accessories),
        ]
        return [
            f"{name}: {end.connector}.{end.pin}"
            for name, end in ends
            if isinstance(end, PinRef) and end.connector in names and end.pin not in pins
        ]
    cores = {core.id for core in new.cores}
    lost = []
    for item in harness.connections:
        match item.conductor:
            case CoreRef(cable=cable, core=core) as conductor:
                is_lost = cable in names and core not in cores
            case ShieldRef(shield=cable) as conductor:
                is_lost = cable in names and not new.shielded
            case conductor:
                is_lost = False
        if is_lost:
            lost.append(f"{item.id}: {label_of(conductor)}")
    return lost


def lost_signals(harness: Harness, new: PartType) -> list[str]:
    """Return the signals of pins that the new type does not have."""
    if not isinstance(new, ConnectorType):
        return []
    pins = {pin.number for pin in new.pins}
    return [
        f"{item.id}.{signal.pin}: {signal.name}"
        for item in harness.connectors
        if item.type == new.part_number
        for signal in item.signals
        if signal.pin not in pins
    ]


def update_type(harness: Harness, new: PartType) -> Harness:
    """Replace a type in the project; this affects all objects that use it."""
    kind: Kind = "connector_types" if isinstance(new, ConnectorType) else "cable_types"
    old = get(harness, kind, new.part_number)
    harness = replace_all(
        harness, kind, tuple(new if item is old else item for item in items(harness, kind))
    )
    if isinstance(new, ConnectorType):
        for item in harness.connectors:
            if item.type == new.part_number:
                harness = drop_lost_signals(harness, item.id)
    return harness


def _names(part: PartType) -> list[str]:
    return [_name(item) for item in (part.pins if isinstance(part, ConnectorType) else part.cores)]


def _changed(name: str, old: object, new: object) -> str:
    return f"{name}: {_word(old)} → {_word(new)}"


def _word(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value) or "nothing"


def _items[T: (Pin, Core)](
    word: str, old: dict[str, T], new: tuple[T, ...], text: Callable[[T], str]
) -> Iterator[str]:
    present = {_name(item): item for item in new}
    for name, item in old.items():
        if name not in present:
            yield f"{word} {name} is gone"
        elif present[name] != item:
            yield f"{word} {name}: {text(item)} → {text(present[name])}"
    for name, item in present.items():
        if name not in old:
            yield f"{word} {name} is new: {text(item)}"


def _name(item: Pin | Core) -> str:
    return item.number if isinstance(item, Pin) else item.id


def _pin_text(pin: Pin) -> str:
    parts = (pin.name, f"({pin.role})" if pin.role else "", pin.description)
    return " ".join(filter(None, parts)) or "nothing"


def _core_text(core: Core) -> str:
    area = f"{number_text(core.area_mm2)} mm²" if core.area_mm2 else ""
    return " ".join(filter(None, (core.color, area))) or "nothing"
