"""The dialog that connects a range of pins at once."""

from collections.abc import Callable, Sequence

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ariwire.app.messages import say
from ariwire.core import assemble, edit
from ariwire.core.base import DataError
from ariwire.core.model import EndPoint, Harness, Wire
from ariwire.core.tables import end_name
from ariwire.core.units import parse_area

Pairs = Sequence[tuple[EndPoint, EndPoint]]
MOST_SHOWN = 8


class RangeDialog(QDialog):
    """Asks for two ranges of pins and the conductors between them."""

    def __init__(
        self,
        harness: Harness,
        join: Callable[[Pairs, str, Wire], bool],
        first: str = "",
        parent: QWidget | None = None,
    ) -> None:
        """``join`` receives the pin pairs, the cable id or an empty string, and a template for
        wires.
        """
        super().__init__(parent)
        self._harness = harness
        self._join = join
        self.setWindowTitle(self.tr("Join contacts in a row"))
        self.connectors = (QComboBox(self), QComboBox(self))
        self.pins = (QComboBox(self), QComboBox(self))
        names = [item.id for item in harness.connectors]
        for box in self.connectors:
            for item in harness.connectors:
                box.addItem(f"{item.id} {item.label}".rstrip(), item.id)
        self.count = QSpinBox(self)
        self.count.setRange(1, 1000)
        self.cable = QComboBox(self)
        self.cable.addItem(self.tr("New wires"), "")
        for cable in harness.cables:
            self.cable.addItem(self.tr("Free cores of {}").format(cable.id), cable.id)
        self.color = QLineEdit(self)
        self.area = QLineEdit(self)
        self.shown = QLabel(self)
        self.shown.setWordWrap(True)
        self.message = QLabel(self)
        self.message.setObjectName("message")
        self.message.setWordWrap(True)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        self.join_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.join_button.setText(self.tr("Join"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Cancel"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._arrange()
        start = names.index(first) if first in names else 0
        self.connectors[0].setCurrentIndex(start)
        self.connectors[1].setCurrentIndex((start + 1) % len(names) if names else -1)
        self._chosen = [box.currentIndex() for box in self.connectors]
        for side in (0, 1):
            self._fill_pins(side)
        self.count.setValue(min((box.count() for box in self.pins), default=1))
        self.connectors[0].currentIndexChanged.connect(self._fill_first)
        self.connectors[1].currentIndexChanged.connect(self._fill_second)
        for combo in (*self.pins, self.cable):
            combo.currentIndexChanged.connect(self.refresh)
        self.count.valueChanged.connect(self.refresh)
        for line in (self.color, self.area):
            line.textChanged.connect(self.refresh)
        self.refresh()

    def _arrange(self) -> None:
        form = QFormLayout()
        for title, connector, pin in zip(
            (self.tr("From"), self.tr("To")), self.connectors, self.pins, strict=True
        ):
            line = QHBoxLayout()
            line.addWidget(connector, 2)
            line.addWidget(pin, 1)
            form.addRow(title, line)
        form.addRow(self.tr("How many"), self.count)
        form.addRow(self.tr("Join with"), self.cable)
        form.addRow(self.tr("Colour code"), self.color)
        form.addRow(self.tr("Area, mm² or AWG"), self.area)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.shown)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)

    def _fill_first(self) -> None:
        self._choose_connector(0)

    def _fill_second(self) -> None:
        self._choose_connector(1)

    def _choose_connector(self, side: int) -> None:
        """Update the pins; if both sides show the same connector, swap them."""
        now, other = self.connectors[side].currentIndex(), self.connectors[1 - side]
        before, self._chosen[side] = self._chosen[side], now
        if other.currentIndex() == now != before:
            other.setCurrentIndex(before)
        self._fill_pins(side)

    def _fill_pins(self, side: int) -> None:
        box = self.pins[side]
        box.clear()
        name = self.connectors[side].currentData()
        if not name:
            return
        connector = edit.get(self._harness, "connectors", name)
        types = {item.part_number: item for item in self._harness.connector_types}
        if connector.type in types:
            box.addItems([pin.number for pin in types[connector.type].pins])

    def pairs(self) -> Pairs:
        """Return the pin pairs; DataError explains why they cannot be connected."""
        rows = [
            assemble.row_of_pins(
                self._harness, connector.currentData() or "", pin.currentText(), self.count.value()
            )
            for connector, pin in zip(self.connectors, self.pins, strict=True)
        ]
        return list(zip(*rows, strict=True))

    def refresh(self) -> None:
        """Show the planned connections, or the reason why they are not possible."""
        is_wire = not self.cable.currentData()
        self.color.setEnabled(is_wire)
        self.area.setEnabled(is_wire)
        try:
            pairs = self.pairs()
            self._try(pairs)
        except DataError as exc:
            self.shown.clear()
            self.message.setText(f"⚠ {say(str(exc))}")
            self.join_button.setEnabled(False)
            return
        names = [f"{end_name(start)} – {end_name(end)}" for start, end in pairs[:MOST_SHOWN]]
        self.shown.setText(", ".join(names) + ("…" if len(pairs) > MOST_SHOWN else ""))
        self.message.clear()
        self.join_button.setEnabled(True)

    def _pattern(self) -> Wire:
        return Wire(id="-", color=self.color.text().strip(), area_mm2=parse_area(self.area.text()))

    def _try(self, pairs: Pairs) -> None:
        cable = self.cable.currentData()
        assemble.connect_range(self._harness, pairs, cable, self._pattern())

    def accept(self) -> None:
        """Create the connections; on failure the dialog stays open."""
        try:
            done = self._join(self.pairs(), self.cable.currentData(), self._pattern())
        except DataError as exc:
            self.message.setText(f"⚠ {say(str(exc))}")
            return
        if done:
            super().accept()
