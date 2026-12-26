"""Comparison of two revisions of a harness."""

from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from ariwire.core.compare import differences
from ariwire.core.cutting import cut_length_mm
from ariwire.core.drawing import Owner
from ariwire.core.edit import Kind, id_of, items
from ariwire.core.index import HarnessIndex, label_of
from ariwire.core.model import (
    Accessory,
    CableRef,
    Connection,
    Connector,
    ConnectorRef,
    EndPoint,
    ExtraPlace,
    Harness,
    PartPlace,
    PinRef,
    Segment,
    SegmentRef,
    SpliceRef,
)
from ariwire.core.parts import CableType, ConnectorType
from ariwire.core.tables import end_name
from ariwire.core.topology import NoRouteError
from ariwire.core.units import number_text


class Action(StrEnum):
    """What happened to an object."""

    ADDED = "added"
    REMOVED = "removed"
    CHANGED = "changed"


@dataclass(frozen=True, slots=True)
class Detail:
    """One changed value; both are display texts."""

    field: str
    old: str
    new: str

    def __str__(self) -> str:
        if not self.field:  # a complete sentence about a type
            return self.new
        return f"{self.field}: {self.old or 'nothing'} → {self.new or 'nothing'}"


@dataclass(frozen=True, slots=True)
class Change:
    """One object that differs; ``kind`` is a word such as "connector" or "harness"."""

    action: Action
    kind: str
    name: str
    details: tuple[Detail, ...] = ()
    owner: Owner = ()  # the object in the harness

    def __str__(self) -> str:
        text = f"{self.action} {self.kind} {self.name}".rstrip()
        return f"{text}: {'; '.join(map(str, self.details))}" if self.details else text


Values = Mapping[str, str]
HEAD = {
    "name": "name",
    "number": "number",
    "revision": "revision",
    "description": "description",
    "customer": "customer",
    "author": "author",
    "checked_by": "checked by",
    "date": "date",
    "label_template": "text of the labels",
}
WORDS: dict[Kind, str] = {
    "connector_types": "connector type",
    "cable_types": "cable type",
    "nodes": "node",
    "segments": "segment",
    "connectors": "connector",
    "splices": "splice",
    "cables": "cable",
    "wires": "wire",
    "connections": "connection",
    "accessories": "part",
}
# Output order: connected objects first, catalogue types last.
ORDER: tuple[Kind, ...] = (
    *("connectors", "connections", "splices", "cables", "wires", "segments", "nodes"),
    *("accessories", "connector_types", "cable_types"),
)


def diff(old: Harness, new: Harness) -> list[Change]:
    """Return all differences; the order of objects in the files is ignored."""
    changes = []
    if head := _details(_head(old), _head(new)):
        changes.append(Change(Action.CHANGED, "harness", "", head))
    before, after = _Side(old), _Side(new)
    for kind in ORDER:
        word = WORDS[kind]
        match = _match_connections if kind == "connections" else _match
        pairs, removed, added = match(kind, items(old, kind), items(new, kind))
        for first, second in pairs:
            if found := _compared(kind, before, first, after, second):
                name = id_of(kind, second)
                changes.append(Change(Action.CHANGED, word, name, found, (kind, name)))
        for item in removed:
            about = before.about(kind, item)
            changes.append(Change(Action.REMOVED, word, id_of(kind, item), about))
        for item in added:
            name = id_of(kind, item)
            about = after.about(kind, item, is_new=True)
            changes.append(Change(Action.ADDED, word, name, about, (kind, name)))
    return changes


Items = Sequence[Any]
Matched = tuple[list[tuple[Any, Any]], list[Any], list[Any]]  # pairs, removed, added


def _match(kind: Kind, old: Items, new: Items) -> Matched:
    """Match objects by id; duplicate ids are matched pairwise."""
    return _match_by(lambda item: id_of(kind, item), old, new)


def _match_connections(kind: Kind, old: Items, new: Items) -> Matched:
    """Match connections by their ends and conductor; ids are used only for the rest.

    The same id with different ends and a different conductor is treated as another connection.
    """
    whole, old, new = _match_by(lambda item: (item.id, _essence(item)), old, new)
    moved, old, new = _match_by(_essence, old, new)
    named, removed, added = _match(kind, old, new)
    pairs = [*whole, *moved]
    for first, second in named:
        if first.conductor == second.conductor or _ends(first) & _ends(second):
            pairs.append((first, second))
        else:
            removed.append(first)
            added.append(second)
    order = {id(item): place for place, item in enumerate(new)}
    pairs.sort(key=lambda pair: order.get(id(pair[1]), -1))
    return pairs, removed, added


def _match_by(key: Callable[[Any], Hashable], old: Items, new: Items) -> Matched:
    waiting: dict[Hashable, list[Any]] = {}
    for item in new:
        waiting.setdefault(key(item), []).append(item)
    pairs, removed = [], []
    for item in old:
        if found := waiting.get(key(item)):
            pairs.append((item, found.pop(0)))
        else:
            removed.append(item)
    left = {id(item) for found in waiting.values() for item in found}
    return pairs, removed, [item for item in new if id(item) in left]


def _ends(item: Connection) -> frozenset[EndPoint]:
    return frozenset((item.start, item.end))


def _essence(item: Connection) -> Hashable:
    return _ends(item), item.conductor


def _compared(
    kind: Kind, before: "_Side", old: Any, after: "_Side", new: Any
) -> tuple[Detail, ...]:
    if isinstance(old, ConnectorType | CableType):
        return tuple(Detail("", "", text) for text in differences(old, new))
    return _details(before.values(kind, old), after.values(kind, new))


def _details(old: Values, new: Values) -> tuple[Detail, ...]:
    fields = dict.fromkeys((*old, *new))
    return tuple(
        Detail(field, old.get(field, ""), new.get(field, ""))
        for field in fields
        if old.get(field, "") != new.get(field, "")
    )


def _head(harness: Harness) -> Values:
    values = {word: str(getattr(harness, field) or "") for field, word in HEAD.items()}
    values["notes"] = " / ".join(harness.notes)
    values["extra for every wire, mm"] = number_text(harness.slack.extra_mm)
    values["extra for every wire, %"] = number_text(harness.slack.percent)
    places = {
        ExtraPlace.CONNECTOR: "at the connector",
        ExtraPlace.SPLICE: "at the splice",
        ExtraPlace.BOTH: "one half at each end",
    }
    values["extra length of a connection is needed"] = places[harness.slack.extra_length_place]
    off = sorted(f"{item.code} ({item.reason.strip()})" for item in harness.disabled_checks)
    values["rules that are off"] = ", ".join(off)
    return values


class _Side:
    """Describes the objects of one harness, which may be incomplete."""

    def __init__(self, harness: Harness) -> None:
        self.harness = harness
        self.index = HarnessIndex(harness)

    def about(self, kind: Kind, item: Any, *, is_new: bool = False) -> tuple[Detail, ...]:
        """Describe an added or removed connection, because its id alone is not informative."""
        if kind != "connections":
            return ()
        values = self.values(kind, item)
        return tuple(
            Detail(field, "" if is_new else text, text if is_new else "")
            for field, text in values.items()
            if text and field in {"ends", "conductor"}
        )

    def values(self, kind: Kind, item: Any) -> Values:
        describe: dict[Kind, Callable[[Any], Values]] = {
            "connectors": self._connector,
            "connections": self._connection,
            "segments": self._segment,
            "accessories": self._accessory,
        }
        return describe.get(kind, _plain)(item)

    def _accessory(self, item: Accessory) -> Values:
        # Segments and cables may have the same id, so the kind is included.
        return {**_plain(item), "place": place_word(item.target)}

    def _connector(self, item: Connector) -> Values:
        values = {"type": item.type, "label": item.label, "node": item.node}
        known = item.type in self.index.connector_types
        for signal in self.index.pinout(item) if known else item.signals:
            values[f"pin {signal.pin}"] = signal.name
            values[f"role of pin {signal.pin}"] = signal.role or ""
            values[f"description of pin {signal.pin}"] = signal.description
        return values

    def _connection(self, item: Connection) -> Values:
        ends = sorted((end_name(item.start), end_name(item.end)))
        try:
            length = cut_length_mm(self.index, item)
        except (KeyError, NoRouteError):
            length = None
        extra = number_text(item.extra_length_mm)
        unknown = f"? + {extra}" if item.extra_length_mm else "?"
        return {
            "ends": " – ".join(ends),
            "conductor": label_of(item.conductor),
            "cut length, mm": unknown if length is None else number_text(length),
        }

    def _segment(self, item: Segment) -> Values:
        return {
            "nodes": " – ".join(sorted((item.start, item.end))),
            "length, mm": "?" if item.length_mm is None else number_text(item.length_mm),
        }


def _plain(item: Any) -> Values:
    hidden = {"id", "position"}
    return {
        name.replace("_mm2", ", mm²").replace("_mm", ", mm").replace("_", " "): _text(value)
        for name, value in item
        if name not in hidden
    }


def place_word(target: PartPlace | None) -> str:
    """Return the kind of the object that an accessory belongs to."""
    match target:
        case PinRef():
            return "pin"
        case ConnectorRef():
            return "connector"
        case SegmentRef():
            return "segment"
        case SpliceRef():
            return "splice"
        case CableRef():
            return "cable"
    return ""


def _text(value: object) -> str:
    match value:
        case None:
            return ""
        case float():
            return number_text(value)
        case PinRef():
            return end_name(value)
        case str() | int():
            return str(value)
    names = [str(part) for _, part in value] if isinstance(value, Iterable) else [str(value)]
    return ".".join(names)
