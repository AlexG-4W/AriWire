"""Export and printing of the current project."""

from functools import partial
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrintPreviewDialog
from PySide6.QtWidgets import QDialog

from ariwire import services
from ariwire.app.export_dialog import DRAWING, ExportDialog, Order
from ariwire.app.messages import say
from ariwire.app.printing import print_drawing, set_paper
from ariwire.core.base import DataError
from ariwire.core.drawing import Drawing
from ariwire.core.validation import Issue

if TYPE_CHECKING:
    from ariwire.app.main_window import MainWindow

MESSAGE_TIME = 15_000
TABLES = ("pinout_table", "connection_table")


class Output(QObject):
    """Exports and prints the project of the main window."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.window = window

    def export(self) -> ExportDialog:
        """Open the export dialog."""
        window = self.window
        settings = window.workspace.settings
        if not settings.export_folder:
            settings = settings.model_copy(update={"export_folder": window.folder()})
        options = window.document.harness.drawing
        own_tables = [name for name in TABLES if getattr(options, name)]
        dialog = ExportDialog(
            window.file_name(),
            window.workspace.registry,
            settings,
            export=self.write,
            questions=window.questions,
            own_tables=own_tables,
            parent=window,
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.dialog = dialog
        dialog.open()
        return dialog

    def write(self, order: Order) -> bool:
        """Write the file in the background and store the settings for the next export."""
        window = self.window
        try:
            window.workspace = services.change_settings(
                window.workspace, window.home, order.settings(), by_user=False
            )
        except (DataError, OSError) as exc:  # must not prevent the export
            window.show_message(say(str(exc)))
        harness, source = window.document.harness, window.document.path
        workspace = window.workspace
        if order.kind == DRAWING:
            tables = {name: name in order.tables for name in TABLES}
            needs_look = order.view == "topology" or bool(order.tables)
            look = 2 if needs_look else None
            shown = services.with_options(harness, look=look, view=order.view, **tables)
            work = partial(services.render_to_file, workspace, shown, order.path, source=source)
        else:
            work = partial(
                services.export_to_file,
                workspace,
                harness,
                order.exporter,
                order.path,
                source=source,
            )
        window.exports.run(work, partial(self._done, order), self._failed)
        return True

    def _done(self, order: Order, _: list[Issue]) -> None:
        text = self.tr("Written: {}").format(order.path)
        self.window.statusBar().showMessage(text, MESSAGE_TIME)

    def _failed(self, error: Exception) -> None:
        if not isinstance(error, DataError | OSError):
            raise error
        self.window.questions.failure(self.tr("Cannot export"), say(str(error)))

    # --- printing ----------------------------------------------------------------------

    def drawing(self) -> Drawing:
        """Return the drawing of the visible tab; the schematic if the table is visible."""
        window = self.window
        is_topology = window.seen_view() is window.topology
        harness = window.document.harness
        # The view itself may include unused pins in wiring mode.
        shown = (
            window.shown(window.topology)
            if is_topology
            else services.with_options(harness, view="schematic")
        )
        return services.draw(window.workspace, shown)

    def _drawing_for_paper(self) -> Drawing | None:
        """Return the drawing, or None after an error message, e.g. if a style plugin fails."""
        try:
            return self.drawing()
        except DataError as exc:
            self.window.questions.failure(self.tr("Cannot print"), say(str(exc)))
            return None

    def _printer(self, drawing: Drawing) -> QPrinter:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setDocName(self.window.file_name())
        set_paper(printer, drawing)
        return printer

    def preview(self) -> QPrintPreviewDialog | None:
        """Show the print preview."""
        drawing = self._drawing_for_paper()
        if drawing is None:
            return None
        self.printer = self._printer(drawing)
        dialog = QPrintPreviewDialog(self.printer, self.window)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.paintRequested.connect(lambda printer: print_drawing(printer, drawing))
        dialog.open()
        return dialog

    def print(self) -> None:
        """Ask for a printer and print."""
        drawing = self._drawing_for_paper()
        if drawing is None:
            return
        self.printer = self._printer(drawing)
        dialog = QPrintDialog(self.printer, self.window)
        if dialog.exec() == QDialog.DialogCode.Accepted:  # Windows shows its native dialog
            self.put_on_paper(self.printer, drawing)

    def put_on_paper(self, printer: QPrinter, drawing: Drawing) -> None:
        """Print and report the scale."""
        try:
            scale = print_drawing(printer, drawing)
        except DataError as exc:
            self.window.questions.failure(self.tr("Cannot print"), say(str(exc)))
            return
        text = self.tr("Printed in the real size")
        if scale < 1:
            text = self.tr("Printed smaller to fit the paper: {:.0%}").format(scale)
        self.window.statusBar().showMessage(text, MESSAGE_TIME)
