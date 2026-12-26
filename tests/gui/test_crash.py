"""An unhandled error is logged, the project is saved and the window stays open."""

import logging
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot
from tests.gui.conftest import Answers

from ariwire import services
from ariwire.app import crash
from ariwire.app.main_window import MainWindow
from ariwire.app.questions import Answer
from ariwire.core.edit import change_harness


@pytest.fixture(autouse=True)
def clean_log() -> Iterator[None]:
    level = crash.log.level
    yield
    crash.log.setLevel(level)
    for handler in crash.log.handlers[:]:
        crash.log.removeHandler(handler)
        handler.close()


def raised(watch: crash.Watch, error: BaseException) -> None:
    try:
        raise error
    except BaseException as exc:
        watch.caught(type(exc), exc, exc.__traceback__)


def test_error_is_written_and_the_project_is_saved(
    window: MainWindow, answers: Answers, home: Path
) -> None:
    path = crash.start_log(home)
    window.new_project()
    window.do("Name", lambda harness: change_harness(harness, name="A"))
    raised(crash.Watch(window.rescue), ZeroDivisionError("a test"))
    text = path.read_text(encoding="utf-8")
    assert "ZeroDivisionError: a test" in text
    assert "in raised" in text, "the place of the mistake"
    [(kind, title, message)] = answers.asked
    assert (kind, title) == ("trouble", "Something went wrong")
    assert str(window.autosave.file) in message
    assert "ariwire.log" in message
    assert services.open_project(window.autosave.file).name == "A"
    assert window.is_open
    answers.unsaved_answer = Answer.DISCARD


def test_error_without_a_project_says_nothing_about_copies(
    window: MainWindow, answers: Answers
) -> None:
    raised(crash.Watch(window.rescue), ValueError("x"))
    assert "copy" not in answers.asked[0][2]


def test_error_in_the_rescue_is_only_written(home: Path) -> None:
    path = crash.start_log(home)
    calls = []

    def rescue(text: str) -> None:
        calls.append(text)
        raised(watch, RuntimeError("second"))
        raise RuntimeError("third")

    watch = crash.Watch(rescue)
    raised(watch, RuntimeError("first"))
    assert calls == ["RuntimeError: first"]
    text = path.read_text(encoding="utf-8")
    assert all(word in text for word in ("first", "second", "third"))


def test_log_does_not_grow_for_ever(home: Path) -> None:
    path = crash.start_log(home)
    for _ in range(30):
        crash.log.error("x" * 100_000)
    sizes = [item.stat().st_size for item in path.parent.iterdir()]
    assert len(sizes) == 2
    assert max(sizes) <= crash.LARGEST_LOG + 200_000


def test_program_works_without_a_log(home: Path) -> None:
    (home / "logs").write_text("a file stands in the way", encoding="utf-8")
    crash.start_log(home)
    crash.watch_hard_crashes(home)
    logging.getLogger("ariwire").error("nowhere to write")


# A slot that raises, called by Qt as in the real program.
SLOT = """
import sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from ariwire.app import main, main_window, questions

def wrong():
    QTimer.singleShot(200, QApplication.quit)
    raise RuntimeError("a mistake in a slot")

questions.Questions.trouble = lambda self, title, text: print(ascii(title))
QTimer.singleShot(0, lambda: None)
shown = main_window.MainWindow.offer_recovery
def offer(window):
    shown(window)
    QTimer.singleShot(0, wrong)
main_window.MainWindow.offer_recovery = offer
sys.exit(main.main())
"""


@pytest.mark.long
def test_program_goes_on_after_a_mistake_in_a_slot(home: Path) -> None:
    done = subprocess.run(
        (sys.executable, "-c", SLOT), capture_output=True, text=True, check=False, timeout=60
    )
    assert done.returncode == 0, done.stderr
    assert "Something went wrong" in done.stdout
    assert "a mistake in a slot" in (home / "logs/ariwire.log").read_text(encoding="utf-8")


def test_error_of_another_thread_is_told_in_the_window_thread(qtbot: QtBot, home: Path) -> None:
    crash.start_log(home)
    places: list[int] = []
    watch = crash.Watch(lambda _: places.append(threading.get_ident()))
    thread = threading.Thread(target=raised, args=(watch, RuntimeError("in a plugin")))
    thread.start()
    thread.join()
    qtbot.waitUntil(lambda: bool(places))
    assert places == [threading.get_ident()]
