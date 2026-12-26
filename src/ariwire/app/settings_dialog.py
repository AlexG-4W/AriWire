"""The dialog with the user settings."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ariwire.app.fields import Choice, ChoiceEditor, Editor, TextEditor
from ariwire.app.messages import say
from ariwire.app.questions import Questions
from ariwire.core.base import DataError
from ariwire.core.cutting import check_label
from ariwire.core.model import ExtraPlace
from ariwire.io.settings import UserSettings

SHEETS = ("A4", "A3", "A2", "A1", "A0")


class SettingsDialog(QDialog):
    """Shows all settings; ``save`` receives the changed ones."""

    def __init__(
        self,
        settings: UserSettings,
        save: Callable[[dict[str, object]], object],
        questions: Questions,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._save = save
        self._questions = questions
        self.setWindowTitle(self.tr("Settings"))
        self.setMinimumWidth(520)
        self.editors: dict[str, Editor] = {}
        self.message = QLabel(self)
        self.message.setObjectName("message")
        self.message.setWordWrap(True)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Save"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Cancel"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self._window_group())
        layout.addWidget(self._project_group())
        layout.addWidget(self._folder_group())
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)

    def _window_group(self) -> QGroupBox:
        box, form = self._group(self.tr("Window"))
        system = self.tr("As in Windows")
        self._choice(
            form,
            self.tr("Language (at the next start)"),
            "language",
            (("system", system), ("en", "English"), ("ru", "Русский")),
        )
        themes = (("system", system), ("light", self.tr("Light")), ("dark", self.tr("Dark")))
        self._choice(form, self.tr("Theme"), "theme", themes)
        units = [(name, unit_word(name)) for name in ("mm", "cm", "m", "in")]
        self._choice(form, self.tr("Lengths in"), "length_unit", units)
        return box

    def _project_group(self) -> QGroupBox:
        box, form = self._group(self.tr("New projects"))
        self._text(form, self.tr("Drawn by"), "author")
        self._text(form, self.tr("Company"), "company")
        self._path(form, self.tr("Logo, SVG"), "logo", self._choose_logo)
        self._text(form, self.tr("Text of the labels"), "label_template")
        self._choice(form, self.tr("Extra of a connection is"), "extra_place", extra_places())
        languages = (("window", self.tr("As in the window")), ("en", "English"), ("ru", "Русский"))
        self._choice(form, self.tr("Language of the drawing"), "drawing_language", languages)
        sheets: list[Choice] = [(None, self.tr("The smallest that fits"))]
        sheets += [(name, name) for name in SHEETS]
        self._choice(form, self.tr("Sheet"), "sheet", sheets)
        return box

    def _folder_group(self) -> QGroupBox:
        box, form = self._group(self.tr("Folders"))
        for title, name in (
            (self.tr("Projects"), "project_folder"),
            (self.tr("Export"), "export_folder"),
        ):
            self._path(form, title, name, self._choose_folder)
        return box

    # --- building blocks ---------------------------------------------------------------

    def _group(self, title: str) -> tuple[QGroupBox, QFormLayout]:
        box = QGroupBox(title, self)
        return box, QFormLayout(box)

    def _add(self, form: QFormLayout, title: str, name: str, editor: Editor) -> None:
        editor.put(getattr(self._settings, name))
        editor.setAccessibleName(title)
        self.editors[name] = editor
        form.addRow(title, editor)

    def _choice(self, form: QFormLayout, title: str, name: str, choices: Sequence[Choice]) -> None:
        editor = ChoiceEditor(self)
        editor.offer(choices)
        self._add(form, title, name, editor)

    def _text(self, form: QFormLayout, title: str, name: str) -> None:
        self._add(form, title, name, TextEditor(self))

    def _path(
        self, form: QFormLayout, title: str, name: str, choose: Callable[[str], None]
    ) -> None:
        editor = TextEditor(self)
        editor.put(getattr(self._settings, name))
        self.editors[name] = editor
        button = QPushButton(self.tr("Choose…"), self)
        button.clicked.connect(lambda: choose(name))
        line = QHBoxLayout()
        line.addWidget(editor, 1)
        line.addWidget(button)
        form.addRow(title, line)

    def _choose_logo(self, name: str) -> None:
        filters = self.tr("SVG images (*.svg)")
        self._put(name, self._questions.file_to_open(self.tr("Logo"), "", filters))

    def _choose_folder(self, name: str) -> None:
        present = str(self.editors[name].take())
        self._put(name, self._questions.folder(self.tr("Folder"), present))

    def _put(self, name: str, path: Path | None) -> None:
        if path is not None:
            self.editors[name].put(str(path))

    def values(self) -> dict[str, Any]:
        """Return the settings that differ from the current ones."""
        changed = {}
        for name, editor in self.editors.items():
            value = editor.take()
            value = value.strip() if isinstance(value, str) else value
            if value != getattr(self._settings, name):
                changed[name] = value
        return changed

    def accept(self) -> None:
        """Save the settings; on failure the dialog stays open."""
        try:
            values = self.values()
            check_label(str(values.get("label_template", "")))
            self._save(values)
        except (DataError, OSError) as exc:
            self.message.setText(f"⚠ {say(str(exc))}")
            return
        super().accept()


def unit_word(name: str) -> str:
    """Return the translated name of a length unit."""
    words = {
        "mm": QCoreApplication.translate("Units", "mm"),
        "cm": QCoreApplication.translate("Units", "cm"),
        "m": QCoreApplication.translate("Units", "m"),
        "in": QCoreApplication.translate("Units", "in"),
    }
    return words[name]


def extra_places() -> list[Choice]:
    """Return the translated choices for the place of the extra length of a connection."""
    return [
        (ExtraPlace.CONNECTOR, QCoreApplication.translate("Places", "at the connector")),
        (ExtraPlace.SPLICE, QCoreApplication.translate("Places", "at the splice")),
        (ExtraPlace.BOTH, QCoreApplication.translate("Places", "one half at each end")),
    ]
