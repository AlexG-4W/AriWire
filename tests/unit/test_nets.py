"""Nets go through wires, shields and splices; the table is for the continuity test."""

import time

from hypothesis import given
from tests.strategies import harnesses

from ariwire.core import assemble, edit
from ariwire.core.model import (
    Connection,
    FreeEnd,
    Harness,
    PinRef,
    ShieldRef,
    SpliceRef,
    Wire,
    WireRef,
)
from ariwire.core.nets import Net, loose_shields, nets
from ariwire.core.parts import ConnectorType, Pin
from ariwire.core.report import continuity_report
from ariwire.core.tables import end_name


def names(net: Net) -> list[str]:
    return [end_name(pin) for pin in net.pins]


def test_net_goes_through_a_splice(branched: Harness) -> None:
    found = {tuple(names(net)): net for net in nets(branched)}
    ground = found["X1.5", "X2.5", "X3.2"]
    assert ground.splices == ["SP1"]
    assert ground.way(ground.pins[1], ground.pins[2]) == ["L1", "SP1", "L2"]
    assert ground.way(ground.pins[0], ground.pins[1]) == ["W1:3", "SP1", "L1"]
    assert ("X1.2", "X2.3") in found
    assert ("X2.7", "X2.8") in found, "a loop on one connector"
    assert ("X1.1",) in found, "a contact without a wire"


def test_free_ends_join_nothing(shielded: Harness) -> None:
    for net in nets(shielded):
        ends = {end for item in net.connections for end in (item.start, item.end)}
        assert set(net.pins) <= ends or len(net.pins) == 1


def test_shield_is_a_wire_when_it_is_joined(shielded: Harness, branched: Harness) -> None:
    assert loose_shields(shielded) == []
    assert loose_shields(branched) == [("W1",)]


def test_table_of_the_test_harness(branched: Harness) -> None:
    report = continuity_report(branched)
    rows = [row[1:7] for row in report.rows]
    connected = [row for row in rows if row[0] == "connected"]
    isolated = [row for row in rows if row[0] == "isolated"]
    assert ("connected", "RXD / TXD", "X1.2", "X2.3", "W1:1") in [
        (row[0], *row[2:]) for row in connected
    ]
    assert len(connected) == 6
    assert ("GND / -", "X1.5", "all other nets", "X2.5, X3.2") in [row[2:] for row in isolated]
    assert ("", "W1: shield", "all other nets", "") in [row[2:] for row in isolated]
    assert ("", "X1.1", "all other nets", "") in [row[2:] for row in isolated]
    assert all(row[7:] == (None, None) for row in report.rows), "room for the result"
    assert [row[0] for row in report.rows] == list(range(1, len(rows) + 1))
    assert report.header[-2:] == ("Result", "Signature")
    russian = continuity_report(edit.change_drawing(branched, language="ru"))
    assert {row[1] for row in russian.rows} == {"есть связь", "изоляция"}


@given(harnesses())
def test_every_contact_is_in_one_net_and_pairs_prove_it(harness: Harness) -> None:
    found = nets(harness)
    pins = [pin for net in found for pin in net.pins]
    everything = [end for end in assemble.all_ends(harness).values() if isinstance(end, PinRef)]
    assert len(pins) == len(set(pins))
    assert set(everything) <= set(pins)
    place = {pin: number for number, net in enumerate(found) for pin in net.pins}
    for item in harness.connections:
        if isinstance(item.start, PinRef) and isinstance(item.end, PinRef):
            assert place[item.start] == place[item.end]
    for net in found:
        for pin in net.pins[1:]:
            assert net.way(net.pins[0], pin), "there is a way to every contact"


# --- joined splices and shields ------------------------------------------------------------


def test_splices_are_joined_to_each_other(branched: Harness) -> None:
    harness, second = assemble.add_splice(branched)
    ends = assemble.all_ends(harness)
    harness, _ = assemble.connect(harness, ends["SP1"], ends[second])
    harness, _ = assemble.connect(harness, ends[second], ends["X1.1"])
    [ground] = [net for net in nets(harness) if "X1.5" in names(net)]
    assert names(ground) == ["X1.1", "X1.5", "X2.5", "X3.2"]
    assert ground.splices == ["SP1", second]


def shield_between(harness: Harness, start: str, end: str) -> Harness:
    ends = assemble.all_ends(harness)
    [shield] = [item.id for item in harness.connections if isinstance(item.conductor, ShieldRef)]
    return edit.change(harness, "connections", shield, start=ends[start], end=ends[end])


def test_shield_that_no_probe_can_reach_is_in_the_table(shielded: Harness) -> None:
    node = f"free ({shielded.nodes[0].id})"
    for start in (node, "SP1"):
        harness = shielded
        if start == "SP1" and not harness.splices:
            harness, _ = assemble.add_splice(harness)
        harness = shield_between(harness, start, node)
        harness = harness.model_copy(
            update={
                "connections": tuple(
                    item
                    for item in harness.connections
                    if isinstance(item.conductor, ShieldRef)
                    or not any(getattr(end, "splice", "") for end in (item.start, item.end))
                )
            }
        )
        assert loose_shields(harness) == [("W1",)], start
        places = [row[4] for row in continuity_report(harness).rows]
        assert "W1: shield" in places


def test_large_net_is_quick() -> None:
    count = 1200
    part = ConnectorType(
        part_number="T", pins=tuple(Pin(number=str(number)) for number in range(count))
    )
    harness, connector = assemble.add_connector(Harness(name="Large"), part)
    harness, splice = assemble.add_splice(harness)
    numbers = range(count)
    harness = harness.model_copy(
        update={
            "wires": tuple(Wire(id=f"L{number}") for number in numbers),
            "connections": tuple(
                Connection(
                    id=f"C{number}",
                    conductor=WireRef(wire=f"L{number}"),
                    start=PinRef(connector=connector, pin=str(number)),
                    end=SpliceRef(splice=splice),
                )
                for number in numbers
            ),
        }
    )
    start = time.perf_counter()
    report = continuity_report(harness)
    assert len(report.rows) == count
    assert report.rows[-2][6] == f"L0 – {splice} – L{count - 1}"
    assert time.perf_counter() - start < 2


def test_shields_that_are_joined_are_one_net(branched: Harness) -> None:
    harness, second = assemble.add_cable(branched, branched.cable_types[0])
    harness, splice = assemble.add_splice(harness)
    free = FreeEnd(node=harness.nodes[0].id)
    for number, cable in enumerate(("W1", second)):
        shield = Connection(
            id=f"CS{number}",
            conductor=ShieldRef(shield=cable),
            start=SpliceRef(splice=splice),
            end=free,
        )
        harness = edit.add(harness, shield)
    assert loose_shields(harness) == [("W1", second)]
    found = [row for row in continuity_report(harness).rows if "shield" in str(row[4])]
    assert [row[4] for row in found] == [f"W1, {second}: shield"], "a probe finds them joined"
