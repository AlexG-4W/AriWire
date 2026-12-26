"""The export dialog: format, contents and destination."""

from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ariwire.app.fields import Choice, ChoiceEditor
from ariwire.app.messages import say
from ariwire.app.questions import Questions
from ariwire.core.base import DataError
from ariwire.io.settings import UserSettings
from ariwire.plugins.registry import PluginRegistry

DRAWING, DATA = "drawing", "data"


@dataclass(frozen=True, slots=True)
class Order:
    """The settings of one export."""

    kind: str  # DRAWING or a data export
    exporter: str
    path: Path
    view: str
    tables: tuple[str, ...]
    remembered: tuple[str, ...]  # tables preselected in the next export

    def settings(self) -> dict[str, object]:
        """Return the values to be stored as defaults for the next export."""
        return {
            "export_format": f"{self.kind}/{self.exporter}",
            "export_folder": str(self.path.parent),
            "export_view": self.view,
            "export_tables": self.remembered,
        }


class ExportDialog(QDialog):
    """Starts with the settings of the last export."""

    def __init__(
        self,
        name: str,
        registry: PluginRegistry,
        settings: UserSettings,
        *,
        export: Callable[[Order], bool],
        questions: Questions,
        own_tables: Collection[str] = (),
        parent: QWidget | None = None,
    ) -> None:
        """``name`` is the file name without suffix; ``export`` starts the export.

        ``own_tables`` are the tables that are enabled in the project itself.
        """
        super().__init__(parent)
        self._export = export
        self._questions = questions
        self._suffixes: dict[str, str] = {}
        # Tables enabled only by this project are not stored as defaults for other projects.
        self._forgotten = set(own_tables) - set(settings.export_tables)
        self.setWindowTitle(self.tr("Export"))
        self.setMinimumWidth(480)
        self.format = ChoiceEditor(self)
        self.format.offer(self._formats(registry))
        if settings.export_format in self._suffixes:
            self.format.put(settings.export_format)
        self.view = ChoiceEditor(self)
        views = (("schematic", self.tr("Schematic")), ("topology", self.tr("Topology")))
        self.view.offer(views)
        self.view.put(settings.export_view)
        self.tables = {
            "pinout_table": QCheckBox(self.tr("Table of contacts"), self),
            "connection_table": QCheckBox(self.tr("Table of connections"), self),
        }
        for key, box in self.tables.items():
            box.setChecked(key in settings.export_tables or key in own_tables)
        self.folder = QLineEdit(settings.export_folder, self)
        self.folder_button = QPushButton(self.tr("Choose…"), self)
        self.folder_button.clicked.connect(self._choose_folder)
        self.name = QLineEdit(name, self)
        self._base = self._offered = name
        self.shown = QLabel(self)
        self.shown.setWordWrap(True)
        self.message = QLabel(self)
        self.message.setObjectName("message")
        self.message.setWordWrap(True)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        self.export_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.export_button.setText(self.tr("Export"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Cancel"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._arrange()
        for choice in (self.format, self.view):
            choice.edited.connect(self.refresh)
        for line in (self.folder, self.name):
            line.textChanged.connect(self.refresh)
        self.refresh()

    def _formats(self, registry: PluginRegistry) -> list[Choice]:
        choices: list[Choice] = []
        for drawing in registry.drawing_exporters.values():
            key = f"{DRAWING}/{drawing.id}"
            self._suffixes[key] = drawing.suffixes[0]
            choices.append((key, self.tr("Drawing: {}").format(say(drawing.title))))
        for data in registry.exporters.values():
            key = f"{DATA}/{data.id}"
            self._suffixes[key] = data.suffixes[0]
            choices.append((key, self.tr("Data: {}").format(say(data.title))))
        return choices

    def _arrange(self) -> None:
        form = QFormLayout()
        form.addRow(self.tr("Format"), self.format)
        form.addRow(self.tr("View"), self.view)
        for box in self.tables.values():
            form.addRow("", box)
        line = QHBoxLayout()
        line.addWidget(self.folder, 1)
        line.addWidget(self.folder_button)
        form.addRow(self.tr("Folder"), line)
        form.addRow(self.tr("File name"), self.name)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.shown)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)

    def _choose_folder(self) -> None:
        path = self._questions.folder(self.tr("Folder"), self.folder.text())
        if path is not None:
            self.folder.setText(str(path))

    def order(self) -> Order:
        """Return the selected settings; DataError names a missing one."""
        if not self.folder.text().strip():
            raise DataError(self.tr("Choose a folder"))
        if not self.name.text().strip():
            raise DataError(self.tr("Write a file name"))
        key = str(self.format.take())
        kind, _, exporter = key.partition("/")
        suffix = self._suffixes[key]
        name = self.name.text().strip()
        path = Path(self.folder.text().strip()) / f"{name.removesuffix(suffix)}{suffix}"
        if not path.parent.is_dir():
            raise DataError(self.tr("There is no folder {}").format(path.parent))
        tables = tuple(name for name, box in self.tables.items() if box.isChecked())
        kept = tuple(name for name in tables if name not in self._forgotten)
        return Order(kind, exporter, path, str(self.view.take()), tables, kept)

    def _name_for(self, *, is_drawing: bool) -> str:
        """Return a file name that includes the contents, so that exports do not overwrite each
        other.
        """
        if is_drawing:
            what = self.tr("topology") if self.view.take() == "topology" else ""
        else:
            title = self.format.box.currentText().partition(": ")[2]
            what = title.partition(" (")[0].casefold()
        what = "".join("_" if sign in '<>:"/\\|?*' else sign for sign in what)
        return f"{self._base} - {what}" if what else self._base

    def refresh(self) -> None:
        """Show the destination, or what is missing."""
        is_drawing = str(self.format.take()).startswith(DRAWING)
        if self.name.text() == self._offered:  # not edited by the user
            self._offered = self._name_for(is_drawing=is_drawing)
            with QSignalBlocker(self.name):
                self.name.setText(self._offered)
        self.view.setEnabled(is_drawing)
        for box in self.tables.values():
            box.setEnabled(is_drawing)
        self.message.clear()
        try:
            self.shown.setText(str(self.order().path))
        except DataError as exc:
            self.shown.clear()
            self.message.setText(f"⚠ {exc}")
        self.export_button.setEnabled(bool(self.shown.text()))

    def accept(self) -> None:
        """Start the export; ask before overwriting an existing file."""
        try:
            order = self.order()
            if order.path.exists() and not self._questions.confirm(
                self.tr("The file exists"),
                self.tr("{} exists already. Replace it?").format(order.path.name),
                self.tr("Replace"),
            ):
                return
            if self._export(order):
                super().accept()
        except (DataError, OSError) as exc:
            self.message.setText(f"⚠ {say(str(exc))}")
