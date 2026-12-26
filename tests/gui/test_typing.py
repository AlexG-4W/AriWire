"""A text that is typed but not confirmed with Enter is never lost silently."""

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tests.gui.conftest import Answers
from tests.gui.test_properties import row

from ariwire import services
from ariwire.app.fields import LinesEditor, TextEditor
from ariwire.app.grid import Grid
from ariwire.app.main_window import MainWindow
from ariwire.app.questions import Answer
from ariwire.core.edit import change, get

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture
def opened(window: MainWindow, answers: Answers, tmp_path: Path) -> MainWindow:
    path = tmp_path / "a.ariwire"
    shutil.copy(FIXTURES / "projects/branched.ariwire", path)
    window.open_project(path)
    window.show()
    window.activateWindow()
    window.selection.set(("connectors", "X1"))
    return window


def type_only(window: MainWindow, name: str, text: str) -> TextEditor:
    """Type a text and leave the cursor in the field."""
    editor = row(window, name).editor
    assert isinstance(editor, TextEditor)
    editor.line.setFocus()
    editor.line.setText(text)
    return editor


def type_cell(grid: Grid, place: tuple[int, int], text: str) -> None:
    grid.view.setFocus()
    grid.view.setCurrentIndex(grid.model.index(*place))
    QTest.keyClick(grid.view, Qt.Key.Key_F2)
    cell = QApplication.focusWidget()
    assert cell is not None
    QTest.keyClicks(cell, text)


def saved(window: MainWindow) -> str:
    assert window.document.path is not None
    label = get(services.open_project(window.document.path), "connectors", "X1").label
    return str(label)


def test_save_takes_the_typed_text(opened: MainWindow) -> None:
    type_only(opened, "label", "NEW")
    opened.actions_["save"].trigger()
    assert saved(opened) == "NEW"
    assert not opened.document.is_modified


def test_close_asks_about_the_typed_text(opened: MainWindow, answers: Answers) -> None:
    type_only(opened, "label", "NEW")
    answers.unsaved_answer = Answer.CANCEL
    assert not opened.close()
    assert answers.asked == [("unsaved", "a.ariwire")]
    answers.unsaved_answer = Answer.SAVE
    assert opened.close()
    assert saved(opened) == "NEW"


def test_notes_and_open_cells_are_taken_too(opened: MainWindow) -> None:
    type_cell(opened.properties.pinout.grid, (0, 1), "CELL")
    opened.actions_["save"].trigger()
    signals = get(opened.document.harness, "connectors", "X1").signals
    assert signals[0].name == "CELL"
    opened.selection.set(())
    notes = row(opened, "notes").editor
    assert isinstance(notes, LinesEditor)
    notes.box.setFocus()
    notes.box.setPlainText("One note")
    opened.actions_["save"].trigger()
    assert opened.document.harness.notes == ("One note",)
    opened.tabs.setCurrentWidget(opened.connections)
    type_cell(opened.connections.grid, (5, 4), "BU")
    opened.actions_["save"].trigger()
    assert get(opened.document.harness, "wires", "L3").color == "BU"


@pytest.mark.parametrize("action", ["splice", "node", "part", "duplicate"])
def test_command_after_a_typed_text_is_a_second_step(opened: MainWindow, action: str) -> None:
    before = opened.document.harness
    type_only(opened, "label", "NEW")
    opened.actions_[action].trigger()
    assert opened.document.stack.count() == 2
    label = get(opened.document.harness, "connectors", "X1").label
    assert label == "NEW"
    opened.document.stack.undo()
    opened.document.stack.undo()
    assert opened.document.harness == before
    assert not opened.document.is_modified


def test_undo_takes_back_the_typed_text(opened: MainWindow) -> None:
    before = opened.document.harness
    type_only(opened, "label", "NEW")
    opened.document.stack.canUndoChanged.emit(True)  # undo is disabled without a step
    opened.actions_["undo"].setEnabled(True)
    opened.actions_["undo"].trigger()
    assert opened.document.harness == before
    opened.actions_["redo"].trigger()
    assert get(opened.document.harness, "connectors", "X1").label == "NEW"


def test_wrong_text_stops_the_command_and_is_explained(opened: MainWindow) -> None:
    before = opened.document.harness
    editor = type_only(opened, "id", "X2")
    for action in ("save", "splice"):
        opened.actions_[action].trigger()
        assert opened.document.harness is before
        assert editor.line.text() == "X2", "the user can correct it"
        assert "Correct the marked value" in opened.statusBar().currentMessage()
    assert "already used" in row(opened, "id").message.text()


def test_wrong_text_is_not_lost_at_the_end_without_a_question(
    opened: MainWindow, answers: Answers
) -> None:
    type_only(opened, "id", "X2")
    assert not opened.close()
    assert answers.asked[-1][:2] == ("confirm", "A typed value is not accepted")
    answers.confirm_answer = True
    assert opened.close()


def test_wrong_text_left_for_another_object_is_told(opened: MainWindow) -> None:
    type_only(opened, "id", "X2")
    opened.tree.search.setFocus()
    opened.selection.set(("connectors", "X3"))
    assert "X2 is already used" in opened.statusBar().currentMessage()


def test_change_inside_a_change_is_a_mistake(opened: MainWindow) -> None:
    errors: list[str] = []

    def nested() -> None:
        try:
            opened.document.do("Inner", lambda harness: harness.model_copy(update={"name": "B"}))
        except RuntimeError as exc:
            errors.append(str(exc))

    opened.document.changed.connect(nested)
    opened.do("Outer", lambda harness: harness.model_copy(update={"name": "A"}))
    assert errors
    assert opened.document.harness.name == "A"
    assert opened.document.stack.count() == 1


@pytest.mark.parametrize(("name", "text"), [("label", "Bench 2"), ("id", "X9")])
def test_undo_right_after_enter_takes_the_value_back(
    opened: MainWindow, name: str, text: str
) -> None:
    before = opened.document.harness
    editor = row(opened, name).editor
    assert isinstance(editor, TextEditor)
    editor.line.setFocus()
    editor.line.selectAll()
    QTest.keyClicks(editor.line, text)
    QTest.keyClick(editor.line, Qt.Key.Key_Return)
    assert opened.document.harness != before
    editor = row(opened, name).editor
    assert isinstance(editor, TextEditor)
    QTest.keyClick(editor.line, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert opened.document.harness == before, "the field alone would change its text"
    editor = row(opened, name).editor
    assert isinstance(editor, TextEditor)
    assert editor.line.text() == {"label": "Стенд", "id": "X1"}[name]


def test_undo_while_typing_only_changes_the_text(opened: MainWindow) -> None:
    opened.do("Before", lambda harness: change(harness, "connectors", "X2", label="Before"))
    editor = row(opened, "label").editor
    assert isinstance(editor, TextEditor)
    editor.line.setFocus()
    QTest.keyClicks(editor.line, "abc")
    QTest.keyClick(editor.line, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert editor.line.text() == "Стенд"
    stack = opened.document.stack
    assert (stack.count(), stack.index()) == (1, 1), "the project has not seen the text at all"
