"""An editable table with spreadsheet-like keyboard and clipboard handling.

The table is independent of the harness model. The caller supplies the rows and one function that
receives all changed cells at once, so pasting a table is a single step or fails as a whole.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from PySide6.QtCore import (
    QAbstractItemModel,
    QAbstractTableModel,
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QGuiApplication, QKeyEvent, QKeySequence, QMouseEvent, QPalette
from PySide6.QtWidgets import (
    QAbstractItemDelegate,
    QAbstractItemView,
    QComboBox,
    QLabel,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ariwire.app.messages import say
from ariwire.core.base import DataError
from ariwire.core.cells import format_cells, parse_cells

MOVES = {
    *(Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Backtab),
    *(Qt.Key.Key_Home, Qt.Key.Key_End, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown),
}
Index = QModelIndex | QPersistentModelIndex
Changes = dict[tuple[int, int], str]  # (row, column) -> new text
Cells = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Column:
    """Description of a column.

    Values pasted into a key column must match the existing ones. A pasted cell with ``belongs_to``
    is written whenever that column changes, even if its own text is the same: a colour, for
    example, belongs to the conductor of the row.
    """

    title: str
    width: int = 80
    is_editable: bool = True
    is_key: bool = False
    choices: tuple[str, ...] = ()
    belongs_to: int | None = None


class _Model(QAbstractTableModel):
    def __init__(self, columns: Sequence[Column], parent: "Grid") -> None:
        super().__init__(parent)
        self.columns = list(columns)
        self.rows: list[Cells] = []
        self.grid = parent

    def show_rows(self, rows: Sequence[Cells]) -> None:
        """Replace the rows; the current cell is kept when rows are added."""
        before, now = len(self.rows), len(rows)
        if now > before:
            self.beginInsertRows(QModelIndex(), before, now - 1)
            self.rows = list(rows)
            self.endInsertRows()
        elif now < before:
            self.beginRemoveRows(QModelIndex(), now, before - 1)
            self.rows = list(rows)
            self.endRemoveRows()
        elif self.rows == list(rows):
            return
        self.rows = list(rows)
        if rows:
            last = self.index(now - 1, len(self.columns) - 1)
            self.dataChanged.emit(self.index(0, 0), last)

    def rowCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008 (as Qt declares it)
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008 (as Qt declares it)
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        text = self.rows[index.row()][index.column()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return text
        if role == Qt.ItemDataRole.ToolTipRole:
            return text or None
        if role == Qt.ItemDataRole.ForegroundRole and not self.columns[index.column()].is_editable:
            return self.grid.palette().color(QPalette.ColorRole.PlaceholderText)
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        is_title = orientation == Qt.Orientation.Horizontal and section < len(self.columns)
        if is_title and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section].title
        return super().headerData(section, orientation, role)

    def flags(self, index: Index) -> Qt.ItemFlag:
        flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        if index.isValid() and self.columns[index.column()].is_editable:
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index: Index, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role != Qt.ItemDataRole.EditRole or str(value) == self.data(index):
            return False
        return self.grid.change({(index.row(), index.column()): str(value)})


class _List(QComboBox):
    """Distinguishes a choice from the list from Enter; Qt emits ``activated`` for both."""

    chosen = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._has_closed = False
        self.activated.connect(self._tell)

    def hidePopup(self) -> None:
        self._has_closed = True  # ``activated`` follows immediately if an entry was chosen
        QTimer.singleShot(0, self, self._forget)
        super().hidePopup()

    def _forget(self) -> None:
        self._has_closed = False

    def _tell(self) -> None:
        if self._has_closed:
            self.chosen.emit()


class _Delegate(QStyledItemDelegate):
    """Offers a list in columns with predefined values; other values can still be typed."""

    def __init__(self, columns: Sequence[Column], parent: QWidget) -> None:
        super().__init__(parent)
        self._columns = columns
        self.cell: QWidget | None = None  # the open editor

    def createEditor(self, parent: QWidget, option: QStyleOptionViewItem, index: Index) -> QWidget:
        choices = self._columns[index.column()].choices
        if not choices:
            self.cell = super().createEditor(parent, option, index)
            return self.cell
        self.cell = box = _List(parent)
        box.setEditable(True)
        box.addItems(["", *choices])
        box.chosen.connect(lambda: self._choose(box))
        return box

    def destroyEditor(self, editor: QWidget, index: Index) -> None:
        self.cell = None
        super().destroyEditor(editor, index)

    def _choose(self, box: QComboBox) -> None:
        self.commitData.emit(box)
        self.closeEditor.emit(box, QAbstractItemDelegate.EndEditHint.NoHint)

    def setEditorData(self, editor: QWidget, index: Index) -> None:
        if isinstance(editor, QComboBox):
            editor.setCurrentText(index.data(Qt.ItemDataRole.EditRole))
            line = editor.lineEdit()
            if line is not None:
                line.selectAll()
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor: QWidget, model: QAbstractItemModel, index: Index) -> None:
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentText(), Qt.ItemDataRole.EditRole)
        else:
            super().setModelData(editor, model, index)


class _View(QTableView):
    """Spreadsheet navigation: Enter moves down, Delete clears, the clipboard handles tables."""

    def __init__(self, grid: "Grid") -> None:
        super().__init__(grid)
        self._grid = grid
        self._first: int | None = None  # column where data entry with Tab started
        self._keys: dict[QKeySequence.StandardKey, Callable[[], None]] = {
            QKeySequence.StandardKey.Copy: grid.copy,
            QKeySequence.StandardKey.Cut: grid.cut,
            QKeySequence.StandardKey.Paste: grid.paste,
            QKeySequence.StandardKey.Delete: grid.clear,
            QKeySequence.StandardKey.SelectAll: self.selectAll,
        }

    def event(self, event: QEvent) -> bool:
        """Claim the table's keys before the shortcuts of the main window."""
        is_key = event.type() == QEvent.Type.ShortcutOverride and isinstance(event, QKeyEvent)
        if is_key and self._is_mine(event):  # type: ignore[arg-type]
            event.accept()
            return True
        return super().event(event)

    def _is_mine(self, event: QKeyEvent) -> bool:
        others = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
        is_text = event.text().isprintable() and event.text() and not event.modifiers() & others
        if event.key() == Qt.Key.Key_F2:  # F2 is also the shortcut of the rename command
            return bool(self.currentIndex().flags() & Qt.ItemFlag.ItemIsEditable)
        return bool(is_text) or any(event.matches(key) for key in self._keys)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        for key, action in self._keys.items():
            if event.matches(key):
                action()
                return
        if event.key() == Qt.Key.Key_Tab:
            self._begin_row()
        elif event.key() in MOVES:
            self._first = None
        is_enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if is_enter and self.state() != QAbstractItemView.State.EditingState:
            is_back = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.go_down(-1 if is_back else 1)
            return
        super().keyPressEvent(event)

    def closeEditor(self, editor: QWidget, hint: QAbstractItemDelegate.EndEditHint) -> None:
        """Move to the next row after Enter."""
        if hint == QAbstractItemDelegate.EndEditHint.EditNextItem:
            self._begin_row()
        super().closeEditor(editor, hint)
        if hint == QAbstractItemDelegate.EndEditHint.SubmitModelCache:
            self.go_down(1)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._first = None
        super().mousePressEvent(event)

    def _begin_row(self) -> None:
        if self._first is None:
            self._first = self.currentIndex().column()

    def go_down(self, step: int) -> None:
        """Move to another row; after Tab, return to the column where data entry started."""
        now = self.currentIndex()
        row = min(max(now.row() + step, 0), self.model().rowCount() - 1)
        column = now.column() if self._first is None else self._first
        self._first = None
        self.go_to(row, column)

    def go_to(self, row: int, column: int) -> None:
        """Select one cell; ``setCurrentIndex`` would extend the selection while Ctrl is held."""
        only = QItemSelectionModel.SelectionFlag.ClearAndSelect
        self.selectionModel().setCurrentIndex(self.model().index(row, column), only)


class Grid(QWidget):
    """A table with a message line below it."""

    row_picked = Signal(int)

    def __init__(
        self,
        columns: Sequence[Column],
        write: Callable[[Changes], object],
        parent: QWidget | None = None,
        *,
        grows: bool = False,
    ) -> None:
        """``write`` receives the changed cells and raises DataError to reject all of them.

        With ``grows`` the table also accepts changes below its last row.
        """
        super().__init__(parent)
        self._write = write
        self._grows = grows
        self._is_showing = False
        self.model = _Model(columns, self)
        self.view = _View(self)
        self.view.setModel(self.model)
        self._delegate = _Delegate(columns, self.view)
        self.view.setItemDelegate(self._delegate)
        self.view.verticalHeader().hide()
        self.view.verticalHeader().setDefaultSectionSize(self.fontMetrics().height() + 10)
        self.view.horizontalHeader().setStretchLastSection(True)
        self.view.horizontalHeader().setHighlightSections(False)
        self.view.setEditTriggers(
            QAbstractItemView.EditTrigger.AnyKeyPressed
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.DoubleClicked
        )
        self.view.setTabKeyNavigation(True)
        for number, column in enumerate(columns):
            self.view.setColumnWidth(number, column.width)
        self.view.selectionModel().currentRowChanged.connect(self._tell_row)
        self.message = QLabel(self)
        self.message.setObjectName("message")
        self.message.setWordWrap(True)
        self.message.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.view)
        layout.addWidget(self.message)
        self.setFocusProxy(self.view)

    def set_title(self, column: int, title: str) -> None:
        """Set the title of a column."""
        self.model.columns[column] = replace(self.model.columns[column], title=title)
        self.model.headerDataChanged.emit(Qt.Orientation.Horizontal, column, column)

    def show_rows(self, rows: Sequence[Cells]) -> None:
        """Replace the rows and clear the message."""
        self._is_showing = True  # cursor moves during the update are not user selections
        try:
            self.model.show_rows(rows)
        finally:
            self._is_showing = False
        self.tell("")

    def tell(self, text: str) -> None:
        """Show a message below the table; an empty text hides the line."""
        self.message.setText(f"⚠ {text}" if text else "")
        self.message.setVisible(bool(text))

    def finish(self) -> bool:
        """Commit the open cell as if Enter was pressed; return False if it is rejected."""
        if (cell := self._delegate.cell) is None:
            return True
        self.view.commitData(cell)
        self.view.closeEditor(cell, QAbstractItemDelegate.EndEditHint.NoHint)
        return self.message.isHidden()

    def drop_cell(self) -> None:
        """Close the open cell and discard its text."""
        if (cell := self._delegate.cell) is not None:
            self.view.closeEditor(cell, QAbstractItemDelegate.EndEditHint.RevertModelCache)

    def select_row(self, row: int) -> None:
        """Move the cursor to a row; a negative value clears the selection."""
        if row < 0:
            self.view.clearSelection()
        elif row != self.view.currentIndex().row():
            column = max(0, self.view.currentIndex().column())
            self.view.go_to(row, column)

    def _tell_row(self, now: QModelIndex) -> None:
        if now.isValid() and not self._is_showing:
            self.row_picked.emit(now.row())

    # --- changes -----------------------------------------------------------------------

    def change(self, changes: Changes) -> bool:
        """Write cells through the callback; show a message if they are rejected."""
        new = {
            (row, column)
            for (row, column), text in changes.items()
            if row >= len(self.model.rows) or self.model.rows[row][column] != text
        }
        owners = [column.belongs_to for column in self.model.columns]
        changes = {
            (row, column): text
            for (row, column), text in changes.items()
            if (row, column) in new or (row, owners[column]) in new
        }
        if not changes:
            self.tell("")
            return True
        try:
            self._write(changes)
        except DataError as exc:
            self.tell(say(str(exc)))
            return False
        self.tell("")
        return True

    def _selected(self) -> list[tuple[int, int]]:
        indexes = self.view.selectionModel().selectedIndexes()
        return sorted((index.row(), index.column()) for index in indexes)

    def _editable(self, column: int) -> bool:
        return self.model.columns[column].is_editable

    def copy(self) -> None:
        """Copy the selected cells to the clipboard."""
        cells = self._selected()
        if not cells:
            return
        chosen = set(cells)
        columns = range(min(cell[1] for cell in cells), max(cell[1] for cell in cells) + 1)
        rows = [
            [self.model.rows[row][column] if (row, column) in chosen else "" for column in columns]
            for row in sorted({row for row, _ in cells})
        ]
        QGuiApplication.clipboard().setText(format_cells(rows))

    def cut(self) -> None:
        """Copy the selected cells and clear them."""
        self.copy()
        self.clear()

    def clear(self) -> None:
        """Clear the selected cells."""
        self.change({cell: "" for cell in self._selected() if self._editable(cell[1])})

    def paste(self) -> None:
        """Paste a table at the first selected cell, completely or not at all."""
        rows = parse_cells(QGuiApplication.clipboard().text())
        selected = self._selected()
        if not rows or not selected:
            return
        try:
            self.change(self._pasted(rows, selected))
        except DataError as exc:
            self.tell(say(str(exc)))

    def _pasted(self, rows: list[list[str]], selected: list[tuple[int, int]]) -> Changes:
        if len(rows) == 1 and len(rows[0]) == 1:  # a single value fills all selected cells
            return {cell: rows[0][0].strip() for cell in selected if self._editable(cell[1])}
        top, left = selected[0][0], min(column for _, column in selected)
        titles = [column.title.casefold() for column in self.model.columns[left:]]
        heading = [cell.strip().casefold() for cell in rows[0]]
        if len(rows) > 1 and heading == titles[: len(heading)]:
            rows = rows[1:]  # skip a copied header row
        room = len(self.model.rows) - top
        if len(rows) > room and not self._grows:
            raise DataError(
                self.tr(
                    "The clipboard has {} rows, but only {} fit from here on. "
                    "Nothing has been changed."
                ).format(len(rows), room)
            )
        across = max(len(row) for row in rows)
        if across > len(titles):
            raise DataError(
                self.tr(
                    "The clipboard has {} columns, but only {} fit from here on. "
                    "Nothing has been changed."
                ).format(across, len(titles))
            )
        changes: Changes = {}
        for down, row in enumerate(rows):
            for right, text in enumerate(row):
                place = (top + down, left + right)
                if self._editable(place[1]):
                    changes[place] = text.strip()
                elif self.model.columns[place[1]].is_key:
                    self._check_key(place, text.strip())
        return changes

    def _check_key(self, place: tuple[int, int], text: str) -> None:
        is_row = place[0] < len(self.model.rows)
        present = self.model.rows[place[0]][place[1]] if is_row else ""
        if present and text != present:  # the key of a new row is still empty
            raise DataError(
                self.tr(
                    "Row {}: the clipboard has {}, the table has {}. Nothing has been changed."
                ).format(place[0] + 1, text, present)
            )
