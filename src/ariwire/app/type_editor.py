"""The editor for connector and cable types."""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ariwire import services
from ariwire.app.canvas import DrawingView
from ariwire.app.grid import Changes, Column, Grid
from ariwire.app.messages import say
from ariwire.app.questions import Questions
from ariwire.core.base import DataError
from ariwire.core.cells import changed_rows
from ariwire.core.compare import PartType
from ariwire.core.parts import CableType, ConnectorType, PinRole
from ariwire.core.picture import Picture
from ariwire.core.pinout import parse_role
from ariwire.core.units import number_text, parse_area, parse_length
from ariwire.render.part_view import draw_part

MOST_CONTACTS = 1000
SIZE = (860, 560)


class TypeEditor(QDialog):
    """Edits a type independently of the project; ``save`` receives the valid result."""

    def __init__(
        self,
        part: PartType | None,
        *,
        is_connector: bool,
        save: Callable[[PartType, bool], object],
        questions: Questions,
        is_used: bool = False,
        language: str = "en",
        parent: QWidget | None = None,
    ) -> None:
        """``save`` receives the type and whether to use it in the project at once."""
        super().__init__(parent)
        self._is_connector = is_connector
        self._save = save
        self._language = language
        self._questions = questions
        self._picture: Picture | None = part.picture if isinstance(part, ConnectorType) else None
        self._points = part.points if isinstance(part, ConnectorType) else ()
        self._rows: list[list[str]] = self._rows_of(part)
        self.setWindowTitle(self.tr("Connector type") if is_connector else self.tr("Cable type"))
        self.resize(*SIZE)
        self.number = QLineEdit(part.part_number if part else "", self)
        self.maker = QLineEdit(part.manufacturer if part else "", self)
        self.about = QLineEdit(part.description if part else "", self)
        self.shielded = QCheckBox(self.tr("The cable has a shield"), self)
        self.shielded.setChecked(isinstance(part, CableType) and part.shielded)
        self.shielded.setVisible(not is_connector)
        outer = part.outer_diameter_mm if isinstance(part, CableType) else None
        self.outer = QLineEdit(number_text(outer), self)
        self.outer.setVisible(not is_connector)
        self.count = QSpinBox(self)
        self.count.setRange(1, MOST_CONTACTS)
        self.count.setValue(max(1, len(self._rows)))
        self.fill_button = QPushButton(self.tr("Number them from 1"), self)
        self.fill_button.clicked.connect(self.fill)
        self.grid = Grid(self._columns(), self._write, self, grows=True)
        self.picture_label = QLabel(self)
        self.picture_label.setWordWrap(True)
        self.picture_button = QPushButton(self.tr("Picture…"), self)
        self.picture_button.clicked.connect(self.choose_picture)
        self.no_picture_button = QPushButton(self.tr("Remove the picture"), self)
        self.no_picture_button.clicked.connect(self.remove_picture)
        self.in_project = QCheckBox(self.tr("Also change this type in the open project"), self)
        self.in_project.setChecked(is_used)
        self.in_project.setVisible(is_used)
        self.preview = DrawingView(self)
        self.message = QLabel(self)
        self.message.setObjectName("message")
        self.message.setWordWrap(True)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, self
        )
        self.save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText(self.tr("Save to my library"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Cancel"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._arrange()
        for line in (self.number, self.maker, self.about, self.outer):
            line.textChanged.connect(self._refresh)
        self.shielded.toggled.connect(self._refresh)
        self._show_rows()
        self._first = self._typed()

    def _roles(self) -> dict[PinRole | None, str]:
        return {
            PinRole.IN: self.tr("in"),
            PinRole.OUT: self.tr("out"),
            PinRole.IO: self.tr("in/out"),
            PinRole.PWR: self.tr("power"),
            PinRole.GND: self.tr("ground"),
        }

    def _rows_of(self, part: PartType | None) -> list[list[str]]:
        match part:
            case ConnectorType(pins=pins):
                roles = self._roles()
                return [
                    [pin.number, pin.name, roles.get(pin.role, ""), pin.description] for pin in pins
                ]
            case CableType(cores=cores):
                return [[core.id, core.color, number_text(core.area_mm2)] for core in cores]
        return []

    def _columns(self) -> tuple[Column, ...]:
        if not self._is_connector:
            return (
                Column(self.tr("Core"), 60),
                Column(self.tr("Colour code"), 100),
                Column(self.tr("Area, mm² or AWG"), 140),
            )
        return (
            Column(self.tr("No."), 60),
            Column(self.tr("Signal"), 100),
            Column(self.tr("Role"), 80, choices=tuple(self._roles().values())),
            Column(self.tr("Description"), 140),
        )

    def _arrange(self) -> None:
        form = QFormLayout()
        form.addRow(self.tr("Part number"), self.number)
        form.addRow(self.tr("Manufacturer"), self.maker)
        form.addRow(self.tr("Description"), self.about)
        if not self._is_connector:
            form.addRow(self.tr("Outer diameter, mm"), self.outer)
            form.addRow("", self.shielded)
        line = QHBoxLayout()
        line.addWidget(self.count)
        line.addWidget(self.fill_button, 1)
        form.addRow(self.tr("Contacts") if self._is_connector else self.tr("Cores"), line)
        left = QWidget(self)
        layout = QVBoxLayout(left)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(form)
        layout.addWidget(self.grid, 1)
        right = QWidget(self)
        side = QVBoxLayout(right)
        side.setContentsMargins(0, 0, 0, 0)
        side.addWidget(self.preview, 1)
        for widget in (self.picture_label, self.picture_button, self.no_picture_button):
            side.addWidget(widget)
            widget.setVisible(self._is_connector)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([SIZE[0] * 3 // 5, SIZE[0] * 2 // 5])
        whole = QVBoxLayout(self)
        whole.addWidget(splitter, 1)
        whole.addWidget(self.message)
        whole.addWidget(self.in_project)
        whole.addWidget(self.buttons)

    # --- contents ----------------------------------------------------------------------

    def fill(self) -> None:
        """Resize the table and number its rows 1, 2, 3; the other cells are kept."""
        width = len(self.grid.model.columns)
        rows = [list(row) for row in self._rows[: self.count.value()]]
        rows += [[""] * width for _ in range(self.count.value() - len(rows))]
        for number, row in enumerate(rows, 1):
            row[0] = str(number)
        self._rows = rows
        self._show_rows()

    def _write(self, changes: Changes) -> None:
        # Roles and areas are validated here, while the cell is still open.
        for (_, column), text in changes.items():
            if self._is_connector and column == len(("number", "name")):
                parse_role(text)
            if not self._is_connector and column == len(("id", "color")):
                parse_area(text)
        self._rows = changed_rows(self._rows, changes, len(self.grid.model.columns))
        # The row count is the size used by ``fill``, so it must include new rows.
        self.count.setValue(max(1, len(self._rows)))
        self._show_rows()

    def _show_rows(self) -> None:
        width = len(self.grid.model.columns)
        self.grid.show_rows([*(tuple(row) for row in self._rows), ("",) * width])
        self._refresh()

    def part(self) -> PartType:
        """Return the type from the current input; DataError names what is missing."""
        if not self.number.text().strip():
            raise DataError(self.tr("Write the part number"))
        if not self._rows:
            raise DataError(self.tr("Fill the table: at least one row is needed"))
        for place, row in enumerate(self._rows, 1):
            if not row[0].strip():
                raise DataError(self.tr("Row {} has no number").format(place))
        numbers = [row[0].strip() for row in self._rows]
        if repeated := next((name for name in numbers if numbers.count(name) > 1), ""):
            raise DataError(self.tr("{} is in the table twice").format(repeated))
        head = {
            "part_number": self.number.text().strip(),
            "manufacturer": self.maker.text().strip(),
            "description": self.about.text().strip(),
        }
        if self._is_connector:
            pins = [
                {"number": number, "name": name, "role": parse_role(role), "description": about}
                for number, (_, name, role, about) in zip(numbers, self._rows, strict=True)
            ]
            made = ConnectorType.from_plain({**head, "pins": pins}, head["part_number"])
            return made.model_copy(update={"picture": self._picture, "points": self._points})
        cores = [
            {"id": number, "color": color.strip(), "area_mm2": parse_area(area)}
            for number, (_, color, area) in zip(numbers, self._rows, strict=True)
        ]
        shielded = self.shielded.isChecked()
        outer = parse_length(self.outer.text())
        plain = {**head, "shielded": shielded, "outer_diameter_mm": outer, "cores": cores}
        return CableType.from_plain(plain, head["part_number"])

    def _refresh(self) -> None:
        """Show the preview, or what is missing."""
        self.no_picture_button.setEnabled(self._picture is not None)
        try:
            part = self.part()
        except DataError as exc:
            self.message.setText(f"⚠ {say(str(exc))}")
            self.save_button.setEnabled(False)
            return
        self.message.setText("")
        self.save_button.setEnabled(True)
        self.preview.fits = True
        self.preview.show_drawing(draw_part(part, self._language))

    # --- the picture -------------------------------------------------------------------

    def choose_picture(self) -> None:
        """Ask for an image file and convert it."""
        filters = self.tr("Images (*.svg *.png *.jpg *.jpeg)")
        path = self._questions.file_to_open(self.tr("Picture of the connector"), "", filters)
        if path is not None:
            self.load_picture(path)

    def load_picture(self, path: Path) -> None:
        """Load an image and list the parts of it that cannot be shown."""
        try:
            self._picture, problems = services.load_picture(path)
        except (DataError, OSError) as exc:
            self.picture_label.setText(f"⚠ {say(str(exc))}")
            return
        self._points = ()  # connection points of the previous picture
        self.picture_label.setText("\n".join(f"⚠ {say(problem)}" for problem in problems))
        self._refresh()

    def remove_picture(self) -> None:
        """Remove the picture of the type."""
        self._picture, self._points = None, ()
        self.picture_label.clear()
        self._refresh()

    def _typed(self) -> tuple[object, ...]:
        lines = (self.number, self.maker, self.about, self.outer)
        texts = tuple(line.text() for line in lines)
        rows = [tuple(row) for row in self._rows]
        return texts, rows, self.shielded.isChecked(), self._picture

    def reject(self) -> None:
        """Close the dialog; ask first if the input was changed."""
        self.grid.finish()
        if self._typed() == self._first or self._questions.confirm(
            self.tr("Close without saving?"),
            self.tr("What you have changed here will be lost."),
            self.tr("Close"),
        ):
            super().reject()

    def accept(self) -> None:
        """Save the type; on failure the dialog stays open with all input."""
        if not self.grid.finish():
            return
        try:
            is_wanted = self.in_project.isVisibleTo(self) and self.in_project.isChecked()
            self._save(self.part(), is_wanted)
        except (DataError, OSError) as exc:
            self.message.setText(f"⚠ {say(str(exc))}")
            return
        super().accept()
