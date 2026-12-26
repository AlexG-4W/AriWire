"""Changes of the signals of a connector, for several pins in one step."""

from collections.abc import Mapping
from typing import Any

from ariwire.core import edit
from ariwire.core.base import DataError
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness, PinSignal
from ariwire.core.parts import PinRole

ROLE_WORDS = {
    PinRole.IN: ("in", "i", "input", "вход", "вх", "вх."),
    PinRole.OUT: ("out", "o", "output", "выход", "вых", "вых."),
    PinRole.IO: ("io", "i/o", "in/out", "inout", "вход/выход", "вх/вых"),
    PinRole.PWR: ("pwr", "power", "питание", "пит", "пит.", "vcc", "+"),
    PinRole.GND: ("gnd", "ground", "земля", "общий", "-"),
}
_ROLES = {word: role for role, words in ROLE_WORDS.items() for word in words}


def parse_role(text: str) -> PinRole | None:
    """Parse a pin role in English or Russian; an empty text returns None."""
    word = text.strip().casefold()
    if not word:
        return None
    if word not in _ROLES:
        raise DataError(f"unknown role {text.strip()}: write in, out, io, pwr or gnd")
    return _ROLES[word]


def lost_signals(harness: Harness, connector: str) -> tuple[PinSignal, ...]:
    """Return the signals of pins that the connector type does not have."""
    item = edit.get(harness, "connectors", connector)
    types = {part.part_number: part for part in harness.connector_types}
    if item.type not in types:
        return ()
    pins = {pin.number for pin in types[item.type].pins}
    return tuple(signal for signal in item.signals if signal.pin not in pins)


def drop_lost_signals(harness: Harness, connector: str) -> Harness:
    """Remove the signals of missing pins, which can be neither seen nor edited."""
    lost = lost_signals(harness, connector)
    if not lost:
        return harness
    kept = edit.get(harness, "connectors", connector).signals
    kept = tuple(signal for signal in kept if signal not in lost)
    return edit.change(harness, "connectors", connector, signals=kept)


def change_type(harness: Harness, connector: str, number: str) -> Harness:
    """Change the type of a connector and drop the signals of missing pins."""
    return drop_lost_signals(edit.change(harness, "connectors", connector, type=number), connector)


def change_pins(
    harness: Harness, connector: str, changes: Mapping[str, Mapping[str, Any]]
) -> Harness:
    """Change name, role or description of the signals by pin number.

    A pin whose signal equals the data of its type gets no signal of its own.
    """
    item = edit.get(harness, "connectors", connector)
    index = HarnessIndex(harness)
    part = edit.get(harness, "connector_types", item.type)
    present = {signal.pin: signal for signal in index.pinout(item)}
    own = {signal.pin: signal for signal in item.signals}
    plain = {
        pin.number: PinSignal(
            pin=pin.number, name=pin.name, role=pin.role, description=pin.description
        )
        for pin in part.pins
    }
    for pin, values in changes.items():
        if pin not in present:
            raise DataError(f"there is no pin {connector}.{pin}")
        signal = edit.rebuilt(present[pin], values)
        if signal == plain[pin]:
            own.pop(pin, None)
        else:
            own[pin] = signal
    order = {number: place for place, number in enumerate(plain)}
    signals = sorted(own.values(), key=lambda signal: order.get(signal.pin, len(order)))
    if tuple(signals) == item.signals:
        return harness
    return edit.change(harness, "connectors", connector, signals=tuple(signals))
