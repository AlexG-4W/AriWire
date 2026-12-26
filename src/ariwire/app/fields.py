"""Editors for single values, used by the property panel and the dialogs."""

import datetime
from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, QStringListModel, Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent, QKeySequence, QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ariwire.core.base import DataError

Choice = tuple[object, str]  # value and display text


class Editor(QWidget):
    """Base class; ``edited`` is emitted when the user has finished editing a value."""

    edited = Signal()

    def _wrap(self, inner: QWidget) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(inner)
        self.setFocusProxy(inner)

    def put(self, value: Any) -> None:
        """Show a value without emitting ``edited``."""
        raise NotImplementedError

    def take(self) -> object:
        """Return the entered value; raises DataError if it cannot be parsed."""
        raise NotImplementedError

    def finish(self) -> bool:
        """Commit the entered value as if Enter was pressed; return False if it is rejected."""
        return True


def _leaves_undo(event: QEvent) -> bool:
    """Leave undo and redo to the main window.

    The field would otherwise undo only its own text, which would then differ from the project.
    """
    if event.type() != QEvent.Type.ShortcutOverride or not isinstance(event, QKeyEvent):
        return False
    keys = (QKeySequence.StandardKey.Undo, QKeySequence.StandardKey.Redo)
    if not any(event.matches(key) for key in keys):
        return False
    event.ignore()
    return True


class TextEditor(Editor):
    """A single-line editor; ``parse`` and ``show`` convert between text and value."""

    def __init__(
        self,
        parent: QWidget | None = None,
        parse: Callable[[str], object] = str,
        show: Callable[[Any], str] = str,
    ) -> None:
        super().__init__(parent)
        self.line = QLineEdit(self)
        self._wrap(self.line)
        self._parse, self._show = parse, show
        self._shown = ""
        self._names: QStringListModel | None = None
        self.line.editingFinished.connect(self._finish)
        self.line.installEventFilter(self)

    def put(self, value: Any) -> None:
        self._shown = self._show(value)
        if self.line.text() != self._shown:
            self.line.setText(self._shown)
            self.line.setCursorPosition(0)  # show the beginning of a long text

    def take(self) -> object:
        return self._parse(self.line.text())

    def _finish(self) -> None:
        # editingFinished is also emitted when the field only loses the focus.
        if self.line.text() != self._shown:
            self.edited.emit()

    def finish(self) -> bool:
        self._finish()
        return self.line.text() == self._shown

    def _finish_later(self) -> None:
        QTimer.singleShot(0, self, self._finish)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Escape restores the value; undo of a committed value is left to the window."""
        if self.line.text() == self._shown and _leaves_undo(event):
            return True
        is_escape = isinstance(event, QKeyEvent) and event.key() == Qt.Key.Key_Escape
        if is_escape and event.type() == QEvent.Type.KeyPress and self.line.text() != self._shown:
            self.line.setText(self._shown)
            self.edited.emit()  # clears an old error message
            return True
        return super().eventFilter(watched, event)

    def suggest(self, names: Sequence[str]) -> None:
        """Offer completions while the user types."""
        if self._names is None:
            self._names = QStringListModel(self)
            completer = QCompleter(self._names, self)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            # QCompleter emits this signal before it updates the line edit.
            completer.activated.connect(self._finish_later)
            self.line.setCompleter(completer)
        if self._names.stringList() != list(names):
            self._names.setStringList(list(names))


class LinesEditor(Editor):
    """A multi-line editor with one value per line; empty lines are ignored."""

    def __init__(self, parent: QWidget | None = None, hint: str = "") -> None:
        super().__init__(parent)
        self.box = QPlainTextEdit(self)
        self.box.setPlaceholderText(hint)
        self.box.setTabChangesFocus(True)
        self.box.setMaximumHeight(90)
        self._wrap(self.box)
        self._shown: tuple[str, ...] = ()
        self.box.installEventFilter(self)

    def put(self, value: Any) -> None:
        self._shown = tuple(value)
        if self.take() != self._shown:
            self.box.setPlainText("\n".join(value))

    def take(self) -> object:
        lines = (line.strip() for line in self.box.toPlainText().split("\n"))
        return tuple(line for line in lines if line)

    def finish(self) -> bool:
        if self.take() != self._shown:
            self.edited.emit()
        return self.take() == self._shown

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Commit the value when the field loses the focus."""
        if self.take() == self._shown and _leaves_undo(event):
            return True
        if event.type() == QEvent.Type.FocusOut and self.take() != self._shown:
            self.edited.emit()
        return super().eventFilter(watched, event)


class ChoiceEditor(Editor):
    """A choice from a list; values that are in use can be shown as disabled."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.box = QComboBox(self)
        self.box.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.box.setMinimumContentsLength(8)
        # Without focus the wheel scrolls the panel instead of changing the value.
        self.box.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.box.installEventFilter(self)
        self._wrap(self.box)
        self._values: list[object] = []
        self.box.activated.connect(lambda _: self.edited.emit())

    def offer(self, choices: Sequence[Choice], busy: Sequence[object] = ()) -> None:
        """Set the choices; ``busy`` values are disabled."""
        with QSignalBlocker(self.box):
            self.box.clear()
            self._values = [value for value, _ in choices]
            self.box.addItems([text for _, text in choices])
            model = self.box.model()
            for number, value in enumerate(self._values):
                if isinstance(model, QStandardItemModel) and value in busy:
                    model.item(number).setEnabled(False)

    def put(self, value: Any) -> None:
        with QSignalBlocker(self.box):
            if value not in self._values:
                self._values.append(value)
                self.box.addItem(str(value))
            self.box.setCurrentIndex(self._values.index(value))

    def take(self) -> object:
        return self._values[self.box.currentIndex()]

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Ignore the wheel unless the box has the focus."""
        if event.type() == QEvent.Type.Wheel and not self.box.hasFocus():
            event.ignore()
            return True
        return super().eventFilter(watched, event)


class FlagEditor(Editor):
    """A check box with a label."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.box = QCheckBox(text, self)
        self._wrap(self.box)
        self.box.clicked.connect(lambda _: self.edited.emit())

    def put(self, value: Any) -> None:
        self.box.setChecked(bool(value))

    def take(self) -> object:
        return self.box.isChecked()


def parse_date(text: str) -> datetime.date | None:
    """Parse 2026-12-25 or 25.12.2026; an empty text returns None."""
    text = text.strip()
    if not text:
        return None
    for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    raise DataError(f"{text} is not a date; write it as 2026-12-25")


def show_date(value: datetime.date | None) -> str:
    """Return the date in ISO format, as on the sheet."""
    return value.isoformat() if value else ""
