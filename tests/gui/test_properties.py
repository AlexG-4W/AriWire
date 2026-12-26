"""The selected object is edited in place."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot
from tests.gui.conftest import Answers

from ariwire.app.fields import ChoiceEditor, FlagEditor, LinesEditor, TextEditor
from ariwire.app.main_window import MainWindow
from ariwire.app.properties import Row
from ariwire.core import edit
from ariwire.core.drawing import Owner
from ariwire.core.model import (
    Accessory,
    CableRef,
    CoreRef,
    ExtraPlace,
    PinRef,
    SegmentRef,
    SpliceRef,
    WireRef,
)
from ariwire.core.parts import AccessoryKind

FIXTURES = Path(__file__).parents[1] / "fixtures"
HARNESS = ["Harness", "Drawing", "For the workshop", "List of changes"]


@pytest.fixture
def branched_window(window: MainWindow) -> MainWindow:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.show()
    return window


def row(window: MainWindow, name: str, section: int = 0) -> Row:
    return next(item for item in window.properties.sections[section].rows if item.name == name)


def type_into(window: MainWindow, name: str, text: str, section: int = 0) -> Row:
    """Replace the text of a field and press Enter."""
    found = row(window, name, section)
    assert isinstance(found.editor, TextEditor)
    found.editor.line.setFocus()
    found.editor.line.clear()
    found.editor.line.insert(text)
    QTest.keyClick(found.editor.line, Qt.Key.Key_Return)
    return found


def choose(window: MainWindow, name: str, value: object, section: int = 0) -> None:
    editor = row(window, name, section).editor
    assert isinstance(editor, ChoiceEditor)
    editor.put(value)
    editor.edited.emit()


def titles(window: MainWindow) -> list[str]:
    return [section.box.title() for section in window.properties.sections]


@pytest.mark.parametrize(
    ("owner", "expected"),
    [
        ((), HARNESS),
        (("connectors", "X1"), ["Connector X1"]),
        (("connectors", "X1", "3"), ["Connector X1"]),
        (("splices", "SP1"), ["Splice SP1"]),
        (("cables", "W1"), ["Cable W1"]),
        (("wires", "L1"), ["Wire L1"]),
        (("nodes", "N1"), ["Node N1"]),
        (("segments", "S1"), ["Segment S1"]),
        (("connections", "C1"), ["Connection C1"]),
        (("connections", "C6"), ["Connection C6", "Wire L3"]),
        (("connectors", "no such"), HARNESS),
    ],
)
def test_every_kind_of_object_has_its_fields(
    branched_window: MainWindow, owner: Owner, expected: list[str]
) -> None:
    branched_window.selection.set(owner)
    assert titles(branched_window) == expected


@pytest.mark.parametrize(
    ("owner", "name", "text", "value"),
    [
        ((), "name", "New name", "New name"),
        ((), "customer", "Test customer", "Test customer"),
        (("connectors", "X1"), "label", "Дверь", "Дверь"),
        (("splices", "SP1"), "label", "Star", "Star"),
        (("wires", "L1"), "area_mm2", "AWG 20", 0.518),
        (("wires", "L1"), "color", "BU", "BU"),
        (("nodes", "N2"), "label", "Middle", "Middle"),
        (("segments", "S1"), "length_mm", "35,5 cm", 355.0),
        (("connections", "C1"), "extra_length_mm", "20", 20.0),
        (("connections", "C1"), "end", "x2.4", PinRef(connector="X2", pin="4")),
    ],
)
def test_typed_value_gets_into_the_harness_as_one_step(
    branched_window: MainWindow, owner: Owner, name: str, text: str, value: object
) -> None:
    before = branched_window.document.harness
    branched_window.selection.set(owner)
    found = type_into(branched_window, name, text)
    harness = branched_window.document.harness
    item = edit.get(harness, owner[0], owner[1]) if owner else harness  # type: ignore[arg-type]
    assert getattr(item, name) == value
    assert found.message.isHidden()
    assert branched_window.document.stack.count() == 1
    branched_window.document.stack.undo()
    assert branched_window.document.harness == before
    assert found.editor.take() == getattr(
        edit.get(before, owner[0], owner[1]) if owner else before,  # type: ignore[arg-type]
        name,
    )


@pytest.mark.parametrize(
    ("owner", "name", "text", "message"),
    [
        ((), "name", "", "at least 1 character"),
        ((), "date", "yesterday", "is not a date"),
        (("connectors", "X1"), "id", "X2", "X2 is already used"),
        (("connectors", "X1"), "id", " ", "needs a name"),
        (("wires", "L1"), "area_mm2", "abc", "is not a positive number"),
        (("segments", "S1"), "length_mm", "0", "greater than zero"),
        (("connections", "C1"), "end", "X2.77", "there is no contact X2.77"),
    ],
)
def test_wrong_value_is_explained_next_to_the_field(
    branched_window: MainWindow, owner: Owner, name: str, text: str, message: str
) -> None:
    before = branched_window.document.harness
    branched_window.selection.set(owner)
    found = type_into(branched_window, name, text)
    assert branched_window.document.harness is before
    assert not found.message.isHidden()
    assert message in found.message.text()
    assert isinstance(found.editor, TextEditor)
    assert found.editor.line.text() == text, "the user can correct it"
    QTest.keyClick(found.editor.line, Qt.Key.Key_Escape)
    assert found.message.isHidden()
    assert branched_window.document.stack.count() == 0


def test_end_is_chosen_from_the_suggestions(branched_window: MainWindow, qtbot: QtBot) -> None:
    branched_window.selection.set(("connections", "C1"))
    editor = row(branched_window, "end").editor
    assert isinstance(editor, TextEditor)
    completer = editor.line.completer()
    completer.setCompletionPrefix("x3.")
    names = completer.completionModel()
    found = [names.data(names.index(line, 0)) for line in range(names.rowCount())]
    assert found == ["X3.1", "X3.2"]
    editor.line.setText("X3.2")
    completer.activated.emit("X3.2")
    end = PinRef(connector="X3", pin="2")
    qtbot.waitUntil(lambda: branched_window.document.harness.connections[0].end == end)


def test_renamed_object_stays_selected_and_is_followed(branched_window: MainWindow) -> None:
    branched_window.selection.set(("connectors", "X1"))
    branched_window.actions_["rename"].trigger()
    editor = row(branched_window, "id").editor
    assert isinstance(editor, TextEditor)
    assert editor.line.selectedText() == "X1"
    type_into(branched_window, "id", "DOOR")
    assert branched_window.selection.owner == ("connectors", "DOOR")
    assert titles(branched_window) == ["Connector DOOR"]
    assert branched_window.document.harness.connections[0].start == PinRef(
        connector="DOOR", pin="2"
    )
    type_into(branched_window, "label", "Left")
    assert edit.get(branched_window.document.harness, "connectors", "DOOR").label == "Left"


def test_tab_goes_to_the_next_field_after_a_change(branched_window: MainWindow) -> None:
    branched_window.activateWindow()
    branched_window.selection.set(("wires", "L1"))
    color, area = (row(branched_window, name).editor for name in ("color", "area_mm2"))
    assert isinstance(color, TextEditor)
    assert isinstance(area, TextEditor)
    color.line.setFocus()
    color.line.selectAll()
    QTest.keyClicks(color.line, "BK")
    QTest.keyClick(color.line, Qt.Key.Key_Tab)
    assert edit.get(branched_window.document.harness, "wires", "L1").color == "BK"
    assert QApplication.focusWidget() is area.line


def test_used_conductors_are_shown_but_cannot_be_chosen(branched_window: MainWindow) -> None:
    branched_window.selection.set(("connections", "C1"))
    editor = row(branched_window, "conductor").editor
    assert isinstance(editor, ChoiceEditor)
    texts = [editor.box.itemText(number) for number in range(editor.box.count())]
    assert "L3 (used by C6)" in texts
    model = editor.box.model()
    states = {
        text: bool(model.flags(model.index(number, 0)) & Qt.ItemFlag.ItemIsEnabled)
        for number, text in enumerate(texts)
    }
    assert not states["L3 (used by C6)"]
    assert states["W1:4"]
    choose(branched_window, "conductor", CoreRef(cable="W1", core="4"))
    conductor = branched_window.document.harness.connections[0].conductor
    assert conductor == CoreRef(cable="W1", core="4")


def test_conductor_of_the_connection_decides_what_is_shown(branched_window: MainWindow) -> None:
    branched_window.selection.set(("connections", "C6"))
    choose(branched_window, "conductor", CoreRef(cable="W1", core="4"))
    assert titles(branched_window) == ["Connection C6"]
    branched_window.selection.set(("connections", "C1"))
    choose(branched_window, "conductor", WireRef(wire="L3"))
    assert titles(branched_window) == ["Connection C1", "Wire L3"]


def test_part_belongs_to_a_chosen_place(branched_window: MainWindow) -> None:
    part = Accessory(id="P1", kind=AccessoryKind.CONDUIT, part_number="TEST-TUBE")
    branched_window.do("Part", lambda harness: edit.add(harness, part))
    branched_window.selection.set(("accessories", "P1"))
    type_into(branched_window, "target", "S2")
    type_into(branched_window, "quantity", "2,5")
    choose(branched_window, "kind", AccessoryKind.LABEL)
    [found] = branched_window.document.harness.accessories
    assert (found.target, found.quantity, found.kind) == (
        SegmentRef(segment="S2"),
        2.5,
        AccessoryKind.LABEL,
    )


@pytest.mark.parametrize(
    ("text", "target"), [("SP1", SpliceRef(splice="SP1")), ("w1", CableRef(cable="W1"))]
)
def test_part_belongs_to_a_splice_or_a_cable(
    branched_window: MainWindow, text: str, target: SpliceRef | CableRef
) -> None:
    part = Accessory(id="P1", kind=AccessoryKind.OTHER, part_number="TEST-TUBE")
    branched_window.do("Part", lambda harness: edit.add(harness, part))
    branched_window.selection.set(("accessories", "P1"))
    type_into(branched_window, "target", text)
    assert branched_window.document.harness.accessories[0].target == target
    editor = row(branched_window, "target").editor
    assert isinstance(editor, TextEditor)
    assert editor.line.text() == text.upper()


def test_places_with_one_name_are_told_apart(branched_window: MainWindow) -> None:
    part = Accessory(id="P1", kind=AccessoryKind.OTHER, part_number="TEST-TUBE")
    branched_window.do("Name", lambda harness: edit.rename(harness, "cables", "W1", "S1"))
    branched_window.do("Part", lambda harness: edit.add(harness, part))
    branched_window.selection.set(("accessories", "P1"))
    for text, target in (
        ("S1 (cable)", CableRef(cable="S1")),
        ("S1 (segment)", SegmentRef(segment="S1")),
        ("S2", SegmentRef(segment="S2")),
    ):
        editor = type_into(branched_window, "target", text).editor
        assert branched_window.document.harness.accessories[0].target == target
        assert isinstance(editor, TextEditor)
        assert editor.line.text() == text


def test_outer_diameter_of_a_wire(branched_window: MainWindow) -> None:
    branched_window.selection.set(("wires", "L1"))
    type_into(branched_window, "outer_diameter_mm", "2,1")
    assert branched_window.document.harness.wires[0].outer_diameter_mm == 2.1
    type_into(branched_window, "outer_diameter_mm", "")
    assert branched_window.document.harness.wires[0].outer_diameter_mm is None


def test_options_of_the_drawing_are_seen_at_once(branched_window: MainWindow) -> None:
    before = len(branched_window.view.scene().items())
    choose(branched_window, "look", 2, section=1)
    choose(branched_window, "style", "sheet", section=1)
    choose(branched_window, "sheet", "A3", section=1)
    flag = row(branched_window, "pinout_table", section=1).editor
    assert isinstance(flag, FlagEditor)
    flag.box.click()
    options = branched_window.document.harness.drawing
    assert (options.look, options.style, options.sheet) == (2, "sheet", "A3")
    assert options.pinout_table
    assert branched_window.sheet_label.text() == "A3"
    assert len(branched_window.view.scene().items()) > before + 50
    choose(branched_window, "sheet", None, section=1)
    assert branched_window.document.harness.drawing.sheet is None


def test_notes_are_one_per_line(branched_window: MainWindow) -> None:
    editor = row(branched_window, "notes").editor
    assert isinstance(editor, LinesEditor)
    editor.box.setPlainText("First\n\n  Second ")
    editor.edited.emit()
    assert branched_window.document.harness.notes == ("First", "Second")


# --- copying and deleting ------------------------------------------------------------------


def test_copy_is_selected(branched_window: MainWindow) -> None:
    branched_window.selection.set(("connectors", "X1"))
    branched_window.actions_["duplicate"].trigger()
    assert branched_window.selection.owner == ("connectors", "X4")
    assert titles(branched_window) == ["Connector X4"]
    branched_window.selection.set(("connections", "C1"))
    assert not branched_window.actions_["duplicate"].isEnabled()
    assert "Select a connector" in branched_window.actions_["duplicate"].toolTip()


def test_user_sees_what_else_is_deleted(branched_window: MainWindow, answers: Answers) -> None:
    before = branched_window.document.harness
    branched_window.selection.set(("connectors", "X3"))
    branched_window.actions_["delete"].trigger()
    [(_, title, text, _)] = answers.asked
    assert title == "Delete X3?"
    assert "Wires: L2, L3" in text
    assert branched_window.document.harness is before, "the user said no"
    answers.confirm_answer = True
    branched_window.actions_["delete"].trigger()
    assert [item.id for item in branched_window.document.harness.connectors] == ["X1", "X2"]
    assert titles(branched_window) == HARNESS
    branched_window.document.stack.undo()
    assert branched_window.document.harness == before


def test_wire_on_the_drawing_is_deleted_without_a_question(
    branched_window: MainWindow, answers: Answers
) -> None:
    branched_window.selection.set(("connections", "C6"))
    branched_window.actions_["delete"].trigger()
    assert answers.asked == []
    harness = branched_window.document.harness
    assert "C6" not in [item.id for item in harness.connections]
    assert "L3" not in [item.id for item in harness.wires]


def test_nothing_to_delete_is_explained(branched_window: MainWindow) -> None:
    branched_window.selection.set(())
    for name in ("rename", "duplicate", "delete"):
        assert not branched_window.actions_[name].isEnabled()
    assert "Select an object first" in branched_window.actions_["delete"].toolTip()


def test_fields_do_not_pile_up_in_memory(branched_window: MainWindow) -> None:
    owners: list[Owner] = [("connectors", "X1"), ("wires", "L1"), ()]
    for owner in owners * 5:
        branched_window.selection.set(owner)
    QApplication.sendPostedEvents(None, 52)  # QEvent.DeferredDelete
    count = len(branched_window.findChildren(TextEditor))
    for owner in owners * 5:
        branched_window.selection.set(owner)
    QApplication.sendPostedEvents(None, 52)
    assert len(branched_window.findChildren(TextEditor)) == count


def test_extra_length_and_labels_for_the_workshop(branched_window: MainWindow) -> None:
    section = titles(branched_window).index("For the workshop")
    type_into(branched_window, "extra_mm", "2 cm", section)
    type_into(branched_window, "percent", "10", section)
    slack = branched_window.document.harness.slack
    assert (slack.extra_mm, slack.percent) == (20, 10)
    place = row(branched_window, "extra_length_place", section).editor
    assert place.take() is ExtraPlace.CONNECTOR
    place.put(ExtraPlace.BOTH)
    place.edited.emit()
    assert branched_window.document.harness.slack.extra_length_place is ExtraPlace.BOTH
    branched_window.document.stack.undo()
    assert place.take() is ExtraPlace.CONNECTOR
    found = type_into(branched_window, "label_template", "{wrong}", section)
    assert "no field wrong" in found.message.text()
    type_into(branched_window, "label_template", "{wire}", section)
    assert branched_window.document.harness.label_template == "{wire}"
    branched_window.selection.set(("connections", "C6"))
    label, _ = branched_window.properties.sections[0].facts[-1]
    assert label.text() == "515 mm", "450 × 1.1 + 20"
    branched_window.selection.set(())
    type_into(branched_window, "extra_mm", "", section)
    assert branched_window.document.harness.slack.extra_mm == 0
