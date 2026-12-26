"""The sheet is printed at its real size. A PDF file stands for the printer."""

from pathlib import Path

import pytest
from pypdf import PdfReader
from PySide6.QtCore import QMarginsF
from PySide6.QtGui import QPageLayout, QPageSize
from PySide6.QtPrintSupport import QPrinter
from tests.gui.conftest import Answers

from ariwire import services
from ariwire.app.main_window import MainWindow
from ariwire.app.printing import print_drawing, set_paper
from ariwire.core.drawing import Drawing, Polyline, Stroke
from ariwire.core.edit import change_drawing

MM = 72 / 25.4


@pytest.fixture
def printer(qapp: object, tmp_path: Path) -> QPrinter:
    result = QPrinter(QPrinter.PrinterMode.HighResolution)
    result.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    result.setOutputFileName(str(tmp_path / "paper.pdf"))
    return result


def page(tmp_path: Path) -> tuple[float, float]:
    box = PdfReader(tmp_path / "paper.pdf").pages[0].mediabox
    return round(float(box.width) / MM), round(float(box.height) / MM)


@pytest.mark.parametrize(("name", "size"), [("A4", (297, 210)), ("A3", (420, 297))])
def test_paper_is_as_large_as_the_sheet(
    window: MainWindow, printer: QPrinter, tmp_path: Path, name: str, size: tuple[int, int]
) -> None:
    window.open_example()
    window.do("Sheet", lambda harness: change_drawing(harness, sheet=name))
    drawing = window.output.drawing()
    set_paper(printer, drawing)
    window.output.put_on_paper(printer, drawing)
    assert page(tmp_path) == size
    assert window.statusBar().currentMessage() == "Printed in the real size"


def test_large_sheet_is_made_smaller_for_small_paper(
    window: MainWindow, printer: QPrinter, tmp_path: Path
) -> None:
    window.open_example()
    window.do("Sheet", lambda harness: change_drawing(harness, sheet="A3"))
    paper = QPageSize(QPageSize.PageSizeId.A4)
    printer.setPageLayout(QPageLayout(paper, QPageLayout.Orientation.Landscape, QMarginsF()))
    window.output.put_on_paper(printer, window.output.drawing())
    assert page(tmp_path) == (297, 210)
    assert "Printed smaller to fit the paper: 71%" in window.statusBar().currentMessage()


def test_drawing_without_a_sheet_keeps_its_size(printer: QPrinter, tmp_path: Path) -> None:
    line = Polyline(((10, 10), (110, 10)), Stroke(width=1))
    drawing = Drawing("T", 120, 60, (line,))
    set_paper(printer, drawing)
    assert print_drawing(printer, drawing) == 1
    width, height = page(tmp_path)
    assert sorted((width, height)) == pytest.approx([60, 120], abs=1)


def test_seen_tab_is_printed(window: MainWindow, workspace: services.Workspace) -> None:
    window.open_example()
    schematic = window.output.drawing()
    window.tabs.setCurrentWidget(window.topology)
    topology = window.output.drawing()
    assert schematic != topology
    window.tabs.setCurrentWidget(window.connections)
    assert window.output.drawing() == schematic


def test_preview_shows_the_page(window: MainWindow) -> None:
    window.open_example()
    dialog = window.output.preview()
    assert dialog is not None
    assert dialog.isVisible()
    dialog.close()


def test_margins_of_the_printer_do_not_move_the_sheet(printer: QPrinter) -> None:
    drawing = Drawing("T", 210, 297, (Polyline(((0, 0), (210, 297)), Stroke(width=1)),))
    set_paper(printer, drawing)
    printer.setFullPage(False)
    assert print_drawing(printer, drawing) == 1
    assert printer.fullPage(), "the corner of the sheet is the corner of the paper"


def test_printer_with_margins_gets_the_right_paper(
    printer: QPrinter, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The driver of a real printer rejects a layout without margins as a whole.
    monkeypatch.setattr(QPrinter, "setPageLayout", lambda *_: False)
    printer.setPageSize(QPageSize(QPageSize.PageSizeId.A5))
    set_paper(printer, Drawing("T", 297, 210, ()))
    layout = printer.pageLayout()
    assert layout.pageSize().id() == QPageSize.PageSizeId.A4
    assert layout.orientation() == QPageLayout.Orientation.Landscape


def test_failed_print_is_not_called_printed(
    window: MainWindow, answers: Answers, tmp_path: Path
) -> None:
    window.open_example()
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(tmp_path / "missing/x.pdf"))
    window.output.put_on_paper(printer, window.output.drawing())
    assert answers.asked[-1][:2] == ("failure", "Cannot print")
    assert "Printed" not in window.statusBar().currentMessage()


def test_paper_has_what_the_project_shows(window: MainWindow) -> None:
    window.open_example()
    window.do("Hide", lambda harness: change_drawing(harness, hide_unused_pins=True))
    before = window.output.drawing()
    window.actions_["wire"].trigger()  # makes the window show the hidden contacts
    assert window.output.drawing() == before


def test_broken_style_is_an_ordinary_refusal(
    window: MainWindow, answers: Answers, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.open_example()

    def fail(*_: object) -> Drawing:
        raise RuntimeError("broken")

    monkeypatch.setattr(window.workspace.registry.styles["sheet"], "apply", fail)
    assert window.output.preview() is None
    kind, title, text = answers.asked[-1]
    assert (kind, title) == ("failure", "Cannot print")
    assert "RuntimeError: broken" in text
