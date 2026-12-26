"""Export of harness tables to Excel and CSV; the reference example for an Exporter."""

import csv
import re
from pathlib import Path
from typing import TYPE_CHECKING

from ariwire.core.fonts import one_line
from ariwire.core.model import Harness
from ariwire.core.report import (
    Cell,
    Maker,
    Report,
    bom_report,
    continuity_report,
    cut_report,
    label_report,
)
from ariwire.plugins.api import Registry

if TYPE_CHECKING:
    from openpyxl.worksheet.worksheet import Worksheet

# CONTROL is invalid in Excel cells, NOT_IN_TITLE in sheet names.
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
NOT_IN_TITLE = re.compile(r"[\[\]:*?/\\]")
LONGEST_TITLE = 31
LONGEST_TEXT = 32_767
FORMULA = ("=", "+", "-", "@", "\t", "\r")
DANGEROUS = re.compile(r"\b[^\W\d][\w.]*\(|[|!]")  # function call, DDE command or sheet reference
WIDEST, NARROWEST = 60, 6
HEADER_COLOR, LINE_COLOR = "E8EDF2", "9E9E9E"


class ExcelExporter:
    """One table as a workbook that is ready to print."""

    suffixes = (".xlsx",)

    def __init__(self, name: str, title: str, make: Maker) -> None:
        self.id = f"{name}-excel"
        self.title = f"{title} (Excel)"
        self._make = make

    def export(self, harness: Harness, path: Path) -> None:
        """Write the table to a file."""
        # Not imported at program start: openpyxl loads numpy, which takes a second and 500 MB of
        # memory.
        from openpyxl import Workbook  # noqa: PLC0415 (slow import)
        from openpyxl.worksheet.worksheet import Worksheet  # noqa: PLC0415 (slow import)

        report = self._make(harness)
        book = Workbook()
        sheet = book.active
        if not isinstance(sheet, Worksheet):  # always true for a new workbook
            raise TypeError("the new workbook has no sheet")
        sheet.title = NOT_IN_TITLE.sub("_", report.title)[:LONGEST_TITLE]
        _fill(sheet, report)
        book.properties.title = one_line(CONTROL.sub("\ufffd", harness.name))
        book.properties.creator = "AriWire"
        with path.open("wb") as stream:
            book.save(stream)
        book.close()


class CsvExporter:
    """One table as CSV: UTF-8 with BOM, comma-separated, with decimal points."""

    suffixes = (".csv",)

    def __init__(self, name: str, title: str, make: Maker) -> None:
        self.id = f"{name}-csv"
        self.title = f"{title} (CSV)"
        self._make = make

    def export(self, harness: Harness, path: Path) -> None:
        """Write the table to a file."""
        report = self._make(harness)
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(report.header)
            writer.writerows([_plain(cell) for cell in row] for row in report.rows)


def _fill(sheet: "Worksheet", report: Report) -> None:
    from openpyxl.styles import (  # noqa: PLC0415 (slow import)
        Alignment,
        Border,
        Font,
        PatternFill,
        Side,
    )
    from openpyxl.utils import get_column_letter  # noqa: PLC0415 (slow import)
    from openpyxl.worksheet.properties import PageSetupProperties  # noqa: PLC0415 (slow import)

    line = Side(style="thin", color=LINE_COLOR)
    grid = Border(left=line, right=line, top=line, bottom=line)
    heading = PatternFill("solid", fgColor=HEADER_COLOR)
    for number, row in enumerate((report.header, *report.rows), 1):
        for column, value in enumerate(row, 1):
            cell = sheet.cell(number, column)
            if isinstance(value, str):
                cell.value = _for_excel(value)
                cell.data_type = "s"  # never a formula, regardless of the text
            else:
                cell.value = value
            cell.border = grid
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if number == 1:
                cell.font = Font(bold=True)
                cell.fill = heading
    for column in range(1, len(report.header) + 1):
        texts = [str(row[column - 1] or "") for row in (report.header, *report.rows)]
        width = max(map(len, texts)) + 2
        letter = get_column_letter(column)
        sheet.column_dimensions[letter].width = min(WIDEST, max(NARROWEST, width))
    sheet.freeze_panes = "A2"
    sheet.print_title_rows = "1:1"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)


def _plain(value: Cell) -> str | int | float:
    """Return a value for CSV; texts that Excel would run as a formula get an apostrophe.

    Names such as =A1-X1 (IEC 81346), +5V and -W3 stay unchanged, because label printers need them;
    without a function call or an external command such a formula is harmless.
    """
    if value is None:
        return ""
    if isinstance(value, str) and value.startswith(FORMULA) and DANGEROUS.search(value):
        return f"'{value}"
    return value


def _for_excel(text: str) -> str:
    """Return a text that fits into an Excel cell; a truncated one ends with a note."""
    text = CONTROL.sub("\ufffd", text)
    if len(text) <= LONGEST_TEXT:
        return text
    note = f"… ({len(text)} characters, the CSV file has all)"
    return text[: LONGEST_TEXT - len(note)] + note


class SpreadsheetPlugin:
    """Registers every table in both formats."""

    name = "Tables"
    requires_api = ">=0.1,<0.2"

    def register(self, registry: Registry) -> None:
        """Register the exporters; called once at program start."""
        for name, title, make in (
            ("bom", "Bill of materials", bom_report),
            ("cut-list", "Cut list", cut_report),
            ("labels", "Labels", label_report),
            ("continuity", "Continuity test", continuity_report),
        ):
            registry.add_exporter(ExcelExporter(name, title, make))
            registry.add_exporter(CsvExporter(name, title, make))


plugin = SpreadsheetPlugin()
