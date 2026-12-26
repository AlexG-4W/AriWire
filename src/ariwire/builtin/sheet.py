"""The default drawing sheet: frame, title block, revisions and notes.

This module is the reference example for a DrawingStyle. A style receives a finished drawing and
returns a new one, so it does not depend on how the harness was laid out.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from ariwire.core.company import Company
from ariwire.core.drawing import (
    Arc,
    Circle,
    Drawing,
    Image,
    Layer,
    Polyline,
    Rect,
    Shape,
    Stroke,
    Text,
    moved,
    turned_box,
)
from ariwire.core.fonts import SMALLEST_TEXT, fit, text_width, wrap
from ariwire.core.model import Harness
from ariwire.core.picture import drawn
from ariwire.plugins.api import Registry

# Width and height of the landscape formats in mm, in ascending order.
SHEETS = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841)}
BINDING, MARGIN = 20.0, 10.0  # the wider left margin is for binding
GAP = 6.0
BLOCK_WIDTH, BLOCK_HEIGHT = 180.0, 40.0
LINE = 5.0
SMALL, NORMAL, LARGE, TITLE = 1.8, 2.5, 3.5, 5.0
PAD = 1.5
THICK, THIN = Stroke(width=0.5), Stroke(width=0.25)
MOST_REVISIONS = 8
MOST_LINES_OF_NOTE = 100
REVISION_WIDTHS = (15.0, 25.0, 100.0, 40.0)

LABELS = {
    "en": {
        "title": "Title", "number": "Number", "revision": "Revision", "sheet": "Sheet size",
        "customer": "Customer", "author": "Drawn by", "checked": "Checked by", "date": "Date",
        "scale": "Scale", "none": "not to scale", "description": "Description", "notes": "Notes",
        "earlier": "earlier changes: {}", "more": "… more lines in the project: {}",
        "changes": ("Rev.", "Date", "Change", "By"),
    },
    "ru": {
        "title": "Название", "number": "Номер", "revision": "Ревизия", "sheet": "Формат",
        "customer": "Заказчик", "author": "Разработал", "checked": "Проверил", "date": "Дата",
        "scale": "Масштаб", "none": "без масштаба", "description": "Описание",
        "notes": "Примечания", "earlier": "более ранних изменений: {}",
        "more": "… ещё строк в проекте: {}", "changes": ("Рев.", "Дата", "Изменение", "Кто"),
    },
}  # fmt: skip


class SheetStyle:
    """Sheets from A4 to A0 with a title block in the corner."""

    id = "sheet"
    title = "Sheet with a title block"

    def apply(self, drawing: Drawing, harness: Harness, company: Company) -> Drawing:
        """Choose the sheet, scale the drawing down if needed and add the frame."""
        # The heading is omitted, because the title block contains the name of the harness.
        shapes = [shape for shape in drawing.shapes if shape.owner != ("harness",)]
        name, scale = _choose(harness.drawing.sheet, shapes, harness)
        width, height = SHEETS[name]
        frame = _Box(BINDING, MARGIN, width - BINDING - MARGIN, height - 2 * MARGIN)
        band = _band_height(harness, frame)
        area = _Box(frame.x + GAP, frame.y + GAP, frame.width - 2 * GAP, frame.height - band - GAP)
        left, top, right, bottom = _bounds(shapes)
        dx = area.x + (area.width - (right - left) * scale) / 2 - left * scale
        dy = area.y + (area.height - (bottom - top) * scale) / 2 - top * scale
        placed = tuple(moved(shape, scale, dx, dy) for shape in shapes)
        border = _rect(frame, THICK)
        extra = (border, *_title_block(harness, company, name, frame), *_notes(harness, frame))
        extra = (*extra, *_revisions(harness, frame))
        return Drawing(drawing.title, width, height, (*placed, *extra))


class SheetPlugin:
    """Registers the sheet style."""

    name = "Sheet"
    requires_api = ">=0.1,<0.2"

    def register(self, registry: Registry) -> None:
        """Register the style; called once at program start."""
        registry.add_style(SheetStyle())


plugin = SheetPlugin()


@dataclass(frozen=True, slots=True)
class _Box:
    x: float
    y: float
    width: float
    height: float


def _rect(box: _Box, stroke: Stroke) -> Rect:
    return Rect(box.x, box.y, box.width, box.height, stroke, layer=Layer.FRAME)


def _choose(wanted: str | None, shapes: list[Shape], harness: Harness) -> tuple[str, float]:
    """Return the sheet format and the scale of the drawing on it."""
    # Small texts on connector pictures must not lead to a larger sheet.
    sizes = [
        shape.size
        for shape in shapes
        if isinstance(shape, Text) and shape.layer is not Layer.SYMBOL
    ]
    smallest = min(sizes, default=NORMAL)
    left, top, right, bottom = _bounds(shapes)
    name, scale = "A4", 1.0
    for name in [wanted] if wanted else SHEETS:
        width, height = SHEETS[name]
        frame = _Box(BINDING, MARGIN, width - BINDING - MARGIN, height - 2 * MARGIN)
        across = frame.width - 2 * GAP
        down = frame.height - _band_height(harness, frame) - GAP
        scale = min(1.0, across / max(right - left, 1.0), down / max(bottom - top, 1.0))
        notes_fit = len(_all_note_lines(harness, frame)) <= _most_note_lines(frame)
        if smallest * scale >= SMALLEST_TEXT and notes_fit:
            break
    return name, scale


def _bounds(shapes: Iterable[Shape]) -> tuple[float, float, float, float]:
    """Return the bounding box of the shapes: left, top, right, bottom."""
    boxes = [_bounds_of(shape) for shape in shapes] or [(0.0, 0.0, 1.0, 1.0)]
    lefts, tops, rights, bottoms = zip(*boxes, strict=True)
    return min(lefts), min(tops), max(rights), max(bottoms)


def _bounds_of(shape: Shape) -> tuple[float, float, float, float]:
    match shape:
        case Text():
            right = shape.x + text_width(shape.text, shape.size)
            box = (shape.x, shape.y - shape.size, right, shape.y + shape.size * 0.3)
            return turned_box(box, (shape.x, shape.y), shape.angle)
        case Rect():
            return shape.x, shape.y, shape.x + shape.width, shape.y + shape.height
        case Polyline():
            xs, ys = zip(*shape.points, strict=True)
            return min(xs), min(ys), max(xs), max(ys)
        case Image():
            xs, ys = zip(*shape.corners(), strict=True)
            return min(xs), min(ys), max(xs), max(ys)
        case Circle() | Arc():
            radius = shape.radius
            return shape.x - radius, shape.y - radius, shape.x + radius, shape.y + radius


# --- the band at the bottom ------------------------------------------------------------------


def _band_height(harness: Harness, frame: _Box) -> float:
    changes = min(len(harness.revisions), MOST_REVISIONS + 1)  # plus a row about omitted ones
    right = BLOCK_HEIGHT + (LINE * (changes + 1) if changes else 0.0)
    lines = len(_note_lines(harness, frame))
    left = LINE * (lines + 1) + 2 * PAD if lines else 0.0
    return max(right, left) + GAP


def _title_block(harness: Harness, company: Company, sheet: str, frame: _Box) -> Iterator[Shape]:
    labels = LABELS[harness.drawing.language]
    x0 = frame.x + frame.width - BLOCK_WIDTH
    y0 = frame.y + frame.height - BLOCK_HEIGHT

    def cell(
        box: tuple[float, float, float, float], label: str, value: str, size: float = NORMAL
    ) -> Iterator[Shape]:
        x, y, width, height = box
        yield Rect(x0 + x, y0 + y, width, height, THIN, "#ffffff", Layer.FRAME)
        room = width - 2 * PAD
        text = fit(str(labels[label]), SMALL, room)
        left = x0 + x + PAD
        yield Text(left, y0 + y + 2.6, text, SMALL, color="#616161", layer=Layer.FRAME)
        size, lines = _filled(value, size, room, height - SMALL - PAD)
        for number, line in enumerate(lines, 1):
            baseline = y0 + y + height - PAD - (len(lines) - number) * size * 1.3
            yield Text(left, baseline, line, size, bold=size > NORMAL, layer=Layer.FRAME)

    yield from _company(company, x0, y0)
    yield from cell((60, 0, 75, 24), "title", harness.name, TITLE)
    yield from cell((135, 0, 45, 12), "number", harness.number, LARGE)
    yield from cell((135, 12, 22.5, 12), "revision", harness.revision, LARGE)
    yield from cell((157.5, 12, 22.5, 12), "sheet", sheet, LARGE)
    yield from cell((0, 24, 60, 8), "customer", harness.customer)
    yield from cell((60, 24, 37.5, 8), "author", harness.author)
    yield from cell((97.5, 24, 37.5, 8), "checked", harness.checked_by)
    date = harness.date.isoformat() if harness.date else ""
    yield from cell((135, 24, 45, 8), "date", date)
    yield from cell((0, 32, 135, 8), "description", harness.description)
    yield from cell((135, 32, 45, 8), "scale", str(labels["none"]))
    yield Rect(x0, y0, BLOCK_WIDTH, BLOCK_HEIGHT, THICK, layer=Layer.FRAME)


def _filled(value: str, size: float, width: float, height: float) -> tuple[float, list[str]]:
    """Return the largest size at which the whole text fits into a cell, and its lines.

    A truncated document number would refer to another drawing, so the text shrinks instead.
    """
    for smaller in (size, *(step for step in (LARGE, NORMAL, SMALL) if step < size)):
        size = smaller
        most = max(1, int(height / (size * 1.3)))
        lines = wrap(value, size, width, most)
        if not any(line.endswith("…") for line in lines):
            return size, lines
    return size, wrap(value, size, width, most, inside_words=True)


def _company(company: Company, x: float, y: float) -> Iterator[Shape]:
    width, height = 60.0, 24.0
    yield Rect(x, y, width, height, THIN, "#ffffff", Layer.FRAME)
    room = height - 2 * PAD
    if company.name:
        room -= LARGE + PAD
        name = fit(company.name, LARGE, width - 2 * PAD)
        left = x + (width - text_width(name, LARGE)) / 2
        baseline = y + height - PAD - 0.5 if company.logo else y + height / 2 + LARGE * 0.35
        yield Text(left, baseline, name, LARGE, bold=True, layer=Layer.FRAME)
    if logo := company.logo:
        scale = min((width - 2 * PAD) / logo.width, room / logo.height)
        left = x + (width - logo.width * scale) / 2
        yield from drawn(logo, left, y + PAD + (room - logo.height * scale) / 2, scale)


def _revisions(harness: Harness, frame: _Box) -> Iterator[Shape]:
    """Draw the latest revisions above the title block, the newest one at the bottom."""
    changes = harness.revisions[-MOST_REVISIONS:]
    if not changes:
        return
    labels = LABELS[harness.drawing.language]
    rows = [tuple(labels["changes"])]
    if earlier := len(harness.revisions) - len(changes):
        rows.append(("…", "", str(labels["earlier"]).format(earlier), ""))
    rows += [
        (item.revision, item.date.isoformat() if item.date else "", item.description, item.author)
        for item in changes
    ]
    top = frame.y + frame.height - BLOCK_HEIGHT - LINE * len(rows)
    left = frame.x + frame.width - BLOCK_WIDTH
    for number, row in enumerate(rows):
        x, y = left, top + LINE * number
        for width, value in zip(REVISION_WIDTHS, row, strict=True):
            fill = "#e8edf2" if number == 0 else "#ffffff"
            yield Rect(x, y, width, LINE, THIN, fill, Layer.FRAME)
            text = fit(value, NORMAL, width - 2 * PAD)
            if text:
                yield Text(x + PAD, y + LINE - PAD, text, bold=number == 0, layer=Layer.FRAME)
            x += width


def _most_note_lines(frame: _Box) -> int:
    """Return the maximum number of note lines; half of the height is reserved for the drawing."""
    return int(frame.height / 2 / LINE) - 1


def _all_note_lines(harness: Harness, frame: _Box) -> list[str]:
    room = frame.width - BLOCK_WIDTH - 2 * PAD - GAP
    return [
        line
        for number, note in enumerate(harness.notes, 1)
        for line in wrap(f"{number}. {note}", NORMAL, room, MOST_LINES_OF_NOTE, inside_words=True)
    ]


def _note_lines(harness: Harness, frame: _Box) -> list[str]:
    """Return the notes; if they do not fit, the last line states how many are omitted."""
    lines = _all_note_lines(harness, frame)
    most = _most_note_lines(frame)
    if len(lines) > most:
        more = str(LABELS[harness.drawing.language]["more"]).format(len(lines) - most + 1)
        lines = [*lines[: most - 1], more]
    return lines


def _notes(harness: Harness, frame: _Box) -> Iterator[Shape]:
    lines = _note_lines(harness, frame)
    if not lines:
        return
    x = frame.x + PAD
    y = frame.y + frame.height - PAD - LINE * len(lines)
    heading = str(LABELS[harness.drawing.language]["notes"])
    for number, line in enumerate([heading, *lines]):
        yield Text(x, y + LINE * number, line, bold=number == 0, layer=Layer.FRAME)
