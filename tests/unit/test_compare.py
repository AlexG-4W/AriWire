"""Differences between a type in the project and the one in the library."""

import pytest

from ariwire.core.assemble import add_cable
from ariwire.core.base import DataError
from ariwire.core.compare import differences, lost_contacts, lost_signals, update_type
from ariwire.core.edit import add, change, get
from ariwire.core.model import Accessory, Harness, PinRef, PinSignal, ShieldRef
from ariwire.core.parts import AccessoryKind, CableType, ConnectorType, Core, Pin, PinRole
from ariwire.core.picture import Picture, PicturePoint
from ariwire.core.pinout import change_type

OLD = ConnectorType(
    part_number="T", description="Old", pins=(Pin(number="1", name="A"), Pin(number="2"))
)
CABLE = CableType(part_number="C", cores=(Core(id="1", color="RD", area_mm2=0.5), Core(id="2")))


def test_same_types_have_no_differences() -> None:
    assert differences(OLD, OLD.model_copy()) == []


def test_every_difference_of_a_connector_is_named() -> None:
    new = ConnectorType(
        part_number="T",
        manufacturer="Test",
        pins=(Pin(number="1", name="B", role=PinRole.IN), Pin(number="3", name="C")),
        picture=Picture(width=1, height=1, shapes=()),
    )
    assert differences(OLD, new) == [
        "manufacturer: nothing → Test",
        "description: Old → nothing",
        "pin 1: A → B (in)",
        "pin 2 is gone",
        "pin 3 is new: C",
        "the picture is another one",
    ]


def test_order_of_contacts_is_a_difference() -> None:
    turned = OLD.model_copy(update={"pins": OLD.pins[::-1]})
    assert differences(OLD, turned) == ["the order is another one"]


def test_differences_of_a_cable() -> None:
    new = CableType(
        part_number="C",
        shielded=True,
        outer_diameter_mm=7.2,
        cores=(Core(id="1", color="BU", area_mm2=0.75),),
    )
    assert differences(CABLE, new) == [
        "shielded: no → yes",
        "outer diameter, mm: nothing → 7.2",
        "core 1: RD 0.5 mm² → BU 0.75 mm²",
        "core 2 is gone",
    ]


def test_connector_and_cable_cannot_be_compared() -> None:
    with pytest.raises(DataError, match="a connector and a cable"):
        differences(OLD, CABLE)


def test_update_changes_every_use_and_names_what_breaks(branched: Harness) -> None:
    part = get(branched, "connector_types", "DSUB-9")
    shorter = part.model_copy(update={"pins": part.pins[:4]})
    assert lost_contacts(branched, shorter) == [
        "C3: X1.5",
        "C4: X2.5",
        "C6: X1.9",
        "C7: X2.7",
        "C7: X2.8",
    ]
    updated = update_type(branched, shorter)
    assert get(updated, "connector_types", "DSUB-9") == shorter
    # The new type has no contacts 5 to 9, so their signals must go as well.
    kept = [[item for item in x.signals if int(item.pin) <= 4] for x in branched.connectors]
    assert [list(x.signals) for x in updated.connectors] == kept
    cable = branched.cable_types[0]
    one = cable.model_copy(update={"cores": cable.cores[:1]})
    assert lost_contacts(branched, one) == ["C2: W1:2", "C3: W1:3"]
    assert update_type(branched, one).cable_types == (one,)


def test_signals_of_lost_contacts_go_with_them(branched: Harness) -> None:
    signals = (PinSignal(pin="2", name="TX"), PinSignal(pin="7", name="RTS"))
    harness = change(branched, "connectors", "X1", signals=signals)
    part = get(harness, "connector_types", "DSUB-9")
    shorter = part.model_copy(update={"pins": part.pins[:4]})
    assert "X1.7: RTS" in lost_signals(harness, shorter)
    assert get(update_type(harness, shorter), "connectors", "X1").signals == signals[:1]
    small = ConnectorType(part_number="SMALL", pins=(Pin(number="1"), Pin(number="2")))
    changed = change_type(add(harness, small), "X1", "SMALL")
    item = get(changed, "connectors", "X1")
    assert (item.type, item.signals) == ("SMALL", signals[:1])


def test_place_of_the_picture_file_is_no_difference() -> None:
    assert differences(OLD, OLD.model_copy(update={"image": "images/t.svg"})) == []


def test_other_points_are_another_picture() -> None:
    moved = OLD.model_copy(update={"points": (PicturePoint(x=1.0, y=1.0),)})
    assert differences(OLD, moved) == ["the picture is another one"]


def test_lost_shield_and_lost_place_of_a_part_are_named(branched: Harness) -> None:
    harness, other = add_cable(
        branched, branched.cable_types[0].model_copy(update={"part_number": "OTHER"})
    )
    joined = {"conductor": ShieldRef(shield="W1")}
    harness = change(harness, "connections", "C3", **joined)
    bare = branched.cable_types[0].model_copy(update={"shielded": False, "cores": ()})
    assert lost_contacts(harness, bare) == ["C1: W1:1", "C2: W1:2", "C3: W1:shield"]
    assert lost_contacts(harness, bare, only=other) == [], "it has no wires"
    assert lost_contacts(harness, bare.model_copy(update={"part_number": "OTHER"})) == []
    plug = Accessory(
        id="P1",
        kind=AccessoryKind.SEAL,
        part_number="PLUG",
        target=PinRef(connector="X1", pin="6"),
    )
    part = get(branched, "connector_types", "DSUB-9")
    without = part.model_copy(update={"pins": tuple(p for p in part.pins if p.number != "6")})
    assert lost_contacts(add(branched, plug), without) == ["P1: X1.6"]
