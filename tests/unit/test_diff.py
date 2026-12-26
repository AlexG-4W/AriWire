"""Two revisions are compared by meaning, not by the order in the file."""

from random import Random

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tests.strategies import harnesses

from ariwire.core import assemble, edit
from ariwire.core.diff import diff
from ariwire.core.model import CableRef, CoreRef, ExtraPlace, Harness, PinRef, PinSignal, Position
from ariwire.core.parts import PinRole
from ariwire.core.pinout import change_pins


def lines(old: Harness, new: Harness) -> list[str]:
    return [str(change) for change in diff(old, new)]


def test_same_harness_has_no_differences(branched: Harness) -> None:
    assert diff(branched, branched) == []


@given(harnesses(), st.integers(0, 1000))
def test_order_does_not_matter(harness: Harness, seed: int) -> None:
    source = Random(seed)  # noqa: S311 (not for security)
    shuffled = harness
    for kind in edit.KINDS:
        found = list(edit.items(harness, kind))
        source.shuffle(found)
        shuffled = edit.replace_all(shuffled, kind, tuple(found))
    assert diff(harness, shuffled) == []


def test_turned_wire_and_another_number_are_the_same(branched: Harness) -> None:
    first = branched.connections[0]
    turned = edit.change(branched, "connections", "C1", start=first.end, end=first.start)
    assert diff(branched, turned) == []
    assert diff(branched, edit.rename(branched, "connections", "C1", "C77")) == []


def test_place_and_look_of_the_drawing_do_not_count(branched: Harness) -> None:
    other = assemble.set_positions(branched, {"X1": Position(column=1, y=5)})
    assert diff(branched, edit.change_drawing(other, look=2, language="ru")) == []


def test_signals_labels_and_head(branched: Harness) -> None:
    new = change_pins(branched, "X1", {"3": {"name": "DATA", "description": "slow"}})
    new = edit.change(new, "connectors", "X2", label="Main board")
    new = edit.change_harness(new, revision="B", notes=("One", "Two"))
    assert lines(branched, new) == [
        "changed harness: revision: A → B; notes: nothing → One / Two",
        "changed connector X1: pin 3: TXD → DATA; description of pin 3: nothing → slow",
        "changed connector X2: label: Плата → Main board",
    ]


def test_wire_is_moved_added_and_removed(branched: Harness) -> None:
    new = edit.change(branched, "connections", "C1", end=PinRef(connector="X2", pin="4"))
    new = assemble.discard(new, "connections", "C6")
    ends = PinRef(connector="X1", pin="1"), PinRef(connector="X2", pin="1")
    new, name = assemble.connect(new, *ends, CoreRef(cable="W1", core="4"))
    assert name == "C6", "the number is free again, but this is another wire"
    assert lines(branched, new) == [
        "changed connection C1: ends: X1.2 – X2.3 → X1.2 – X2.4",
        "removed connection C6: ends: X1.9 – X3.1 → nothing; conductor: L3 → nothing",
        "added connection C6: ends: nothing → X1.1 – X2.1; conductor: nothing → W1:4",
        "removed wire L3",
    ]
    fewer = assemble.discard(branched, "connections", "C6")
    gone = "removed connection C6: ends: X1.9 – X3.1 → nothing; conductor: L3 → nothing"
    assert lines(branched, fewer) == [gone, "removed wire L3"]
    assert lines(fewer, branched)[0].startswith("added connection C6: ends: nothing → X1.9")


def test_length_of_a_segment_changes_its_wires(branched: Harness) -> None:
    new = edit.change(branched, "segments", "S3", length_mm=200.0)
    assert lines(branched, new) == [
        "changed connection C5: cut length, mm: 120 → 200",
        "changed connection C6: cut length, mm: 450 → 530",
        "changed segment S3: length, mm: 120 → 200",
    ]
    slack = edit.change_slack(branched, extra_mm=10.0)
    assert "changed harness: extra for every wire, mm: 0 → 10" in lines(branched, slack)
    place = edit.change_slack(branched, extra_length_place=ExtraPlace.SPLICE)
    text = (
        "changed harness: extra length of a connection is needed: at the connector → at the splice"
    )
    assert lines(branched, place) == [text]
    assert "changed connection C7: cut length, mm: 40 → 50" in lines(branched, slack)


def test_type_that_was_updated(branched: Harness) -> None:
    pins = branched.connector_types[0].pins[:-1]
    new = edit.change(branched, "connector_types", "DSUB-9", pins=pins)
    assert "changed connector type DSUB-9: pin 9 is gone" in lines(branched, new)


def test_wire_and_parts(branched: Harness) -> None:
    new = edit.change(branched, "wires", "L3", color="BU", area_mm2=1.0)
    new, _ = assemble.add_accessory(new, ("connectors", "X1", "3"))
    assert lines(branched, new) == [
        "changed wire L3: color: RD → BU; area, mm²: 0.75 → 1",
        "added part P1",
    ]


def test_place_of_a_part_and_a_diameter(branched: Harness) -> None:
    old = edit.rename(branched, "cables", "W1", "S1")
    old, part = assemble.add_accessory(old, ("segments", "S1"))
    new = edit.change(old, "accessories", part, target=CableRef(cable="S1"))
    assert lines(old, new) == ["changed part P1: place: segment → cable"]
    new = edit.change(old, "wires", "L3", outer_diameter_mm=2.1)
    assert lines(old, new) == ["changed wire L3: outer diameter, mm: nothing → 2.1"]


@pytest.mark.parametrize("field", ["connector_types", "cables", "segments", "nodes"])
def test_unfinished_harness_can_be_compared(branched: Harness, field: str) -> None:
    broken = branched.model_copy(update={field: ()})
    assert diff(branched, broken)
    assert diff(broken, branched)


@given(harnesses(), harnesses())
def test_the_way_back_has_the_same_objects(first: Harness, second: Harness) -> None:
    there = {(change.kind, change.name) for change in diff(first, second)}
    back = {(change.kind, change.name) for change in diff(second, first)}
    kinds = {kind for kind, _ in there} - {"connection"}
    assert {item for item in there if item[0] in kinds} == {
        item for item in back if item[0] in kinds
    }


# --- renumbered and changed objects --------------------------------------------------------


def renumbered(harness: Harness, numbers: dict[str, str]) -> Harness:
    changed = tuple(
        item.model_copy(update={"id": numbers.get(item.id, item.id)})
        for item in harness.connections
    )
    return harness.model_copy(update={"connections": changed})


def test_numbers_may_move_or_be_exchanged(branched: Harness) -> None:
    assert diff(branched, renumbered(branched, {"C1": "C2", "C2": "C1"})) == []
    fewer = assemble.discard(branched, "connections", "C1")
    moved = renumbered(fewer, {f"C{number}": f"C{number - 1}" for number in range(2, 8)})
    assert lines(branched, moved) == [
        "removed connection C1: ends: X1.2 – X2.3 → nothing; conductor: W1:1 → nothing"
    ]


def test_renumbered_and_turned_wire_is_the_same(branched: Harness) -> None:
    first = branched.connections[0]
    turned = edit.change(branched, "connections", "C1", start=first.end, end=first.start)
    assert diff(branched, renumbered(turned, {"C1": "C9"})) == []


def test_renumbered_wire_is_still_compared(branched: Harness) -> None:
    longer = edit.change(branched, "connections", "C1", extra_length_mm=20.0)
    assert lines(branched, renumbered(longer, {"C1": "C9"})) == [
        "changed connection C9: cut length, mm: 550 → 570"
    ]


def test_other_conductor_between_the_same_contacts_is_a_change(branched: Harness) -> None:
    core = CoreRef(cable="W1", core="4")
    changed = edit.change(branched, "connections", "C1", conductor=core)
    assert "changed connection C1: conductor: W1:1 → W1:4" in lines(branched, changed)
    assert len(diff(branched, renumbered(changed, {"C1": "C9"}))) == 2, "one gone, one new"


def test_connector_at_another_node(branched: Harness) -> None:
    found = lines(branched, assemble.move_to_node(branched, "X3", "N1"))
    assert found[0] == "changed connector X3: node: N4 → N1"


def test_repeated_names_are_not_swallowed(branched: Harness) -> None:
    twin = branched.connectors[0].model_copy(update={"label": "Twin"})
    double = branched.model_copy(update={"connectors": (*branched.connectors, twin)})
    assert lines(branched, double) == ["added connector X1"]
    assert lines(double, branched) == ["removed connector X1"]
    other = PinRef(connector="X2", pin="9")
    wire = branched.connections[0].model_copy(update={"end": other})
    double = branched.model_copy(update={"connections": (*branched.connections, wire)})
    assert len(diff(branched, double)) == 1


def test_extra_length_is_seen_without_the_length_of_a_segment(branched: Harness) -> None:
    unknown = edit.change(branched, "segments", "S1", length_mm=None)
    longer = edit.change(unknown, "connections", "C1", extra_length_mm=500.0)
    assert lines(unknown, longer) == ["changed connection C1: cut length, mm: ? → ? + 500"]


def test_rules_that_are_turned_off_are_compared(branched: Harness) -> None:
    quiet = edit.disable_check(branched, "signal-names", "two makers")
    assert lines(branched, quiet) == [
        "changed harness: rules that are off: nothing → signal-names (two makers)"
    ]


def test_name_role_and_description_of_a_contact_are_not_mixed(branched: Harness) -> None:
    def signal(**values: object) -> Harness:
        found = PinSignal.model_validate({"pin": "2", "name": "", **values})
        return edit.change(branched, "connectors", "X1", signals=(found,))

    moved = lines(signal(name="GND"), signal(description="GND"))
    assert moved == [
        "changed connector X1: pin 2: GND → nothing; description of pin 2: nothing → GND"
    ], "the cut list and the drawing show only the name"
    assert lines(signal(name="A (in)"), signal(name="A", role=PinRole.IN)) == [
        "changed connector X1: pin 2: A (in) → A; role of pin 2: nothing → in"
    ]
