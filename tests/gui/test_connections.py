"""The table of connections, and joining a range of contacts."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from tests.gui.conftest import Answers
from tests.gui.test_properties import row as row_of

from ariwire.app.fields import ChoiceEditor
from ariwire.app.grid import Grid
from ariwire.app.main_window import MainWindow
from ariwire.core.cells import format_cells
from ariwire.core.compare import update_type
from ariwire.core.edit import change_slack, get
from ariwire.core.model import CoreRef, PinRef
from ariwire.core.tables import end_name

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture
def table_window(window: MainWindow) -> MainWindow:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.show()
    window.tabs.setCurrentWidget(window.connections)
    return window


def column(window: MainWindow, number: int) -> list[str]:
    return [row[number] for row in window.connections.grid.model.rows[:-1]]


def test_every_connection_has_a_row(table_window: MainWindow) -> None:
    rows = table_window.connections.grid.model.rows
    assert rows[0] == ("C1", "X1.2", "X2.3", "W1:1", "WH", "0.5", "", "550")
    assert column(table_window, 0) == [f"C{number}" for number in range(1, 8)]
    assert rows[-1] == ("",) * 8, "for a new one"
    assert table_window.connections.count.text() == "7"


def test_rows_are_filtered_and_sorted(table_window: MainWindow) -> None:
    panel = table_window.connections
    panel.search.setText("x2 w1")
    assert column(table_window, 0) == ["C1", "C2"]
    assert panel.count.text() == "2 of 7"
    panel.search.clear()
    panel.sort(1)
    names = column(table_window, 1)
    assert names == ["SP1", "SP1", "X1.2", "X1.3", "X1.5", "X1.9", "X2.7"]
    panel.sort(1)
    assert column(table_window, 1) == names[::-1]
    panel.sort(7)
    assert column(table_window, 7) == ["40", "120", "250", "300", "450", "550", "550"]


def test_cell_is_changed_in_a_sorted_table(table_window: MainWindow) -> None:
    panel = table_window.connections
    panel.sort(7)
    panel.grid.change({(4, 4): "BU", (4, 5): "1"})
    wire = get(table_window.document.harness, "wires", "L3")
    assert (wire.color, wire.area_mm2) == ("BU", 1.0)
    assert table_window.document.stack.count() == 1


def test_wrong_cell_is_explained_and_nothing_changes(table_window: MainWindow) -> None:
    before = table_window.document.harness
    grid = table_window.connections.grid
    assert not grid.change({(0, 3): "L3"})
    assert "L3 would be used by C1 and C6" in grid.message.text()
    assert not grid.change({(0, 4): "RD"})
    assert "belong to the type of the cable" in grid.message.text()
    assert table_window.document.harness is before


def test_new_connection_waits_for_both_ends(table_window: MainWindow) -> None:
    grid = table_window.connections.grid
    assert grid.change({(7, 1): "X1.1"})
    assert table_window.document.stack.count() == 0
    assert grid.model.rows[-1][1] == "X1.1"
    assert not grid.change({(7, 2): "X1.1"})
    assert "both ends are the same" in grid.message.text()
    assert grid.model.rows[-1][1] == "X1.1", "what was typed stays"
    assert grid.change({(7, 2): "X2.1"})
    assert table_window.document.harness.connections[-1].end == PinRef(connector="X2", pin="1")
    assert table_window.selection.owner == ("connections", "C8")
    assert grid.model.rows[-1] == ("",) * 8


def test_pasted_table_makes_connections_in_one_step(table_window: MainWindow) -> None:
    grid = table_window.connections.grid
    grid.view.setCurrentIndex(grid.model.index(7, 1))
    QGuiApplication.clipboard().setText("X1.1\tX2.1\tDOOR-1\tRD\t0,5\nX1.4\tX2.4\tW1:4\nX1.6\tX2.6")
    grid.paste()
    assert grid.message.isHidden(), grid.message.text()
    harness = table_window.document.harness
    assert len(harness.connections) == 10
    assert get(harness, "wires", "DOOR-1").area_mm2 == 0.5
    assert table_window.document.stack.count() == 1


def test_row_and_drawing_share_the_selection(table_window: MainWindow) -> None:
    table_window.activateWindow()
    grid = table_window.connections.grid
    table_window.selection.set(("connections", "C3"))
    assert grid.view.currentIndex().row() == 2
    grid.view.setFocus()
    grid.view.setCurrentIndex(grid.model.index(4, 1))
    assert table_window.selection.owner == ("connections", "C5")
    table_window.actions_["delete"].trigger()
    assert column(table_window, 0) == ["C1", "C2", "C3", "C4", "C6", "C7"]


def test_broken_harness_is_shown_too(table_window: MainWindow) -> None:
    table_window.do("Break", lambda harness: harness.model_copy(update={"segments": ()}))
    assert "?" in column(table_window, 7)
    table_window.do("Break", lambda harness: harness.model_copy(update={"cables": ()}))
    assert column(table_window, 3)[0] == "W1:1", "the name tells what is lost"


# --- joining a range of contacts -----------------------------------------------------------


def test_contacts_are_joined_in_a_row(window: MainWindow) -> None:
    window.new_project()
    part = window.workspace.catalog.connector("DSUB-9")
    assert part is not None
    assert "Add two connectors first" in window.actions_["range"].toolTip()
    window.parts.add_part(part)
    window.parts.add_part(part)
    window.selection.set(("connectors", "X1"))
    dialog = window.editing.join_range()
    assert dialog.count.value() == 9
    dialog.count.setValue(3)
    dialog.pins[1].setCurrentText("4")
    assert dialog.shown.text() == "X1.1 – X2.4, X1.2 – X2.5, X1.3 – X2.6"
    dialog.color.setText("RD")
    dialog.area.setText("AWG 20")
    steps = window.document.stack.count()
    dialog.accept()
    harness = window.document.harness
    assert [item.start for item in harness.connections] == [
        PinRef(connector="X1", pin=number) for number in "123"
    ]
    assert {(wire.color, wire.area_mm2) for wire in harness.wires} == {("RD", 0.518)}
    assert window.document.stack.count() == steps + 1


def test_cores_of_a_cable_join_contacts(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    dialog = window.editing.join_range()
    dialog.cable.setCurrentIndex(1)
    assert not dialog.color.isEnabled()
    dialog.count.setValue(2)
    assert "all cores of W1 are used" in dialog.message.text()
    assert not dialog.join_button.isEnabled()
    dialog.count.setValue(1)
    assert dialog.join_button.isEnabled()
    dialog.accept()
    conductor = window.document.harness.connections[-1].conductor
    assert conductor == CoreRef(cable="W1", core="4")


def test_too_long_row_is_explained(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    dialog = window.editing.join_range()
    dialog.connectors[1].setCurrentIndex(2)
    dialog.count.setValue(5)
    assert "X3 has only 2 contacts" in dialog.message.text()
    dialog.count.setValue(1)
    dialog.area.setText("thick")
    assert "not a positive number" in dialog.message.text()


def test_cut_length_has_the_slack_of_the_project(table_window: MainWindow) -> None:
    table_window.do("Slack", lambda harness: change_slack(harness, extra_mm=15.0, percent=3.0))
    assert column(table_window, 7)[5] == "478.5"


def test_extra_length_can_be_set_to_zero(table_window: MainWindow) -> None:
    grid = table_window.connections.grid
    assert grid.change({(5, 6): "0"}), grid.message.text()
    connection = get(table_window.document.harness, "connections", "C6")
    assert connection.extra_length_mm == 0


def paste(window: MainWindow, text: str, place: tuple[int, int]) -> str:
    """Paste a text, starting at a cell; return the message of the table."""
    grid = window.connections.grid
    grid.view.setFocus()
    grid.view.setCurrentIndex(grid.model.index(*place))
    QGuiApplication.clipboard().setText(text)
    grid.paste()
    return grid.message.text()


def copied(window: MainWindow, columns: int = 8) -> list[list[str]]:
    return [list(row[:columns]) for row in window.connections.grid.model.rows[:-1]]


def test_rows_pasted_in_another_order_are_refused(table_window: MainWindow) -> None:
    before = table_window.document.harness
    text = format_cells(copied(table_window, 3))
    table_window.connections.sort(1)
    assert "Row 1: the clipboard has C1, the table has C4" in paste(table_window, text, (0, 0))
    assert table_window.document.harness is before
    table_window.connections.sort(0)
    assert not paste(table_window, text, (0, 0))
    assert table_window.document.harness is before


def test_pasted_colour_follows_the_new_wire(table_window: MainWindow) -> None:
    rows = copied(table_window)
    assert (rows[3][3:5], rows[5][3:5]) == (["L1", "GNYE"], ["L3", "RD"])
    rows[3][3], rows[5][3] = "L3", "L1"
    assert not paste(table_window, format_cells(rows), (0, 0))
    after = copied(table_window)
    assert (after[3][3:5], after[5][3:5]) == (["L3", "GNYE"], ["L1", "RD"])
    assert table_window.document.stack.count() == 1


def test_cores_exchanged_in_a_pasted_table_keep_their_own_colours(
    table_window: MainWindow,
) -> None:
    rows = copied(table_window)
    colours = {row[3]: row[4] for row in rows}
    rows[0][3], rows[1][3] = rows[1][3], rows[0][3]
    assert not paste(table_window, format_cells(rows), (0, 0))
    assert {row[3]: row[4] for row in copied(table_window)} == colours


def test_f2_opens_the_cell_and_not_the_name(table_window: MainWindow) -> None:
    grid = table_window.connections.grid
    grid.view.setFocus()
    grid.view.setCurrentIndex(grid.model.index(5, 4))
    QTest.keyClick(grid.view, Qt.Key.Key_F2)
    cell = QApplication.focusWidget()
    assert cell is not None
    QTest.keyClicks(cell, "BU")
    QTest.keyClick(cell, Qt.Key.Key_Return)
    QApplication.processEvents()  # Qt closes the cell in a later event
    assert get(table_window.document.harness, "wires", "L3").color == "BU"
    assert column(table_window, 0) == [f"C{number}" for number in range(1, 8)]


def test_sorted_column_is_filled_from_top_to_bottom(table_window: MainWindow) -> None:
    panel = table_window.connections
    panel.sort(4)
    names = column(table_window, 0)
    wires = [row for row, name in enumerate(column(table_window, 3)) if ":" not in name]
    for row, colour in zip(wires, ("YE", "BK", "RD"), strict=False):
        assert panel.grid.change({(row, 4): colour})
        assert column(table_window, 0) == names, "the rows stay while the user fills them"
        assert column(table_window, 4)[row] == colour
    panel.sort(4)
    panel.sort(4)
    assert column(table_window, 4) == sorted(column(table_window, 4))


def test_new_rows_are_seen_in_a_filtered_table(table_window: MainWindow) -> None:
    panel = table_window.connections
    panel.search.setText("x2 w1")
    rows = [["X1.1", "X2.1"], ["X1.4", "X2.4"], ["X1.6", "X2.6"]]
    assert not paste(table_window, format_cells(rows), (0, 1))
    assert column(table_window, 0) == ["C1", "C2", "C8"]
    assert panel.count.text() == "3 of 8"
    panel.search.setText("x2 w1 ")
    assert column(table_window, 0) == ["C1", "C2"], "the user has filtered again"


# --- keyboard input ------------------------------------------------------------------------


def click(grid: Grid, row: int, column: int) -> None:
    place = grid.view.visualRect(grid.model.index(row, column)).center()
    QTest.mouseClick(
        grid.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, place
    )
    QApplication.processEvents()


def focused() -> QWidget:
    widget = QApplication.focusWidget()
    assert widget is not None
    return widget


def type_text(text: str, key: Qt.Key = Qt.Key.Key_Tab) -> None:
    """Type a text and leave the cell; the first letter opens the editor."""
    for letter in text:
        QTest.keyClicks(focused(), letter)
    QTest.keyClick(focused(), key)
    QApplication.processEvents()


def ends(window: MainWindow) -> dict[str, tuple[str, str]]:
    return {
        item.id: (end_name(item.start), end_name(item.end))
        for item in window.document.harness.connections
    }


@pytest.fixture
def wide(table_window: MainWindow) -> MainWindow:
    table_window.resize(1500, 950)
    QApplication.processEvents()
    return table_window


@pytest.mark.parametrize("column", [0, 1])
def test_typed_new_row_does_not_touch_the_selected_connection(
    wide: MainWindow, column: int
) -> None:
    grid, before = wide.connections.grid, ends(wide)
    if column:
        wide.connections.sort(column)
    click(grid, 0, 2)  # select a connection
    click(grid, 7, 1)  # then go to the empty row
    assert wide.selection.owner == ()
    for start, end in (("X1.1", "X2.1"), ("X1.4", "X2.4")):
        type_text(start)
        type_text(end)
        click(grid, len(ends(wide)), 1)
    after = ends(wide)
    assert {name: after[name] for name in before} == before
    assert (after["C8"], after["C9"]) == (("X1.1", "X2.1"), ("X1.4", "X2.4"))


def test_command_in_the_empty_row_does_not_delete_what_was_selected(wide: MainWindow) -> None:
    grid, before = wide.connections.grid, ends(wide)
    click(grid, 0, 2)
    click(grid, 7, 1)
    assert not wide.actions_["delete"].isEnabled()
    wide.actions_["delete"].trigger()
    assert ends(wide) == before


def test_unfinished_row_is_told_and_stays_in_its_project(
    wide: MainWindow, answers: Answers, tmp_path: Path
) -> None:
    grid = wide.connections.grid
    click(grid, 7, 1)
    type_text("X1.1")
    answers.file = tmp_path / "a.ariwire"
    wide.actions_["save_as"].trigger()
    assert "Saved without the new row" in wide.statusBar().currentMessage()
    wide.new_project()
    assert answers.asked[-1][:2] == ("confirm", "The new row of the table is not finished")
    assert grid.model.rows[-1][1] == "X1.1", "the user wants to go on with it"
    answers.confirm_answer = True
    wide.new_project()
    assert wide.connections.grid.model.rows == [("",) * 8]


def test_connection_with_a_lost_core_is_repaired_in_the_table(wide: MainWindow) -> None:
    old = wide.document.harness.cable_types[0]
    wide.do(
        "Type",
        lambda harness: update_type(harness, old.model_copy(update={"cores": old.cores[1:]})),
    )
    grid = wide.connections.grid
    assert grid.model.rows[0][3] == "W1:1"
    assert grid.change({(0, 3): "W1:4"}), grid.message.text()
    assert get(wide.document.harness, "connections", "C1").conductor == CoreRef(
        cable="W1", core="4"
    )


def test_new_wire_does_not_take_a_name_from_another_row(wide: MainWindow) -> None:
    grid = wide.connections.grid
    grid.view.setCurrentIndex(grid.model.index(7, 1))
    QGuiApplication.clipboard().setText("X1.4\tX2.4\t\tRD\t0.5\r\nX1.6\tX2.6\tL5\tBU\t0.5\r\n")
    grid.paste()
    assert grid.message.isHidden(), grid.message.text()
    wires = {item.id: item.color for item in wide.document.harness.wires}
    assert (wires["L5"], wires["L6"]) == ("BU", "RD")


def test_lost_core_has_its_name_in_the_properties(wide: MainWindow) -> None:
    old = wide.document.harness.cable_types[0]
    fewer = old.model_copy(update={"cores": old.cores[1:]})
    wide.do("Type", lambda harness: update_type(harness, fewer))
    wide.selection.set(("connections", "C1"))
    editor = row_of(wide, "conductor").editor
    assert isinstance(editor, ChoiceEditor)
    assert editor.box.currentText() == "W1:1"


def test_connectors_of_a_row_change_places(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.selection.set(("connectors", "X2"))
    dialog = window.editing.join_range()
    first, second = dialog.connectors
    assert (first.currentData(), second.currentData()) == ("X2", "X3")
    first.setCurrentIndex(first.findData("X3"))
    assert (first.currentData(), second.currentData()) == ("X3", "X2")
    assert dialog.pins[0].count() == 2, "the contacts of X3"
    second.setCurrentIndex(second.findData("X1"))
    assert (first.currentData(), second.currentData()) == ("X3", "X1")
    dialog.reject()
