"""Fixtures for window tests. The test answers the questions of the window."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any, NoReturn

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QWidget
from pytestqt.qtbot import QtBot

from ariwire import services
from ariwire.app.main_window import MainWindow
from ariwire.app.questions import Answer, Questions


class Answers(Questions):
    """Gives prepared answers and records what was asked."""

    unsaved_answer = Answer.CANCEL
    confirm_answer = False
    recover_answer = Answer.CANCEL
    text_answer: str | None = None
    file: Path | None = None
    folder_answer: Path | None = None

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.asked: list[tuple[str, ...]] = []

    def unsaved(self, name: str) -> Answer:
        self.asked.append(("unsaved", name))
        return self.unsaved_answer

    def confirm(self, title: str, text: str, action: str) -> bool:
        self.asked.append(("confirm", title, text, action))
        return self.confirm_answer

    def recover(self, name: str, time: str) -> Answer:
        self.asked.append(("recover", name, time))
        return self.recover_answer

    def trouble(self, title: str, text: str) -> None:
        self.asked.append(("trouble", title, text))

    def text(self, title: str, label: str) -> str | None:
        self.asked.append(("text", title, label))
        return self.text_answer

    def failure(self, title: str, text: str, details: str = "") -> None:
        self.asked.append(("failure", title, text))

    def file_to_open(self, title: str, folder: str, filters: str) -> Path | None:
        self.asked.append(("open", title, folder, filters))
        return self.file

    def folder(self, title: str, folder: str) -> Path | None:
        self.asked.append(("folder", title, folder))
        return self.folder_answer

    def file_to_save(self, title: str, name: str, filters: str) -> Path | None:
        self.asked.append(("save", title, name, filters))
        return self.file


@pytest.fixture(autouse=True)
def no_modal_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """A modal window would block the test run, so opening one is a failure."""

    def refuse(*_: Any, **__: Any) -> NoReturn:
        raise AssertionError("a modal window was opened in a test")

    for name in ("exec", "warning", "question", "information", "critical"):
        monkeypatch.setattr(QMessageBox, name, refuse)
    for name in ("getOpenFileName", "getSaveFileName", "getExistingDirectory"):
        monkeypatch.setattr(QFileDialog, name, refuse)
    monkeypatch.setattr(QDialog, "exec", refuse)


@pytest.fixture(autouse=True)
def no_key_stays_down(qapp: QApplication) -> Iterator[None]:
    """QTest leaves Ctrl pressed, which would change how the next test selects cells."""
    yield
    if qapp.keyboardModifiers() != Qt.KeyboardModifier.NoModifier:
        QTest.keyRelease(QWidget(), Qt.Key.Key_Control)


@pytest.fixture
def window(qtbot: QtBot, workspace: services.Workspace, home: Path) -> MainWindow:
    main_window = MainWindow(workspace, home)
    main_window.questions = Answers(main_window)
    # Otherwise closing the window at the end could ask about unsaved changes.
    main_window.questions.unsaved_answer = Answer.DISCARD
    qtbot.addWidget(main_window)
    return main_window


@pytest.fixture
def answers(window: MainWindow) -> Answers:
    assert isinstance(window.questions, Answers)
    window.questions.unsaved_answer = Answer.CANCEL

    return window.questions
