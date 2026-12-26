"""The About dialog: program version and library licences."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ariwire import about

SIZE = (760, 560)
ICON = QSize(48, 48)
SPARE = 16  # extra width in px: the Windows 11 style needs more than the cell's size hint


class AboutDialog(QDialog):
    """Lists the libraries in a table and shows the licence text of the selected one below."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("About AriWire"))
        self.resize(*SIZE)
        self.libraries = about.libraries()

        picture = QLabel(self)
        picture.setPixmap(QApplication.windowIcon().pixmap(ICON))
        self.title = QLabel(f"AriWire {about.version()}", self)
        self.title.setObjectName("title")
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        words = QLabel(
            self.tr("Cable and harness drawings. The licence of the program is MIT."), self
        )
        head = QVBoxLayout()
        head.addWidget(self.title)
        head.addWidget(words)
        top = QHBoxLayout()
        top.addWidget(picture)
        top.addLayout(head, 1)

        self.table = QTableWidget(len(self.libraries), 3, self)
        self.table.setHorizontalHeaderLabels(
            [self.tr("Library"), self.tr("Version"), self.tr("Licence")]
        )
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setTabKeyNavigation(False)  # Tab moves the focus to the licence text
        self.table.verticalHeader().hide()
        for row, library in enumerate(self.libraries):
            for column, text in enumerate((library.name, library.version, library.licence)):
                self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        for column in (0, 1):
            self.table.setColumnWidth(column, self.table.columnWidth(column) + SPARE)
        self.table.horizontalHeader().setStretchLastSection(True)

        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        self.table.currentCellChanged.connect(self._show_licence)
        self.table.setCurrentCell(0, 0)
        halves = QSplitter(Qt.Orientation.Vertical, self)
        halves.addWidget(self.table)
        halves.addWidget(self.text)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Close"))
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(QLabel(self.tr("The program uses these libraries:"), self))
        layout.addWidget(halves, 1)
        layout.addWidget(self.buttons)
        self.table.setFocus()

    def _show_licence(self, row: int) -> None:
        if 0 <= row < len(self.libraries):
            self.text.setPlainText(self.libraries[row].text)
