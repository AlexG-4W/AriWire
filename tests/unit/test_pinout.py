"""Signals of a connector are changed together."""

import pytest

from ariwire.core.base import DataError
from ariwire.core.edit import get
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness, PinSignal
from ariwire.core.parts import PinRole
from ariwire.core.pinout import change_pins, parse_role


def signals(harness: Harness, name: str) -> dict[str, tuple[str, PinRole | None, str]]:
    index = HarnessIndex(harness)
    pinout = index.pinout(index.connectors[name])
    return {item.pin: (item.name, item.role, item.description) for item in pinout}


@pytest.mark.parametrize(
    ("text", "role"),
    [
        ("", None),
        (" IN ", PinRole.IN),
        ("Выход", PinRole.OUT),
        ("in/out", PinRole.IO),
        ("Вход/выход", PinRole.IO),
        ("пит.", PinRole.PWR),
        ("Земля", PinRole.GND),
    ],
)
def test_role_in_two_languages(text: str, role: PinRole | None) -> None:
    assert parse_role(text) == role


def test_unknown_role_is_explained() -> None:
    with pytest.raises(DataError, match="unknown role sideways: write in, out, io, pwr or gnd"):
        parse_role("sideways")


def test_several_contacts_change_at_once(branched: Harness) -> None:
    before = signals(branched, "X1")
    changed = change_pins(
        branched, "X1", {"1": {"name": "DCD", "role": PinRole.IN}, "3": {"description": "To door"}}
    )
    after = signals(changed, "X1")
    assert after["1"] == ("DCD", PinRole.IN, before["1"][2])
    assert after["3"] == (*before["3"][:2], "To door")
    assert {pin: after[pin] for pin in after if pin not in "13"} == {
        pin: before[pin] for pin in before if pin not in "13"
    }
    assert signals(changed, "X2") == signals(branched, "X2")


def test_signal_of_the_type_is_not_repeated_in_the_project(branched: Harness) -> None:
    part = get(branched, "connector_types", "DSUB-9")
    pin = part.pins[0]
    changed = change_pins(branched, "X2", {pin.number: {"name": "Other"}})
    assert pin.number in [item.pin for item in get(changed, "connectors", "X2").signals]
    back = change_pins(changed, "X2", {pin.number: {"name": pin.name}})
    assert pin.number not in [item.pin for item in get(back, "connectors", "X2").signals]


def test_nothing_changes_for_the_same_values(branched: Harness) -> None:
    assert change_pins(branched, "X1", {"3": {"name": signals(branched, "X1")["3"][0]}}) is branched
    assert change_pins(branched, "X1", {}) is branched


def test_unknown_contact_is_refused(branched: Harness) -> None:
    with pytest.raises(DataError, match=r"no pin X1\.77"):
        change_pins(branched, "X1", {"77": {"name": "A"}})


def test_signals_stay_in_the_order_of_the_type(branched: Harness) -> None:
    changed = change_pins(branched, "X3", {"2": {"name": "B"}, "1": {"name": "A"}})
    assert get(changed, "connectors", "X3").signals == (
        PinSignal(pin="1", name="A", role=PinRole.PWR, description=signals(changed, "X3")["1"][2]),
        PinSignal(pin="2", name="B", role=PinRole.GND, description=signals(changed, "X3")["2"][2]),
    )
