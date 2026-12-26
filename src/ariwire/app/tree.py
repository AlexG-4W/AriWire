"""The tree of all objects of the harness, with a search field."""

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ariwire.app.selection import Selection
from ariwire.app.settings_dialog import unit_word
from ariwire.core.drawing import Owner
from ariwire.core.edit import Kind, id_of, items
from ariwire.core.model import Harness
from ariwire.core.search import find
from ariwire.core.units import LengthUnit

OWNER = Qt.ItemDataRole.UserRole
GROUPS: tuple[Kind, ...] = (
    "connectors",
    "splices",
    "cables",
    "wires",
    "nodes",
    "segments",
    "accessories",
)


class HarnessTree(QWidget):
    """Lists the objects by kind; the selection is shared with the drawing."""

    activated = Signal(object)

    def __init__(self, selection: Selection, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._selection = selection
        self.unit = LengthUnit()
        self._harness: Harness | None = None
        self._places: dict[Owner, QTreeWidgetItem] = {}
        self._found: list[Owner] = []
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(self.tr("Find: id, signal, part number"))
        self.search.setToolTip(self.tr("Enter goes to the next match, Shift+Enter to the previous"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._search)
        self.search.installEventFilter(self)
        self.count = QLabel(self)
        self.next_button = QToolButton(self)
        self.next_button.setText("›")
        self.next_button.setToolTip(self.tr("Next match (Enter)"))
        self.next_button.clicked.connect(lambda: self.go(1))
        self.tree = QTreeWidget(self)
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(1)
        self.tree.currentItemChanged.connect(self._pick)
        self.tree.itemDoubleClicked.connect(
            lambda item, _: self.activated.emit(item.data(0, OWNER) or ())
        )
        line = QHBoxLayout()
        line.addWidget(self.search)
        line.addWidget(self.count)
        line.addWidget(self.next_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(line)
        layout.addWidget(self.tree)
        selection.changed.connect(self._show_selection)
        self._show_count()

    def all_titles(self) -> dict[Kind, str]:
        """Return the display names of all kinds, including connections, which have no group."""
        return {**self.titles(), "connections": self.tr("Connections")}

    def titles(self) -> dict[Kind, str]:
        """Return the titles of the groups."""
        return {
            "connectors": self.tr("Connectors"),
            "splices": self.tr("Splices"),
            "cables": self.tr("Cables"),
            "wires": self.tr("Wires"),
            "nodes": self.tr("Nodes"),
            "segments": self.tr("Segments"),
            "accessories": self.tr("Parts"),
        }

    def show_harness(self, harness: Harness) -> None:
        """Rebuild the tree and keep the collapsed groups."""
        groups = map(self.tree.topLevelItem, range(self.tree.topLevelItemCount()))
        closed = {group.data(0, OWNER) for group in groups if group and not group.isExpanded()}
        first = self._harness is None
        self._harness = harness
        self.tree.blockSignals(True)
        self.tree.clear()
        self._places.clear()
        for kind, title in self.titles().items():
            found = items(harness, kind)
            group = QTreeWidgetItem(self.tree, [f"{title} ({len(found)})"])
            group.setData(0, OWNER, (kind,))
            for item in found:
                name = id_of(kind, item)
                texts = (name, getattr(item, "label", ""), _details(kind, item, self.unit))
                entry = QTreeWidgetItem(group, [" ".join(filter(None, texts))])
                entry.setData(0, OWNER, (kind, name))
                self._places[kind, name] = entry
            few = kind in {"connectors", "splices", "cables"}
            group.setExpanded(few if first else (kind,) not in closed)
        self.tree.blockSignals(False)
        self._show_selection()
        if self.search.text():
            self._found = find(harness, self.search.text())
            self._show_count()

    def _pick(self, item: QTreeWidgetItem | None) -> None:
        owner = item.data(0, OWNER) if item is not None else ()
        if owner and len(owner) > 1:
            self._selection.set(tuple(owner))

    def _show_selection(self) -> None:
        item = self._places.get(self._selection.owner[:2])
        self.tree.blockSignals(True)
        self.tree.setCurrentItem(item)  # type: ignore[arg-type]
        self.tree.blockSignals(False)
        if item is not None:
            self.tree.scrollToItem(item)

    # --- search ------------------------------------------------------------------------

    def _search(self, text: str) -> None:
        self._found = find(self._harness, text) if self._harness is not None else []
        if self._found:
            self._selection.set(self._found[0])
        self._show_count()

    def go(self, step: int) -> None:
        """Select the next or previous match."""
        if not self._found:
            return
        owner = self._selection.owner
        now = self._found.index(owner) if owner in self._found else -step
        self._selection.set(self._found[(now + step) % len(self._found)])
        self._show_count()

    def _show_count(self) -> None:
        owner = self._selection.owner
        text = ""
        if self.search.text().strip():
            number = self._found.index(owner) + 1 if owner in self._found else 0
            text = f"{number}/{len(self._found)}"
        self.count.setText(text)
        self.next_button.setEnabled(len(self._found) > 1)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Enter and Shift+Enter go to the next and previous match, Escape clears the search."""
        if watched is self.search and isinstance(event, QKeyEvent):
            is_press = event.type() == QEvent.Type.KeyPress
            if is_press and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                back = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                self.go(-1 if back else 1)
                return True
            if is_press and event.key() == Qt.Key.Key_Escape:
                self.search.clear()
                return True
        return super().eventFilter(watched, event)


def _details(kind: Kind, item: object, unit: LengthUnit) -> str:
    """Return a short detail shown next to the name of an object."""
    if kind in {"connectors", "cables"}:
        return f"· {getattr(item, 'type', '')}"
    if kind == "wires":
        return f"· {getattr(item, 'color', '')}" if getattr(item, "color", "") else ""
    if kind == "segments":
        length = getattr(item, "length_mm", None)
        return f"· {'?' if length is None else unit.text(length)} {unit_word(unit.name)}"
    if kind == "accessories":
        return f"· {getattr(item, 'part_number', '')}"
    return ""
