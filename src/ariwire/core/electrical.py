"""Electrical checks of nets, based only on the roles and names of the pins.

Pins without a role are not checked, because guesses would produce false warnings.
"""

import re
from collections.abc import Iterator
from itertools import combinations

from ariwire.core.index import HarnessIndex
from ariwire.core.model import FreeEnd, Harness, PinRef, PinSignal
from ariwire.core.nets import Net, nets
from ariwire.core.parts import PinRole
from ariwire.core.tables import end_name

Finding = tuple[str, str, str]  # code, place, message
Contacts = list[tuple[PinRef, PinSignal]]

SUPPLY = {PinRole.PWR, PinRole.GND}
# Signal names that differ on purpose at the two ends of a wire.
_PAIRS = {
    frozenset(pair)
    for pair in (
        *(("tx", "rx"), ("rts", "cts"), ("dtr", "dsr"), ("out", "in")),
        *(("sdi", "sdo"), ("mosi", "sdi"), ("miso", "sdo")),
    )
}
_SHORT = {"txd": "tx", "rxd": "rx"}
_GROUND = {"0v", "0в", "com", "pe", "vss", "ground", "земля", "общий", "-"}
_WORDS = re.compile(r"[^\W\d_]+|\d+|[+-]")
_VOLTS = re.compile(r"([+-]?)(\d+(?:\.\d+)?)[vв](?:dc|ac)?")
_VOLTS_INSIDE = re.compile(r"([+-]?)(\d+)[vв](\d+)")
_SIGN_ONLY = re.compile(r"([+-])(\d+(?:\.\d+)?)")


def electrical_findings(harness: Harness) -> Iterator[Finding]:
    """Check every net with more than one pin."""
    index = HarnessIndex(harness)
    signals = {
        PinRef(connector=connector.id, pin=signal.pin): signal
        for connector in harness.connectors
        for signal in index.pinout(connector)
    }
    for net in nets(harness):
        if len(net.pins) > 1:
            contacts = [(pin, signals[pin]) for pin in net.pins]
            yield from _roles(contacts, net)
            yield from _names(contacts)


def _roles(contacts: Contacts, net: Net) -> Iterator[Finding]:
    by_role: dict[PinRole | None, list[str]] = {}
    for pin, signal in contacts:
        by_role.setdefault(signal.role, []).append(end_name(pin))
    outputs = by_role.get(PinRole.OUT, [])
    if len(outputs) > 1:
        yield "two-outputs", outputs[0], f"several outputs are joined: {', '.join(outputs)}"
    if PinRole.PWR in by_role and PinRole.GND in by_role:
        power, ground = by_role[PinRole.PWR][0], by_role[PinRole.GND][0]
        yield "power-to-ground", power, f"power {power} is joined to ground {ground}"
    is_open = any(
        isinstance(end, FreeEnd) for item in net.connections for end in (item.start, item.end)
    )
    if set(by_role) == {PinRole.IN} and not is_open:
        inputs = by_role[PinRole.IN]
        yield "no-source", inputs[0], f"inputs without a source: {', '.join(inputs)}"


def _names(contacts: Contacts) -> Iterator[Finding]:
    # Pins without a role are skipped.
    known = [(end_name(pin), signal) for pin, signal in contacts if signal.role]
    if any(signal.role in SUPPLY for _, signal in known):
        yield from _supplies(known)
        return
    named = [(place, signal) for place, signal in known if signal.name.strip()]
    names = dict.fromkeys(signal.name for _, signal in named)
    if any(not _is_same_signal(first, second) for first, second in combinations(names, 2)):
        yield "signal-names", named[0][0], f"one net has different signals: {_listed(named)}"


def _supplies(contacts: list[tuple[str, PinSignal]]) -> Iterator[Finding]:
    """Check a net with a supply: inputs may be tied to it, outputs may not."""
    volts = {
        place: value
        for place, signal in contacts
        if signal.role in {PinRole.PWR, PinRole.OUT} and (value := voltage(signal.name)) is not None
    }
    if len(set(volts.values())) > 1:
        shown = [(place, signal) for place, signal in contacts if place in volts]
        yield "voltages", shown[0][0], f"different voltages are joined: {_listed(shown)}"
    grounds = [item for item in contacts if item[1].role is PinRole.GND]
    supplies = [item for item in contacts if item[1].role is PinRole.PWR]
    for place, signal in contacts:
        if signal.role is not PinRole.OUT:
            continue
        # The output of a power supply has the name of the supply itself: +12V OUT, VBAT.
        is_supply = place in volts or any(
            _is_same_signal(signal.name, other.name) for _, other in supplies
        )
        if grounds and not _is_ground(signal.name):
            other = grounds[0]
        elif supplies and not is_supply:
            other = supplies[0]
        else:
            continue
        text = f"output {_listed([(place, signal)])} is joined to {_listed([other])}"
        yield "output-to-supply", place, text


def _listed(contacts: list[tuple[str, PinSignal]]) -> str:
    return ", ".join(f"{place} {signal.name.strip()}".rstrip() for place, signal in contacts)


def _is_same_signal(first: str, second: str) -> bool:
    """Return True if two names mean the same signal or a pair such as TXD and RXD."""
    words = [_words(name) for name in (first, second)]
    return len(words[0]) == len(words[1]) and all(
        a == b or frozenset((a, b)) in _PAIRS for a, b in zip(*words, strict=True)
    )


def _words(name: str) -> list[str]:
    return [_SHORT.get(word, word) for word in _WORDS.findall(_plain(name))]


def _plain(name: str) -> str:
    return name.strip().casefold().replace("\N{MINUS SIGN}", "-").replace(",", ".")


def _is_ground(name: str) -> bool:
    return _plain(name) in _GROUND or "gnd" in _plain(name)


def voltage(name: str) -> float | None:
    """Return the voltage stated in a name, such as +5V, 3V3, +24V_IO or -12, else None.

    A bare number is a pin number. Two different voltages in one name are ambiguous.
    """
    plain = re.sub(r"(\d)\s+([vв])", r"\1\2", _plain(name))
    if found := _SIGN_ONLY.fullmatch(plain):
        return float(f"{found[1]}{found[2]}")
    values = set()
    for part in re.split(r"[\s_/()]+", plain):
        if found := _VOLTS.fullmatch(part):
            values.add(float(f"{found[1]}{found[2]}"))
        elif found := _VOLTS_INSIDE.fullmatch(part):
            values.add(float(f"{found[1]}{found[2]}.{found[3]}"))
    return values.pop() if len(values) == 1 else None
