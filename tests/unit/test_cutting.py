"""The cut list and the labels."""

import pytest
from hypothesis import given
from tests.strategies import harnesses

from ariwire.core import assemble, edit
from ariwire.core.base import DataError
from ariwire.core.bom import bom_rows
from ariwire.core.cutting import DEFAULT_LABEL, CutRow, cut_rows, labels
from ariwire.core.model import Accessory, ConnectorRef, ExtraPlace, Harness, PinRef
from ariwire.core.parts import AccessoryKind
from ariwire.core.report import cut_report, label_report
from ariwire.core.validation import validate


def rows(harness: Harness) -> dict[str, CutRow]:
    return {row.name: row for row in cut_rows(harness)}


def with_part(harness: Harness, name: str, number: str, **values: object) -> Harness:
    values = {"kind": AccessoryKind.TERMINAL, **values}
    return edit.add(
        harness, Accessory.model_validate({"id": name, "part_number": number, **values})
    )


def test_cable_comes_before_its_cores(branched: Harness) -> None:
    found = cut_rows(branched)
    assert [(row.kind, row.name, row.length_mm) for row in found] == [
        ("cable", "W1", 550),
        ("core", "W1:1", 550),
        ("core", "W1:2", 550),
        ("core", "W1:3", 300),
        ("wire", "L1", 250),
        ("wire", "L2", 120),
        ("wire", "L3", 450),
        ("wire", "L4", 40),
    ]
    assert (found[0].start.place, found[0].end.place) == ("X1", "X2, SP1")
    wire = found[6]
    assert (wire.start.place, wire.start.signal) == ("X1.9", "+5V")


def test_slack_is_added_to_every_piece_but_not_to_the_drawing(branched: Harness) -> None:
    harness = edit.change_slack(branched, extra_mm=15.0, percent=3.0)
    found = rows(harness)
    assert found["L3"].length_mm == 478.5  # 450 × 1.03 + 15
    assert found["W1"].length_mm == 581.5
    with pytest.raises(DataError, match="greater than or equal to 0"):
        edit.change_slack(branched, percent=-1.0)


def test_unknown_length_stays_unknown(branched: Harness) -> None:
    harness = edit.change(branched, "segments", "S2", length_mm=None)
    harness = edit.change_slack(harness, extra_mm=15.0)
    found = rows(harness)
    assert found["W1:1"].length_mm is None
    assert found["W1"].length_mm is None, "one core is not known, so the cable is not either"
    assert found["W1:3"].length_mm == 315
    lengths = {row[2]: row[6] for row in cut_report(harness).rows}
    assert lengths["W1"] == "?"


def test_terminals_of_the_contact_win_over_those_of_the_connector(branched: Harness) -> None:
    pin = PinRef(connector="X1", pin="9")
    harness = with_part(branched, "P1", "TEST-T1", target=pin)
    harness = with_part(harness, "P2", "TEST-S1", target=pin, kind=AccessoryKind.SEAL)
    harness = with_part(harness, "P3", "TEST-T2", target=ConnectorRef(connector="X1"))
    harness = with_part(
        harness, "P4", "TEST-TUBE", target=ConnectorRef(connector="X1"), kind=AccessoryKind.CONDUIT
    )
    found = rows(harness)
    assert found["L3"].start.terminals == ("TEST-T1", "TEST-S1")
    assert found["W1:1"].start.terminals == ("TEST-T2",)
    assert found["W1:1"].end.terminals == ()


def test_shield_and_free_ends_are_in_the_list(shielded: Harness) -> None:
    found = rows(shielded)
    assert found["W1:shield"].kind == "shield"
    assert any(row.end.place.startswith("free (") for row in found.values())


# --- labels --------------------------------------------------------------------------------


def test_every_end_has_a_label(branched: Harness) -> None:
    texts = {(label.piece, label.place): label.text for label in labels(branched)}
    assert texts["L3", "X1.9"] == "L3 X1.9/X3.1"
    assert texts["L3", "X3.1"] == "L3 X3.1/X1.9"
    assert len(texts) == 2 * len(cut_rows(branched))


def test_template_of_the_project_is_used(branched: Harness) -> None:
    template = "{number} {near_signal}>{far_signal} {color} {length} {revision}"
    harness = edit.change_harness(branched, label_template=template)
    texts = {(label.piece, label.place): label.text for label in labels(harness)}
    assert texts["L3", "X1.9"] == "AW-0001 +5V>+ RD 450 A"


@pytest.mark.parametrize("template", ["{wire.__class__}", "{0}", "{}", "{signal}"])
def test_unknown_field_is_refused(branched: Harness, template: str) -> None:
    harness = edit.change_harness(branched, label_template=template)
    with pytest.raises(DataError, match="a label has no field"):
        labels(harness)


def test_reports_have_one_cell_for_every_heading(branched: Harness) -> None:
    for make in (cut_report, label_report):
        for language in ("en", "ru"):
            report = make(edit.change_drawing(branched, language=language))
            assert len(set(report.header)) == len(report.header)
            assert {len(row) for row in report.rows} == {len(report.header)}


@given(harnesses())
def test_any_harness_can_be_cut(harness: Harness) -> None:
    found = cut_rows(harness)
    used = {row.name for row in found if row.kind != "cable"}
    assert len(used) == len(harness.connections)
    assert len(labels(harness)) == 2 * len(found)
    assert DEFAULT_LABEL
    # The bill of materials and the cut list must have the same totals.
    pieces = [row for row in found if row.kind in {"cable", "wire"}]
    cut = sum(row.length_mm or 0 for row in pieces)
    bought = sum(row.quantity for row in bom_rows(harness) if row.kind in {"cable", "wire"})
    assert cut == pytest.approx(bought)
    longest: dict[str, float] = {}
    for row in found:
        cable = row.name.rpartition(":")[0]
        if row.kind in {"core", "shield"} and row.length_mm:
            longest[cable] = max(longest.get(cable, 0), row.length_mm)
    for row in found:
        if row.kind == "cable" and row.length_mm is not None:
            assert row.length_mm >= longest[row.name], "a core would not reach its end"


# --- cables, ends and terminals ------------------------------------------------------------


def moved_core(harness: Harness, name: str, start: str, end: str) -> Harness:
    ends = assemble.all_ends(harness)
    return edit.change(harness, "connections", name, start=ends[start], end=ends[end])


def test_wire_between_contacts_of_one_node_has_no_length_yet(branched: Harness) -> None:
    harness = edit.change(branched, "connections", "C7", extra_length_mm=0.0)
    assert rows(harness)["L4"].length_mm is None, "nobody can use a wire of 0 mm"
    slack = edit.change_slack(harness, extra_mm=15.0)
    assert rows(slack)["L4"].length_mm is None, "the slack alone is not a length either"
    assert "zero-length" in {item.code for item in validate(harness)}
    assert "zero-length" not in {item.code for item in validate(branched)}


def test_cable_reaches_all_its_ends(branched: Harness) -> None:
    # No core runs the full length: X1 to SP1 is 300 mm, SP1 to X2 is 250 mm.
    harness = moved_core(branched, "C1", "X1.2", "SP1")
    harness = moved_core(harness, "C2", "SP1", "X2.2")
    found = rows(harness)
    assert (found["W1:1"].length_mm, found["W1:2"].length_mm) == (300, 250)
    assert found["W1"].length_mm == 550
    unknown = edit.change(harness, "segments", "S2", length_mm=None)
    assert rows(unknown)["W1"].length_mm is None


def test_extra_length_of_a_short_core_does_not_make_the_cable_longer(branched: Harness) -> None:
    harness = edit.change(branched, "connections", "C3", extra_length_mm=100.0)
    assert rows(harness)["W1"].length_mm == 550
    longer = edit.change(branched, "connections", "C1", extra_length_mm=100.0)
    assert rows(longer)["W1"].length_mm == 650


def test_seal_of_a_contact_does_not_hide_the_terminal_of_the_connector(branched: Harness) -> None:
    whole = ConnectorRef(connector="X1")
    pin = PinRef(connector="X1", pin="9")
    harness = with_part(branched, "P1", "TEST-T", target=whole)
    harness = with_part(harness, "P2", "TEST-S", target=pin, kind=AccessoryKind.SEAL)
    found = rows(harness)
    assert found["L3"].start.terminals == ("TEST-T", "TEST-S")
    assert found["W1:1"].start.terminals == ("TEST-T",)


def test_turned_core_does_not_mix_the_ends_of_the_cable(branched: Harness) -> None:
    turned = moved_core(branched, "C2", "X2.2", "X1.3")
    cable = rows(turned)["W1"]
    assert (cable.start.place, cable.end.place) == ("X1", "X2, SP1")


def test_only_what_is_used_is_cut(branched: Harness) -> None:
    harness, wire = assemble.add_wire(branched, "RD")
    harness, cable = assemble.add_cable(harness, branched.cable_types[0])
    assert not {wire, cable} & set(rows(harness))


def test_wrong_label_is_a_warning_before_the_export(branched: Harness) -> None:
    harness = edit.change_harness(branched, label_template="{сигнал}")
    [found] = [item for item in validate(harness) if item.code == "label-field"]
    assert "a label has no field сигнал" in found.message


# --- cables with splices and branches ------------------------------------------------------


def test_cable_with_a_splice_in_its_middle(branched: Harness) -> None:
    harness = moved_core(branched, "C1", "X1.2", "SP1")
    harness = moved_core(harness, "C2", "SP1", "X2.2")
    harness = edit.remove(harness, "connections", "C3")
    cable = rows(harness)["W1"]
    assert (cable.start.place, cable.end.place) == ("X1", "X2"), "the splice is inside"
    assert labels(harness)[0].text == "W1 X1/X2"
    for name in ("C1", "C2"):
        harness = edit.change(harness, "connections", name, extra_length_mm=50.0)
    assert rows(harness)["W1"].length_mm == 650, "both cores need their extra length"


@pytest.mark.parametrize(
    ("place", "length"),
    [
        (ExtraPlace.CONNECTOR, 550 + 50 + 30),  # extra length at both connectors
        (ExtraPlace.SPLICE, 550),  # extra length at the splice is inside the cable
        (ExtraPlace.BOTH, 550 + 25 + 15),
    ],
)
def test_place_of_the_extra_length_counts_for_a_cable_with_a_splice_inside(
    branched: Harness, place: ExtraPlace, length: float
) -> None:
    harness = moved_core(branched, "C1", "X1.2", "SP1")
    harness = moved_core(harness, "C2", "SP1", "X2.2")
    harness = edit.remove(harness, "connections", "C3")
    harness = edit.change(harness, "connections", "C1", extra_length_mm=50.0)
    harness = edit.change(harness, "connections", "C2", extra_length_mm=30.0)
    assert harness.slack.extra_length_place is ExtraPlace.CONNECTOR, "as most programs and shops do"
    found = rows(edit.change_slack(harness, extra_length_place=place))
    assert found["W1"].length_mm == length
    assert [found[f"W1:{core}"].length_mm for core in "12"] == [350, 280], "a core gets all of it"


@pytest.mark.parametrize("place", ExtraPlace)
def test_cable_is_never_shorter_than_its_cores(branched: Harness, place: ExtraPlace) -> None:
    harness = moved_core(branched, "C1", "X1.2", "SP1")
    harness = moved_core(harness, "C2", "SP1", "X2.2")
    harness = edit.remove(harness, "connections", "C3")
    harness = edit.change(harness, "connections", "C1", extra_length_mm=1000.0)
    found = rows(edit.change_slack(harness, extra_length_place=place))
    assert (found["W1"].length_mm or 0) >= (found["W1:1"].length_mm or 0) == 1300


def test_cable_to_two_branches_is_as_long_as_the_longer_core(branched: Harness) -> None:
    harness = edit.change(branched, "segments", "S1", length_mm=100.0)
    harness = edit.change(harness, "segments", "S3", length_mm=300.0)
    harness = moved_core(harness, "C3", "X1.5", "X3.2")
    found = rows(harness)
    assert [found[f"W1:{core}"].length_mm for core in "123"] == [350, 350, 400]
    assert found["W1"].length_mm == 400, "no core runs from X2 to X3"
    assert (found["W1"].start.place, found["W1"].end.place) == ("X1", "X2, X3")


def test_ends_of_a_cable_are_known_without_lengths(branched: Harness) -> None:
    harness = moved_core(branched, "C1", "X1.2", "SP1")
    harness = moved_core(harness, "C2", "SP1", "X2.2")
    harness = edit.remove(harness, "connections", "C3")
    for name in ("S1", "S2"):
        harness = edit.change(harness, "segments", name, length_mm=None)
    cable = rows(harness)["W1"]
    assert (cable.start.place, cable.end.place, cable.length_mm) == ("X1", "X2", None)


def test_free_end_is_called_in_the_language_of_the_drawing(shielded: Harness) -> None:
    russian = edit.change_drawing(shielded, look=2, language="ru")
    assert any("свободный" in str(row[3]) for row in label_report(russian).rows)
    assert not any("free" in str(cell) for row in label_report(russian).rows for cell in row)
