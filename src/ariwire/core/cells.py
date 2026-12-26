"""Conversion between tables and the text format of the clipboard, as used by Excel."""

import csv
import io
import re
from collections.abc import Iterable, Mapping, Sequence

# A lone quote is often typed as a ditto mark, and Excel copies it unescaped. A quoted cell is
# therefore accepted only if it contains tabs or line breaks, but not both, and does not start with
# a line break.
_LINES = r'(?!\r)(?:[^"\t]|"")*'
_WITH_TABS = r'(?:[^"\r]|"")*'
_CELL = r'"({})"(?=[\t\r]|\Z)|([^\t\r]*)'


def parse_cells(text: str) -> list[list[str]]:
    """Split a copied table into rows and cells; cells with line breaks are quoted."""
    # Excel ends rows with CR LF and uses a lone LF inside cells; other programs end rows with LF.
    text = text.replace("\r\n", "\r") if "\r\n" in text else text.replace("\n", "\r")
    text = text.removesuffix("\r")
    if not text:
        return []
    rows = _split(text, _CELL.format(f"{_WITH_TABS}|{_LINES}"))
    if len({len(row) for row in rows}) > 1:  # two ditto marks were read as one quoted cell
        rows = _split(text, _CELL.format(_LINES))
    return rows


def _split(text: str, pattern: str) -> list[list[str]]:
    cell = re.compile(pattern)
    rows: list[list[str]] = [[]]
    place = 0
    while found := cell.match(text, place):
        quoted, plain = found.groups()
        rows[-1].append(plain if quoted is None else quoted.replace('""', '"').replace("\r", "\n"))
        place = found.end()
        if place == len(text):
            break
        if text[place] == "\r":
            rows.append([])
        place += 1
    return rows


def changed_rows(
    rows: Iterable[Sequence[str]], changes: Mapping[tuple[int, int], str], width: int
) -> list[list[str]]:
    """Return a table with changed cells; it grows if needed, and empty rows are removed."""
    result = [list(row) for row in rows]
    for (row, column), text in sorted(changes.items()):
        while len(result) <= row:
            result.append([""] * width)
        result[row][column] = text
    return [row for row in result if any(cell.strip() for cell in row)]


def format_cells(rows: Iterable[Sequence[str]]) -> str:
    """Return a table in the clipboard format of Excel."""
    buffer = io.StringIO(newline="")
    csv.writer(buffer, dialect="excel-tab", lineterminator="\r\n").writerows(rows)
    return buffer.getvalue()
