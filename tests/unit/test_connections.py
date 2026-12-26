"""Connections are written as rows of a table."""

import pytest

from ariwire.core.base import DataError
from ariwire.core.connections import end_of, free_conductors, write_connections
from ariwire.core.edit import get
from ariwire.core.model import CoreRef, FreeEnd, Harness, PinRef, ShieldRef, SpliceRef, WireRef
from ariwire.core.validation import has_errors, validate


def test_cells_of_a_row_are_changed(branched: Harness) -> None:
    changed, new = write_connections(
        branched,
        {
            "C6": {"end": "x3.2", "color": "BU", "area_mm2": "AWG 18", "extra_length_mm": "2 cm"},
            "C1": {"start": "free (N1)"},
        },
    )
    assert new == ()
    item = get(changed, "connections", "C6")
    assert item.end == PinRef(connector="X3", pin="2")
    assert item.extra_length_mm == 20
    wire = get(changed, "wires", "L3")
    assert (wire.color, wire.area_mm2) == ("BU", 0.823)
    assert get(changed, "connections", "C1").start == FreeEnd(node="N1")


def test_two_rows_exchange_their_conductors(branched: Harness) -> None:
    changed, _ = write_connections(
        branched, {"C1": {"conductor": "W1:2"}, "C2": {"conductor": "W1:1"}}
    )
    assert get(changed, "connections", "C1").conductor == CoreRef(cable="W1", core="2")
    assert get(changed, "connections", "C2").conductor == CoreRef(cable="W1", core="1")
    assert not has_errors(validate(changed))


def test_new_rows_make_connections_and_wires(branched: Harness) -> None:
    rows = [
        {"start": "X1.1", "end": "X2.1"},
        {"start": "X1.4", "end": "SP1", "conductor": "DOOR", "color": "RD", "area_mm2": "0,5"},
        {"start": "X1.6", "end": "X2.6", "conductor": "W1:4", "color": "", "area_mm2": ""},
    ]
    changed, new = write_connections(branched, {}, rows)
    first, second, third = (get(changed, "connections", name) for name in new)
    assert first.conductor == WireRef(wire="L5")
    assert second.conductor == WireRef(wire="DOOR")
    assert second.end == SpliceRef(splice="SP1")
    assert get(changed, "wires", "DOOR").area_mm2 == 0.5
    assert third.conductor == CoreRef(cable="W1", core="4")
    assert not has_errors(validate(changed))


@pytest.mark.parametrize(
    ("changes", "new", "message"),
    [
        ({"C1": {"end": "X9.1"}}, [], r"there is no contact X9\.1"),
        ({"C1": {"end": ""}}, [], "contact: nothing is chosen"),
        ({"C1": {"end": "X1.2"}}, [], "C1: both ends are the same"),
        ({"C1": {"conductor": "L3"}}, [], "L3 would be used by C1 and C6"),
        ({"C1": {"conductor": "L99"}}, [], "there is no conductor L99"),
        ({"C1": {"color": "RD"}}, [], "belong to the type of the cable"),
        ({"C6": {"area_mm2": "thick"}}, [], "not a positive number"),
        ({}, [{"start": "X1.1"}], "contact: nothing is chosen"),
        ({}, [{"start": "X1.1", "end": "X1.1"}], "both ends are the same"),
        ({}, [{"start": "X1.1", "end": "X2.1", "conductor": "W1:9"}], "no conductor W1:9"),
        ({}, [{"start": "X1.1", "end": "X2.1", "conductor": "L1"}], "L1 would be used by"),
    ],
)
def test_wrong_rows_are_explained(
    branched: Harness, changes: dict[str, dict[str, str]], new: list[dict[str, str]], message: str
) -> None:
    with pytest.raises(DataError, match=message):
        write_connections(branched, changes, new)


def test_next_free_conductor_of_every_cable(branched: Harness) -> None:
    found = free_conductors(branched)
    assert found == {
        "W1": ("W1:4", CoreRef(cable="W1", core="4")),
        "W1:shield": ("W1:shield", ShieldRef(shield="W1")),
    }
    full, _ = write_connections(
        branched,
        {},
        [
            {"start": "X1.1", "end": "X2.1", "conductor": "W1:4"},
            {"start": "X1.4", "end": "X2.4", "conductor": "W1:shield"},
        ],
    )
    assert free_conductors(full) == {"W1": ("W1", None), "W1:shield": ("W1:shield", None)}


def test_places_on_the_drawing_are_ends() -> None:
    assert end_of(("connectors", "X1", "2")) == PinRef(connector="X1", pin="2")
    assert end_of(("splices", "SP1")) == SpliceRef(splice="SP1")
    assert end_of(("nodes", "N1")) == FreeEnd(node="N1")
    assert end_of(("connectors", "X1")) is None
    assert end_of(()) is None


def test_look_of_a_core_is_compared_with_its_cable(branched: Harness) -> None:
    moved = {"conductor": "W1:2", "color": "WH", "area_mm2": "0.5"}
    changed, _ = write_connections(branched, {"C1": moved, "C2": {"conductor": "W1:1"}})
    assert get(changed, "connections", "C1").conductor == CoreRef(cable="W1", core="2")
    with pytest.raises(DataError, match="belong to the type of the cable"):
        write_connections(branched, {"C1": {**moved, "color": "PK"}, "C2": {"conductor": "W1:1"}})


def test_blank_wire_goes_when_its_row_gets_a_core(branched: Harness) -> None:
    ends = {"start": "X1.4", "end": "X2.4"}
    harness, (name,) = write_connections(branched, {}, [ends])
    made = harness.connections[-1].conductor
    assert made == WireRef(wire="L5")
    cored, _ = write_connections(harness, {name: {"conductor": "W1:4"}})
    assert "L5" not in {wire.id for wire in cored.wires}, "nobody has asked for it"
    painted, _ = write_connections(harness, {name: {"color": "RD"}})
    cored, _ = write_connections(painted, {name: {"conductor": "W1:4"}})
    assert "L5" in {wire.id for wire in cored.wires}, "it has a colour, so it is wanted"
