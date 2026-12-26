"""The contacts of a connector and the list of changes in the window."""

import datetime
from pathlib import Path

import pytest
from PySide6.QtGui import QGuiApplication

from ariwire.app.grid import Grid
from ariwire.app.main_window import MainWindow
from ariwire.core.edit import get
from ariwire.core.parts import PinRole

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture
def connector_window(window: MainWindow) -> MainWindow:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.show()
    window.selection.set(("connectors", "X1"))
    return window


def go(grid: Grid, row: int, column: int) -> None:
    grid.view.setFocus()
    grid.view.setCurrentIndex(grid.model.index(row, column))


def test_table_tells_everything_about_a_contact(connector_window: MainWindow) -> None:
    grid = connector_window.properties.pinout.grid
    assert len(grid.model.rows) == 9
    assert grid.model.rows[2] == ("3", "TXD", "out", "", "X2.2")
    connector_window.selection.set(("connectors", "X2"))
    assert grid.model.rows[6][4] == "X2.8", "a loop"


def test_pasted_pinout_is_one_step(connector_window: MainWindow) -> None:
    before = connector_window.document.harness
    grid = connector_window.properties.pinout.grid
    go(grid, 0, 0)
    QGuiApplication.clipboard().setText(
        "\n".join(f"{number}\tS{number}\tвход\tНомер {number}" for number in range(1, 10))
    )
    grid.paste()
    signals = get(connector_window.document.harness, "connectors", "X1").signals
    assert [signal.name for signal in signals] == [f"S{number}" for number in range(1, 10)]
    assert {signal.role for signal in signals} == {PinRole.IN}
    assert signals[8].description == "Номер 9"
    assert connector_window.document.stack.count() == 1
    connector_window.document.stack.undo()
    assert connector_window.document.harness == before


def test_unknown_role_is_explained_below_the_table(connector_window: MainWindow) -> None:
    before = connector_window.document.harness
    grid = connector_window.properties.pinout.grid
    assert not grid.change({(0, 2): "sideways"})
    assert "unknown role sideways" in grid.message.text()
    assert connector_window.document.harness is before


def test_contact_is_selected_in_the_table_and_on_the_drawing(connector_window: MainWindow) -> None:
    connector_window.activateWindow()
    grid = connector_window.properties.pinout.grid
    connector_window.selection.set(("connectors", "X1", "5"))
    assert grid.view.currentIndex().row() == 4
    go(grid, 2, 1)
    assert connector_window.selection.owner == ("connectors", "X1", "3")


def test_connector_of_a_missing_type_can_be_shown(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.do("Break", lambda harness: harness.model_copy(update={"connector_types": ()}))
    window.selection.set(("connectors", "X1"))
    grid = window.properties.pinout.grid
    assert grid.model.rows == []
    assert "DSUB-9 is not in the project" in grid.message.text()


def test_connector_is_shown_when_a_wire_is_broken(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.do("Break", lambda harness: harness.model_copy(update={"cables": ()}))
    window.selection.set(("connectors", "X1"))
    assert len(window.properties.pinout.grid.model.rows) == 9


def test_list_of_changes_grows_and_shrinks(window: MainWindow) -> None:
    window.open_example()
    grid = window.properties.revisions.grid
    assert [row[0] for row in grid.model.rows] == ["A", ""]
    grid.change({(1, 0): "B", (1, 1): "26.12.2026", (1, 2): "Longer cable"})
    second = window.document.harness.revisions[1]
    assert (second.revision, second.date) == ("B", datetime.date(2026, 12, 26))
    assert [row[0] for row in grid.model.rows] == ["A", "B", ""]
    assert not grid.change({(2, 2): "Without a number"})
    assert "Write the revision first" in grid.message.text()
    assert not grid.change({(2, 0): "C", (2, 1): "soon"})
    assert "soon is not a date" in grid.message.text()
    grid.change(dict.fromkeys([(0, column) for column in range(4)], ""))
    assert [item.revision for item in window.document.harness.revisions] == ["B"]
