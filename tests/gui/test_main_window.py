"""The main window on the offscreen platform (QT_QPA_PLATFORM=offscreen)."""

import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGraphicsScene
from pytestqt.qtbot import QtBot
from tests.gui.conftest import Answers
from tests.gui.test_properties import row
from tests.samples import busy_harness

from ariwire import services
from ariwire.app.fields import TextEditor
from ariwire.app.main import _quoted, _unquoted
from ariwire.app.main_window import MainWindow
from ariwire.app.questions import Answer
from ariwire.core.base import DataError
from ariwire.core.drawing import Drawing
from ariwire.core.edit import change_drawing, change_harness
from ariwire.core.model import Harness

FIXTURES = Path(__file__).parents[1] / "fixtures"

CYRILLIC = r"C:\Чертежи с пробелом\жгут 50%.ariwire"

# Starts the real program, prints the project that it was asked to open and quits.
START = """
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from ariwire.app import main, main_window

def open_project(window, path):
    print(ascii(str(path)))
    QTimer.singleShot(0, QApplication.quit)

main_window.MainWindow.open_project = open_project
sys.exit(main.main())
"""


def test_project_is_shown(window: MainWindow, workspace: services.Workspace) -> None:
    path = FIXTURES / "projects/branched.ariwire"
    assert window.open_project(path)
    drawing = services.draw(workspace, services.open_project(path))
    assert len(window.view.scene().items()) == len(drawing.shapes)
    assert window.windowTitle() == "branched.ariwire — AriWire"


def test_number_of_warnings_is_shown(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    assert window.issues_label.text() == "0 error(s), 0 warning(s)"
    assert window.problems.list.item(0).text() == "No problems found"
    window.open_project(FIXTURES / "projects/shielded.ariwire")
    assert window.issues_label.text() == "0 error(s), 3 warning(s)"
    assert "Warning: W1:1 has no cross-section" in window.problems.list.item(0).text()


def filled(window: MainWindow) -> float:
    """Return the share of the view that the drawing takes; above 1 it does not fit."""
    view = window.view
    box = view.mapFromScene(view.sceneRect()).boundingRect()
    return max(box.width() / view.viewport().width(), box.height() / view.viewport().height())


@pytest.mark.parametrize("size", [(1800, 1100), (1024, 640), (1100, 1200)])
def test_drawing_fits_the_window_after_resizing(
    qtbot: QtBot, window: MainWindow, size: tuple[int, int]
) -> None:
    window.show()
    window.open_project(FIXTURES / "projects/branched.ariwire")
    assert filled(window) == pytest.approx(1, abs=0.02)
    window.resize(*size)
    qtbot.waitUntil(lambda: (window.width(), window.height()) == size)
    qtbot.waitUntil(lambda: filled(window) == pytest.approx(1, abs=0.02), timeout=1000)


def test_previous_drawing_does_not_stay_in_memory(qtbot: QtBot, window: MainWindow) -> None:
    for _ in range(3):
        window.open_project(FIXTURES / "projects/minimal.ariwire")
        window.open_project(FIXTURES / "projects/branched.ariwire")
    qtbot.waitUntil(lambda: len(window.view.findChildren(QGraphicsScene)) == 1, timeout=1000)
    assert window.view.scene().items()


def test_unreadable_file_keeps_the_current_project(window: MainWindow, answers: Answers) -> None:
    window.open_project(FIXTURES / "projects/minimal.ariwire")
    scene = window.view.scene()
    assert not window.open_project(FIXTURES / "broken/broken-json.ariwire")
    [(kind, title, text)] = answers.asked
    assert (kind, title) == ("failure", "Cannot open the project")
    assert "not valid JSON" in text
    assert window.view.scene() is scene
    assert window.windowTitle() == "minimal.ariwire — AriWire"


def test_harness_with_errors_is_opened_to_be_corrected(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/minimal.ariwire")
    assert window.open_project(FIXTURES / "broken/invalid-unknown-pin.ariwire")
    assert window.issues_label.text() == "1 error(s), 0 warning(s)"
    assert not window.banner.isHidden()
    assert window.banner.text().startswith("There is no drawing")
    assert "unknown pin X1.9" in window.banner.text()
    assert window.sheet_label.text() == ""
    assert window.view.scene() is None, "the drawing of the previous project must not stay"
    window.open_project(FIXTURES / "projects/minimal.ariwire")
    assert window.banner.isHidden()


# --- files ---------------------------------------------------------------------------------


def test_empty_window_shows_the_first_steps(window: MainWindow) -> None:
    assert window.pages.currentIndex() == 0
    assert not window.actions_["save"].isEnabled()
    assert "Open or create a project first" in window.actions_["save"].toolTip()
    window.welcome_buttons["example"].click()
    assert window.pages.currentIndex() == 1
    assert window.document.path is None
    assert not window.document.is_modified
    assert window.issues_label.text() == "0 error(s), 0 warning(s)"
    assert window.sheet_label.text() == "A4"


def test_new_project_is_saved_under_a_chosen_name(
    window: MainWindow, answers: Answers, tmp_path: Path
) -> None:
    window.new_project()
    assert window.document.harness.drawing.look == 2
    window.do("Rename", lambda harness: change_harness(harness, name="A: b?"))
    assert window.windowTitle() == "*A: b? — AriWire"
    answers.file = tmp_path / "жгут"
    window.actions_["save"].trigger()
    assert answers.asked[-1][2] == "A_ b_.ariwire", "Windows forbids some signs"
    assert services.open_project(tmp_path / "жгут.ariwire").name == "A: b?"
    assert window.windowTitle() == "жгут.ariwire — AriWire"
    window.do("Rename", lambda harness: change_harness(harness, name="Second"))
    asked = len(answers.asked)
    window.actions_["save"].trigger()
    assert len(answers.asked) == asked, "the name is known now"
    assert services.open_project(tmp_path / "жгут.ariwire").name == "Second"


def test_failed_save_is_told_and_nothing_is_lost(
    window: MainWindow, answers: Answers, tmp_path: Path
) -> None:
    window.new_project()
    window.do("Rename", lambda harness: change_harness(harness, name="A"))
    answers.file = tmp_path / "missing/a.ariwire"
    assert not window.save()
    assert answers.asked[-1][1] == "Cannot save the project"
    assert window.document.is_modified


@pytest.mark.parametrize(
    ("answer", "closed", "saved"),
    [(Answer.SAVE, True, True), (Answer.DISCARD, True, False), (Answer.CANCEL, False, False)],
)
def test_question_before_changes_are_lost(
    window: MainWindow,
    answers: Answers,
    tmp_path: Path,
    *,
    answer: Answer,
    closed: bool,
    saved: bool,
) -> None:
    path = tmp_path / "a.ariwire"
    shutil.copy(FIXTURES / "projects/minimal.ariwire", path)
    window.open_project(path)
    assert window.close(), "nothing to ask about"
    window.do("Rename", lambda harness: change_harness(harness, name="Changed"))
    answers.unsaved_answer = answer
    assert window.close() is closed
    assert answers.asked == [("unsaved", "a.ariwire")]
    assert (services.open_project(path).name == "Changed") is saved
    answers.unsaved_answer = Answer.DISCARD


def test_other_project_is_not_opened_over_changes(window: MainWindow, answers: Answers) -> None:
    window.open_project(FIXTURES / "projects/minimal.ariwire")
    window.do("Rename", lambda harness: change_harness(harness, name="Changed"))
    assert not window.open_project(FIXTURES / "projects/branched.ariwire")
    assert not window.import_file(FIXTURES / "wireviz/two-connectors.yml")
    window.new_project()
    window.open_example()
    assert window.document.harness.name == "Changed"
    answers.unsaved_answer = Answer.DISCARD


def test_recent_projects_are_remembered(
    window: MainWindow, tmp_path: Path, home: Path, workspace: services.Workspace
) -> None:
    for name in ("a", "b", "a"):
        shutil.copy(FIXTURES / "projects/minimal.ariwire", tmp_path / f"{name}.ariwire")
        window.open_project(tmp_path / f"{name}.ariwire")
    names = [Path(action.text()).name for action in window.recent_menu.actions()]
    assert names == ["a.ariwire", "b.ariwire"]
    again = MainWindow(services.open_workspace(home), home)
    assert [Path(item).name for item in again.workspace.settings.recent] == names
    window.recent_menu.actions()[1].trigger()
    assert window.windowTitle() == "b.ariwire — AriWire"


def test_foreign_file_becomes_a_new_unsaved_project(window: MainWindow, answers: Answers) -> None:
    answers.file = FIXTURES / "wireviz/three-connectors.yml"
    window.actions_["import"].trigger()
    assert window.document.path is None
    assert window.document.is_modified, "it exists nowhere yet"
    assert "RIGHT: image: not imported" in answers.asked[-1][2]
    answers.unsaved_answer = Answer.DISCARD


def test_file_can_be_dropped_on_the_window(window: MainWindow, tmp_path: Path) -> None:
    def drop(path: Path) -> QDropEvent:
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(path))])
        kept.append(data)
        event = QDropEvent(
            QPointF(5, 5),
            Qt.DropAction.CopyAction,
            data,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        window.dropEvent(event)
        return event

    kept: list[QMimeData] = []  # the event does not own the data
    drop(FIXTURES / "projects/branched.ariwire")
    assert window.windowTitle() == "branched.ariwire — AriWire"
    drop(tmp_path / "picture.png")
    assert window.windowTitle() == "branched.ariwire — AriWire"


def test_file_changed_by_another_program(
    window: MainWindow, answers: Answers, tmp_path: Path
) -> None:
    path = tmp_path / "a.ariwire"
    shutil.copy(FIXTURES / "projects/minimal.ariwire", path)
    window.open_project(path)
    window.do("Rename", lambda harness: change_harness(harness, name="Mine"))
    window.check_disk()
    assert answers.asked == []
    other = services.open_project(FIXTURES / "projects/branched.ariwire")
    services.save_project(other, path)

    window.check_disk()
    assert answers.asked[-1][1] == "The file has changed"
    assert window.document.harness.name == "Mine", "the user said no"
    assert window.document.is_modified
    asked = len(answers.asked)
    window.check_disk()
    assert len(answers.asked) == asked, "the same change is asked about once"

    services.save_project(change_harness(other, name="Longer name"), path)
    answers.confirm_answer = True
    window.check_disk()
    assert window.document.harness.name == "Longer name"
    assert not window.document.is_modified
    window.document.stack.undo()
    assert window.document.harness.name == "Mine", "own changes are not lost"
    answers.unsaved_answer = Answer.DISCARD


def test_save_does_not_silently_replace_a_changed_file(
    window: MainWindow, answers: Answers, tmp_path: Path
) -> None:
    path = tmp_path / "a.ariwire"
    shutil.copy(FIXTURES / "projects/minimal.ariwire", path)
    window.open_project(path)
    window.do("Rename", lambda harness: change_harness(harness, name="Mine"))
    shutil.copy(FIXTURES / "projects/branched.ariwire", path)
    assert not window.save()
    assert services.open_project(path).name != "Mine"
    answers.confirm_answer = True
    assert window.save()
    assert services.open_project(path).name == "Mine"


# --- navigation ----------------------------------------------------------------------------


def test_search_selects_everywhere(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.actions_["find"].trigger()
    window.tree.search.setText("txd")
    assert window.selection.owner == ("connectors", "X1", "3")
    assert window.view.selected == ("connectors", "X1", "3")
    item = window.tree.tree.currentItem()
    assert item is not None
    assert item.text(0).startswith("X1")
    assert window.tree.count.text() == "1/2"
    QTest.keyClick(window.tree.search, Qt.Key.Key_Return)
    assert window.selection.owner == ("connectors", "X2", "3")
    QTest.keyClick(window.tree.search, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert window.selection.owner == ("connectors", "X1", "3")
    window.tree.search.setText("nothing like this")
    assert window.tree.count.text() == "0/0"


def test_tree_has_every_object(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    tree = window.tree.tree
    groups = [tree.topLevelItem(number) for number in range(tree.topLevelItemCount())]
    titles = [group.text(0) for group in groups if group is not None]
    assert titles == [
        "Connectors (3)",
        "Splices (1)",
        "Cables (1)",
        "Wires (4)",
        "Nodes (4)",
        "Segments (3)",
        "Parts (0)",
    ]
    second = groups[0].child(1) if groups[0] is not None else None
    assert second is not None
    tree.setCurrentItem(second)
    assert window.selection.owner == ("connectors", "X2")


def test_double_click_on_a_problem_goes_to_the_object(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/shielded.ariwire")
    window.problems.list.itemActivated.emit(window.problems.list.item(0))
    assert window.selection.owner == ("connections", "C1")
    assert window.view.selected == ("connections", "C1")


def test_zoom_stays_after_a_change_and_the_view_is_drawn(window: MainWindow) -> None:
    window.show()
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.actions_["zoom_100"].trigger()
    assert window.view.zoom == pytest.approx(1)
    assert window.zoom_label.text() == "100%"
    window.do("Rename", lambda harness: change_harness(harness, name="Other name"))
    assert window.view.zoom == pytest.approx(1)
    window.actions_["zoom_in"].trigger()
    assert window.zoom_label.text() == "125%"
    window.actions_["fit"].trigger()
    assert filled(window) == pytest.approx(1, abs=0.02)


def test_topology_has_its_own_tab(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    assert window.topology.scene() is None, "it is drawn when it is needed"
    window.tabs.setCurrentWidget(window.topology)
    assert window.topology.scene().items()
    assert window.document.harness.drawing.view == "schematic", "the project does not change"
    window.show()
    plain = window.topology.grab().toImage()
    window.selection.set(("connectors", "X1", "3"))
    assert window.topology.grab().toImage() != plain, "the connector stands for its contact"


def test_undo_and_redo_name_the_step(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/minimal.ariwire")
    undo, redo = window.actions_["undo"], window.actions_["redo"]
    assert not undo.isEnabled()
    assert "Nothing to undo" in undo.toolTip()
    before = window.document.harness
    window.do("Change the name", lambda harness: change_harness(harness, name="B"))
    assert undo.text() == "&Undo Change the name"
    undo.trigger()
    assert window.document.harness == before
    assert not window.document.is_modified
    assert redo.text() == "&Redo Change the name"
    redo.trigger()
    assert window.document.harness.name == "B"


def test_refused_change_is_explained_in_the_status_bar(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/minimal.ariwire")
    assert not window.do("Rename", lambda harness: change_harness(harness, name=""))
    assert "name" in window.statusBar().currentMessage()
    assert not window.document.is_modified


def test_arrangement_of_the_panels_is_remembered_and_reset(
    window: MainWindow, workspace: services.Workspace, home: Path, qtbot: QtBot
) -> None:
    window.show()
    window.docks["problems"].hide()
    window.close()
    assert (home / "window.ini").is_file()
    again = MainWindow(workspace, home)
    qtbot.addWidget(again)
    again.show()
    assert again.docks["problems"].isHidden()
    again.actions_["reset_layout"].trigger()
    assert not again.docks["problems"].isHidden()


@pytest.mark.long
@pytest.mark.parametrize(
    "arguments",
    [
        (CYRILLIC,),
        ("-platform", "offscreen", CYRILLIC),
        (CYRILLIC, "-platform", "offscreen"),
        ("a%41%25.ariwire",),
    ],
)
def test_program_opens_the_given_project(arguments: tuple[str, ...]) -> None:
    done = subprocess.run(
        (sys.executable, "-c", START, *arguments),
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    project = next(argument for argument in arguments if argument.endswith(".ariwire"))
    assert done.stdout.strip() == ascii(project)


def test_file_name_that_is_not_correct_unicode_is_passed_on() -> None:
    # The launcher of uv replaces such characters, so a real start cannot test this.
    name = "a\udc00 50%.ariwire"
    assert _unquoted(_quoted(name)) == name


def test_undo_of_a_name_keeps_the_selection(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.selection.set(("connectors", "X2"))
    editor = row(window, "id").editor
    assert isinstance(editor, TextEditor)
    editor.line.setText("J2")
    editor.edited.emit()
    assert window.selection.owner == ("connectors", "J2")
    window.document.stack.undo()
    assert window.selection.owner == ("connectors", "X2")


def test_refused_step_keeps_the_selection(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.selection.set(("connectors", "X2"))

    def refuse(harness: Harness) -> Harness:
        raise DataError("not today")

    def step(harness: Harness) -> tuple[Harness, str]:
        window.selection.follow(("connectors", "X9"))
        return refuse(harness), "X9"

    assert not window.editing.build("Add", step, "connectors")
    assert window.selection.owner == ("connectors", "X2")


def test_disk_is_asked_about_once_at_a_time(
    window: MainWindow, answers: Answers, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "a.ariwire"
    shutil.copy(FIXTURES / "projects/minimal.ariwire", path)
    window.open_project(path)
    shutil.copy(FIXTURES / "projects/branched.ariwire", path)
    asked: list[str] = []

    def confirm(title: str, _: str, __: str) -> bool:
        asked.append(title)
        if len(asked) < 3:
            window.check_disk()  # the question itself activates the window
        return False

    monkeypatch.setattr(answers, "confirm", confirm)
    window.check_disk()
    assert asked == ["The file has changed"]


def test_window_waits_for_its_drawing_before_it_closes(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.open_example()
    gate, done = threading.Event(), []

    def slow() -> None:
        gate.wait(5)
        done.append(1)

    window.background.run(slow, lambda _: None, lambda _: None)
    threading.Timer(0.1, gate.set).start()
    assert window.close()
    assert done == [1]


def test_name_with_a_point_gets_the_ending(
    window: MainWindow, answers: Answers, tmp_path: Path
) -> None:
    window.open_example()
    answers.file = tmp_path / "Жгут 1.5"
    assert window.save_as()
    assert [path.name for path in tmp_path.glob("*Жгут*")] == ["Жгут 1.5.ariwire"]
    window.new_project()
    assert not window.save_as(), "the file exists, and nobody has asked about it yet"
    assert answers.asked[-1][:2] == ("confirm", "The file exists")


def test_question_before_deleting_names_every_group(window: MainWindow, answers: Answers) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.selection.set(("connectors", "X1"))
    window.editing.delete_selected()
    text = answers.asked[-1][2]
    assert "Connections: C1" in text


# --- changes on the disk, messages, dropped files ------------------------------------------


@pytest.fixture
def shared(window: MainWindow, tmp_path: Path) -> Path:
    """An open project whose file has been replaced on the disk since."""
    path = tmp_path / "a.ariwire"
    shutil.copy(FIXTURES / "projects/minimal.ariwire", path)
    window.open_project(path)
    shutil.copy(FIXTURES / "projects/branched.ariwire", path)
    return path


def test_file_of_a_colleague_is_not_replaced_silently(
    window: MainWindow, answers: Answers, shared: Path
) -> None:
    theirs = shared.read_bytes()
    window.check_disk()  # "Read it again?" is answered with no
    answers.asked.clear()
    window.check_disk()
    assert answers.asked == [], "one question about one change"
    assert not window.save()
    assert answers.asked[-1][:2] == ("confirm", "The file has changed")
    assert "Replace it with your version?" in answers.asked[-1][2]
    assert shared.read_bytes() == theirs
    answers.unsaved_answer = Answer.SAVE
    assert not window.close(), "the user has not agreed to replace the file"
    assert shared.read_bytes() == theirs
    answers.confirm_answer = True
    assert window.save()
    assert shared.read_bytes() != theirs


def test_question_of_the_end_is_not_mixed_with_the_one_about_the_disk(
    window: MainWindow, answers: Answers, shared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.do("Name", lambda harness: change_harness(harness, name="MINE"))
    asked: list[str] = []

    def unsaved(name: str) -> Answer:
        asked.append("unsaved")
        window.check_disk()  # closing the question activates the window
        return Answer.SAVE

    def confirm(title: str, text: str, action: str) -> bool:
        asked.append(action)
        window.check_disk()
        return True

    monkeypatch.setattr(answers, "unsaved", unsaved)
    monkeypatch.setattr(answers, "confirm", confirm)
    assert window.close()
    assert asked == ["unsaved", "Replace"]
    assert services.open_project(shared).name == "MINE"


def test_window_looks_at_the_disk_when_the_user_comes_back(
    window: MainWindow, shared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked: list[int] = []
    monkeypatch.setattr(window, "check_disk", lambda: looked.append(1))
    monkeypatch.setattr(window, "isActiveWindow", lambda: True)
    QApplication.sendEvent(window, QEvent(QEvent.Type.ActivationChange))
    assert looked == [1]


def test_empty_window_has_no_properties_to_change(window: MainWindow, answers: Answers) -> None:
    window.show()
    assert not window.properties.isVisible(), "a name would go into a project that nobody sees"
    width = window.docks["properties"].width()
    assert width > 250
    assert window.saved_label.text() == ""
    window.new_project()
    QApplication.processEvents()
    assert window.properties.isVisible()
    assert window.docks["properties"].width() == width, "the panel keeps its place"
    assert window.saved_label.text() == "New project", "there is no file yet"
    assert answers.asked == []


def test_all_losses_of_an_import_are_told(
    window: MainWindow, answers: Answers, tmp_path: Path
) -> None:
    source = tmp_path / "many.yml"
    text = "connectors:\n"
    text += "".join(f"  J{n}: {{pincount: 2, image: {{src: a.png}}}}\n" for n in range(1, 31))
    text += """cables:
  W1: {wirecount: 1, colors: [RD], gauge: 0.5 mm2, length: 2 m}
  W2: {wirecount: 1, colors: [BK], gauge: 0.5 mm2}
connections:
  - [J1: 1, W1: 1, J2: 1]
  - [J1: 2, W2: 1, J2: 2]
"""
    source.write_text(text, encoding="utf-8")
    window.import_file(source)
    _, title, told = answers.asked[-1]
    assert title == "Not everything was imported"
    lines = told.splitlines()
    assert lines[0].startswith("W2: no length is given"), "somebody has to check it"
    assert lines[-1] == "and 11 more"


def test_drawing_of_the_previous_project_does_not_come_later(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, qtbot: QtBot
) -> None:
    monkeypatch.setattr("ariwire.app.main_window.LARGE", 1)
    gate = threading.Event()
    draw = services.draw

    def slow(*arguments: Any, **options: Any) -> Drawing:
        gate.wait(5)
        return draw(*arguments, **options)

    monkeypatch.setattr(services, "draw", slow)
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.open_project(FIXTURES / "broken/invalid-unknown-pin.ariwire")
    gate.set()
    window.background.wait()
    qtbot.wait(100)
    assert window.view.scene() is None, "it would stand under the name of another project"


def test_letters_that_nobody_can_read_are_a_warning(window: MainWindow) -> None:
    window.open_example()
    window.do("Busy", lambda _: change_drawing(busy_harness(), look=2, style="sheet", sheet="A4"))
    [issue] = [item for item in window.issues if item.code == "small-text"]
    assert "on the sheet A4 the letters are only" in issue.message
    window.fix([issue])
    assert window.document.harness.drawing.sheet is None
    assert "small-text" not in {item.code for item in window.issues}


@pytest.mark.parametrize(("name", "accepted"), [("a.ariwire", True), ("a.txt", False)])
def test_only_files_that_can_be_opened_may_be_dragged(
    window: MainWindow, tmp_path: Path, name: str, accepted: bool
) -> None:
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(tmp_path / name))])
    copy, left = Qt.DropAction.CopyAction, Qt.MouseButton.LeftButton
    event = QDragEnterEvent(QPoint(5, 5), copy, data, left, Qt.KeyboardModifier.NoModifier)
    event.ignore()
    window.dragEnterEvent(event)
    assert event.isAccepted() is accepted
