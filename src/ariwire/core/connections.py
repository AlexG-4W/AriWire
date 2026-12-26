"""Editing of connections as table rows: texts in, a new harness out."""

from collections import Counter
from collections.abc import Collection, Mapping, Sequence

from ariwire.core import edit
from ariwire.core.assemble import all_conductors, all_ends, pick
from ariwire.core.base import DataError
from ariwire.core.index import HarnessIndex, label_of
from ariwire.core.model import (
    ConductorRef,
    Connection,
    EndPoint,
    FreeEnd,
    Harness,
    PinRef,
    SpliceRef,
    Wire,
    WireRef,
)
from ariwire.core.units import number_text, parse_area, parse_extra

Texts = Mapping[str, str]  # keys: start, end, conductor, color, area_mm2, extra_length_mm


def write_connections(
    harness: Harness,
    changes: Mapping[str, Texts],
    new: Sequence[Texts] = (),
    free: str = "free",
) -> tuple[Harness, tuple[str, ...]]:
    """Change connections by id and add new ones; return the ids of the new ones.

    The operation is atomic. Conductors are checked at the end, so two rows may swap theirs.
    """
    ends = all_ends(harness, free)
    # Taken before the first change, because a pasted table refers to the displayed state.
    before = {name: _conductor_of(harness, name) for name in changes}
    looks = {name: _look(harness, conductor) for name, conductor in before.items()}
    for name, texts in changes.items():
        harness = _change(harness, name, texts, ends, looks[name])
    names = []
    wanted = {texts.get("conductor", "").strip() for texts in new}
    for texts in new:
        harness, name = _add(harness, texts, ends, wanted)
        names.append(name)
    touched = {*changes, *names}
    users: dict[ConductorRef, list[str]] = {}
    for item in harness.connections:
        users.setdefault(item.conductor, []).append(item.id)
    for conductor, found in users.items():
        if len(found) > 1 and touched & set(found):
            raise DataError(f"{label_of(conductor)} would be used by {' and '.join(found)}")
    for conductor in before.values():
        if isinstance(conductor, WireRef) and conductor not in users:
            harness = _without_blank(harness, conductor.wire)
    return harness, tuple(names)


def _without_blank(harness: Harness, name: str) -> Harness:
    """Remove a wire that has nothing but an id.

    A new row gets such a wire as soon as both ends are set. It becomes obsolete if the user then
    selects a core.
    """
    if edit.get(harness, "wires", name) == Wire(id=name):
        return edit.remove(harness, "wires", name)
    return harness


def _conductor_of(harness: Harness, name: str) -> ConductorRef:
    item: Connection = edit.get(harness, "connections", name)
    return item.conductor


def _look(harness: Harness, conductor: ConductorRef) -> dict[str, object]:
    """Return the current colour and cross-section of a conductor."""
    try:
        known = HarnessIndex(harness).conductor(conductor)
    except KeyError:  # missing in the changed type; another conductor can still be assigned
        return {"color": "", "area_mm2": None}
    return {"color": known.color, "area_mm2": known.area_mm2}


def _change(
    harness: Harness,
    name: str,
    texts: Texts,
    ends: dict[str, EndPoint],
    look: dict[str, object],
) -> Harness:
    values: dict[str, object] = {}
    for field in ("start", "end"):
        if field in texts:
            values[field] = pick(ends, texts[field], "contact")
    if "conductor" in texts:
        values["conductor"] = pick(all_conductors(harness), texts["conductor"], "conductor")
    if "extra_length_mm" in texts:
        values["extra_length_mm"] = parse_extra(texts["extra_length_mm"])
    if values:
        harness = edit.change(harness, "connections", name, **values)
    item: Connection = edit.get(harness, "connections", name)
    if item.start == item.end:
        raise DataError(f"{name}: both ends are the same")
    return _describe(harness, item.conductor, texts, look if "conductor" in texts else {})


def _add(
    harness: Harness, texts: Texts, ends: dict[str, EndPoint], reserved: Collection[str]
) -> tuple[Harness, str]:
    """Add a connection; ``reserved`` are wire names requested by other rows."""
    start, end = (pick(ends, texts.get(field, ""), "contact") for field in ("start", "end"))
    if start == end:
        raise DataError(f"{texts['start'].strip()}: both ends are the same")
    wanted = texts.get("conductor", "").strip()
    known = all_conductors(harness)
    if not wanted or (wanted not in known and ":" not in wanted):
        # An unknown name in a pasted table creates a new wire.
        name = wanted or edit.free_id(harness, "wires", reserved)
        harness = edit.add(harness, Wire(id=name))
        conductor: ConductorRef = WireRef(wire=name)
    else:
        conductor = pick(known, wanted, "conductor")
    name = edit.free_id(harness, "connections")
    item = Connection(
        id=name,
        conductor=conductor,
        start=start,
        end=end,
        extra_length_mm=parse_extra(texts.get("extra_length_mm", "")),
    )
    return _describe(edit.add(harness, item), conductor, texts), name


def _describe(
    harness: Harness,
    conductor: ConductorRef,
    texts: Texts,
    old: Mapping[str, object] | None = None,
) -> Harness:
    """Set colour and cross-section of a loose wire.

    A core has the values of its cable type. A pasted row may contain them together with a different
    core (``old`` holds the previous values), but new values are rejected.
    """
    values: dict[str, object] = {}
    if "color" in texts:
        values["color"] = texts["color"].strip()
    if "area_mm2" in texts:
        values["area_mm2"] = parse_area(texts["area_mm2"])
    if not values:
        return harness
    if isinstance(conductor, WireRef):
        return edit.change(harness, "wires", conductor.wire, **values)
    given = {field: value for field, value in values.items() if texts[field].strip()}
    looks = [_look(harness, conductor), *([old] if old else [])]
    is_new = any(all(look[field] != given[field] for look in looks) for field in given)
    if is_new or "conductor" not in texts:
        raise DataError(
            f"{label_of(conductor)}: the colour and the area belong to the type of the cable"
        )
    return harness


def free_conductors(harness: Harness) -> dict[str, tuple[str, ConductorRef | None]]:
    """Return the conductors available for a new connection: per cable the next core and the shield.

    Each value is a display text and a reference; None means that nothing is free.
    """
    used = Counter(item.conductor for item in harness.connections)
    types = {item.part_number: item for item in harness.cable_types}
    found: dict[str, tuple[str, ConductorRef | None]] = {}
    known = all_conductors(harness)
    for cable in harness.cables:
        if cable.type not in types:
            continue
        names = [f"{cable.id}:{core.id}" for core in types[cable.type].cores]
        left = next((name for name in names if name in known and not used[known[name]]), None)
        found[cable.id] = (left or cable.id, known[left] if left else None)
        shield = f"{cable.id}:shield"
        if types[cable.type].shielded and shield in known:
            found[shield] = (shield, None if used[known[shield]] else known[shield])
    return found


def end_of(owner: tuple[str, ...]) -> EndPoint | None:
    """Return the end point that corresponds to an object on the drawing."""
    match owner:
        case ("connectors", name, pin):
            return PinRef(connector=name, pin=pin)
        case ("splices", name):
            return SpliceRef(splice=name)
        case ("nodes", name):
            return FreeEnd(node=name)
    return None


def area_text(harness: Harness, conductor: ConductorRef) -> str:
    """Return the cross-section of a loose wire as text."""
    if not isinstance(conductor, WireRef):
        return ""
    return number_text(edit.get(harness, "wires", conductor.wire).area_mm2)
