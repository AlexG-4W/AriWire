"""The bill of materials: one row for every part number, with a note about missing lengths."""

import pytest
from hypothesis import given
from tests.strategies import harnesses

from ariwire.core import assemble, edit
from ariwire.core.bom import bom_rows
from ariwire.core.model import Accessory, Harness, Wire
from ariwire.core.parts import AccessoryKind, Unit
from ariwire.core.report import bom_report


def part(name: str, number: str, quantity: float, unit: Unit = Unit.PIECES) -> Accessory:
    return Accessory(
        id=name, kind=AccessoryKind.TERMINAL, part_number=number, quantity=quantity, unit=unit
    )


def test_rows_of_the_test_harness(branched: Harness) -> None:
    rows = [
        (row.kind, row.part_number, row.quantity, str(row.unit), row.names)
        for row in bom_rows(branched)
    ]
    assert rows == [
        ("connector", "DSUB-9", 2, "pcs", ["X1", "X2"]),
        ("connector", "TERMINAL-2", 1, "pcs", ["X3"]),
        ("cable", "CABLE-4X0.5-SHIELDED", 550, "mm", ["W1"]),
        ("wire", "", 40, "mm", ["L4"]),
        ("wire", "", 370, "mm", ["L1", "L2"]),
        ("wire", "", 450, "mm", ["L3"]),
    ]


def test_wires_of_one_number_and_colour_are_added_up(branched: Harness) -> None:
    for name in ("L1", "L2", "L3"):
        branched = edit.change(branched, "wires", name, part_number="TEST-W", color="RD")
    [row] = [row for row in bom_rows(branched) if row.part_number == "TEST-W"]
    assert (row.quantity, row.names) == (820, ["L1", "L2", "L3"])


def test_unknown_length_is_told_and_not_counted_as_zero(branched: Harness) -> None:
    harness = edit.change(branched, "segments", "S3", length_mm=None)
    rows = {tuple(row.names): row for row in bom_rows(harness)}
    assert (rows["L3",].quantity, rows["L3",].unknown) == (0, 1)
    pair = rows["L1", "L2"]
    assert (pair.quantity, pair.unknown) == (250, 1)
    cells = {row[7]: row for row in bom_report(harness).rows}
    assert cells["L3"][5] is None, "an empty cell, not a zero"
    assert cells["L3"][8] == "without a length: 1"
    assert cells["L1, L2"][5] == 250
    assert cells["X1, X2"][8] == ""


def test_shield_and_free_ends_do_not_break_the_count(shielded: Harness) -> None:
    [cable] = [row for row in bom_rows(shielded) if row.kind == "cable"]
    assert cable.names == ["W1"]
    assert cable.quantity > 0


def test_unused_wire_has_no_length(branched: Harness) -> None:
    harness = edit.add(branched, Wire(id="L9", color="VT"))
    [row] = [row for row in bom_rows(harness) if "L9" in row.names]
    assert row.unknown == 1


def test_parts_are_added_up_by_number_and_unit(branched: Harness) -> None:
    for item in (
        part("P1", "TEST-T", 2),
        part("P2", "TEST-T", 3),
        part("P3", "TEST-T", 150.5, Unit.MILLIMETRES),
    ):
        branched = edit.add(branched, item)
    rows = [row for row in bom_rows(branched) if row.kind == "part"]
    assert [(row.quantity, str(row.unit), row.names) for row in rows] == [
        (5, "pcs", ["P1", "P2"]),
        (150.5, "mm", ["P3"]),
    ]


@pytest.mark.parametrize(("language", "title"), [("en", "BOM"), ("ru", "Спецификация")])
def test_report_speaks_the_language_of_the_drawing(
    branched: Harness, language: str, title: str
) -> None:
    report = bom_report(edit.change_drawing(branched, language=language))
    assert report.title == title
    assert len(report.header) == len(report.rows[0]) == 9
    assert [row[0] for row in report.rows] == [1, 2, 3, 4, 5, 6]


@given(harnesses())
def test_every_object_is_in_exactly_one_row(harness: Harness) -> None:
    names = [name for row in bom_rows(harness) for name in row.names]
    expected = [
        edit.id_of(kind, item)
        for kind in (*assemble.PLACED[:1], "cables", "wires", "accessories")
        for item in edit.items(harness, kind)
    ]
    assert sorted(names) == sorted(expected)
    assert all(row.quantity >= 0 for row in bom_rows(harness))


# --- quantities and separate rows ----------------------------------------------------------


def test_slack_of_the_project_is_bought_too(branched: Harness) -> None:
    harness = edit.change_slack(branched, extra_mm=15.0, percent=3.0)
    rows = {tuple(row.names): row.quantity for row in bom_rows(harness)}
    assert rows["L3",] == 478.5
    assert rows["L1", "L2"] == pytest.approx(250 * 1.03 + 15 + 120 * 1.03 + 15)
    assert rows["W1",] == 581.5


def test_wires_of_different_cross_sections_are_different_wires(branched: Harness) -> None:
    for name, area in (("L1", 0.5), ("L2", 0.75)):
        branched = edit.change(branched, "wires", name, part_number="T", color="RD", area_mm2=area)
    rows = [row for row in bom_rows(branched) if row.part_number == "T"]
    assert [row.names for row in rows] == [["L1"], ["L2"]]


def test_wires_of_different_diameters_are_different_wires(branched: Harness) -> None:
    before = {(row.description, *row.names) for row in bom_rows(branched)}
    assert any(names == ("L1", "L2") for _, *rest in before if (names := tuple(rest)))
    thick = edit.change(branched, "wires", "L2", outer_diameter_mm=3.2)
    found = {tuple(row.names): row.description for row in bom_rows(thick)}
    assert found["L1",] == "GNYE 0.75 mm²"
    assert found["L2",] == "GNYE 0.75 mm² Ø3.2 mm"


def test_fractions_add_up_without_a_tail(branched: Harness) -> None:
    for name, quantity in (("P1", 0.1), ("P2", 0.2), ("P3", 1.1)):
        branched = edit.add(branched, part(name, "TEST-T", quantity))
    [row] = [row for row in bom_rows(branched) if row.kind == "part"]
    assert row.quantity == 1.4


def test_no_description_of_a_part_is_lost(branched: Harness) -> None:
    for name, text in (("P1", "Tin"), ("P2", "Gold"), ("P3", "Tin")):
        item = part(name, "TEST-T", 1).model_copy(update={"description": text})
        branched = edit.add(branched, item)
    [row] = [row for row in bom_rows(branched) if row.kind == "part"]
    assert row.description == "Tin; Gold"
