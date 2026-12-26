"""Dialog with the differences between two revisions of a harness."""

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ariwire.app.messages import say
from ariwire.core.diff import Action, Change, Detail

OWNER = Qt.ItemDataRole.UserRole
SIZE = (720, 480)


class DiffDialog(QDialog):
    """Modeless dialog; a double click shows the object in the main window."""

    activated = Signal(object)

    def __init__(
        self, other: str, changes: Sequence[Change], parent: QWidget | None = None
    ) -> None:
        """``other`` names the older revision; the changes lead from it to the current one."""
        super().__init__(parent)
        self.setWindowTitle(self.tr("Differences from {}").format(other))
        self.resize(*SIZE)
        text = self.tr("Changes since {}: {}").format(other, len(changes))
        self.title = QLabel(text if changes else self.tr("There are no differences"), self)
        self.title.setWordWrap(True)
        self.tree = QTreeWidget(self)
        self.tree.setHeaderLabels([self.tr("Object"), self.tr("Before"), self.tr("Now")])
        self.tree.setColumnWidth(0, SIZE[0] // 3)
        self.tree.setColumnWidth(1, SIZE[0] // 3)
        for change in changes:
            self._add(change)
        self.tree.expandAll()
        self.tree.itemDoubleClicked.connect(self._activate)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Close"))
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addWidget(self.tree)
        layout.addWidget(self.buttons)

    def _add(self, change: Change) -> None:
        # A sign and a word, so that the meaning does not depend on colour alone.
        words = {
            Action.ADDED: self.tr("+ added: {}"),
            Action.REMOVED: self.tr("− removed: {}"),
            Action.CHANGED: self.tr("~ changed: {}"),
        }
        name = f"{say(change.kind)} {change.name}".rstrip()
        item = QTreeWidgetItem(self.tree, [words[change.action].format(name)])
        item.setData(0, OWNER, change.owner)
        for detail in change.details:
            line = QTreeWidgetItem(item, _cells(detail))
            line.setData(0, OWNER, change.owner)

    def _activate(self, item: QTreeWidgetItem) -> None:
        if owner := item.data(0, OWNER):
            self.activated.emit(tuple(owner))


def _cells(detail: Detail) -> list[str]:
    if not detail.field:  # a complete sentence about a type
        return [say(detail.new)]
    return [say(detail.field), detail.old, detail.new]
