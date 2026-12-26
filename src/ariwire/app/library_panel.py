"""The panel with the types of the parts libraries."""

import json
from collections.abc import Callable, Sequence

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ariwire import services
from ariwire.app.canvas import DrawingView
from ariwire.app.language import chosen_language
from ariwire.core.compare import PartType
from ariwire.core.parts import CableType, ConnectorType
from ariwire.render.part_view import draw_part

PART = Qt.ItemDataRole.UserRole
MIME = "application/x-ariwire-part"
PREVIEW_HEIGHT = 220


class _PartTree(QTreeWidget):
    """The list of types; items can be dragged onto the drawing."""

    def mimeData(self, items: Sequence[QTreeWidgetItem]) -> QMimeData:
        data = QMimeData()
        if items and (part := items[0].data(0, PART)) is not None:
            kind = "connector" if isinstance(part, ConnectorType) else "cable"
            data.setData(MIME, json.dumps([kind, part.part_number]).encode())
        return data

    def mimeTypes(self) -> list[str]:
        return [MIME]


class LibraryPanel(QWidget):
    """Searches for a type, shows its pins and adds it to the harness."""

    chosen = Signal(object)  # type to be added
    edit_wanted = Signal(object)  # type to be edited
    new_wanted = Signal(str)  # "connector" or "cable"

    def __init__(
        self, workspace: Callable[[], services.Workspace], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._workspace = workspace
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(self.tr("Find: part number, maker, description"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        self.search.returnPressed.connect(self._add)
        self.tree = _PartTree(self)
        self.tree.setHeaderHidden(True)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.tree.currentItemChanged.connect(self._show_part)
        self.tree.itemDoubleClicked.connect(self._add)
        self.preview = DrawingView(self)
        self.source = QLabel(self)
        self.source.setWordWrap(True)
        self.add_button = QPushButton(self.tr("Add to the harness"), self)
        self.add_button.clicked.connect(self._add)
        self.edit_button = QPushButton(self.tr("Edit…"), self)
        self.edit_button.clicked.connect(self._edit)
        self.new_connector = QPushButton(self.tr("New connector…"), self)
        self.new_connector.clicked.connect(self._new_connector)
        self.new_cable = QPushButton(self.tr("New cable…"), self)
        self.new_cable.clicked.connect(self._new_cable)
        self._arrange()
        self.refresh()

    def _arrange(self) -> None:
        details = QWidget(self)
        inner = QVBoxLayout(details)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(self.preview)
        inner.addWidget(self.source)
        splitter = QSplitter(Qt.Orientation.Vertical, self)
        splitter.addWidget(self.tree)
        splitter.addWidget(details)
        splitter.setSizes([PREVIEW_HEIGHT, PREVIEW_HEIGHT])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.search)
        layout.addWidget(splitter, 1)
        for buttons in (
            (self.add_button, self.edit_button),
            (self.new_connector, self.new_cable),
        ):
            line = QHBoxLayout()
            for button in buttons:
                line.addWidget(button)
            layout.addLayout(line)

    def refresh(self) -> None:
        """Show the types that match the search."""
        present = self.part()
        self.tree.clear()
        groups = {
            kind: QTreeWidgetItem(self.tree, [title])
            for kind, title in (
                (ConnectorType, self.tr("Connectors")),
                (CableType, self.tr("Cables")),
            )
        }
        again = None
        for part, library in self._workspace().catalog.find(self.search.text()):
            texts = (part.part_number, part.description)
            item = QTreeWidgetItem(groups[type(part)], [" · ".join(filter(None, texts))])
            item.setData(0, PART, part)
            item.setToolTip(0, self.tr("Library: {}").format(library))
            if present is not None and (type(part), part.part_number) == (
                type(present),
                present.part_number,
            ):
                again = item
        for group in groups.values():
            group.setText(0, f"{group.text(0)} ({group.childCount()})")
            group.setExpanded(True)
        firsts = [group.child(0) for group in groups.values() if group.childCount()]
        if chosen := again or next(iter(firsts), None):
            self.tree.setCurrentItem(chosen)
        self._show_part()

    def part(self) -> PartType | None:
        """Return the selected type."""
        item = self.tree.currentItem()
        found: PartType | None = item.data(0, PART) if item is not None else None
        return found

    def choose(self, kind: type[PartType]) -> None:
        """Select the first type of a kind."""
        for place in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(place)
            first = group.child(0) if group is not None and group.childCount() else None
            if first is not None and isinstance(first.data(0, PART), kind):
                self.tree.setCurrentItem(first)

    def _show_part(self) -> None:
        part = self.part()
        for button in (self.add_button, self.edit_button):
            button.setEnabled(part is not None)
            button.setToolTip("" if part else self.tr("Choose a type first"))
        if part is None:
            self.preview.clear()
            self.source.clear()
            return
        self.preview.fits = True
        self.preview.show_drawing(
            draw_part(part, chosen_language(self._workspace().settings.language))
        )
        item = self.tree.currentItem()
        texts = (part.manufacturer, part.description, item.toolTip(0) if item else "")
        self.source.setText("\n".join(filter(None, texts)))

    def _add(self) -> None:
        if (part := self.part()) is not None:
            self.chosen.emit(part)

    def _edit(self) -> None:
        if (part := self.part()) is not None:
            self.edit_wanted.emit(part)

    def _new_connector(self) -> None:
        self.new_wanted.emit("connector")

    def _new_cable(self) -> None:
        self.new_wanted.emit("cable")


def dragged_part(data: QMimeData, workspace: services.Workspace) -> PartType | None:
    """Return the type dragged from the list, or None for other data."""
    if not data.hasFormat(MIME):
        return None
    kind, number = json.loads(bytes(data.data(MIME).data()))
    catalog = workspace.catalog
    return catalog.connector(number) if kind == "connector" else catalog.cable(number)
