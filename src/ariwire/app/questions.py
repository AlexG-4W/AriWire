"""Modal dialogs. Tests replace this class to supply their own answers."""

from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox, QWidget


class Answer(Enum):
    """Answer to a question about unsaved changes or a recovery copy."""

    SAVE = auto()
    DISCARD = auto()
    CANCEL = auto()


class Questions(QObject):
    """Modal dialogs, used only if data could be lost or the work cannot continue."""

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self._window = window

    def unsaved(self, name: str) -> Answer:
        """Ask what to do with unsaved changes."""
        box = QMessageBox(
            QMessageBox.Icon.Warning,
            self.tr("Changes are not saved"),
            self.tr('Save the changes in "{}"?').format(name),
            parent=self._window,
        )
        role = QMessageBox.ButtonRole
        save = box.addButton(self.tr("Save"), role.AcceptRole)
        discard = box.addButton(self.tr("Do not save"), role.DestructiveRole)
        box.addButton(self.tr("Cancel"), role.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save:
            return Answer.SAVE
        return Answer.DISCARD if clicked is discard else Answer.CANCEL

    def confirm(self, title: str, text: str, action: str) -> bool:
        """Ask for confirmation; ``action`` is the label of the button."""
        box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=self._window)
        yes = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
        box.addButton(self.tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is yes

    def recover(self, name: str, time: str) -> Answer:
        """Ask about a recovery copy: SAVE restores it, DISCARD deletes it, CANCEL decides later."""
        box = QMessageBox(
            QMessageBox.Icon.Question,
            self.tr("The program has not been closed properly"),
            self.tr('There is a copy of "{}" from {}. Restore it?').format(name, time),
            parent=self._window,
        )
        role = QMessageBox.ButtonRole
        restore = box.addButton(self.tr("Restore"), role.AcceptRole)
        delete = box.addButton(self.tr("Delete the copy"), role.DestructiveRole)
        box.addButton(self.tr("Ask later"), role.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is restore:
            return Answer.SAVE
        return Answer.DISCARD if clicked is delete else Answer.CANCEL

    def trouble(self, title: str, text: str) -> None:
        """Report an internal error without blocking."""
        box = QMessageBox(QMessageBox.Icon.Critical, title, text, parent=self._window)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()

    def text(self, title: str, label: str) -> str | None:
        """Ask for one line of text; None if the dialog is cancelled."""
        text, is_given = QInputDialog.getText(self._window, title, label)
        return text if is_given else None

    def failure(self, title: str, text: str, details: str = "") -> None:
        """Report a failed operation; ``details`` can be expanded by the user."""
        box = QMessageBox(QMessageBox.Icon.Warning, title, text, parent=self._window)
        box.setDetailedText(details)
        box.exec()

    def file_to_open(self, title: str, folder: str, filters: str) -> Path | None:
        """Ask for an existing file."""
        name, _ = QFileDialog.getOpenFileName(self._window, title, folder, filters)
        return Path(name) if name else None

    def folder(self, title: str, folder: str) -> Path | None:
        """Ask for an existing folder."""
        name = QFileDialog.getExistingDirectory(self._window, title, folder)
        return Path(name) if name else None

    def file_to_save(self, title: str, name: str, filters: str) -> Path | None:
        """Ask for a file to write; the dialog itself confirms overwriting."""
        name, _ = QFileDialog.getSaveFileName(self._window, title, name, filters)
        return Path(name) if name else None
