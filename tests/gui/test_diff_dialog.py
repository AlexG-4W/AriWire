"""The open harness is compared with the saved one and with another file."""

from pathlib import Path

from tests.gui.conftest import Answers

from ariwire import services
from ariwire.app.main_window import MainWindow
from ariwire.core import edit
from ariwire.core.model import Harness

FIXTURES = Path(__file__).parents[1] / "fixtures"


def rows(window: MainWindow) -> list[str]:
    tree = window.diff_dialog.tree
    items = (tree.topLevelItem(number) for number in range(tree.topLevelItemCount()))
    return [item.text(0) for item in items if item is not None]


def test_changes_since_the_file_was_saved(window: MainWindow) -> None:
    window.new_project()
    assert not window.actions_["diff_saved"].isEnabled()
    assert "has no file yet" in window.actions_["diff_saved"].toolTip()
    window.open_project(FIXTURES / "projects/branched.ariwire")
    dialog = window.compare_saved()
    assert dialog is not None
    assert dialog.title.text() == "There are no differences"
    window.do("Label", lambda harness: edit.change(harness, "connectors", "X2", label="Main"))
    window.actions_["diff_saved"].trigger()
    assert rows(window) == ["~ changed: connector X2"]
    item = window.diff_dialog.tree.topLevelItem(0)
    line = item.child(0) if item is not None else None
    assert line is not None
    assert [line.text(column) for column in range(3)] == ["label", "Плата", "Main"]
    window.diff_dialog.tree.itemDoubleClicked.emit(line, 0)
    assert window.selection.owner == ("connectors", "X2")


def test_comparing_with_another_revision(
    window: MainWindow, answers: Answers, tmp_path: Path, branched: Harness
) -> None:
    older = tmp_path / "older.ariwire"
    services.save_project(edit.change_harness(branched, revision="0"), older)
    window.open_project(FIXTURES / "projects/branched.ariwire")
    assert window.compare_file() is None, "nothing was chosen"
    answers.file = older
    window.actions_["diff_file"].trigger()
    assert rows(window) == ["~ changed: harness"]
    answers.file = tmp_path / "missing.ariwire"
    window.compare_file()
    assert answers.asked[-1][0] == "failure"


def test_object_that_is_gone_is_not_selected(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.do("Label", lambda harness: edit.change(harness, "segments", "S3", length_mm=1.0))
    dialog = window.compare_saved()
    assert dialog is not None
    window.document.stack.undo()
    assert window.open_project(FIXTURES / "projects/minimal.ariwire")
    dialog.activated.emit(("segments", "S3"))
    assert window.selection.owner == ()
    assert "S3 is not in the project any more" in window.statusBar().currentMessage()
    window.actions_["part"].trigger()
    assert window.document.harness.accessories[0].target is None
    assert window.issues_label.text().startswith("0 error(s)")


def test_selection_does_not_outlive_its_object(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.actions_["splice"].trigger()
    assert "SP2" in window.selection.owner
    window.document.stack.undo()
    assert not window.selection.owner
