"""The pin table of the selected connector."""

from typing import Any, Protocol

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from ariwire.app.document import Document
from ariwire.app.grid import Changes, Column, Grid
from ariwire.app.selection import Selection
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness
from ariwire.core.parts import PinRole
from ariwire.core.pinout import change_pins, parse_role
from ariwire.core.tables import end_name, pin_rows

FIELDS = ("pin", "name", "role", "description")


class Named(Protocol):
    """Provides the name of the displayed connector."""

    name: str


class Pinout(QObject):
    """Fills the table and applies changed cells as one step."""

    def __init__(
        self, document: Document, selection: Selection, connector: Named, parent: QWidget
    ) -> None:
        super().__init__(parent)
        self._document = document
        self._selection = selection
        self._connector = connector
        self._pins: list[str] = []
        self._roles = {
            PinRole.IN: self.tr("in"),
            PinRole.OUT: self.tr("out"),
            PinRole.IO: self.tr("in/out"),
            PinRole.PWR: self.tr("power"),
            PinRole.GND: self.tr("ground"),
        }
        columns = (
            Column(self.tr("No."), 40, is_editable=False, is_key=True),
            Column(self.tr("Signal"), 80),
            Column(self.tr("Role"), 64, choices=tuple(self._roles.values())),
            Column(self.tr("Description"), 90),
            Column(self.tr("Goes to"), 90, is_editable=False),
        )
        self.grid = Grid(columns, self._write, parent)
        self.grid.setMinimumHeight(220)
        self.grid.row_picked.connect(self._pick)

    def refresh(self, harness: Harness) -> None:
        """Show the pins of the selected connector."""
        index = HarnessIndex(harness)
        connector = index.connectors[self._connector.name]
        if connector.type not in index.connector_types:
            self._pins = []
            self.grid.show_rows([])
            self.grid.tell(self.tr("The type {} is not in the project").format(connector.type))
            return
        try:
            rows = pin_rows(index, connector)
        except KeyError:  # a wire refers to a missing cable or type; reported as a problem
            rows = pin_rows(HarnessIndex(harness.model_copy(update={"connections": ()})), connector)
        self._pins = [row.pin for row in rows]
        self.grid.show_rows(
            [
                (
                    row.pin,
                    row.signal,
                    self._roles[row.role] if row.role else "",
                    row.description,
                    ", ".join(end_name(end, self.tr("free")) for _, end, _ in row.joined),
                )
                for row in rows
            ]
        )
        owner = self._selection.owner
        pin = owner[2] if owner[:2] == ("connectors", connector.id) and owner[2:3] else ""
        self.grid.select_row(self._pins.index(pin) if pin in self._pins else -1)

    def _pick(self, row: int) -> None:
        if self.grid.view.hasFocus() and row < len(self._pins):
            self._selection.set(("connectors", self._connector.name, self._pins[row]))

    def _write(self, changes: Changes) -> None:
        values: dict[str, dict[str, Any]] = {}
        for (row, column), text in changes.items():
            field = FIELDS[column]
            value = parse_role(text) if field == "role" else text
            values.setdefault(self._pins[row], {})[field] = value
        name = self._connector.name
        title = self.tr("Contacts of {}").format(name)
        self._document.do(title, lambda harness: change_pins(harness, name, values))
