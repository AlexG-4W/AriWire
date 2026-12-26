"""A copy of the project survives a crash."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from pytestqt.qtbot import QtBot
from tests.gui.conftest import Answers

from ariwire import services
from ariwire.app.autosave import PERIOD_MS, Autosave
from ariwire.app.document import Document
from ariwire.app.fields import TextEditor
from ariwire.app.main_window import MainWindow
from ariwire.app.questions import Answer
from ariwire.core.edit import change_harness
from ariwire.core.model import Harness

FIXTURES = Path(__file__).parents[1] / "fixtures"

# Changes a project, saves the copy and exits without any cleanup.
CRASH = """
import os, sys
from pathlib import Path
from PySide6.QtWidgets import QApplication
from ariwire import services
from ariwire.app.main_window import MainWindow
from ariwire.core.edit import change_harness

application = QApplication([])
home, project = map(Path, sys.argv[1:])
window = MainWindow(services.open_workspace(home), home)
window.open_project(project)
window.do("Name", lambda harness: change_harness(harness, name="Жгут до сбоя"))
assert window.autosave.save()
os._exit(3)
"""


@pytest.fixture
def document(qapp: object, branched: Harness) -> Document:
    result = Document(branched)
    result.replace(branched, None)
    return result


def rename(document: Document, name: str) -> None:
    document.do("Name", lambda harness: change_harness(harness, name=name))


def test_copy_is_written_only_for_changes(document: Document, home: Path) -> None:
    autosave = Autosave(document, home)
    assert autosave.timer.interval() == PERIOD_MS == 60_000
    assert autosave.timer.isActive()
    assert autosave.save()
    assert not autosave.file.exists()
    rename(document, "A")
    assert autosave.save()
    assert services.open_project(autosave.file).name == "A"
    written = autosave.file.stat().st_mtime_ns
    assert autosave.save()
    assert autosave.file.stat().st_mtime_ns == written, "nothing is new"
    rename(document, "B")
    autosave.timer.timeout.emit()
    assert services.open_project(autosave.file).name == "B"


def test_copy_goes_when_the_project_is_saved(
    document: Document, home: Path, tmp_path: Path
) -> None:
    autosave = Autosave(document, home)
    rename(document, "A")
    autosave.save()
    document.save(tmp_path / "a.ariwire")
    assert list((home / "autosave").iterdir()) == []


def test_living_program_keeps_its_copy_for_itself(document: Document, home: Path) -> None:
    first, second = Autosave(document, home), Autosave(document, home)
    rename(document, "A")
    first.save()
    assert second.found() == []
    assert first.found() == []


def test_failure_to_write_is_not_the_end(document: Document, home: Path) -> None:
    (home / "autosave").write_text("a file stands in the way", encoding="utf-8")
    autosave = Autosave(document, home)
    rename(document, "A")
    assert not autosave.save()


def crashed(home: Path, project: Path) -> None:
    done = subprocess.run(
        (sys.executable, "-c", CRASH, str(home), str(project)),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 3, done.stderr


@pytest.fixture
def project(tmp_path: Path, branched: Harness) -> Path:
    path = tmp_path / "a.ariwire"
    services.save_project(branched, path)
    return path


@pytest.mark.long
def test_project_is_restored_after_a_crash(
    window: MainWindow, answers: Answers, home: Path, project: Path, branched: Harness
) -> None:
    crashed(home, project)
    answers.recover_answer = Answer.CANCEL
    window.offer_recovery()
    assert not window.is_open
    answers.recover_answer = Answer.SAVE
    window.offer_recovery()
    assert answers.asked[-1][:2] == ("recover", "Жгут до сбоя")
    assert window.document.harness.name == "Жгут до сбоя"
    assert window.document.path == project
    assert window.document.is_modified, "the user decides whether it replaces the file"
    assert services.open_project(project) == branched
    assert [path.name for path in (home / "autosave").glob("*.ariwire")] == [
        window.autosave.file.name
    ], "the project is safe again, the old copy is gone"
    answers.unsaved_answer = Answer.DISCARD
    assert window.close()
    assert list((home / "autosave").glob("*.ariwire")) == []


@pytest.mark.long
def test_copy_is_deleted_if_nobody_wants_it(
    window: MainWindow, answers: Answers, home: Path, project: Path
) -> None:
    crashed(home, project)
    answers.recover_answer = Answer.DISCARD
    window.offer_recovery()
    assert not window.is_open
    asked = len(answers.asked)
    window.offer_recovery()
    assert len(answers.asked) == asked


def test_damaged_copy_is_explained(window: MainWindow, answers: Answers, home: Path) -> None:
    (home / "autosave").mkdir()
    (home / "autosave/old.ariwire").write_text("{", encoding="utf-8")
    answers.recover_answer = Answer.SAVE
    window.offer_recovery()
    assert answers.asked[-1][0] == "failure"
    assert not window.is_open


def test_window_without_changes_leaves_no_copy(
    qtbot: QtBot, workspace: services.Workspace, home: Path
) -> None:
    window = MainWindow(workspace, home)
    qtbot.addWidget(window)
    window.open_example()
    window.close()
    assert not (home / "autosave").exists() or not list((home / "autosave").iterdir())


def left_copy(home: Path, harness: Harness, path: Path | None) -> Path:
    """Leave a copy as a crashed program would, without starting one."""
    document = Document(harness)
    document.replace(harness, path)
    autosave = Autosave(document, home)
    rename(document, "Before the crash")
    assert autosave.save()
    assert autosave._lock is not None
    autosave._lock.unlock()
    autosave.timer.stop()
    document.state_changed.disconnect()
    return autosave.file


def test_restored_copy_does_not_replace_a_newer_file(
    window: MainWindow, answers: Answers, home: Path, project: Path, branched: Harness
) -> None:
    left_copy(home, branched, project)
    services.save_project(change_harness(branched, name="A day of work later"), project)
    answers.recover_answer = Answer.SAVE
    window.offer_recovery()
    assert window.document.harness.name == "Before the crash"
    assert window.document.is_changed_on_disk()
    answers.confirm_answer = False
    assert not window.save()
    assert answers.asked[-1][:2] == ("confirm", "The file has changed")
    assert services.open_project(project).name == "A day of work later"


def test_copy_without_a_known_file_state_asks_too(
    window: MainWindow, answers: Answers, home: Path, project: Path, branched: Harness
) -> None:
    about = left_copy(home, branched, project).with_suffix(".json")
    plain = json.loads(about.read_text(encoding="utf-8"))
    assert plain.pop("stamp")
    about.write_text(json.dumps(plain), encoding="utf-8")
    answers.recover_answer = Answer.SAVE
    window.offer_recovery()
    assert window.document.is_changed_on_disk()


def test_old_copy_stays_until_there_is_a_new_one(
    window: MainWindow,
    answers: Answers,
    home: Path,
    branched: Harness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    file = left_copy(home, branched, None)

    def full(*_: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(services, "save_project", full)
    answers.recover_answer = Answer.SAVE
    window.offer_recovery()
    assert window.document.harness.name == "Before the crash"
    assert file.exists()
    assert "could not be written" in window.statusBar().currentMessage()


def test_copy_that_cannot_be_written_is_told(window: MainWindow, home: Path) -> None:
    (home / "autosave").write_text("a file stands in the way", encoding="utf-8")
    window.open_example()
    window.do("Name", lambda harness: change_harness(harness, name="A"))
    window.autosave.timer.timeout.emit()
    assert "could not be written" in window.statusBar().currentMessage()


# --- start and end of the session ----------------------------------------------------------


MAIN = """
import sys
from PySide6.QtCore import QTimer
from ariwire.app import main
from ariwire.app.main_window import MainWindow
from ariwire.app.questions import Answer, Questions

asked = []
Questions.recover = lambda self, name, time: asked.append(time) or Answer.SAVE
Questions.unsaved = lambda self, name: asked.append("unsaved") or Answer.DISCARD
def look():
    window = next(w for w in main.QApplication.topLevelWidgets() if isinstance(w, MainWindow))
    print(window.document.harness.name, "|", window.statusBar().currentMessage(), "|", asked)
    sys.stdout.flush()
    main.sys.exit(0)
real = main.QApplication.exec
main.QApplication.exec = lambda *a: (QTimer.singleShot(0, look), real())[1]
sys.exit(main.main())
"""


@pytest.mark.parametrize("same", [True, False])
def test_restored_work_is_not_replaced_by_the_file_of_the_double_click(
    home: Path, tmp_path: Path, branched: Harness, same: bool
) -> None:
    project, other = tmp_path / "a.ariwire", tmp_path / "b.ariwire"
    for path in (project, other):
        services.save_project(branched, path)
    crashed(home, project)
    given = str(project if same else other)
    environment = os.environ | {"PYTHONUTF8": "1"}
    done = subprocess.run(
        (sys.executable, "-c", MAIN, given),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
        check=False,
        timeout=60,
    )
    name, message, asked = done.stdout.strip().split(" | ")
    assert name == "Жгут до сбоя", done.stderr
    assert ("b.ariwire" in message) is not same
    assert "unsaved" not in asked
    assert re.fullmatch(r"\['\d{4}-\d\d-\d\d \d\d:\d\d'\]", asked), "a time for people"


def test_copy_knows_the_whole_path_of_the_project(
    window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, branched: Harness
) -> None:
    services.save_project(branched, tmp_path / "a.ariwire")
    monkeypatch.chdir(tmp_path)
    window.open_project(Path("a.ariwire"))
    assert window.document.path == tmp_path / "a.ariwire", "the next start is in another folder"


def test_copy_is_written_when_windows_ends_the_session(window: MainWindow) -> None:
    # Windows shuts down, or the installer closes the program to replace it.
    window.open_project(FIXTURES / "projects/branched.ariwire")
    field = next(item for item in window.properties.sections[0].rows if item.name == "number")
    assert isinstance(field.editor, TextEditor)
    field.editor.line.setFocus()
    QTest.keyClicks(field.editor.line, "7")  # not confirmed with Enter
    application = QGuiApplication.instance()
    assert isinstance(application, QGuiApplication)
    application.commitDataRequest.emit(None)
    copy = services.open_project(window.autosave.file)
    assert copy.number == "7AW-0001"
