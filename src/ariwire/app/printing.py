"""Printing of a drawing."""

from PySide6.QtCore import QRectF, QSizeF
from PySide6.QtGui import QPageLayout, QPageSize, QPainter
from PySide6.QtPrintSupport import QPrinter

from ariwire.app.canvas import fill_scene
from ariwire.core.base import DataError
from ariwire.core.drawing import Drawing

MM_PER_INCH = 25.4


def set_paper(printer: QPrinter, drawing: Drawing) -> None:
    """Select the paper that matches the sheet, including its orientation."""
    is_wide = drawing.width > drawing.height
    size = QSizeF(*sorted((drawing.width, drawing.height)))
    paper = QPageSize(size, QPageSize.Unit.Millimeter, "", QPageSize.SizeMatchPolicy.FuzzyMatch)
    sides = QPageLayout.Orientation
    # Set separately: setPageLayout() with zero margins is rejected by printers that require some.
    printer.setPageSize(paper)
    printer.setPageOrientation(sides.Landscape if is_wide else sides.Portrait)


def print_drawing(printer: QPrinter, drawing: Drawing) -> float:
    """Print at real size if the paper allows it; return the scale that was used.

    Raises DataError if the printer cannot be started, e.g. because it is not available.
    """
    printer.setFullPage(True)  # the sheet has its own margins
    dots = printer.resolution() / MM_PER_INCH
    paper = printer.paperRect(QPrinter.Unit.Millimeter)
    scale = min(1.0, paper.width() / drawing.width, paper.height() / drawing.height)
    if scale > 1 - 1e-3:
        scale = 1.0  # compensates for rounded paper sizes
    width, height = drawing.width * scale, drawing.height * scale
    left, top = (paper.width() - width) / 2, (paper.height() - height) / 2
    target = QRectF(left * dots, top * dots, width * dots, height * dots)
    scene = fill_scene(drawing)
    painter = QPainter(printer)
    if not painter.isActive():
        raise DataError(f"{printer.printerName() or 'the printer'}: nothing has been printed")
    try:
        scene.render(painter, target, scene.sceneRect())
    finally:
        painter.end()
    return scale
