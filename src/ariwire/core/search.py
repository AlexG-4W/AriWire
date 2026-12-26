"""Full-text search for objects of a harness."""

import re
from collections.abc import Iterator

from ariwire.core.drawing import Owner
from ariwire.core.edit import KINDS, id_of, items
from ariwire.core.index import HarnessIndex, label_of
from ariwire.core.model import Harness


def find(harness: Harness, text: str) -> list[Owner]:
    """Return all objects that contain the text, exact ids first; case is ignored."""
    wanted = text.strip().casefold()
    if not wanted:
        return []
    found: dict[Owner, int] = {}
    for owner, texts in _texts(harness):
        folded = [item.casefold() for item in texts if item]
        if wanted in folded:
            rank = 0
        elif any(item.startswith(wanted) for item in folded):
            rank = 1
        elif any(wanted in item for item in folded):
            rank = 2
        else:
            continue
        found[owner] = min(rank, found.get(owner, rank))
    return sorted(found, key=lambda owner: found[owner])


def natural_key(text: str) -> tuple[tuple[int, int, str], ...]:
    """Return a sort key for natural order, which puts X1.2 before X1.10."""
    parts = re.findall(r"\d{1,18}|\D+|\d+", text.casefold())
    return tuple((0, int(part), "") if part.isdecimal() else (1, 0, part) for part in parts)


def owner_of(harness: Harness, where: str) -> Owner:
    """Return the object that an issue names in ``where``, or an empty owner for the harness.

    ``where`` is an id, a pin such as X1.3 or a conductor such as W1:2.
    """
    conductor = next(
        (item for item in harness.connections if label_of(item.conductor) == where), None
    )
    if conductor is not None:
        return ("connections", conductor.id)
    for kind in KINDS:
        if any(id_of(kind, item) == where for item in items(harness, kind)):
            return (kind, where)
    for connector in harness.connectors:
        if where.startswith(f"{connector.id}."):
            return ("connectors", connector.id, where.removeprefix(f"{connector.id}."))
    return ()


def _texts(harness: Harness) -> Iterator[tuple[Owner, tuple[str, ...]]]:
    known = {item.part_number for item in harness.connector_types}
    for kind in KINDS:
        if kind.endswith("_types"):
            continue  # types are found through the objects that use them
        for item in items(harness, kind):
            fields = ("label", "type", "part_number", "description")
            texts = tuple(getattr(item, field, "") for field in fields)
            yield (kind, id_of(kind, item)), (id_of(kind, item), *texts)
    index = HarnessIndex(harness)
    for connector in harness.connectors:
        if connector.type not in known:
            continue
        for signal in index.pinout(connector):
            owner = ("connectors", connector.id, signal.pin)
            yield owner, (signal.name, signal.description, f"{connector.id}.{signal.pin}")
