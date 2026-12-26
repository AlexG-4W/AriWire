"""The connection table with sorting, filtering and spreadsheet-like editing."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from ariwire.app.document import Document
from ariwire.app.grid import Cells, Changes, Column, Grid
from ariwire.app.selection import Selection
from ariwire.app.settings_dialog import unit_word
from ariwire.core.connections import write_connections
from ariwire.core.cutting import cut_length_mm
from ariwire.core.index import HarnessIndex, label_of
from ariwire.core.model import Harness
from ariwire.core.search import natural_key
from ariwire.core.tables import connection_row, end_name
from ariwire.core.topology import NoRouteError
from ariwire.core.units import LengthUnit, number_text

FIELDS = ("id", "start", "end", "conductor", "color", "area_mm2", "extra_length_mm", "length")


class ConnectionPanel(QWidget):
    """Shows all connections; an empty last row creates a new one."""

    def __init__(
        self, document: Document, selection: Selection, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._document = document
        self._selection = selection
        self._ids: list[str] = []
        self._draft: dict[str, str] = {}
        self._unit = LengthUnit()
        self._order = (0, False)  # column, descending
        self._is_writing = False
        self._made: set[str] = set()  # new rows stay visible even if they do not match the filter
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(self.tr("Show only rows with these words"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.count = QLabel(self)
        columns = (
            Column(self.tr("No."), 60, is_editable=False, is_key=True),
            Column(self.tr("From"), 110),
            Column(self.tr("To"), 110),
            Column(self.tr("Conductor"), 110),
            Column(self.tr("Colour"), 80, belongs_to=FIELDS.index("conductor")),
            Column(self.tr("Area, mm²"), 90, belongs_to=FIELDS.index("conductor")),
            Column("", 90),  # title is set in set_unit
            Column("", 120, is_editable=False),
        )
        self.grid = Grid(columns, self._write, self, grows=True)
        self.grid.row_picked.connect(self._pick)
        header = self.grid.view.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        header.sectionClicked.connect(self.sort)
        line = QHBoxLayout()
        line.addWidget(self.search)
        line.addWidget(self.count)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(line)
        layout.addWidget(self.grid)
        selection.changed.connect(self._show_selection)

    def set_unit(self, unit: LengthUnit) -> None:
        """Show lengths in another unit."""
        self._unit = unit
        word = unit_word(unit.name)
        extra, cut = FIELDS.index("extra_length_mm"), FIELDS.index("length")
        self.grid.set_title(extra, self.tr("Extra, {}").format(word))
        self.grid.set_title(cut, self.tr("Cut length, {}").format(word))
        self.refresh()

    # --- displayed rows ----------------------------------------------------------------

    def _filter(self) -> None:
        self._made.clear()
        self.refresh()

    def refresh(self) -> None:
        """Show the connections that match the filter, in the selected order.

        While the table is being edited, rows keep their position.
        """
        rows = self._rows(self._document.harness)
        words = self.search.text().casefold().split()
        places = {name: place for place, name in enumerate(self._ids)} if self._is_writing else {}
        found = [
            row
            for row in rows
            if row[0] in places
            or row[0] in self._made
            or all(word in " ".join(row).casefold() for word in words)
        ]
        column, is_down = self._order
        found.sort(key=lambda row: natural_key(row[column]), reverse=is_down)
        found.sort(key=lambda row: places.get(row[0], len(places)))
        self._ids = [row[0] for row in found]
        last = tuple(self._draft.get(field, "") for field in FIELDS)
        self.grid.show_rows([*found, last])
        text = self.tr("{} of {}") if len(found) < len(rows) else "{}"
        self.count.setText(text.format(len(found), len(rows)))
        self._show_selection()

    def _rows(self, harness: Harness) -> list[Cells]:
        index = HarnessIndex(harness)
        rows: list[Cells] = []
        for connection in harness.connections:
            ends = (end_name(end, self.tr("free")) for end in (connection.start, connection.end))
            extra = self._unit.text(connection.extra_length_mm or None)
            try:
                row = connection_row(index, connection)
            except (KeyError, NoRouteError):  # reported in the list of problems
                label = label_of(connection.conductor)
                rows.append((connection.id, *ends, label, "", "", extra, "?"))
                continue
            cut = cut_length_mm(index, connection)
            length = "?" if cut is None else self._unit.text(cut)
            area = number_text(row.area_mm2)
            rows.append((row.id, *ends, row.conductor, row.color, area, extra, length))
        return rows

    def has_draft(self) -> bool:
        """Return True if the new row is started but does not yet have both ends."""
        return any(text.strip() for text in self._draft.values())

    def forget(self) -> None:
        """Discard the unfinished row and the filter when another project is opened."""
        self._draft = {}
        self._made.clear()
        self.search.clear()

    def finish(self) -> bool:
        """Commit the open cell; return False if the value is rejected."""
        return self.grid.finish()

    def sort(self, column: int) -> None:
        """Sort by a column; sorting by the same column again reverses the order."""
        now, is_down = self._order
        self._order = (column, not is_down if column == now else False)
        order = Qt.SortOrder.DescendingOrder if self._order[1] else Qt.SortOrder.AscendingOrder
        self.grid.view.horizontalHeader().setSortIndicator(column, order)
        self.refresh()

    # --- the selection -----------------------------------------------------------------

    def _pick(self, row: int) -> None:
        if not self.grid.view.hasFocus():
            return
        if row < len(self._ids):
            self._selection.set(("connections", self._ids[row]))
        else:  # otherwise the next cell would edit the previously selected connection
            self._selection.set(())

    def _show_selection(self) -> None:
        owner = self._selection.owner
        is_row = owner[:1] == ("connections",) and owner[1] in self._ids
        if is_row:
            self.grid.select_row(self._ids.index(owner[1]))

    # --- changes -----------------------------------------------------------------------

    def _write(self, changes: Changes) -> None:
        old: dict[str, dict[str, str]] = {}
        new: dict[int, dict[str, str]] = {}
        for (row, column), written in changes.items():
            text = written
            if FIELDS[column] == "extra_length_mm" and written.strip():
                text = f"{number_text(self._unit.parse_extra(written))} mm"
            if row < len(self._ids):
                old.setdefault(self._ids[row], {})[FIELDS[column]] = text
            else:
                new.setdefault(row, {})[FIELDS[column]] = text
        first = len(self._ids)
        if first in new:
            new[first] = {**self._draft, **new[first]}
            if list(new) == [first] and not (new[first].get("start") and new[first].get("end")):
                # A new row filled cell by cell is kept as a draft until both ends are set.
                self._draft = new.pop(first)
        made: tuple[str, ...] = ()

        def change(harness: Harness) -> Harness:
            nonlocal made
            rows = [texts for texts in new.values() if any(text.strip() for text in texts.values())]
            harness, made = write_connections(harness, old, rows, self.tr("free"))
            self._made.update(made)
            return harness

        self._is_writing = True
        draft = self._draft
        try:
            if old or new:
                self._draft = {} if new else draft
                self._document.do(self.tr("Table of connections"), change)
            if made:
                self._selection.set(("connections", made[-1]))
            self.refresh()
        except BaseException:
            self._draft = draft
            raise
        finally:
            self._is_writing = False
