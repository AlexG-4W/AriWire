"""Tables are written as Excel and CSV files; the values are read back."""

import csv
from pathlib import Path

import pytest
from openpyxl import load_workbook

from ariwire.builtin.spreadsheet import CsvExporter, ExcelExporter, _plain
from ariwire.core.model import Harness
from ariwire.core.report import Report, bom_report


def report(_: Harness) -> Report:
    return Report(
        "A/B [test]: " + "long " * 20,
        ("Text", "Number", "Nothing"),
        (("=1+1", 5, None), ("+5V", 0.25, ""), ("line\nbreak \x01", -3, "@SUM(A1)")),
    )


def test_workbook_has_the_same_values(tmp_path: Path, branched: Harness) -> None:
    path = tmp_path / "bom.xlsx"
    ExcelExporter("bom", "BOM", bom_report).export(branched, path)
    book = load_workbook(path)
    [sheet] = book.worksheets
    expected = bom_report(branched)
    assert sheet.title == "BOM"
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0] == expected.header
    assert [tuple(cell or None for cell in row) for row in rows[1:]] == [
        tuple(cell or None for cell in row) for row in expected.rows
    ]
    assert sheet.freeze_panes == "A2"
    assert isinstance(sheet["F2"].value, int)


def test_texts_are_never_formulas(tmp_path: Path, branched: Harness) -> None:
    path = tmp_path / "a.xlsx"
    ExcelExporter("a", "A", report).export(branched, path)
    [sheet] = load_workbook(path).worksheets
    assert sheet["A2"].data_type == "s"
    assert sheet["A2"].value == "=1+1"
    assert sheet["C4"].data_type == "s"
    assert sheet["A4"].value == "line\nbreak \ufffd"
    assert sheet["B2"].value == 5
    assert len(sheet.title) <= 31


def test_csv_can_be_read_by_programs(tmp_path: Path, branched: Harness) -> None:
    path = tmp_path / "a.csv"
    CsvExporter("a", "A", report).export(branched, path)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf"), "Excel needs the mark for Cyrillic"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows == [
        ["Text", "Number", "Nothing"],
        ["=1+1", "5", ""],
        ["+5V", "0.25", ""],
        ["line\nbreak \x01", "-3", "'@SUM(A1)"],
    ]


# --- texts in cells ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "written"),
    [
        ("=A1-X1", "=A1-X1"),  # an IEC 81346 designation; label printers need it unchanged
        ("+5V (IO)", "+5V (IO)"),
        ("-W3", "-W3"),
        ("@home", "@home"),
        ('=HYPERLINK("http://x")', '\'=HYPERLINK("http://x")'),
        ("+cmd|' /C calc'!A0", "'+cmd|' /C calc'!A0"),
        ("-2+SUM(A1)", "'-2+SUM(A1)"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("SUM(A1)", "SUM(A1)"),
    ],
)
def test_only_texts_that_could_do_something_are_changed(text: str, written: str) -> None:
    assert _plain(text) == written


def test_text_that_excel_cannot_hold_says_so(tmp_path: Path, branched: Harness) -> None:
    path = tmp_path / "a.xlsx"
    text = "L1, " * 10_000

    def make(_: object) -> Report:
        return Report("A", ("Text",), ((text,),))

    ExcelExporter("a", "A", make).export(branched, path)
    [sheet] = load_workbook(path).worksheets
    value = str(sheet["A2"].value)
    assert len(value) <= 32767
    assert value.endswith("… (40000 characters, the CSV file has all)")
