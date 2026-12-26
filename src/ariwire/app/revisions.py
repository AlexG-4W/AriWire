"""The revision table of the harness."""

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from ariwire.app.document import Document
from ariwire.app.fields import parse_date, show_date
from ariwire.app.grid import Changes, Column, Grid
from ariwire.core.base import DataError
from ariwire.core.cells import changed_rows
from ariwire.core.edit import change_harness
from ariwire.core.model import Harness, Revision


class Revisions(QObject):
    """One row per revision; the empty last row adds a new one."""

    def __init__(self, document: Document, parent: QWidget) -> None:
        super().__init__(parent)
        self._document = document
        columns = (
            Column(self.tr("Rev."), 44),
            Column(self.tr("Date"), 90),
            Column(self.tr("Change"), 110),
            Column(self.tr("By"), 60),
        )
        self.grid = Grid(columns, self._write, parent, grows=True)
        self.grid.setMinimumHeight(120)

    def refresh(self, harness: Harness) -> None:
        """Show the revisions followed by an empty row."""
        self.grid.show_rows([*map(_cells, harness.revisions), ("",) * len(self.grid.model.columns)])

    def _write(self, changes: Changes) -> None:
        present = [_cells(item) for item in self._document.harness.revisions]
        revisions = []
        for number, date, description, author in changed_rows(present, changes, 4):
            if not number.strip():
                raise DataError(self.tr("Write the revision first"))
            revisions.append(
                Revision(
                    revision=number.strip(),
                    date=parse_date(date),
                    description=description,
                    author=author,
                )
            )
        self._document.do(
            self.tr("List of changes"),
            lambda harness: change_harness(harness, revisions=tuple(revisions)),
        )


def _cells(item: Revision) -> tuple[str, str, str, str]:
    return item.revision, show_date(item.date), item.description, item.author
