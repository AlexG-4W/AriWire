"""Tables below the schematic: pinouts and the list of connections.

A long table is split into parts of about ``MOST_ROWS`` lines, each with its own header. The parts
are placed side by side and continue below when the width is used up. Long texts are wrapped and not
truncated, because the tables are used for manufacturing.
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from ariwire.core.drawing import Drawing, Owner, Rect, Shape, Text
from ariwire.core.fonts import text_width, wrap
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness
from ariwire.core.tables import connection_rows, end_name, pin_rows
from ariwire.core.units import number_text
from ariwire.render import styles
from ariwire.render.texts import Words

ROW = 4.5
MOST_ROWS = 40
MOST_LINES = 200  # per cell; only a safeguard against extreme texts
CELL_LIMIT = 60.0
GAP = 8.0
SMALLEST_WIDTH = 250.0


@dataclass(frozen=True, slots=True)
class Table:
    """A table whose rows have an owner."""

    title: str
    header: tuple[str, ...]
    rows: tuple[tuple[Owner, tuple[str, ...]], ...]


def with_tables(drawing: Drawing, harness: Harness) -> Drawing:
    """Add the tables enabled in the drawing options."""
    return below(drawing, _tables(harness))


def below(drawing: Drawing, tables: Iterable[Table]) -> Drawing:
    """Place tables below a drawing."""
    parts = [part for table in tables for part in _parts(table)]
    if not parts:
        return drawing
    shapes: list[Shape] = list(drawing.shapes)
    limit = max(drawing.width, SMALLEST_WIDTH) - styles.MARGIN
    x, y, lowest, widest = styles.MARGIN, drawing.height, drawing.height, drawing.width
    for part in parts:
        widths = _widths(part)
        width = max(sum(widths), text_width(part.title, styles.TEXT_SIZE))
        if x > styles.MARGIN and x + width > limit:
            x, y = styles.MARGIN, lowest + GAP
        shapes.extend(_draw(part, widths, x, y))
        x += width + GAP
        widest = max(widest, x - GAP + styles.MARGIN)
        lines = sum(_lines_of(cells) for _, cells in part.rows)
        lowest = max(lowest, y + ROW * (lines + 2))
    return Drawing(drawing.title, widest, lowest + styles.MARGIN, tuple(shapes))


def _tables(harness: Harness) -> Iterator[Table]:
    options = harness.drawing
    words = Words(options.language)
    index = HarnessIndex(harness)
    if options.pinout_table:
        for connector in harness.connectors:
            yield Table(
                title=" · ".join(filter(None, (connector.id, connector.label, connector.type))),
                header=tuple(
                    words(name) for name in ("pin", "signal", "role", "description", "joined")
                ),
                rows=tuple(
                    (
                        ("connectors", connector.id, row.pin),
                        (
                            row.pin,
                            row.signal,
                            words(row.role) if row.role else "",
                            row.description,
                            ", ".join(end_name(end, words("free")) for _, end, _ in row.joined),
                        ),
                    )
                    for row in pin_rows(index, connector)
                    if row.joined or not options.hide_unused_pins
                ),
            )
    if options.connection_table:
        yield Table(
            title=words("connections"),
            header=tuple(
                words(name)
                for name in ("from", "to", "conductor", "color", "area_mm2", "length_mm")
            ),
            rows=tuple(
                (
                    ("connections", row.id),
                    (
                        end_name(row.start, words("free")),
                        end_name(row.end, words("free")),
                        row.conductor,
                        words("shield") if row.is_shield else row.color,
                        number_text(row.area_mm2),
                        "?" if row.length_mm is None else number_text(row.length_mm),
                    ),
                )
                for row in connection_rows(index)
            ),
        )


def _parts(table: Table) -> Iterator[Table]:
    """Split a long table; a table without rows is omitted."""
    parts: list[list[tuple[Owner, tuple[str, ...]]]] = []
    room = 0
    for row in table.rows:
        needed = _lines_of(row[1])
        if not parts or needed > room:
            parts.append([])
            room = MOST_ROWS
        parts[-1].append(row)
        room -= needed
    for number, rows in enumerate(parts, 1):
        title = table.title if len(parts) == 1 else f"{table.title} ({number}/{len(parts)})"
        yield Table(title, table.header, tuple(rows))


def _wrapped(cell: str) -> list[str]:
    return wrap(cell, styles.TEXT_SIZE, CELL_LIMIT, MOST_LINES, inside_words=True) or [""]


def _lines_of(cells: Iterable[str]) -> int:
    return max(len(_wrapped(cell)) for cell in cells)


def _widths(table: Table) -> list[float]:
    columns = zip(table.header, *(cells for _, cells in table.rows), strict=True)
    return [
        min(CELL_LIMIT, max(text_width(text, styles.TEXT_SIZE) for text in column))
        + 2 * styles.PADDING
        for column in columns
    ]


def _draw(table: Table, widths: Sequence[float], x: float, y: float) -> Iterator[Shape]:
    yield Text(x, y + ROW * 0.7, table.title, bold=True)
    lines: list[tuple[Owner, tuple[str, ...]]] = [((), table.header), *table.rows]
    top = y + ROW
    for number, (owner, cells) in enumerate(lines):
        left, height = x, ROW * _lines_of(cells)
        for width, cell in zip(widths, cells, strict=True):
            fill = "#ffffff" if number else styles.HEADER_FILL
            yield Rect(left, top, width, height, fill=fill, owner=owner)
            for line, text in enumerate(_wrapped(cell)):
                if text:
                    baseline = top + ROW * (line + 0.5) + styles.TEXT_SIZE * 0.35
                    yield Text(left + styles.PADDING, baseline, text, bold=not number, owner=owner)
            left += width
        top += height
