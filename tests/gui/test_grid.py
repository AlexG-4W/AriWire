"""Keys, clipboard and selection work in the table as in Excel."""

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox
from pytestqt.qtbot import QtBot

from ariwire.app.grid import Changes, Column, Grid
from ariwire.core.base import DataError

COLUMNS = (
    Column("No.", 40, is_editable=False, is_key=True),
    Column("Signal"),
    Column("Role", choices=("in", "out")),
    Column("Goes to", is_editable=False),
)
ROWS = (("1", "A", "in", "X"), ("2", "B", "", ""), ("3", "", "out", ""))


class Owner:
    """Holds the rows and records every change."""

    def __init__(self, qtbot: QtBot, *, grows: bool = False) -> None:
        self.steps: list[Changes] = []
        self.rows = [list(row) for row in ROWS]
        self.grid = Grid(COLUMNS, self.write, grows=grows)
        qtbot.addWidget(self.grid)
        self.grid.resize(500, 300)
        self.grid.show()
        self.show()

    def show(self) -> None:
        self.grid.show_rows([tuple(row) for row in self.rows])

    def write(self, changes: Changes) -> None:
        if "wrong" in changes.values():
            raise DataError("wrong is not allowed")
        self.steps.append(changes)
        for (row, column), text in changes.items():
            while len(self.rows) <= row:
                self.rows.append([""] * len(COLUMNS))
            self.rows[row][column] = text
        self.show()

    def go(self, row: int, column: int) -> None:
        self.grid.view.setFocus()
        self.grid.view.setCurrentIndex(self.grid.model.index(row, column))

    def select(self, *cells: tuple[int, int]) -> None:
        self.go(*cells[0])
        for row, column in cells:
            index = self.grid.model.index(row, column)
            flag = QItemSelectionModel.SelectionFlag.Select
            self.grid.view.selectionModel().select(index, flag)

    @property
    def place(self) -> tuple[int, int]:
        index = self.grid.view.currentIndex()
        return index.row(), index.column()

    def key(self, key: Qt.Key, *, shift: bool = False) -> None:
        """Press a key in the widget with the focus: the table or the open cell."""
        keys = Qt.KeyboardModifier.ShiftModifier if shift else Qt.KeyboardModifier.NoModifier
        QTest.keyClick(QApplication.focusWidget() or self.grid.view, key, keys)
        QApplication.processEvents()  # Enter closes the cell in a later event

    def type(self, text: str) -> None:
        QTest.keyClicks(QApplication.focusWidget() or self.grid.view, text)

    def press(self, key: QKeySequence.StandardKey) -> None:
        QTest.keySequence(self.grid.view, QKeySequence(key))


@pytest.fixture
def owner(qtbot: QtBot) -> Owner:
    result = Owner(qtbot)
    result.grid.activateWindow()
    return result


def copied(text: str) -> None:
    QGuiApplication.clipboard().setText(text)


def test_typing_replaces_a_cell_and_enter_goes_down(owner: Owner) -> None:
    owner.go(0, 1)
    owner.type("R")
    owner.type("XD")
    owner.key(Qt.Key.Key_Return)
    assert owner.steps == [{(0, 1): "RXD"}]
    assert owner.place == (1, 1)
    owner.key(Qt.Key.Key_Return)
    assert owner.place == (2, 1), "Enter in a closed cell only moves"
    owner.key(Qt.Key.Key_Return, shift=True)
    assert owner.place == (1, 1)


def test_f2_edits_and_escape_forgets(owner: Owner) -> None:
    owner.go(0, 1)
    owner.key(Qt.Key.Key_F2)
    owner.type("Z")
    owner.key(Qt.Key.Key_Escape)
    assert owner.steps == []
    owner.key(Qt.Key.Key_F2)
    owner.key(Qt.Key.Key_End)
    owner.type("1")
    owner.key(Qt.Key.Key_Tab)
    assert owner.steps == [{(0, 1): "A1"}]
    assert owner.place == (0, 2), "Tab goes to the right"


def test_arrows_move(owner: Owner) -> None:
    owner.go(0, 1)
    owner.key(Qt.Key.Key_Down)
    owner.key(Qt.Key.Key_Right)
    assert owner.place == (1, 2)


def test_read_only_cell_does_not_open(owner: Owner) -> None:
    owner.go(0, 3)
    owner.type("a")
    owner.key(Qt.Key.Key_Return)
    assert owner.steps == []


def test_choices_are_offered(owner: Owner) -> None:
    owner.go(1, 2)
    owner.key(Qt.Key.Key_F2)
    [box] = owner.grid.view.findChildren(QComboBox)
    assert [box.itemText(number) for number in range(box.count())] == ["", "in", "out"]
    box.showPopup()
    QApplication.processEvents()
    shown = box.view()
    place = shown.visualRect(box.model().index(2, 0)).center()
    left, plain = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    QTest.mouseMove(shown.viewport(), place)
    QTest.mouseClick(shown.viewport(), left, plain, place)
    assert owner.steps == [{(1, 2): "out"}], "a click in the list is enough"


def test_copy_and_delete(owner: Owner) -> None:
    owner.select((0, 0), (0, 1), (1, 0), (1, 1))
    owner.press(QKeySequence.StandardKey.Copy)
    assert QGuiApplication.clipboard().text().replace("\r\n", "\n") == "1\tA\n2\tB\n"
    owner.press(QKeySequence.StandardKey.Delete)
    assert owner.steps == [{(0, 1): "", (1, 1): ""}], "numbers cannot be deleted"


def test_table_is_pasted_as_one_step(owner: Owner) -> None:
    owner.go(0, 1)
    copied("RXD\tin\nTXD\tout\nGND\t\n")
    owner.press(QKeySequence.StandardKey.Paste)
    assert owner.steps == [{(0, 1): "RXD", (1, 1): "TXD", (1, 2): "out", (2, 1): "GND", (2, 2): ""}]
    assert owner.grid.message.isHidden()


def test_copied_heading_and_right_numbers_are_accepted(owner: Owner) -> None:
    owner.go(0, 0)
    copied("No.\tSignal\n1\tRXD\n2\tTXD")
    owner.press(QKeySequence.StandardKey.Paste)
    assert owner.steps == [{(0, 1): "RXD", (1, 1): "TXD"}]


@pytest.mark.parametrize(
    ("place", "text", "message"),
    [
        ((1, 1), "A\nB\nC", "has 3 rows, but only 2 fit"),
        ((0, 2), "a\tb\tc", "has 3 columns, but only 2 fit"),
        ((0, 0), "1\tRXD\n3\tTXD", "Row 2: the clipboard has 3, the table has 2"),
        ((0, 1), "RXD\nwrong", "wrong is not allowed"),
    ],
)
def test_wrong_table_changes_nothing_and_is_explained(
    owner: Owner, place: tuple[int, int], text: str, message: str
) -> None:
    owner.go(*place)
    copied(text)
    owner.press(QKeySequence.StandardKey.Paste)
    assert owner.steps == []
    assert message in owner.grid.message.text()
    assert not owner.grid.message.isHidden()
    owner.show()
    assert owner.grid.message.isHidden()


def test_one_value_fills_the_selection(owner: Owner) -> None:
    owner.select((0, 0), (0, 1), (1, 1), (2, 1))
    copied("GND\n")
    owner.press(QKeySequence.StandardKey.Paste)
    assert owner.steps == [{(0, 1): "GND", (1, 1): "GND", (2, 1): "GND"}]


def test_table_may_grow(qtbot: QtBot) -> None:
    owner = Owner(qtbot, grows=True)
    owner.go(2, 1)
    copied("C\nD\nE")
    owner.press(QKeySequence.StandardKey.Paste)
    assert [row[1] for row in owner.rows] == ["A", "B", "C", "D", "E"]


def test_same_text_is_not_a_change(owner: Owner) -> None:
    owner.go(0, 1)
    copied("A")
    owner.press(QKeySequence.StandardKey.Paste)
    assert owner.steps == []


def test_enter_after_tab_goes_back_to_the_first_cell_of_the_row(owner: Owner) -> None:
    owner.go(0, 1)
    owner.type("A")
    owner.key(Qt.Key.Key_Tab)
    owner.type("in")
    owner.key(Qt.Key.Key_Return)
    assert owner.place == (1, 1), "as in Excel"
    owner.key(Qt.Key.Key_Tab)
    owner.key(Qt.Key.Key_Left)
    owner.key(Qt.Key.Key_Right)
    owner.key(Qt.Key.Key_Return)
    assert owner.place == (2, 2), "after an arrow Enter goes straight down"


@pytest.mark.parametrize("text", ["in", "i", "other", ""])
@pytest.mark.parametrize("row", [0, 1])
def test_enter_in_a_list_goes_down_one_row(owner: Owner, text: str, row: int) -> None:
    owner.go(row, 1)
    owner.type("Q")
    owner.key(Qt.Key.Key_Tab)
    owner.type(text)
    owner.key(Qt.Key.Key_Return)
    assert owner.place == (row + 1, 1)
    owner.go(row, 2)
    owner.type(text or "out")
    owner.key(Qt.Key.Key_Return)
    assert owner.place == (row + 1, 2)


def test_cursor_stays_when_the_table_grows(qtbot: QtBot) -> None:
    grid = Grid((Column("A"), Column("B")), lambda _: None, grows=True)
    qtbot.addWidget(grid)
    picked: list[int] = []
    grid.row_picked.connect(picked.append)
    grid.show_rows([("", "")])
    grid.view.setCurrentIndex(grid.model.index(0, 1))
    picked.clear()
    grid.show_rows([("1", "2"), ("", "")])
    assert grid.view.currentIndex() == grid.model.index(0, 1)
    grid.view.setCurrentIndex(grid.model.index(1, 1))
    picked.clear()
    grid.show_rows([("1", "2")])
    assert picked == [], "the user has not picked the row above"


def test_one_row_is_selected_also_while_ctrl_is_held(owner: Owner) -> None:
    owner.go(0, 1)
    QTest.keyPress(owner.grid.view, Qt.Key.Key_Control, Qt.KeyboardModifier.ControlModifier)
    owner.grid.select_row(2)  # as undo does
    chosen = owner.grid.view.selectionModel().selectedIndexes()
    assert [(index.row(), index.column()) for index in chosen] == [(2, 1)]


def test_no_key_is_left_from_another_test(qapp: QApplication) -> None:
    assert qapp.keyboardModifiers() == Qt.KeyboardModifier.NoModifier
