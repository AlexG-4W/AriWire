"""Warnings about nets come only from given roles and names."""

import pytest

from ariwire.core import assemble, edit
from ariwire.core.base import DataError
from ariwire.core.electrical import voltage
from ariwire.core.model import DisabledCheck, FreeEnd, Harness, PinRef
from ariwire.core.parts import ConnectorType, Pin, PinRole
from ariwire.core.validation import Severity, validate

RULES = {
    *("two-outputs", "power-to-ground", "output-to-supply"),
    *("no-source", "signal-names", "voltages"),
}


def joined(*contacts: tuple[str, str], free: bool = False) -> Harness:
    """Join contacts, each with a name and a role, into one net with a splice."""
    harness, splice = assemble.add_splice(Harness(name="Test"))
    for number, (name, role) in enumerate(contacts):
        pin = Pin(number="1", name=name, role=PinRole(role) if role else None)
        part = ConnectorType(part_number=f"TEST-{number}", pins=(pin,))
        harness, connector = assemble.add_connector(harness, part)
        ends = assemble.all_ends(harness)
        harness, _ = assemble.connect(harness, PinRef(connector=connector, pin="1"), ends[splice])
    if free:
        end = FreeEnd(node=harness.nodes[0].id)
        harness, _ = assemble.connect(harness, ends[splice], end)
    return harness


def found(harness: Harness) -> dict[str, str]:
    return {item.code: item.message for item in validate(harness) if item.code in RULES}


FOUND = "one net has different signals: X1.1 MOSI, X2.1 MISO"


@pytest.mark.parametrize(
    ("contacts", "expected"),
    [
        ((("A", "out"), ("A", "in")), {}),
        ((("A", "out"), ("A", "out")), {"two-outputs": "several outputs are joined: X1.1, X2.1"}),
        ((("A", "in"), ("A", "in")), {"no-source": "inputs without a source: X1.1, X2.1"}),
        ((("A", "in"), ("A", "")), {}),
        ((("CAN_H", "io"), ("CAN_H", "io")), {}),
        ((("SDA", "io"), ("SDA", "in")), {}),
        ((("SDA", "io"), ("SDA", "out")), {}),
        ((("SDA", "io"), ("+5V", "pwr")), {}),
        (
            (("CAN_H", "io"), ("CAN_L", "io")),
            {"signal-names": "one net has different signals: X1.1 CAN_H, X2.1 CAN_L"},
        ),
        ((("A", ""), ("A", "")), {}),
        ((("EN", "in"), ("GND", "gnd")), {}),
        ((("EN", "in"), ("+5V", "pwr")), {}),
        (
            (("+5V", "pwr"), ("GND", "gnd")),
            {"power-to-ground": "power X1.1 is joined to ground X2.1"},
        ),
        ((("GND", "gnd"), ("0V", "gnd"), ("-", "gnd")), {}),
        ((("+5V", "pwr"), ("VCC", "pwr"), ("+", "pwr")), {}),
        ((("5V", "pwr"), ("+5 V", "pwr")), {}),
        (
            (("+5V", "pwr"), ("VCC", "pwr"), ("3V3", "pwr")),
            {"voltages": "different voltages are joined: X1.1 +5V, X3.1 3V3"},
        ),
        ((("TXD", "out"), ("RXD", "in")), {}),
        ((("tx1", "out"), ("RX 1", "in")), {}),
        ((("TX", "out"), ("RXD", "in")), {}),
        ((("MOSI", "out"), ("SDI", "in")), {}),
        ((("SDO", "out"), ("MISO", "in")), {}),
        ((("MOSI", "out"), ("MISO", "in")), {"signal-names": FOUND}),
        ((("DOOR OUT", "out"), ("DOOR IN", "in")), {}),
        (
            (("TX1", "out"), ("RX2", "in")),
            {"signal-names": "one net has different signals: X1.1 TX1, X2.1 RX2"},
        ),
        (
            (("CLK", "out"), ("DATA", "in"), ("", "in")),
            {"signal-names": "one net has different signals: X1.1 CLK, X2.1 DATA"},
        ),
        ((("CLK", "out"), ("", "in")), {}),
        # Without roles there are no warnings, whatever the names are.
        ((("CLK", ""), ("DATA", "")), {}),
        ((("GND", ""), ("0V", "")), {}),
        ((("+5V", ""), ("VCC", "")), {}),
        ((("CLK", "out"), ("DATA", "")), {}),
        # An input may be tied to a supply, an output may not.
        ((("EN", "in"), ("MODE", "in"), ("GND", "gnd")), {}),
        (
            (("DATA", "out"), ("GND", "gnd")),
            {"output-to-supply": "output X1.1 DATA is joined to X2.1 GND"},
        ),
        (
            (("+12V", "pwr"), ("CLK", "in"), ("DATA", "out")),
            {"output-to-supply": "output X3.1 DATA is joined to X1.1 +12V"},
        ),
        ((("+12V OUT", "out"), ("+12V", "pwr")), {}),
        ((("VBAT", "out"), ("VBAT", "pwr")), {}),
        (
            (("GND", "gnd"), ("+5V", "pwr")),
            {"power-to-ground": "power X2.1 is joined to ground X1.1"},
        ),
    ],
)
def test_rules(contacts: tuple[tuple[str, str], ...], expected: dict[str, str]) -> None:
    assert found(joined(*contacts)) == expected


def test_source_may_be_behind_a_free_end() -> None:
    assert found(joined(("A", "in"), ("A", "in"), free=True)) == {}


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("+5V", 5),
        ("3V3", 3.3),
        ("-12", -12),
        ("24 В", 24),
        ("+3,3V", 3.3),
        ("1V8", 1.8),
        ("VCC", None),
        ("+", None),
        ("V5", None),
        ("", None),
        ("5VA", None),
        ("+24V_IO", 24),
        ("+5VDC", 5),
        ("VCC_3V3", 3.3),
        ("12V_1", 12),
        ("\N{MINUS SIGN}12V", -12),
        ("0V", 0),
        ("+12", 12),
        ("1", None),
        ("12", None),
        ("CAN1", None),
    ],
)
def test_voltage_of_a_name(name: str, value: float | None) -> None:
    assert voltage(name) == value


def test_rule_is_turned_off_with_a_reason() -> None:
    harness = joined(("A", "out"), ("A", "out"))
    with pytest.raises(DataError, match="write why the rule is turned off"):
        edit.disable_check(harness, "two-outputs", " ")
    quiet = edit.disable_check(harness, "two-outputs", "open collectors")
    assert found(quiet) == {}
    assert [(item.code, item.reason) for item in quiet.disabled_checks] == [
        ("two-outputs", "open collectors")
    ]
    again = edit.disable_check(quiet, "two-outputs", "diodes")
    assert [item.reason for item in again.disabled_checks] == ["diodes"]
    assert found(edit.enable_check(again, "two-outputs")) == found(harness)


def test_errors_cannot_be_turned_off(branched: Harness) -> None:
    broken = branched.model_copy(update={"cables": ()})
    quiet = edit.disable_check(broken, "unknown-reference", "I do not care")
    assert any(item.severity is Severity.ERROR for item in validate(quiet))


def test_rule_without_a_reason_stays_on() -> None:
    harness = joined(("A", "out"), ("A", "out"))
    item = DisabledCheck(code="two-outputs", reason="  ")
    silent = harness.model_copy(update={"disabled_checks": (item,)})
    issues = {issue.code: issue.message for issue in validate(silent)}
    assert "two-outputs" in issues
    assert issues["no-reason"] == "the rule two-outputs has no reason to be off, so it stays on"
