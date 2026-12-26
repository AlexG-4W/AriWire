"""Changes of a harness: every kind of object, references, refusals."""

import pytest

from ariwire.core import assemble, edit
from ariwire.core.base import DataError, StrictModel
from ariwire.core.drawing import Owner
from ariwire.core.model import (
    Accessory,
    CableRef,
    Connection,
    Connector,
    CoreRef,
    FreeEnd,
    Harness,
    Node,
    PinRef,
    SegmentRef,
    Splice,
    SpliceRef,
    Wire,
)
from ariwire.core.parts import AccessoryKind
from ariwire.core.validation import has_errors, validate


@pytest.fixture
def full(shielded: Harness) -> Harness:
    """At least one object of every kind."""
    harness = edit.add(shielded, Wire(id="L1", color="RD"))
    harness = edit.add(harness, Splice(id="SP1", node="N2"))
    parts = (
        Accessory(
            id="P1", kind=AccessoryKind.CONDUIT, part_number="T", target=SegmentRef(segment="S1")
        ),
        Accessory(
            id="P2",
            kind=AccessoryKind.SEAL,
            part_number="T",
            target=PinRef(connector="X1", pin="1"),
        ),
    )
    for part in parts:
        harness = edit.add(harness, part)
    return harness


def test_every_class_with_an_id_is_an_editable_kind() -> None:
    lists = {
        name
        for name, value in Harness(name="A")
        if isinstance(value, tuple) and name not in ("revisions", "notes", "disabled_checks")
    }
    assert set(edit.KINDS) == lists


def test_every_reference_is_known() -> None:
    """A new field that holds an id must be added to the table in edit.py."""
    known = {(class_.__name__, field) for class_, field in edit._REFERENCES}
    own = {("PinRef", "pin"), ("CoreRef", "core")}  # belong to a type, not to the harness
    classes: list[type[StrictModel]] = [
        item for item in StrictModel.__subclasses__() if item.__name__.endswith("Ref")
    ]
    classes.append(FreeEnd)
    found = {(item.__name__, field) for item in classes for field in item.model_fields}
    assert found - own <= known


def test_added_object_comes_last_or_at_a_position(minimal: Harness) -> None:
    node = Node(id="N9")
    assert edit.add(minimal, node).nodes[-1] == node
    assert edit.add(minimal, node, 0).nodes[0] == node


@pytest.mark.parametrize(
    ("item", "message"),
    [
        (Node(id="N1"), "N1 is already used"),
        (Connector(id="SP1", type="TEST-2", node="N1"), "SP1 is already used"),
        (Wire(id="W1"), "W1 is already used"),
        (Node(id=" "), "a node needs a name"),
    ],
)
def test_id_must_be_new(full: Harness, item: edit.Item, message: str) -> None:
    with pytest.raises(DataError, match=message):
        edit.add(full, item)


@pytest.mark.parametrize("kind", edit.KINDS)
def test_rename_updates_every_reference(full: Harness, kind: edit.Kind) -> None:
    old = edit.id_of(kind, edit.items(full, kind)[0])
    renamed = edit.rename(full, kind, old, "NEW")
    assert edit.get(renamed, kind, "NEW")
    assert not has_errors(validate(renamed))
    assert [issue.code for issue in validate(renamed)] == [issue.code for issue in validate(full)]
    assert edit.rename(renamed, kind, "NEW", old) == full


def test_rename_changes_only_references_to_this_kind(full: Harness) -> None:
    # A node and a wire may have the same name.
    harness = edit.add(full, Node(id="L1"))
    renamed = edit.rename(harness, "nodes", "L1", "N8")
    assert edit.get(renamed, "wires", "L1")


def test_rename_to_a_used_name_is_refused(full: Harness) -> None:
    with pytest.raises(DataError, match="X2 is already used"):
        edit.rename(full, "connectors", "X1", "X2")
    assert edit.rename(full, "connectors", "X1", "X1") is full


def test_removed_connector_takes_its_connections_and_parts(full: Harness) -> None:
    lost = edit.dependents(full, "connectors", "X1")
    assert set(lost) == {
        ("accessories", "P2"),
        *(("connections", name) for name in ("C1", "C2", "C3", "C4")),
    }
    harness = edit.remove(full, "connectors", "X1")
    assert [item.id for item in harness.connectors] == ["X2"]
    assert harness.connections == ()
    assert [item.id for item in harness.accessories] == ["P1"]


def test_removed_node_takes_a_whole_chain(full: Harness) -> None:
    lost = edit.dependents(full, "nodes", "N1")
    assert {("segments", "S1"), ("connectors", "X1"), ("connections", "C1")} <= set(lost)
    assert ("accessories", "P1") in lost, "the conduit was on the segment"


@pytest.mark.parametrize("kind", edit.KINDS)
def test_nothing_refers_to_a_removed_object(full: Harness, kind: edit.Kind) -> None:
    harness = edit.remove(full, kind, edit.id_of(kind, edit.items(full, kind)[0]))
    assert "unknown-reference" not in {issue.code for issue in validate(harness)}


def test_change_checks_the_values(full: Harness) -> None:
    changed = edit.change(full, "segments", "S1", length_mm=42.0)
    assert edit.get(changed, "segments", "S1").length_mm == 42
    with pytest.raises(DataError, match="length_mm: Input should be greater than 0"):
        edit.change(full, "segments", "S1", length_mm=-1.0)
    with pytest.raises(DataError, match="lenght: Extra inputs"):
        edit.change(full, "segments", "S1", lenght=1.0)
    with pytest.raises(DataError, match="use rename"):
        edit.change(full, "segments", "S1", id="S9")
    with pytest.raises(DataError, match="there is no segment S7"):
        edit.change(full, "segments", "S7", length_mm=1.0)


@pytest.mark.parametrize("kind", edit.KINDS)
def test_every_field_of_every_kind_can_be_changed(full: Harness, kind: edit.Kind) -> None:
    item = edit.items(full, kind)[0]
    for field, value in item:
        if field != edit.id_field(kind):
            changed = edit.change(full, kind, edit.id_of(kind, item), **{field: value})
            assert changed == full


def test_kind_of_a_part_can_be_changed(full: Harness) -> None:
    changed = edit.change(full, "accessories", "P2", kind=AccessoryKind.TERMINAL)
    assert edit.get(changed, "accessories", "P2").kind is AccessoryKind.TERMINAL


def test_change_of_the_harness_itself(full: Harness) -> None:
    changed = edit.change_harness(full, customer="Test customer", notes=("First",))
    assert (changed.customer, changed.notes) == ("Test customer", ("First",))
    with pytest.raises(DataError, match="name: String should have at least 1 character"):
        edit.change_harness(full, name="")


def test_free_id_skips_names_that_are_used_together(full: Harness) -> None:
    assert edit.free_id(full, "connectors") == "X3"
    assert edit.free_id(full, "wires") == "L2"
    assert edit.free_id(edit.add(full, Wire(id="W2")), "cables") == "W3"


def test_connection_can_be_changed_as_a_whole(full: Harness) -> None:
    new = Connection(
        id="C9",
        conductor=CoreRef(cable="W1", core="3"),
        start=PinRef(connector="X1", pin="3"),
        end=FreeEnd(node="N3"),
    )
    harness = edit.add(edit.remove(full, "connections", "C4"), new, 3)
    assert not has_errors(validate(harness))


def test_object_of_the_drawing_exists(branched: Harness) -> None:
    here: list[Owner] = [("connectors", "X1"), ("connectors", "X1", "3"), ("wires", "L1")]
    gone: list[Owner] = [(), ("harness",), ("connectors", "X9"), ("connectors", "X1", "77")]
    assert all(edit.exists(branched, owner) for owner in here)
    assert not any(edit.exists(branched, owner) for owner in gone)
    without_types = branched.model_copy(update={"connector_types": ()})
    assert edit.exists(without_types, ("connectors", "X1", "3")), "nobody knows its contacts"


def test_renamed_object_is_followed(branched: Harness) -> None:
    renamed = edit.rename(branched, "connectors", "X2", "J2")
    assert edit.successor(renamed, branched, ("connectors", "J2", "3")) == ("connectors", "X2", "3")
    assert edit.successor(branched, branched, ("connectors", "X2")) == ("connectors", "X2")
    without = edit.remove(branched, "connectors", "X2")
    assert edit.successor(branched, without, ("connectors", "X2")) == ()
    both = edit.rename(renamed, "connectors", "X1", "J1")
    assert edit.successor(both, branched, ("connectors", "J2")) == (), "another project perhaps"
    assert edit.successor(branched, branched, ()) == ()


def test_parts_follow_their_splice_and_cable(branched: Harness) -> None:
    harness = branched
    for owner in (("splices", "SP1"), ("cables", "W1")):
        harness, _ = assemble.add_accessory(harness, owner)
    harness = edit.rename(harness, "splices", "SP1", "SP9")
    harness = edit.rename(harness, "cables", "W1", "W9")
    assert [item.target for item in harness.accessories] == [
        SpliceRef(splice="SP9"),
        CableRef(cable="W9"),
    ]
    assert has_errors(validate(harness)) is False
    assert ("accessories", "P1") in edit.dependents(harness, "splices", "SP9")
    left = edit.remove(harness, "splices", "SP9")
    assert [item.id for item in left.accessories] == ["P2"]
    assert edit.remove(left, "cables", "W9").accessories == ()
