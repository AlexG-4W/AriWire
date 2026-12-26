"""Topology view: nodes, segments with their lengths, connectors at the ends.

It is not to scale. The longest path is a straight line with branches above and below it. Every end
has its own height, so nothing overlaps. A segment that would close a ring is drawn as a branch that
ends at a dashed circle with the name of the other node.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from ariwire.core.bundles import FORMULA, Bundle, bundles, is_measured
from ariwire.core.drawing import (
    Circle,
    Drawing,
    Layer,
    Owner,
    Point,
    Polyline,
    Rect,
    Shape,
    Stroke,
    Text,
)
from ariwire.core.fonts import fit, text_width
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness, Segment
from ariwire.core.units import number_text
from ariwire.render import styles
from ariwire.render.tables import Table, below
from ariwire.render.texts import Words

ROW = 4.5
LINE = Stroke(width=1.2)
LOOP = Stroke("#616161", 0.8, (3.0, 1.5))
COPY = Stroke("#616161", 0.3, (0.8, 0.6))
THIN = Stroke(width=0.18)
RADIUS = 1.6
LEAST_STEP = 45.0
ABOVE, BELOW = 11.0, 9.0  # space for the dimension above and the text below a segment
BOX_GAP = 6.0
TICK = 1.2
LIMIT = 60.0
NAME_LIMIT = 40.0
TITLE_LIMIT = 260.0


@dataclass(slots=True)
class _Place:
    """A node on the sheet."""

    id: str
    parent: "_Place | None" = None
    segment: Segment | None = None  # leads here from the parent
    children: list["_Place"] = field(default_factory=list)
    depth: int = 0
    row: int = 0
    is_copy: bool = False  # refers to a node that is drawn elsewhere
    x: float = 0.0
    y: float = 0.0


def build_topology(harness: Harness) -> Drawing:
    """Draw the topology of a harness that has passed validation."""
    return _TopologyView(harness).drawing()


class _TopologyView:
    def __init__(self, harness: Harness) -> None:
        self.harness = harness
        self.words = Words(harness.drawing.language)
        self.index = HarnessIndex(harness)
        self.bundles = {bundle.segment.id: bundle for bundle in bundles(self.index)}
        self.at_node: dict[str, list[tuple[Owner, tuple[str, ...]]]] = defaultdict(list)
        for connector in harness.connectors:
            heading = f"{connector.id} {connector.label}".rstrip()
            texts = tuple(fit(line, styles.TEXT_SIZE, LIMIT) for line in (heading, connector.type))
            self.at_node[connector.node].append((("connectors", connector.id), texts))
        for splice in harness.splices:
            heading = fit(f"{splice.id} {splice.label}".rstrip(), styles.TEXT_SIZE, LIMIT)
            self.at_node[splice.node].append((("splices", splice.id), (heading,)))
        self.shapes: list[Shape] = []
        self.right = 0.0

    def drawing(self) -> Drawing:
        title = self.words.heading(self.harness, TITLE_LIMIT)
        y = styles.MARGIN + styles.TITLE_SIZE
        self.shapes.append(
            Text(styles.MARGIN, y, title, styles.TITLE_SIZE, bold=True, owner=("harness",))
        )
        self.right = styles.MARGIN + text_width(title, styles.TITLE_SIZE)
        y += ROW * 1.5
        note = f"{self.words('topology')} · {self.words('not_to_scale')}"
        self.shapes.append(Text(styles.MARGIN, y, note, layer=Layer.DIMENSION))
        self.right = max(self.right, styles.MARGIN + text_width(note, styles.TEXT_SIZE))
        y += ROW
        for root in self.trees():
            y = self.tree(root, y)
        drawing = Drawing(title, self.right + styles.MARGIN, y + styles.MARGIN, tuple(self.shapes))
        return below(drawing, [self.table()]) if self.harness.segments else drawing

    # --- the tree --------------------------------------------------------------------------

    def trees(self) -> list[_Place]:
        """Split the harness into trees; rings are cut open and end at a copy of a node."""
        neighbours: dict[str, list[tuple[str, Segment]]] = defaultdict(list)
        for segment in self.harness.segments:
            neighbours[segment.start].append((segment.end, segment))
            neighbours[segment.end].append((segment.start, segment))
        roots = []
        seen: set[str] = set()
        for node in self.harness.nodes:
            if node.id not in seen:
                # The farthest node from any node is an end of the longest path.
                start = _walk(node.id, neighbours)[-1].id
                places = _walk(start, neighbours)
                seen |= {place.id for place in places}
                self.cut_rings(places)
                _arrange(places)
                roots.append(places[0])
        return roots

    def cut_rings(self, places: list[_Place]) -> None:
        """Add a branch for every segment that closes a ring in the tree."""
        found = {place.id: place for place in places}
        used = {place.segment.id for place in places if place.segment}
        for segment in self.harness.segments:
            if segment.id not in used and segment.start in found:
                near = found[segment.start]
                copy = _Place(segment.end, near, segment, depth=near.depth + 1, is_copy=True)
                near.children.append(copy)
                places.append(copy)

    def tree(self, root: _Place, top: float) -> float:
        """Draw one tree and return the y coordinate below it."""
        found = [root]
        for place in found:
            found.extend(place.children)
        lowest_row = min(place.row for place in found)
        for place in found:
            place.row -= lowest_row
        self.columns(root, found)
        heights = [0.0] * (max(place.row for place in found) + 1)
        for place in found:
            heights[place.row] = max(heights[place.row], self.room_below(place))
        rows = []
        y = top
        for height in heights:
            y += ABOVE
            rows.append(y)
            y += height
        for place in found:
            place.y = rows[place.row]
        for place in found:
            if place.segment is not None:
                self.segment(place)
        for place in found:
            self.node(place)
        return y

    def columns(self, root: _Place, found: list[_Place]) -> None:
        """Set the x coordinates; every step is as wide as its longest text."""
        steps: dict[int, float] = defaultdict(lambda: LEAST_STEP)
        for place in found:
            if place.segment is not None:
                texts = self.segment_texts(place.segment)
                wide = max(text_width(text, styles.TEXT_SIZE) for text in texts)
                names = self.name_width(place)
                if place.parent is root:
                    names += self.name_width(root)  # placed on the other side of its node
                needed = max(wide + 4 * styles.PADDING, names + 4 * RADIUS)
                steps[place.depth] = max(steps[place.depth], needed)
            if place.children and place is not root:
                # The boxes of an inner node are below it and must not reach the next node.
                steps[place.depth + 1] = max(steps[place.depth + 1], self.box_width(place) + 8)
        x = styles.MARGIN + self.box_width(root) + (BOX_GAP if self.items_at(root) else RADIUS)
        for depth in range(max(place.depth for place in found) + 1):
            x += steps[depth] if depth else 0.0
            for place in found:
                if place.depth == depth:
                    place.x = x

    def items_at(self, place: _Place) -> list[tuple[Owner, tuple[str, ...]]]:
        """Return the connectors and splices to be drawn at a place."""
        return [] if place.is_copy else self.at_node[place.id]

    def name_of(self, place: _Place) -> str:
        node = self.index.nodes[place.id]
        name = f"{node.id} {node.label}".rstrip()
        return fit(f"→ {name}" if place.is_copy else name, styles.TEXT_SIZE, NAME_LIMIT)

    def name_width(self, place: _Place) -> float:
        return text_width(self.name_of(place), styles.TEXT_SIZE)

    def box_width(self, place: _Place) -> float:
        texts = [line for _, lines in self.items_at(place) for line in lines]
        if not texts:
            return 0.0
        return max(text_width(line, styles.TEXT_SIZE) for line in texts) + 2 * styles.PADDING

    def room_below(self, place: _Place) -> float:
        """Return the space that a node needs below its line."""
        rows = sum(len(lines) for _, lines in self.items_at(place))
        boxes = len(self.items_at(place))
        height = rows * ROW + (boxes - 1) * 2 if boxes else 0.0
        inner = place.parent is not None and bool(place.children)
        return BELOW + (height + BOX_GAP if inner else max(0.0, height - ROW))

    # --- shapes ----------------------------------------------------------------------------

    def segment_texts(self, segment: Segment) -> tuple[str, str]:
        """Return the texts above and below a segment."""
        length = "?" if segment.length_mm is None else number_text(segment.length_mm)
        bundle = self.bundles[segment.id]
        above = f"{segment.id} · {self.words('length_text', length)}"
        if not bundle.connections:
            return above, self.words("empty")
        return above, self.words("bundle", len(bundle.connections), _diameter(bundle))

    def segment(self, place: _Place) -> None:
        segment, parent = place.segment, place.parent
        assert segment is not None and parent is not None  # noqa: S101, PT018 (the caller checks)
        owner = ("segments", segment.id)
        points = [(parent.x, parent.y), (parent.x, place.y), (place.x, place.y)]
        path = tuple(points if parent.y != place.y else points[1:])
        self.shapes.append(Polyline(path, LOOP if place.is_copy else LINE, owner=owner))
        above, under = self.segment_texts(segment)
        y = place.y - ABOVE * 0.42
        self.shapes.append(Polyline(((parent.x, y), (place.x, y)), THIN, Layer.DIMENSION, owner))
        for x in (parent.x, place.x):
            tick = ((x - TICK, y + TICK), (x + TICK, y - TICK))
            line = ((x, y - TICK), (x, place.y - RADIUS))
            self.shapes.append(Polyline(tick, THIN, Layer.DIMENSION, owner))
            self.shapes.append(Polyline(line, THIN, Layer.DIMENSION, owner))
        middle = (parent.x + place.x) / 2
        for text, height in ((above, y - 0.8), (under, place.y + styles.TEXT_SIZE + 1.4)):
            left = middle - text_width(text, styles.TEXT_SIZE) / 2
            self.shapes.append(Text(left, height, text, layer=Layer.DIMENSION, owner=owner))

    def node(self, place: _Place) -> None:
        node = self.index.nodes[place.id]
        owner = ("nodes", node.id)
        border = COPY if place.is_copy else Stroke(width=0.3)
        self.shapes.append(Circle(place.x, place.y, RADIUS, border, "#ffffff", owner=owner))
        items = self.items_at(place)
        inner = place.parent is not None and bool(place.children)
        # Below the texts of the segments; at the root the name is on the right, otherwise on the
        # left.
        width = self.name_width(place)
        left = place.x + RADIUS if place.parent is None else place.x - width - RADIUS
        name = Text(left, place.y + 7.6, self.name_of(place), color="#616161", owner=owner)
        self.shapes.append(name)
        self.right = max(self.right, place.x + RADIUS, left + width)
        if not items:
            return
        width = self.box_width(place)
        line: tuple[Point, ...]
        if inner:
            x, y = place.x + 1, place.y + BELOW
            line = ((place.x, place.y + RADIUS), (place.x, y + ROW / 2), (x, y + ROW / 2))
        elif place.parent is None:
            x, y = place.x - BOX_GAP - width, place.y - ROW / 2
            line = ((x + width, place.y), (place.x - RADIUS, place.y))
        else:
            x, y = place.x + BOX_GAP, place.y - ROW / 2
            line = ((place.x + RADIUS, place.y), (x, place.y))
        self.shapes.append(Polyline(line, Stroke(width=0.35), Layer.TABLE, owner))
        for item, lines in items:
            self.box(item, lines, x, y, width)
            y += ROW * len(lines) + 2
        self.right = max(self.right, x + width)

    def box(self, owner: Owner, lines: tuple[str, ...], x: float, y: float, width: float) -> None:
        fill = styles.HEADER_FILL if owner[0] == "connectors" else "#ffffff"
        self.shapes.append(Rect(x, y, width, ROW * len(lines), fill=fill, owner=owner))
        for number, line in enumerate(lines):
            baseline = y + ROW * (number + 0.5) + styles.TEXT_SIZE * 0.35
            self.shapes.append(
                Text(x + styles.PADDING, baseline, line, bold=number == 0, owner=owner)
            )

    def table(self) -> Table:
        header = ("segment", "from", "to", "length_mm", "wires", "diameter", "content")
        rows = []
        for bundle in self.bundles.values():
            segment = bundle.segment
            length = "?" if segment.length_mm is None else number_text(segment.length_mm)
            diameter = _diameter(bundle) if bundle.connections else ""
            count = str(len(bundle.connections))
            names = ", ".join(bundle.names)
            cells = (segment.id, segment.start, segment.end, length, count, diameter, names)
            rows.append((("segments", segment.id), cells))
        title = f"{self.words('segments')} · {self.words('estimate')} {FORMULA}"
        if is_measured(self.harness):
            title += f"; {self.words('measured')}"
        return Table(title, tuple(self.words(name) for name in header), tuple(rows))


def _diameter(bundle: Bundle) -> str:
    return f"{'' if bundle.is_complete else '>'}{bundle.diameter_mm:.1f}"


def _walk(start: str, neighbours: dict[str, list[tuple[str, Segment]]]) -> list[_Place]:
    """Return the reachable nodes in breadth-first order."""
    places = [_Place(start)]
    seen = {start}
    for place in places:
        for name, segment in neighbours[place.id]:
            if name not in seen:
                seen.add(name)
                child = _Place(name, place, segment, depth=place.depth + 1)
                place.children.append(child)
                places.append(child)
    return places


def _arrange(places: list[_Place]) -> None:
    """Assign rows: the longest path stays straight, other branches go above and below it."""
    longest: dict[str, int] = {}
    for place in reversed(places):
        longest[place.id] = max((longest[child.id] + 1 for child in place.children), default=0)
    order: list[_Place] = []  # leaves from the top row to the bottom row
    stack: list[tuple[_Place, bool]] = [(places[0], False)]
    main: dict[str, _Place] = {}
    while stack:
        place, expanded = stack.pop()
        if not place.children:
            order.append(place)
            continue
        if expanded:
            continue
        ordered = sorted(place.children, key=lambda child: -longest[child.id])
        main[place.id] = ordered[0]
        above, below_ = ordered[1::2], ordered[2::2]
        # The stack is processed from its end, so the lowest branch is pushed first.
        stack.extend((child, False) for child in [*reversed(above[::-1] + ordered[:1] + below_)])
    for row, place in enumerate(order):
        place.row = row
    for place in reversed(places):
        if place.children:
            place.row = main[place.id].row
