"""Building a harness step by step."""

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tests.strategies import harnesses

from ariwire.core import assemble, edit
from ariwire.core.base import DataError
from ariwire.core.model import (
    Connection,
    CoreRef,
    FreeEnd,
    Harness,
    PinRef,
    ShieldRef,
    SpliceRef,
    Wire,
)
from ariwire.core.parts import CableType, ConnectorType, Core, Pin
from ariwire.core.validation import Severity, validate

PLUG = ConnectorType(
    part_number="TEST-3", pins=tuple(Pin(number=number) for number in ("1", "2", "3"))
)
CABLE = CableType(part_number="TEST-2X1", shielded=True, cores=(Core(id="a"), Core(id="b")))


def pin(connector: str, number: str) -> PinRef:
    return PinRef(connector=connector, pin=number)


def errors(harness: Harness) -> list[str]:
    return [item.message for item in validate(harness) if item.severity is Severity.ERROR]


@pytest.fixture
def pair() -> Harness:
    """Two connectors that are not joined yet."""
    harness, first = assemble.add_connector(Harness(name="Test"), PLUG)
    harness, second = assemble.add_connector(harness, PLUG, label="Other")
    assert (first, second) == ("X1", "X2")
    return harness


def test_new_connectors_can_be_joined_at_once(pair: Harness) -> None:
    assert [item.part_number for item in pair.connector_types] == ["TEST-3"]
    assert [item.id for item in pair.nodes] == ["N1", "N2"]
    assert [(item.start, item.end, item.length_mm) for item in pair.segments] == [
        ("N1", "N2", None)
    ]
    harness, name = assemble.connect(pair, pin("X1", "1"), pin("X2", "3"))
    assert name == "C1"
    assert errors(harness) == []


def test_type_in_the_project_wins(pair: Harness) -> None:
    other = PLUG.model_copy(update={"description": "Changed in the library"})
    harness, _ = assemble.add_connector(pair, other)
    assert harness.connector_types == (PLUG,)


def test_new_wire_looks_like_the_pattern(pair: Harness) -> None:
    pattern = Wire(id="any", color="RD", area_mm2=0.5)
    harness, _ = assemble.connect(pair, pin("X1", "1"), pin("X2", "1"), wire=pattern)
    assert harness.wires == (Wire(id="L1", color="RD", area_mm2=0.5),)


def test_cores_are_taken_in_order_until_they_end(pair: Harness) -> None:
    harness, cable = assemble.add_cable(pair, CABLE)
    pairs = [(pin("X1", number), pin("X2", number)) for number in ("1", "2")]
    harness, names = assemble.connect_range(harness, pairs, cable=cable)
    assert names == ("C1", "C2")
    assert [item.conductor for item in harness.connections] == [
        CoreRef(cable="W1", core="a"),
        CoreRef(cable="W1", core="b"),
    ]
    assert errors(harness) == []
    with pytest.raises(DataError, match="all cores of W1 are used"):
        assemble.connect_range(harness, [(pin("X1", "3"), pin("X2", "3"))], cable=cable)


def test_used_conductor_is_refused(pair: Harness) -> None:
    harness, cable = assemble.add_cable(pair, CABLE)
    core = CoreRef(cable=cable, core="a")
    harness, _ = assemble.connect(harness, pin("X1", "1"), pin("X2", "1"), core)
    with pytest.raises(DataError, match="W1:a is already used by C1"):
        assemble.connect(harness, pin("X1", "2"), pin("X2", "2"), core)
    with pytest.raises(DataError, match="cannot be joined to itself"):
        assemble.connect(harness, pin("X1", "2"), pin("X1", "2"))


def test_row_of_contacts(pair: Harness) -> None:
    assert assemble.row_of_pins(pair, "X1", "2", 2) == [pin("X1", "2"), pin("X1", "3")]
    with pytest.raises(DataError, match="only 2 contacts from 2"):
        assemble.row_of_pins(pair, "X1", "2", 3)
    with pytest.raises(DataError, match=r"no pin X1\.9"):
        assemble.row_of_pins(pair, "X1", "9", 1)


def test_ends_and_conductors_have_names(shielded: Harness) -> None:
    ends = assemble.all_ends(shielded)
    assert ends["X1.1"] == pin("X1", "1")
    assert FreeEnd(node=shielded.nodes[0].id) in ends.values()
    conductors = assemble.all_conductors(shielded)
    assert ShieldRef(shield="W1") in conductors.values()
    assert assemble.pick(ends, " x1.1 ", "end") == pin("X1", "1")
    with pytest.raises(DataError, match=r"there is no end X1\.77"):
        assemble.pick(ends, "X1.77", "end")
    with pytest.raises(DataError, match="end: nothing is chosen"):
        assemble.pick(ends, "", "end")


def test_free_contacts(branched: Harness) -> None:
    assert assemble.free_pins(branched, "X3") == []
    assert "1" in assemble.free_pins(branched, "X1")


# --- removing ------------------------------------------------------------------------------


def test_connector_is_added_and_taken_away_without_a_trace(pair: Harness) -> None:
    harness, name = assemble.add_connector(pair, PLUG)
    harness, _ = assemble.connect(harness, pin("X1", "1"), pin(name, "1"))
    assert assemble.losses(harness, "connectors", name) == (
        ("connections", "C1"),
        ("wires", "L1"),
        ("nodes", "N3"),
        ("segments", "S2"),
    )
    assert assemble.discard(harness, "connectors", name) == pair


def test_measured_segment_and_named_node_stay(pair: Harness) -> None:
    measured = edit.change(pair, "segments", "S1", length_mm=100.0)
    assert assemble.losses(measured, "connectors", "X2") == ()
    named = edit.change(pair, "nodes", "N2", label="Door")
    assert assemble.losses(named, "connectors", "X2") == ()


def test_wire_goes_with_its_connection_but_a_cable_stays(branched: Harness) -> None:
    assert assemble.losses(branched, "connections", "C6") == (("wires", "L3"),)
    assert assemble.losses(branched, "connections", "C1") == ()


def test_unused_objects_of_others_are_not_touched(pair: Harness) -> None:
    harness, wire = assemble.add_wire(pair, "BU")
    harness, name = assemble.connect(harness, pin("X1", "1"), pin("X2", "1"))
    left = assemble.discard(harness, "connections", name)
    assert [item.id for item in left.wires] == [wire]


@pytest.mark.parametrize("name", ["X1", "SP1", "W1", "L1"])
def test_copy_stands_next_to_the_original(branched: Harness, name: str) -> None:
    kind: edit.Kind = {"X": "connectors", "S": "splices", "W": "cables", "L": "wires"}[name[0]]  # type: ignore[assignment]
    harness, copy = assemble.duplicate(branched, kind, name)
    names = [item.id for item in edit.items(harness, kind)]
    assert names.index(copy) == names.index(name) + 1
    assert errors(harness) == []
    assert assemble.discard(harness, kind, copy) == branched


def test_connection_cannot_be_copied(branched: Harness) -> None:
    with pytest.raises(DataError, match="cannot be copied"):
        assemble.duplicate(branched, "connections", "C1")


@given(harnesses(), st.data())
def test_discard_never_breaks_a_harness(harness: Harness, data: st.DataObject) -> None:
    objects = [
        (kind, edit.id_of(kind, item)) for kind in edit.KINDS for item in edit.items(harness, kind)
    ]
    kind, name = data.draw(st.sampled_from(objects))
    lost = assemble.losses(harness, kind, name)
    left = assemble.discard(harness, kind, name)
    count = sum(len(edit.items(left, other)) for other in edit.KINDS)
    assert count == len(objects) - len(lost) - 1
    allowed = {"no-route"} if kind in {"nodes", "segments"} else set()
    found = {item.code for item in validate(left) if item.severity is Severity.ERROR}
    assert found <= allowed


@given(harnesses())
def test_every_end_is_found_by_its_name(harness: Harness) -> None:
    ends = assemble.all_ends(harness)
    for item in harness.connections:
        for end in (item.start, item.end):
            assert end in ends.values()
    assert all(isinstance(end, PinRef | SpliceRef | FreeEnd) for end in ends.values())


def test_place_of_a_part_stays(pair: Harness) -> None:
    harness, part = assemble.add_accessory(pair, ("segments", "S1"))
    assert assemble.losses(harness, "connectors", "X2") == ()
    left = assemble.discard(harness, "connectors", "X2")
    assert errors(left) == []
    assert [item.id for item in left.accessories] == [part]


def test_wire_of_two_connections_goes_with_the_last_one(branched: Harness) -> None:
    conductor = edit.get(branched, "connections", "C4").conductor
    twin = Connection(id="C99", conductor=conductor, start=pin("X1", "1"), end=pin("X2", "1"))
    harness = edit.add(branched, twin)
    assert assemble.losses(harness, "connections", "C99") == ()
    assert assemble.discard(harness, "connections", "C99") == branched
