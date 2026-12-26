"""The open project: harness, file and undo stack."""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack

from ariwire import services
from ariwire.core.model import Harness

Change = Callable[[Harness], Harness]


Stamp = tuple[int, int] | None
NOT_TOLD = "nothing"


class Document(QObject):
    """Holds the current harness; every change goes through ``do`` and can be undone."""

    changed = Signal()  # the harness was replaced
    state_changed = Signal()  # the path or the modified flag has changed

    def __init__(self, harness: Harness, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.harness = harness
        self.path: Path | None = None
        self.stack = QUndoStack(self)
        self.stack.cleanChanged.connect(self.state_changed)
        self.stamp: tuple[int, int] | None = None  # file stamp at the last read or write
        self._told: Stamp | str = NOT_TOLD  # last file stamp that was reported to the user
        self._is_changing = False

    @property
    def is_modified(self) -> bool:
        """Return True if there are unsaved changes."""
        return not self.stack.isClean()

    def replace(self, harness: Harness, path: Path | None, *, saved: bool = True) -> None:
        """Open another project and clear the undo stack."""
        self.harness = harness
        self.path = path
        self.stamp = _stamp_of(path)
        self._told = NOT_TOLD
        self.stack.clear()
        self.stack.setClean()  # clear() does not reset an explicit resetClean()
        if not saved:
            self.stack.resetClean()
        self.changed.emit()
        self.state_changed.emit()

    def do(self, text: str, change: Change) -> bool:
        """Apply a change as one undoable step; return False if nothing changed. May raise
        DataError.
        """
        if self._is_changing:
            # A nested step would reach the undo stack in the wrong order.
            raise RuntimeError(f"the change {text!r} came inside another one")
        harness = change(self.harness)
        if harness is self.harness or harness == self.harness:
            return False
        self.stack.push(_Step(self, text, harness))
        return True

    def save(self, path: Path) -> None:
        """Save the project and mark it as unmodified."""
        services.save_project(self.harness, path)
        self.path = path
        self.stamp = _stamp_of(path)
        self._told = NOT_TOLD
        self.stack.setClean()
        self.state_changed.emit()

    def is_changed_on_disk(self) -> bool:
        """Return True if the file was changed by another program since the last read or write."""
        return self.path is not None and self.stamp != _stamp_of(self.path)

    def is_news(self) -> bool:
        """Return True if the file has changed since the user was last asked about it."""
        return self.is_changed_on_disk() and _stamp_of(self.path) != self._told

    def keep_own(self) -> None:
        """Keep the current harness although the file was changed or deleted.

        The file still counts as changed on disk, so saving asks before overwriting it.
        """
        self._told = _stamp_of(self.path)
        self.stack.resetClean()

    def reload(self, text: str) -> None:
        """Read the file again as an undoable step, so that local changes can be restored."""
        assert self.path is not None  # noqa: S101 (only a saved project can change on the disk)
        harness = services.open_project(self.path)
        self.stamp = _stamp_of(self.path)
        self.do(text, lambda _: harness)
        self.stack.setClean()

    def show(self, harness: Harness) -> None:
        """Set the harness; called only by the undo steps."""
        self.harness = harness
        self._is_changing = True
        try:
            self.changed.emit()
        finally:
            self._is_changing = False


class _Step(QUndoCommand):
    def __init__(self, document: Document, text: str, after: Harness) -> None:
        super().__init__(text)
        self._document = document
        self._before = document.harness
        self._after = after

    def redo(self) -> None:
        self._document.show(self._after)

    def undo(self) -> None:
        self._document.show(self._before)


def _stamp_of(path: Path | None) -> tuple[int, int] | None:
    """Return modification time and size of a file, or None if it does not exist."""
    if path is None:
        return None
    try:
        state = path.stat()
    except OSError:
        return None
    return state.st_mtime_ns, state.st_size
