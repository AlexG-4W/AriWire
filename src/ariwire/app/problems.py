"""The panel with errors and warnings of the harness."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ariwire.app.messages import say
from ariwire.core.fixes import Fix, fix_for
from ariwire.core.model import Harness
from ariwire.core.validation import Issue, Severity

ISSUE = Qt.ItemDataRole.UserRole
OFF = Qt.ItemDataRole.UserRole + 1
SIGNS = {Severity.ERROR: "✖", Severity.WARNING: "⚠"}


class ProblemPanel(QWidget):
    """Lists the issues, errors first, each with a sign and a word for its severity."""

    activated = Signal(object)
    fix_wanted = Signal(list)  # issues to be fixed as one step
    off_wanted = Signal(str)  # code of a rule to be disabled
    on_wanted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.list = QListWidget(self)
        self.list.setWordWrap(True)
        self.list.itemActivated.connect(self._activate)
        self.list.currentItemChanged.connect(self._offer)
        self.fix_button = QPushButton(self)
        self.fix_button.clicked.connect(self._fix)
        self.fix_all_button = QPushButton(self)
        self.fix_all_button.clicked.connect(self._fix_all)
        self.off_button = QPushButton(self.tr("Turn this rule off…"), self)
        self.off_button.clicked.connect(self._turn_off)
        self.on_button = QPushButton(self.tr("Turn the rule on"), self)
        self.on_button.clicked.connect(self._turn_on)
        buttons = QVBoxLayout()
        buttons.addWidget(self.fix_button)
        buttons.addWidget(self.fix_all_button)
        buttons.addWidget(self.off_button)
        buttons.addWidget(self.on_button)
        buttons.addStretch()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.list, 1)
        layout.addLayout(buttons)
        self._harness: Harness | None = None
        self._offer()

    def show_issues(self, harness: Harness, issues: list[Issue]) -> None:
        """Replace the list and keep the current row."""
        self._harness = harness
        row = max(0, self.list.currentRow())
        words = {Severity.ERROR: self.tr("Error"), Severity.WARNING: self.tr("Warning")}
        self.list.clear()
        self.list.setEnabled(bool(issues or harness.disabled_checks))
        if not issues:
            QListWidgetItem(self.tr("No problems found"), self.list)
        for issue in sorted(issues, key=lambda issue: issue.severity is not Severity.ERROR):
            text = f"{SIGNS[issue.severity]} {words[issue.severity]}: {say(issue.message)}"
            item = QListWidgetItem(text, self.list)
            item.setData(ISSUE, issue)
            item.setToolTip(self.tr("Double click shows the object"))
        for check in harness.disabled_checks:
            text = self.tr("The rule {} is off: {}").format(check.code, check.reason)
            item = QListWidgetItem(f"○ {text}", self.list)
            item.setData(OFF, check.code)
        self.list.setCurrentRow(min(row, self.list.count() - 1))
        self._offer()

    def _issue(self) -> Issue | None:
        item = self.list.currentItem()
        issue: Issue | None = item.data(ISSUE) if item is not None else None
        return issue

    def _off_code(self) -> str:
        item = self.list.currentItem()
        return str(item.data(OFF) or "") if item is not None else ""

    def _turn_off(self) -> None:
        if (issue := self._issue()) is not None:
            self.off_wanted.emit(issue.code)

    def _turn_on(self) -> None:
        self.on_wanted.emit(self._off_code())

    def _alike(self) -> list[Issue]:
        """Return all issues of the same kind as the selected one; they are fixed together."""
        issue = self._issue()
        items = (self.list.item(row) for row in range(self.list.count()))
        found = [item.data(ISSUE) for item in items if item is not None]
        return [other for other in found if other and issue and other.code == issue.code]

    def _offer(self) -> None:
        """Show the available fix of the selected issue on the button."""
        issue = self._issue()
        fix = fix_for(self._harness, issue) if self._harness and issue else None
        self.fix_button.setVisible(fix is not None)
        self.off_button.setVisible(issue is not None and issue.severity is Severity.WARNING)
        self.on_button.setVisible(bool(self._off_code()))
        count = len(self._alike())
        self.fix_all_button.setVisible(fix in {Fix.DELETE, Fix.TRIM} and count > 1)
        if issue is None or fix is None:
            return
        words = {
            Fix.DELETE: self.tr("Delete {}").format(issue.where),
            Fix.TRIM: self.tr("Remove the spaces"),
            Fix.NEW_LOOK: self.tr("Use the new look"),
            Fix.NO_STYLE: self.tr("Draw without a style"),
            Fix.NO_SHEET: self.tr("Forget the size of the sheet"),
            Fix.NO_SIGNALS: self.tr("Remove the signals without a contact"),
        }
        self.fix_button.setText(words[fix])
        self.fix_all_button.setText(self.tr("The same for all {}").format(count))

    def _fix(self) -> None:
        if (issue := self._issue()) is not None:
            self.fix_wanted.emit([issue])

    def _fix_all(self) -> None:
        self.fix_wanted.emit(self._alike())

    def _activate(self, item: QListWidgetItem) -> None:
        if (issue := item.data(ISSUE)) is not None:
            self.activated.emit(issue)
