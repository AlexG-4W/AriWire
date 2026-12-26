"""Long work does not stop the window."""

import threading
from functools import partial

import pytest
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot
from tests.samples import busy_harness

from ariwire.app import main_window
from ariwire.app.background import Background
from ariwire.app.main_window import MainWindow
from ariwire.core.edit import change_harness


@pytest.fixture
def background(qapp: object) -> Background:
    return Background(qapp)  # type: ignore[arg-type]


def test_result_comes_back_into_the_window_thread(background: Background, qtbot: QtBot) -> None:
    here = threading.get_ident()
    places: list[int] = []
    background.run(
        threading.get_ident,
        lambda place: places.extend((place, threading.get_ident())),
        lambda error: places.append(-1),
    )
    assert background.is_working
    qtbot.waitUntil(lambda: bool(places))
    assert places[0] != here
    assert places[1] == here


def test_only_the_latest_result_counts(background: Background, qtbot: QtBot) -> None:
    gate = threading.Event()
    results: list[int] = []

    def slow() -> int:
        gate.wait(5)
        return 1

    background.run(slow, results.append, lambda _: None)
    background.run(lambda: 2, results.append, lambda _: None)
    gate.set()
    qtbot.waitUntil(lambda: bool(results))
    qtbot.wait(50)
    assert results == [2]


def test_long_work_shows_that_it_goes_on(background: Background, qtbot: QtBot) -> None:
    gate = threading.Event()
    states: list[bool] = []
    background.busy.connect(states.append)
    background.run(lambda: gate.wait(5), lambda _: None, lambda _: None)
    qtbot.waitUntil(lambda: states == [True])
    gate.set()
    qtbot.waitUntil(lambda: states == [True, False])


def test_error_goes_to_the_caller(background: Background, qtbot: QtBot) -> None:
    errors: list[Exception] = []
    background.run(lambda: 1 // 0, lambda _: None, errors.append)
    qtbot.waitUntil(lambda: bool(errors))
    assert isinstance(errors[0], ZeroDivisionError)


def test_large_harness_is_drawn_beside_the_window(
    window: MainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main_window, "LARGE", 10)
    window.new_project()
    empty = window.view.scene()
    window.do("Fill", lambda _: busy_harness())
    assert window.background.is_working
    assert window.view.scene() is empty, "the window has not waited"
    qtbot.waitUntil(lambda: window.view.scene() is not empty)
    count = len(window.view.scene().items())
    assert count > 500
    window.do("Name", lambda harness: change_harness(harness, name="Other"))
    window.document.stack.undo()
    qtbot.waitUntil(lambda: not window.background.is_working)
    assert len(window.view.scene().items()) == count


def test_every_piece_of_a_queue_is_done(qapp: QApplication, qtbot: QtBot) -> None:
    queue = Background(qapp, drops_old=False)
    gate = threading.Event()
    results: list[object] = []

    def broken() -> int:
        gate.wait(5)
        raise OSError("the file is open")

    queue.run(broken, results.append, lambda error: results.append(str(error)))
    queue.run(lambda: 2, results.append, lambda _: None)
    queue.run(lambda: 3, results.append, lambda _: None)
    assert queue.is_working
    gate.set()
    qtbot.waitUntil(lambda: not queue.is_working)
    assert results == ["the file is open", 2, 3]


def test_waiting_for_a_queue_tells_every_result(qapp: QApplication) -> None:
    queue = Background(qapp, drops_old=False)
    results: list[object] = []
    for number in range(3):
        queue.run(partial(int, number), results.append, lambda _: None)
    queue.run(lambda: 1 // 0, results.append, lambda error: results.append(type(error)))
    queue.wait()
    assert results == [0, 1, 2, ZeroDivisionError]
    assert not queue.is_working
