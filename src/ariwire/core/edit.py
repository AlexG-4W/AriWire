"""Elementary changes of a harness as pure functions that return a new harness.

The user interface wraps them in undo commands. A function rejects only changes that would make the
harness ambiguous, such as a duplicate id. All other rules are checked by
``ariwire.core.validation``, so that a harness may be temporarily incomplete.
"""

from collections import defaultdict, deque
from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import Any, Literal, get_args

from pydantic import ValidationError

from ariwire.core.base import DataError, StrictModel, describe_errors
from ariwire.core.model import (
    Accessory,
    Cable,
    CableRef,
    Connection,
    Connector,
    ConnectorRef,
    CoreRef,
    DisabledCheck,
    FreeEnd,
    Harness,
    Node,
    PinRef,
    Segment,
    SegmentRef,
    ShieldRef,
    Splice,
    SpliceRef,
    Wire,
    WireRef,
)
from ariwire.core.parts import CableType, ConnectorType

Kind = Literal[
    "connector_types",
    "cable_types",
    "nodes",
    "segments",
    "connectors",
    "splices",
    "cables",
    "wires",
    "connections",
    "accessories",
]
Item = (
    ConnectorType
    | CableType
    | Node
    | Segment
    | Connector
    | Splice
    | Cable
    | Wire
    | Connection
    | Accessory
)
KINDS: tuple[Kind, ...] = get_args(Kind)

_CLASSES: dict[Kind, type[StrictModel]] = {
    "connector_types": ConnectorType,
    "cable_types": CableType,
    "nodes": Node,
    "segments": Segment,
    "connectors": Connector,
    "splices": Splice,
    "cables": Cable,
    "wires": Wire,
    "connections": Connection,
    "accessories": Accessory,
}
# Every field that holds the id of another object.
_REFERENCES: dict[tuple[type[StrictModel], str], Kind] = {
    (Segment, "start"): "nodes",
    (Segment, "end"): "nodes",
    (Connector, "type"): "connector_types",
    (Connector, "node"): "nodes",
    (Splice, "node"): "nodes",
    (Cable, "type"): "cable_types",
    (PinRef, "connector"): "connectors",
    (SpliceRef, "splice"): "splices",
    (FreeEnd, "node"): "nodes",
    (CoreRef, "cable"): "cables",
    (WireRef, "wire"): "wires",
    (ShieldRef, "shield"): "cables",
    (ConnectorRef, "connector"): "connectors",
    (SegmentRef, "segment"): "segments",
    (CableRef, "cable"): "cables",
}
# Kinds with a common id space: X1 is either a connector or a splice.
_TOGETHER: tuple[tuple[Kind, ...], ...] = (("connectors", "splices"), ("cables", "wires"))
_PREFIXES: dict[Kind, str] = {
    "connector_types": "TYPE-",
    "cable_types": "CABLE-",
    "nodes": "N",
    "segments": "S",
    "connectors": "X",
    "splices": "SP",
    "cables": "W",
    "wires": "L",
    "connections": "C",
    "accessories": "P",
}


def id_field(kind: Kind) -> str:
    """Return the name of the field that identifies an object."""
    return "part_number" if kind.endswith("_types") else "id"


def id_of(kind: Kind, item: StrictModel) -> str:
    """Return the identifier of an object."""
    return str(getattr(item, id_field(kind)))


def items(harness: Harness, kind: Kind) -> tuple[Any, ...]:
    """Return all objects of one kind."""
    found: tuple[Any, ...] = getattr(harness, kind)
    return found


def get(harness: Harness, kind: Kind, name: str) -> Any:
    """Return an object by its identifier."""
    for item in items(harness, kind):
        if id_of(kind, item) == name:
            return item
    raise DataError(f"there is no {_title(kind)} {name}")


def exists(harness: Harness, owner: Sequence[str]) -> bool:
    """Return True if the object of a shape, for example a pin, exists in the harness."""
    match owner:
        case (kind, name, *rest) if kind in KINDS:
            item = next((x for x in items(harness, kind) if id_of(kind, x) == name), None)
            if item is None or not rest:
                return item is not None
            types = {part.part_number: part for part in harness.connector_types}
            part = types.get(getattr(item, "type", ""))
            return part is None or any(pin.number == rest[0] for pin in part.pins)
    return False


def successor(old: Harness, new: Harness, owner: tuple[str, ...]) -> tuple[str, ...]:
    """Return the corresponding owner in the new harness, following a rename."""
    if exists(new, owner):
        return owner
    if not exists(old, owner):
        return ()
    kind, name, *rest = owner
    if kind not in KINDS:
        return ()
    before = [id_of(kind, item) for item in items(old, kind)]
    after = [id_of(kind, item) for item in items(new, kind)]
    changed = [(one, two) for one, two in zip(before, after, strict=False) if one != two]
    if len(before) != len(after) or [one for one, _ in changed] != [name]:
        return ()  # deleted, or a different project
    found = (kind, changed[0][1], *rest)
    return found if exists(new, found) else ()


def free_id(harness: Harness, kind: Kind, reserved: Collection[str] = ()) -> str:
    """Return the first unused identifier such as ``X3`` that is not in ``reserved``."""
    taken = {*_taken(harness, kind), *reserved}
    number = 1
    while f"{_PREFIXES[kind]}{number}" in taken:
        number += 1
    return f"{_PREFIXES[kind]}{number}"


def change_harness(harness: Harness, /, **values: object) -> Harness:
    """Change fields of the harness itself, such as name, number, revisions and notes."""
    return rebuilt(harness, values)


def change_drawing(harness: Harness, /, **values: object) -> Harness:
    """Change the drawing options."""
    return harness.model_copy(update={"drawing": rebuilt(harness.drawing, values)})


def disable_check(harness: Harness, code: str, reason: str) -> Harness:
    """Disable the warnings of a rule; a reason is required."""
    if not reason.strip():
        raise DataError("write why the rule is turned off")
    kept = enable_check(harness, code).disabled_checks
    item = DisabledCheck(code=code, reason=reason.strip())
    return harness.model_copy(update={"disabled_checks": (*kept, item)})


def enable_check(harness: Harness, code: str) -> Harness:
    """Enable a rule again."""
    kept = tuple(item for item in harness.disabled_checks if item.code != code)
    return harness.model_copy(update={"disabled_checks": kept})


def change_slack(harness: Harness, /, **values: object) -> Harness:
    """Change the length allowance that is added to every conductor."""
    return harness.model_copy(update={"slack": rebuilt(harness.slack, values)})


def add(harness: Harness, item: Item, position: int | None = None) -> Harness:
    """Add an object at the end or at a position."""
    kind = next(kind for kind, class_ in _CLASSES.items() if isinstance(item, class_))
    _check_free(harness, kind, id_of(kind, item))
    present = items(harness, kind)
    at = len(present) if position is None else position
    return replace_all(harness, kind, (*present[:at], item, *present[at:]))


def change(harness: Harness, kind: Kind, name: str, /, **values: object) -> Harness:
    """Change fields of an object; invalid values raise DataError."""
    if id_field(kind) in values:
        raise DataError("use rename to change an identifier")
    old = get(harness, kind, name)
    return replace_all(
        harness,
        kind,
        tuple(rebuilt(item, values) if item is old else item for item in items(harness, kind)),
    )


def rename(harness: Harness, kind: Kind, old: str, new: str) -> Harness:
    """Change an identifier and all references to it."""
    item = get(harness, kind, old)
    if new == old:
        return harness
    _check_free(harness, kind, new)
    renamed = rebuilt(item, {id_field(kind): new})
    present = tuple(renamed if other is item else other for other in items(harness, kind))
    result = replace_all(harness, kind, present)
    for other in KINDS:
        found = items(result, other)
        updated = tuple(_with_reference(item, kind, old, new) for item in found)
        if any(first is not second for first, second in zip(found, updated, strict=True)):
            result = replace_all(result, other, updated)
    return result


def dependents(harness: Harness, kind: Kind, name: str) -> tuple[tuple[Kind, str], ...]:
    """Return all objects that depend on an object directly or indirectly, without the object."""
    users: dict[tuple[Kind, str], list[tuple[Kind, str]]] = defaultdict(list)
    for other in KINDS:
        for item in items(harness, other):
            for target in references(item):
                users[target].append((other, id_of(other, item)))
    lost: dict[tuple[Kind, str], None] = {(kind, name): None}
    queue = deque(lost)
    while queue:
        for user in users[queue.popleft()]:
            if user not in lost:
                lost[user] = None
                queue.append(user)
    return tuple(key for key in lost if key != (kind, name))


def remove(harness: Harness, kind: Kind, name: str) -> Harness:
    """Remove an object and everything that refers to it."""
    get(harness, kind, name)  # raises DataError if the object does not exist
    lost = {(kind, name), *dependents(harness, kind, name)}
    for other in {kind for kind, _ in lost}:
        kept = tuple(
            item for item in items(harness, other) if (other, id_of(other, item)) not in lost
        )
        harness = replace_all(harness, other, kept)
    return harness


def _title(kind: Kind) -> str:
    return "part" if kind == "accessories" else kind.removesuffix("s").replace("_", " ")


def _taken(harness: Harness, kind: Kind) -> set[str]:
    kinds = next((group for group in _TOGETHER if kind in group), (kind,))
    return {id_of(other, item) for other in kinds for item in items(harness, other)}


def _check_free(harness: Harness, kind: Kind, name: str) -> None:
    if not name.strip():
        raise DataError(f"a {_title(kind)} needs a name")
    if name in _taken(harness, kind):
        raise DataError(f"{name} is already used")


def replace_all(harness: Harness, kind: Kind, present: tuple[Any, ...]) -> Harness:
    """Replace all objects of one kind without validation."""
    return harness.model_copy(update={kind: present})


def rebuilt[T: StrictModel](item: T, values: Mapping[str, Any]) -> T:
    """Return a validated copy; ``model_copy`` does not validate."""
    try:
        return type(item)(**{**dict(item), **values})
    except ValidationError as exc:
        raise DataError(describe_errors(exc)) from exc


def references(item: StrictModel) -> Iterator[tuple[Kind, str]]:
    """Yield the kind and id of every object that an object refers to."""
    for field, value in item:
        if isinstance(value, StrictModel):
            yield from references(value)
        elif kind := _REFERENCES.get((type(item), field)):
            yield kind, value


def _with_reference[T: StrictModel](item: T, kind: Kind, old: str, new: str) -> T:
    changes: dict[str, Any] = {}
    for field, value in item:
        if isinstance(value, StrictModel):
            nested = _with_reference(value, kind, old, new)
            if nested is not value:
                changes[field] = nested
        elif value == old and _REFERENCES.get((type(item), field)) == kind:
            changes[field] = new
    return item.model_copy(update=changes) if changes else item
