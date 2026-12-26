"""Look 1: layout of connectors, splices and conductors on a sheet.

Blocks are arranged in columns by their distance from the first connector. A conductor leaves its
block to the right, carries its label and runs straight to the next column. Every conductor has its
own height at both ends, so two conductors can cross but never overlap. Blocks in the same column
are connected by a loop on their right side.
"""

from collections import defaultdict, deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from ariwire.core.drawing import Drawing, Owner, Point, Polyline, Rect, Shape, Stroke, Text
from ariwire.core.index import HarnessIndex
from ariwire.core.model import (
    Connection,
    Connector,
    EndPoint,
    FreeEnd,
    Harness,
    PinRef,
    Splice,
    SpliceRef,
)
from ariwire.core.topology import connection_length_mm
from ariwire.core.units import number_text
from ariwire.render import styles

LEFT, RIGHT = 0, 1
FREE = "free"


@dataclass(slots=True)
class Row:
    """One table row; it grows if several conductors share a pin."""

    cells: tuple[str, ...]
    used: list[int] = field(default_factory=lambda: [0, 0])
    y: float = 0.0

    @property
    def height(self) -> float:
        """Height for all conductors on the busier side."""
        return styles.ROW * max(1, *self.used)

    def take_slot(self, side: int) -> int:
        """Reserve a slot for one more conductor and return its index."""
        self.used[side] += 1
        return self.used[side] - 1


@dataclass(slots=True)
class Block:
    """A connector, a splice or a free end on the sheet. A free end has no header."""

    header: tuple[str, ...]
    rows: dict[str, Row]
    owner: Owner = ()
    column: int = 0
    x: float = 0.0
    y: float = 0.0
    _widths: list[float] = field(default_factory=list)

    @property
    def header_height(self) -> float:
        """Height of the lines above the table."""
        return styles.ROW * len(self.header)

    @property
    def height(self) -> float:
        """Total height."""
        return self.header_height + sum(row.height for row in self.rows.values())

    @property
    def gap(self) -> float:
        """Empty space below the block."""
        return styles.BLOCK_GAP if self.header else 0.0

    @property
    def cell_widths(self) -> list[float]:
        """Widths of the table columns; the last one is extended to the width of the header."""
        if self._widths:  # cached, because every wire needs them and the texts are constant
            return self._widths
        columns = zip(*(row.cells for row in self.rows.values()), strict=True)
        widths = [_widest(column) for column in columns]
        if self.header:
            widths[-1] += max(0.0, _widest(self.header) - sum(widths))
        self._widths = widths
        return widths

    @property
    def right(self) -> float:
        """The x coordinate of the right side."""
        return self.x + sum(self.cell_widths)

    def place(self, x: float, y: float) -> None:
        """Set the position of the block and of its rows."""
        self.x, self.y = x, y
        top = y + self.header_height
        for row in self.rows.values():
            row.y = top
            top += row.height


@dataclass(slots=True)
class Link:
    """A conductor; ``start`` is always the end that it leaves to the right."""

    start: Block
    start_row: Row
    start_slot: int
    end: Block
    end_row: Row
    end_slot: int
    label: str
    color: str
    owner: Owner

    @property
    def is_loop(self) -> bool:
        """True if both ends are in the same column."""
        return self.start.column == self.end.column

    @property
    def start_y(self) -> float:
        """Height at which the conductor leaves."""
        return self.start_row.y + styles.ROW * (self.start_slot + 0.5)

    @property
    def end_y(self) -> float:
        """Height at which the conductor arrives."""
        return self.end_row.y + styles.ROW * (self.end_slot + 0.5)


def build_drawing(harness: Harness) -> Drawing:
    """Draw a harness that has passed validation."""
    index = HarnessIndex(harness)
    blocks = _blocks(index)
    _assign_columns(blocks, harness.connections)
    links = [_link(index, blocks, connection) for connection in harness.connections]
    columns: dict[int, list[Block]] = defaultdict(list)
    for block in blocks.values():
        columns[block.column].append(block)

    revision = f"rev. {harness.revision}" if harness.revision else ""
    title = " · ".join(filter(None, (harness.number, harness.name, revision)))
    baseline = styles.MARGIN + styles.TITLE_SIZE
    top = baseline + styles.MARGIN
    x = styles.MARGIN
    width = x + styles.text_width(title, styles.TITLE_SIZE)
    height = baseline
    wires: list[Shape] = []
    for number in sorted(columns):
        y = top
        for block in columns[number]:
            block.place(x, y)
            height = max(height, y + block.height)
            y += block.height + block.gap
    # The heights are final; a second pass sets the x coordinates from left to right.
    for number in sorted(columns):
        for block in columns[number]:
            block.place(x, block.y)
        edge = max(block.right for block in columns[number])
        outgoing = [link for link in links if link.start.column == number]
        x = _draw_links(wires, outgoing, edge)
        width = max(width, x)

    tables = [shape for block in blocks.values() for shape in _draw_block(block)]
    heading = Text(styles.MARGIN, baseline, title, styles.TITLE_SIZE, bold=True, owner=("harness",))
    size = (width + styles.MARGIN, height + styles.MARGIN)
    return Drawing(title, *size, shapes=(heading, *wires, *tables))


def _widest(texts: Iterable[str]) -> float:
    return max(styles.text_width(text) for text in texts) + 2 * styles.PADDING


def _blocks(index: HarnessIndex) -> dict[str, Block]:
    blocks = {item.id: _connector_block(index, item) for item in index.harness.connectors}
    blocks |= {item.id: _splice_block(item) for item in index.harness.splices}
    free = (
        (address, connection.id)
        for connection in index.harness.connections
        for address, _ in _addresses(connection)
        if address not in blocks
    )
    return blocks | {
        address: Block((), {"": Row((FREE,))}, ("connections", name)) for address, name in free
    }


def _connector_block(index: HarnessIndex, connector: Connector) -> Block:
    heading = f"{connector.id} {connector.label}".rstrip()
    rows = {
        signal.pin: Row((signal.pin, signal.name, signal.role or ""))
        for signal in index.pinout(connector)
    }
    return Block((heading, connector.type), rows, ("connectors", connector.id))


def _splice_block(splice: Splice) -> Block:
    heading = f"{splice.id} {splice.label}".rstrip()
    return Block((heading,), {"": Row(("",))}, ("splices", splice.id))


def _addresses(connection: Connection) -> tuple[tuple[str, str], tuple[str, str]]:
    """Return the block and the row of both ends."""

    def address(end: EndPoint, side: str) -> tuple[str, str]:
        match end:
            case PinRef():
                return end.connector, end.pin
            case SpliceRef():
                return end.splice, ""
            case FreeEnd():
                # Every free end is a separate block; NUL cannot occur in the ids of other objects.
                return f"{FREE}\0{connection.id}\0{side}", ""

    return address(connection.start, "start"), address(connection.end, "end")


def _assign_columns(blocks: dict[str, Block], connections: Iterable[Connection]) -> None:
    neighbours: dict[str, list[str]] = defaultdict(list)
    for connection in connections:
        (first, _), (second, _) = _addresses(connection)
        neighbours[first].append(second)
        neighbours[second].append(first)
    seen: set[str] = set()
    for root in blocks:
        queue = deque([(root, 0)] if root not in seen else [])
        seen.add(root)
        while queue:
            name, column = queue.popleft()
            blocks[name].column = column
            for neighbour in neighbours[name]:
                if neighbour not in seen:
                    seen.add(neighbour)
                    queue.append((neighbour, column + 1))


def _link(index: HarnessIndex, blocks: dict[str, Block], connection: Connection) -> Link:
    (start_id, start_pin), (end_id, end_pin) = _addresses(connection)
    if blocks[start_id].column > blocks[end_id].column:
        start_id, start_pin, end_id, end_pin = end_id, end_pin, start_id, start_pin
    start, end = blocks[start_id], blocks[end_id]
    start_row, end_row = start.rows[start_pin], end.rows[end_pin]
    conductor = index.conductor(connection.conductor)
    length = connection_length_mm(index, connection)
    label = [conductor.label, conductor.color]
    label += [f"{number_text(conductor.area_mm2)} mm²"] if conductor.area_mm2 is not None else []
    label += [f"{number_text(length)} mm"] if length else []  # 0 mm means unknown
    return Link(
        start=start,
        start_row=start_row,
        start_slot=start_row.take_slot(RIGHT),
        end=end,
        end_row=end_row,
        end_slot=end_row.take_slot(RIGHT if start.column == end.column else LEFT),
        label=" ".join(filter(None, label)),
        color=conductor.color,
        owner=("connections", connection.id),
    )


def _draw_links(shapes: list[Shape], links: list[Link], edge: float) -> float:
    """Draw the conductors that leave one column; return the x coordinate of the next column."""
    if not links:
        return edge
    turn = edge + _widest(link.label for link in links)
    for link in links:
        if link.is_loop:
            turn += styles.LANE
            back = (link.end.right, link.end_y)
            path = [
                (link.start.right, link.start_y),
                (turn, link.start_y),
                (turn, link.end_y),
                back,
            ]
            shapes.extend(_wire(path, link, edge))
    through = [link for link in links if not link.is_loop]
    if not through:
        return turn
    turn += styles.LANE
    steepest = max(abs(link.end_y - link.start_y) for link in through)
    next_column = turn + max(styles.MIN_CROSSING, steepest * styles.CROSSING_SLOPE)
    for link in through:
        path = [
            (link.start.right, link.start_y),
            (turn, link.start_y),
            (next_column, link.end_y),
            (next_column + styles.LANE, link.end_y),
        ]
        shapes.extend(_wire(path, link, edge))
    return next_column + styles.LANE


def _wire(path: list[Point], link: Link, edge: float) -> Iterator[Shape]:
    base, stripe = styles.wire_colors(link.color)
    owner = link.owner
    yield Polyline(tuple(path), Stroke(width=styles.WIRE_OUTLINE), owner=owner)
    yield Polyline(tuple(path), Stroke(base, styles.WIRE_WIDTH), owner=owner)
    if stripe:
        dashed = Stroke(stripe, styles.WIRE_WIDTH, styles.STRIPE_DASH)
        yield Polyline(tuple(path), dashed, owner=owner)
    yield Text(edge + styles.PADDING, link.start_y - styles.LABEL_LIFT, link.label, owner=owner)


def _draw_block(block: Block) -> Iterator[Shape]:
    owner = block.owner
    first = block.x + styles.PADDING
    if not block.header:
        for row in block.rows.values():
            yield Text(first, _baseline(row.y + row.height / 2), row.cells[0], owner=owner)
        return
    widths = block.cell_widths
    total = sum(widths)
    fill = styles.HEADER_FILL
    yield Rect(block.x, block.y, total, block.header_height, fill=fill, owner=owner)
    for number, line in enumerate(block.header):
        middle = block.y + styles.ROW * (number + 0.5)
        yield Text(first, _baseline(middle), line, bold=number == 0, owner=owner)
    for pin, row in block.rows.items():
        owner = (*block.owner, pin) if pin else block.owner
        left = block.x
        for width, cell in zip(widths, row.cells, strict=True):
            yield Rect(left, row.y, width, row.height, fill="#ffffff", owner=owner)
            if cell:
                middle = row.y + row.height / 2
                yield Text(left + styles.PADDING, _baseline(middle), cell, owner=owner)
            left += width


def _baseline(middle: float) -> float:
    return middle + styles.TEXT_SIZE * 0.35
