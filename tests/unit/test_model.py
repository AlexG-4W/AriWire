"""Model classes, units and lookups."""

from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError

from ariwire.core.base import DataError
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness, Segment
from ariwire.core.parts import ConnectorType, PinRole, Unit
from ariwire.core.units import awg_to_mm2, mm2_to_awg


def test_pin_number_must_be_text() -> None:
    with pytest.raises(DataError, match=r"x\.yaml: pins\.0\.number: .* quotes"):
        ConnectorType.from_plain({"part_number": "A", "pins": [{"number": 1}]}, "x.yaml")


def test_core_without_its_number_is_not_taken_for_a_shield() -> None:
    connection = {"id": "C", "start": {"node": "N"}, "end": {"node": "N"}}
    with pytest.raises(DataError, match="core"):
        Harness.from_plain(
            {"name": "A", "connections": [{**connection, "conductor": {"cable": "W1"}}]}, "a"
        )


def test_details_of_a_harness_are_read() -> None:
    harness = Harness.from_plain(
        {
            "name": "A",
            "customer": "Test customer",
            "date": "2026-12-25",
            "revisions": [{"revision": "A", "date": "2026-12-24", "author": "Tester"}],
            "notes": ["First", "Second"],
            "accessories": [
                {
                    "id": "P1",
                    "kind": "conduit",
                    "part_number": "TEST",
                    "quantity": 250.5,
                    "unit": "mm",
                }
            ],
        },
        "a",
    )
    assert harness.date == date(2026, 12, 25)
    assert harness.revisions[0].author == "Tester"
    assert harness.accessories[0].unit is Unit.MILLIMETRES
    with pytest.raises(DataError, match="date"):
        Harness.from_plain({"name": "A", "date": "25.12.2026"}, "a")


def test_unknown_field_is_reported() -> None:
    with pytest.raises(DataError, match="conectors"):
        Harness.from_plain({"name": "A", "conectors": []}, "a")


def test_very_deep_value_is_reported() -> None:
    value: list[Any] = []
    for _ in range(100_000):
        value = [value]
    with pytest.raises(DataError, match="unsupported value"):
        Harness.from_plain({"name": value}, "a")


def test_value_that_json_cannot_hold_is_reported() -> None:
    with pytest.raises(DataError, match="unsupported value"):
        Harness.from_plain({"name": {1, 2}}, "a")


@pytest.mark.parametrize("length", [0, -1, float("nan"), float("inf")])
def test_segment_length_must_be_a_positive_number(length: float) -> None:
    with pytest.raises(ValidationError):
        Segment(id="S", start="A", end="B", length_mm=length)


@pytest.mark.parametrize("name", ["length", "extra", "quantity"])
def test_number_that_cannot_be_added_up_is_refused(name: str) -> None:
    def harness(value: float) -> Harness:
        segment = {"id": "S", "start": "A", "end": "B", "length_mm": value}
        connection = {
            "id": "C",
            "conductor": {"wire": "L"},
            "start": {"node": "A"},
            "end": {"node": "B"},
            "extra_length_mm": value,
        }
        part = {"id": "P", "kind": "other", "part_number": "TEST", "quantity": value}
        content = {
            "length": {"segments": [segment]},
            "extra": {"connections": [connection]},
            "quantity": {"accessories": [part]},
        }[name]
        return Harness.from_plain({"name": "A", **content}, "a")

    assert harness(1e12)
    with pytest.raises(DataError, match=r"(_mm|quantity): the number is too large"):
        harness(1e308)


def test_model_cannot_be_changed_in_place(minimal: Harness) -> None:
    with pytest.raises(ValidationError, match="frozen"):
        minimal.name = "Other"  # type: ignore[misc]


def test_harness_signal_overrides_the_pin_of_the_type(branched: Harness) -> None:
    index = HarnessIndex(branched)
    pinout = {signal.pin: signal for signal in index.pinout(index.connectors["X1"])}
    assert (pinout["2"].name, pinout["2"].role) == ("RXD", PinRole.IN)
    assert (pinout["1"].name, pinout["1"].role) == ("", None)


def test_pin_from_the_type_is_used_without_a_signal(branched: Harness) -> None:
    index = HarnessIndex(branched)
    names = [signal.name for signal in index.pinout(index.connectors["X3"])]
    assert names == ["+", "-"]


# Reference values: ASTM B258 table.
@pytest.mark.parametrize(("awg", "area"), [(10, 5.26), (20, 0.518), (24, 0.205), (30, 0.0509)])
def test_awg(awg: int, area: float) -> None:
    assert awg_to_mm2(awg) == pytest.approx(area, rel=0.01)
    assert mm2_to_awg(area) == awg
