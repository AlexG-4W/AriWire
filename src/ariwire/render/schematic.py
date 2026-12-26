"""Look 2: schematic with every wire between its pins, not to scale.

Blocks are arranged in columns by their distance from the first connector, in an order that
minimizes wire crossings. The space between two columns contains, from left to right: wire labels,
cable markers, lanes of wires that return to the same column, the crossing zone. Every wire has its
own height at both ends, so two wires can cross but never overlap. A wire across several columns has
its own row in each of them.
"""

from bisect import bisect_left, bisect_right, insort
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import pairwise

from ariwire.core.drawing import Drawing, Layer, Owner, Point, Polyline, Rect, Shape, Stroke, Text
from ariwire.core.fonts import fit, text_width
from ariwire.core.index import HarnessIndex
from ariwire.core.model import (
    Connection,
    Connector,
    CoreRef,
    DrawingOptions,
    EndPoint,
    FreeEnd,
    Harness,
    PinRef,
    Position,
    ShieldRef,
    Splice,
    SpliceRef,
)
from ariwire.core.picture import Picture, drawn
from ariwire.core.tables import end_name
from ariwire.core.topology import connection_length_mm
from ariwire.core.units import number_text
from ariwire.render import styles
from ariwire.render.texts import Words

LEFT, RIGHT = 0, 1
ROW = 4.5
BLOCK_GAP = 5.0
LANE = 3.0
CELL_LIMIT = 45.0
HEADING_LIMIT = 80.0
LABEL_LIMIT = 90.0
CABLE_LIMIT = 90.0  # the end of a type name often gives the number of cores and the area
TITLE_LIMIT = 260.0
SLOPE = 0.35  # width of the crossing zone / its height; keeps neighbouring wires about 1.5 mm apart
SHIELD_STROKE = Stroke("#424242", 0.5, (1.5, 1.0))
MARK_STROKE = Stroke("#000000", 0.18)
MARK_WIDTH = 2.4
DOT = 1.0
PICTURE_WIDTH, PICTURE_HEIGHT = 50.0, 30.0
SWEEPS = 8
MOST_PASSES = 30
TOP = 2 * styles.MARGIN + styles.TITLE_SIZE  # below the heading


@dataclass(slots=True)
class Row:
    """One pin; it grows if several conductors share it."""

    cells: tuple[str, ...]
    used: list[int] = field(default_factory=lambda: [0, 0])
    y: float = 0.0

    @property
    def height(self) -> float:
        """Height for all conductors on the busier side."""
        return ROW * max(1, *self.used)


@dataclass(slots=True)
class Block:
    """A connector, a splice or a free end. A free end has no header and no frame."""

    owner: Owner
    header: tuple[str, ...]
    rows: dict[str, Row]
    note: str = ""
    picture: Picture | None = None
    position: Position | None = None  # set by the user
    is_pass: bool = False  # only a row through which a wire crosses the column
    column: int = 0
    x: float = 0.0
    y: float = 0.0
    widths: list[float] = field(default_factory=list)
    picture_scale: float = 1.0

    def __post_init__(self) -> None:
        if self.is_pass:
            self.widths = [0.0]
            return
        self._drop_empty_columns()
        cells = list(zip(*(row.cells for row in self.rows.values()), strict=True)) or [("",)]
        self.widths = [_widest(column) for column in cells]
        needed = _widest([*self.header, self.note])
        if self.picture is not None:
            shrink = min(PICTURE_WIDTH / self.picture.width, PICTURE_HEIGHT / self.picture.height)
            self.picture_scale = min(1.0, shrink)
            needed = max(needed, self.picture.width * self.picture_scale + 2 * styles.PADDING)
        self.widths[-1] += max(0.0, needed - sum(self.widths))

    def _drop_empty_columns(self) -> None:
        """Remove the name or role column if it is empty for all pins; pin numbers are kept."""
        cells = [row.cells for row in self.rows.values()]
        kept = [
            number
            for number in range(len(cells[0]) if cells else 0)
            if number == 0 or any(row[number] for row in cells)
        ]
        for row in self.rows.values():
            row.cells = tuple(row.cells[number] for number in kept)

    @property
    def is_free(self) -> bool:
        """True for a free end, which is only a word at the end of a wire."""
        return not self.header

    @property
    def picture_height(self) -> float:
        """Height of the area with the picture."""
        if self.picture is None:
            return 0.0
        return self.picture.height * self.picture_scale + styles.PADDING

    @property
    def header_height(self) -> float:
        """Height of everything above the table."""
        return ROW * len(self.header) + self.picture_height

    @property
    def height(self) -> float:
        """Total height."""
        rows = sum(row.height for row in self.rows.values())
        return self.header_height + rows + (ROW if self.note else 0.0)

    @property
    def right(self) -> float:
        """The x coordinate of the right side."""
        return self.x + sum(self.widths)

    def place(self, y: float) -> None:
        """Set the height of the block and of its rows."""
        self.y = y
        top = y + self.header_height
        for row in self.rows.values():
            row.y = top
            top += row.height


@dataclass(slots=True)
class Wire:
    """A conductor from end to end."""

    connection: Connection
    label: str
    color: str
    cable: str = ""
    is_shield: bool = False
    label_place: Point = (0.0, 0.0)
    path: list[Point] = field(default_factory=list)


@dataclass(slots=True)
class Link:
    """The section of a wire between two columns; it leaves ``start`` to the right."""

    wire: Wire
    start: Block
    start_row: Row
    end: Block
    end_row: Row
    is_first: bool = True
    start_slot: int = 0
    end_slot: int = 0

    @property
    def is_loop(self) -> bool:
        """True if both ends are in the same column."""
        return self.start.column == self.end.column

    @property
    def start_y(self) -> float:
        """Height at which the conductor leaves."""
        return self.start_row.y + ROW * (self.start_slot + 0.5)

    @property
    def end_y(self) -> float:
        """Height at which the conductor arrives."""
        return self.end_row.y + ROW * (self.end_slot + 0.5)


Columns = list[list[Block]]


@dataclass(frozen=True, slots=True)
class Place:
    """Position and size of a block on the schematic."""

    column: int
    x: float
    y: float  # from the top of the schematic, as in ``Position``
    width: float
    height: float


def places(harness: Harness) -> dict[str, Place]:
    """Return the places of the connectors and splices of a validated harness."""
    schematic = _Schematic(harness)
    schematic.drawing()
    return {
        block.owner[1]: Place(block.column, block.x, block.y - TOP, sum(block.widths), block.height)
        for block in schematic.blocks.values()
        if block.owner[:1] in {("connectors",), ("splices",)}
    }


def build_schematic(harness: Harness) -> Drawing:
    """Draw a harness that has passed validation."""
    return _Schematic(harness).drawing()


class _Schematic:
    def __init__(self, harness: Harness) -> None:
        self.harness = harness
        self.options: DrawingOptions = harness.drawing
        self.words = Words(self.options.language)
        self.index = HarnessIndex(harness)
        self.blocks = self._blocks()
        self._assign_columns()
        self.wires: list[Wire] = []
        self.links = [link for item in harness.connections for link in self._links(item)]
        self._take_slots()

    def drawing(self) -> Drawing:
        title = self.words.heading(self.harness, TITLE_LIMIT)
        baseline = styles.MARGIN + styles.TITLE_SIZE
        if any(block.position for block in self.blocks.values()):
            columns = _wanted(self._columns(), self.links)
        else:
            columns = _ordered(self._columns(), self.links, TOP)
        self.columns = columns
        height = max(
            (block.y + block.height for column in columns for block in column), default=baseline
        )
        marks: list[Shape] = []
        x = styles.MARGIN
        width = x + text_width(title, styles.TITLE_SIZE)
        for number, column in enumerate(columns):
            for block in column:
                block.x = x
            edge = max(block.right for block in column)
            outgoing = [link for link in self.links if link.start.column == number]
            x = self._draw_links(marks, outgoing, edge)
            width = max(width, x)
        wires = [shape for wire in self.wires for shape in _wire(wire)]
        tables = [shape for column in columns for block in column for shape in _draw_block(block)]
        heading = Text(
            styles.MARGIN, baseline, title, styles.TITLE_SIZE, bold=True, owner=("harness",)
        )
        size = (width + styles.MARGIN, height + styles.MARGIN)
        return Drawing(title, *size, shapes=(heading, *wires, *marks, *tables))

    # --- blocks and links ----------------------------------------------------------------

    def _blocks(self) -> dict[str, Block]:
        used: dict[str, set[str]] = defaultdict(set)
        for connection in self.harness.connections:
            for end in (connection.start, connection.end):
                if isinstance(end, PinRef):
                    used[end.connector].add(end.pin)
        blocks = {
            item.id: self._connector_block(item, used[item.id]) for item in self.harness.connectors
        }
        blocks |= {item.id: _splice_block(item) for item in self.harness.splices}
        for connection in self.harness.connections:
            for side, end in (("start", connection.start), ("end", connection.end)):
                if isinstance(end, FreeEnd):
                    owner = ("connections", connection.id)
                    name = end_name(end, self.words("free"))
                    rows = {"": Row((fit(name, styles.TEXT_SIZE, HEADING_LIMIT),))}
                    blocks[_address(connection, side, end)[0]] = Block(owner, (), rows)
        return blocks

    def _connector_block(self, connector: Connector, used: set[str]) -> Block:
        pinout = self.index.pinout(connector)
        hide = self.options.hide_unused_pins
        rows = {
            signal.pin: Row(
                (
                    fit(signal.pin, styles.TEXT_SIZE, CELL_LIMIT),
                    fit(signal.name, styles.TEXT_SIZE, CELL_LIMIT),
                    self.words(signal.role) if signal.role else "",
                )
            )
            for signal in pinout
            if not hide or signal.pin in used
        }
        hidden = len(pinout) - len(rows)
        heading = f"{connector.id} {connector.label}".rstrip()
        header = tuple(
            fit(line, styles.TEXT_SIZE, HEADING_LIMIT) for line in (heading, connector.type)
        )
        note = self.words("unused", hidden) if hidden else ""
        picture = self.index.type_of(connector).picture
        owner = ("connectors", connector.id)
        return Block(owner, header, rows, note, picture, connector.position)

    def _links(self, connection: Connection) -> list[Link]:
        """Split a connection into sections from column to column."""
        first = _address(connection, "start", connection.start)
        second = _address(connection, "end", connection.end)
        if self.blocks[first[0]].column > self.blocks[second[0]].column:
            first, second = second, first
        start, end = self.blocks[first[0]], self.blocks[second[0]]
        wire = self._wire(connection)
        self.wires.append(wire)
        places = [(start, start.rows[first[1]])]
        for column in range(start.column + 1, end.column):
            row = Row(("",))
            passing = Block((), (), {"": row}, is_pass=True, column=column)
            self.blocks[f"\0pass\0{column}\0{connection.id}"] = passing
            places.append((passing, row))
        places.append((end, end.rows[second[1]]))
        return [
            Link(wire, *near, *far, is_first=number == 0)
            for number, (near, far) in enumerate(pairwise(places))
        ]

    def _wire(self, connection: Connection) -> Wire:
        reference = connection.conductor
        conductor = self.index.conductor(reference)
        name, cable = conductor.label, ""
        if isinstance(reference, CoreRef):
            cable = reference.cable
        elif isinstance(reference, ShieldRef):
            cable = reference.shield
        label = [name, conductor.color]
        if conductor.area_mm2 is not None:
            label.append(self.words("area", number_text(conductor.area_mm2)))
        length = connection_length_mm(self.index, connection)
        if length:  # 0 mm means unknown and is not shown
            label.append(self.words("length", number_text(length)))
        return Wire(
            connection=connection,
            label=fit(" ".join(filter(None, label)), styles.TEXT_SIZE, LABEL_LIMIT),
            color=conductor.color,
            cable=cable,
            is_shield=conductor.is_shield,
        )

    def _take_slots(self) -> None:
        for link in self.links:
            link.start_slot = link.start_row.used[RIGHT]
            link.start_row.used[RIGHT] += 1
            side = RIGHT if link.is_loop else LEFT
            link.end_slot = link.end_row.used[side]
            link.end_row.used[side] += 1

    def _assign_columns(self) -> None:
        neighbours: dict[str, list[str]] = defaultdict(list)
        for connection in self.harness.connections:
            first = _address(connection, "start", connection.start)[0]
            second = _address(connection, "end", connection.end)[0]
            neighbours[first].append(second)
            neighbours[second].append(first)
        queue = deque(
            (name, block.position.column) for name, block in self.blocks.items() if block.position
        )
        seen = {name for name, _ in queue}
        for root in ("", *self.blocks):
            if root and root not in seen:
                queue.append((root, 0))
                seen.add(root)
            while queue:
                name, column = queue.popleft()
                self.blocks[name].column = column
                for neighbour in neighbours[name]:
                    if neighbour not in seen:
                        seen.add(neighbour)
                        queue.append((neighbour, column + 1))
        # Without gaps in the numbering a wire passes only through existing columns.
        used = sorted({block.column for block in self.blocks.values()})
        rank = {column: number for number, column in enumerate(used)}
        for block in self.blocks.values():
            block.column = rank[block.column]

    def _columns(self) -> Columns:
        columns: dict[int, list[Block]] = defaultdict(list)
        for block in self.blocks.values():
            columns[block.column].append(block)
        return [columns[number] for number in sorted(columns)]

    # --- wires ---------------------------------------------------------------------------

    def _draw_links(self, shapes: list[Shape], links: list[Link], edge: float) -> float:
        """Draw the conductors that leave one column; return the x coordinate of the next column."""
        if not links:
            return edge
        named = [link for link in links if link.is_first]
        turn = edge
        if named:
            turn += _widest(link.wire.label for link in named)
        for link in links:
            if link.is_first:
                link.wire.label_place = (edge + styles.PADDING, link.start_y - styles.LABEL_LIFT)
                link.wire.path.append((link.start.right, link.start_y))
        for name, group in _by_cable(named).items():
            turn = self._draw_cable_mark(shapes, name, group, turn)
        loops = [link for link in links if link.is_loop]
        lanes = _lanes([(link.start_y, link.end_y) for link in loops])
        for link, lane in zip(loops, lanes, strict=True):
            x = turn + LANE * (lane + 1)
            path = [(x, link.start_y), (x, link.end_y), (link.end.right, link.end_y)]
            link.wire.path.extend(path)
        turn += LANE * (max(lanes, default=-1) + 2)
        through = [link for link in links if not link.is_loop]
        if through:
            steepest = max(abs(link.end_y - link.start_y) for link in through)
            arrival = turn + max(styles.MIN_CROSSING, steepest * SLOPE)
            for link in through:
                link.wire.path += [(turn, link.start_y), (arrival, link.end_y)]
                link.wire.path.append((arrival + LANE, link.end_y))
            turn = arrival + LANE
        return turn

    def _draw_cable_mark(
        self, shapes: list[Shape], name: str, links: Sequence[Link], x: float
    ) -> float:
        """Draw a narrow frame around the cores of a cable with its name above it."""
        cable = self.index.cables[name]
        text = fit(f"{cable.id} · {cable.type}", styles.TEXT_SIZE, CABLE_LIMIT)
        owner = ("cables", name)
        heights = [link.start_y for link in links]
        top, bottom = min(heights), max(heights)
        width = text_width(text, styles.TEXT_SIZE)
        shapes.append(Text(x, top - styles.LABEL_LIFT - DOT, text, owner=owner))
        left = x + width + styles.PADDING / 2
        shielded = self.index.cable_types[cable.type].shielded
        stroke = SHIELD_STROKE if shielded else MARK_STROKE
        right, half = left + MARK_WIDTH, ROW * 0.35
        corners = ((left, top - half), (right, top - half), (right, bottom + half))
        frame = (*corners, (left, bottom + half), (left, top - half))
        shapes.append(Polyline(frame, stroke, Layer.TABLE, owner))
        for link in links:
            dot = (left + MARK_WIDTH / 2 - DOT / 2, link.start_y - DOT / 2)
            shapes.append(Rect(*dot, DOT, DOT, MARK_STROKE, "#000000", owner=owner))
        return right + styles.PADDING


def _address(connection: Connection, side: str, end: EndPoint) -> tuple[str, str]:
    """Return the block and the row of an end."""
    match end:
        case PinRef():
            return end.connector, end.pin
        case SpliceRef():
            return end.splice, ""
        case FreeEnd():
            # Every free end is a separate block; NUL cannot occur in the ids of other objects.
            return f"\0{side}\0{connection.id}", ""


def _splice_block(splice: Splice) -> Block:
    heading = fit(f"{splice.id} {splice.label}".rstrip(), styles.TEXT_SIZE, HEADING_LIMIT)
    owner = ("splices", splice.id)
    return Block(owner, (heading,), {"": Row(("",))}, position=splice.position)


def _widest(texts: Iterable[str]) -> float:
    return max(text_width(text, styles.TEXT_SIZE) for text in texts) + 2 * styles.PADDING


def _by_cable(links: Iterable[Link]) -> dict[str, list[Link]]:
    groups: dict[str, list[Link]] = defaultdict(list)
    for link in links:
        if link.wire.cable:
            groups[link.wire.cable].append(link)
    return groups


def _lanes(spans: Sequence[tuple[float, float]]) -> list[int]:
    """Assign lanes to vertical sections; sections that do not overlap may share one."""
    lanes = [0] * len(spans)
    ends: list[float] = []
    order = sorted(range(len(spans)), key=lambda number: min(spans[number]))
    for number in order:
        top, bottom = min(spans[number]), max(spans[number])
        lane = next((lane for lane, end in enumerate(ends) if end < top), len(ends))
        ends[lane : lane + 1] = [bottom]
        lanes[number] = lane
    return lanes


# --- order of the blocks -------------------------------------------------------------------


def _ordered(columns: Columns, links: Sequence[Link], top: float) -> Columns:
    """Order the blocks to reduce wire crossings; the result is deterministic."""
    between: dict[int, list[Link]] = defaultdict(list)
    # Per block: links on the left and on the right side.
    joined: dict[int, tuple[list[Link], list[Link]]] = defaultdict(lambda: ([], []))
    for link in links:
        if not link.is_loop:
            between[link.start.column].append(link)
            joined[id(link.start)][RIGHT].append(link)
            joined[id(link.end)][LEFT].append(link)

    def heights(block: Block, side: int) -> list[float]:
        return sorted(
            link.end_y if side == RIGHT else link.start_y for link in joined[id(block)][side]
        )

    def crossings() -> int:
        pairs = ([(link.start_y, link.end_y) for link in found] for found in between.values())
        return sum(_crossings(pair) for pair in pairs)

    def by_middle(column: list[Block], side: int) -> None:
        """Sort the blocks by the mean height of the blocks that they are connected to."""
        middle = {}
        for block in column:
            found = heights(block, side)
            middle[id(block)] = sum(found) / len(found) if found else block.y
        column.sort(key=lambda block: middle[id(block)])

    def by_neighbours(column: list[Block]) -> None:
        """Swap neighbouring blocks as long as this reduces crossings."""
        sides = {id(block): [heights(block, side) for side in (LEFT, RIGHT)] for block in column}
        for _ in range(MOST_PASSES):
            changed = False
            for upper in range(len(column) - 1):
                first, second = (sides[id(block)] for block in column[upper : upper + 2])
                if sum(map(_inversions, second, first)) < sum(map(_inversions, first, second)):
                    column[upper], column[upper + 1] = column[upper + 1], column[upper]
                    changed = True
            if not changed:
                return

    for column in columns:
        _stack(column, top)
    best, fewest = [list(column) for column in columns], crossings()
    for sweep in range(SWEEPS):
        if not fewest:
            break
        forward = sweep % 2 == 0
        for column in columns if forward else reversed(columns):
            by_middle(column, LEFT if forward else RIGHT)
            by_neighbours(column)
            _stack(column, top)
        found = crossings()
        if found < fewest:
            best, fewest = [list(column) for column in columns], found
    for column in best:
        _stack(column, top)
    return best


def _wanted(columns: Columns, links: Sequence[Link]) -> Columns:
    """Place blocks at the user's positions and the others next to connected blocks."""
    known: set[int] = set()
    for column in columns:
        for block in column:
            if block.position is not None:
                block.place(TOP + block.position.y)
                known.add(id(block))
    left = [link for link in links if not link.is_loop]
    while left:
        waiting = [link for link in left if (id(link.start) in known) != (id(link.end) in known)]
        if not waiting:
            break
        heights: dict[int, tuple[Block, list[float]]] = {}
        for link in waiting:
            is_start = id(link.start) not in known
            block, row = (link.start, link.start_row) if is_start else (link.end, link.end_row)
            block.place(TOP)
            height = link.end_y if is_start else link.start_y
            heights.setdefault(id(block), (block, []))[1].append(height - (row.y - TOP) - ROW / 2)
        for number, (block, found) in heights.items():
            block.place(max(TOP, sum(found) / len(found)))
            known.add(number)
    for column in columns:
        for block in column:
            if id(block) not in known:  # not connected to any placed block
                present = [other for other in column if id(other) in known]
                block.place(max((other.y + other.height for other in present), default=TOP))
                known.add(id(block))
        column.sort(key=lambda block: block.y)
        _stack(column, TOP, keep=True)
    return columns


def _inversions(upper: Sequence[float], lower: Sequence[float]) -> int:
    """Count the crossings if the first block is placed above the second one."""
    return sum(bisect_left(lower, height) for height in upper)


def _stack(column: Sequence[Block], top: float, *, keep: bool = False) -> None:
    """Stack the blocks vertically; with ``keep`` no block moves up."""
    previous: Block | None = None
    for block in column:
        if previous is not None:
            top += 0.0 if previous.is_free and block.is_free else BLOCK_GAP
        block.place(max(top, block.y) if keep else top)
        top = block.y + block.height
        previous = block


def _crossings(pairs: Iterable[tuple[float, float]]) -> int:
    """Count the pairs of wires that swap their order between two columns."""
    seen: list[float] = []
    count = 0
    for _, end in sorted(pairs):
        count += len(seen) - bisect_right(seen, end)
        insort(seen, end)
    return count


# --- shapes ----------------------------------------------------------------------------------


def _wire(wire: Wire) -> Iterator[Shape]:
    owner = ("connections", wire.connection.id)
    points = tuple(wire.path)
    if wire.is_shield:
        yield Polyline(points, SHIELD_STROKE, owner=owner)
    else:
        base, stripe = styles.wire_colors(wire.color)
        yield Polyline(points, Stroke(width=styles.WIRE_OUTLINE), owner=owner)
        yield Polyline(points, Stroke(base, styles.WIRE_WIDTH), owner=owner)
        if stripe:
            yield Polyline(
                points, Stroke(stripe, styles.WIRE_WIDTH, styles.STRIPE_DASH), owner=owner
            )
    yield Text(*wire.label_place, wire.label, owner=owner)


def _draw_block(block: Block) -> Iterator[Shape]:
    if block.is_pass:
        return
    left = block.x + styles.PADDING
    if block.is_free:
        for row in block.rows.values():
            yield Text(left, _baseline(row.y + row.height / 2), row.cells[0], owner=block.owner)
        return
    total = sum(block.widths)
    height = ROW * len(block.header)
    yield Rect(block.x, block.y, total, height, fill=styles.HEADER_FILL, owner=block.owner)
    for number, line in enumerate(block.header):
        middle = block.y + ROW * (number + 0.5)
        yield Text(left, _baseline(middle), line, bold=number == 0, owner=block.owner)
    if block.picture is not None:
        field_top = block.y + height
        yield Rect(
            block.x, field_top, total, block.picture_height, fill="#ffffff", owner=block.owner
        )
        x = block.x + (total - block.picture.width * block.picture_scale) / 2
        top = field_top + styles.PADDING / 2
        yield from drawn(block.picture, x, top, block.picture_scale, block.owner)
    bottom = block.y + block.header_height
    for pin, row in block.rows.items():
        owner = (*block.owner, pin) if pin else block.owner
        x = block.x
        for width, cell in zip(block.widths, row.cells, strict=True):
            yield Rect(x, row.y, width, row.height, fill="#ffffff", owner=owner)
            if cell:
                middle = row.y + row.height / 2
                yield Text(x + styles.PADDING, _baseline(middle), cell, owner=owner)
            x += width
        bottom = row.y + row.height
    if block.note:
        yield Rect(block.x, bottom, total, ROW, fill="#ffffff", owner=block.owner)
        yield Text(
            left, _baseline(bottom + ROW / 2), block.note, color="#616161", owner=block.owner
        )


def _baseline(middle: float) -> float:
    return middle + styles.TEXT_SIZE * 0.35
