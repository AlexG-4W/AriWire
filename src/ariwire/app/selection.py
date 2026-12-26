"""The selection shared by the tree, the drawing, the tables and the property panel."""

from PySide6.QtCore import QObject, Signal

from ariwire.core.drawing import Owner


class Selection(QObject):
    """The selected object: kind and id, for a pin also its number."""

    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.owner: Owner = ()

    def set(self, owner: Owner) -> None:
        """Select an object; an empty owner clears the selection."""
        if owner != self.owner:
            self.owner = owner
            self.changed.emit()

    def follow(self, owner: Owner) -> None:
        """Store the new name of the selected object without a signal; the harness changes next."""
        self.owner = owner
