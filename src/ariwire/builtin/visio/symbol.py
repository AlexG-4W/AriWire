"""Conversion of the shapes of a master to a picture in millimetres.

Content that a picture cannot represent is listed in ``notes``.
"""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element

from ariwire.builtin.visio.package import Master, relation
from ariwire.builtin.visio.paths import Limits, Path, read_path
from ariwire.builtin.visio.sheet import THEMED, Cells, Styles, cells_of, number, rows, sections
from ariwire.core.colors import on_paper
from ariwire.core.curves import Areas, Budget, ImageError, Matrix
from ariwire.core.drawing import Box, turned, turned_box
from ariwire.core.fonts import one_line, text_width
from ariwire.core.picture import (
    ANGLE_DIGITS,
    Picture,
    PictureArc,
    PictureCircle,
    PictureImage,
    PictureLine,
    PicturePoint,
    PictureShape,
    PictureText,
    arc_angles,
    placed_image,
)
from ariwire.core.raster import Part, seen_part

MM_PER_INCH = 25.4
MAX_DEPTH = 40
MAX_POINTS = 50_000
# Cells with image effects, and their default values.
EFFECTS = {"Transparency": 0.0, "Brightness": 0.5, "Contrast": 0.5, "Gamma": 1.0, "Blur": 0.0,
           "Sharpen": 0.0, "Denoise": 0.0}  # fmt: skip
MAX_LETTERS = 5_000  # per text
THEME = "look of the theme"  # colours and widths that only the theme defines
SMALLEST = 0.1  # mm; minimum size of a picture, e.g. of a single straight line
THINNEST = 0.05  # mm; width used for lines with zero width
LINE_STEP = 1.2  # line spacing relative to the text size
BASELINE = 0.95  # distance from the top of a line to the baseline, relative to the text size
BLACK, WHITE = "#000000", "#ffffff"
SOLID, FIRST_GRADIENT = 1, 25  # indexes of line and fill patterns
CENTRE, RIGHT = 1, 2  # any other value is left-aligned
TOP, MIDDLE, BOTTOM = 0, 1, 2
HIDDEN, BEHIND = 0, 1  # DisplayMode of a group's own geometry; default is in front of members


@dataclass(slots=True)
class Symbol:
    """The picture of a master with its connection points."""

    picture: Picture | None = None
    points: tuple[PicturePoint, ...] = ()
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Look:
    """Colours and line width; None means not drawn."""

    line: str | None
    width: float
    fill: str | None


@dataclass(frozen=True, slots=True)
class _Arc:
    """An arc and its approximation by line segments."""

    arc: PictureArc
    pieces: PictureLine

    def chosen(self, field: Box) -> PictureShape:
        """Return the arc if its full circle lies within the picture, otherwise the segments.

        The SVG reader accepts an arc only if its whole circle is inside the picture.
        """
        x, y, reach = self.arc.x, self.arc.y, self.arc.radius
        left, top, right, bottom = field
        is_inside = left <= x - reach and x + reach <= right
        return self.arc if is_inside and top <= y - reach and y + reach <= bottom else self.pieces


def read_symbol(master: Master, styles: Styles) -> Symbol:
    """Return the picture of a master, its connection points and notes about missing parts."""
    reader = _Reader(styles, master.images, master.effort)
    page = cells_of(master.page)
    scale = number(page.get("PageScale"), 1.0) / (number(page.get("DrawingScale"), 1.0) or 1.0)
    size = MM_PER_INCH * scale
    if size <= 0:
        raise ImageError("the scale of the page is not positive")
    reader.hidden = {
        row.get("IX", "0")
        for section in sections(master.page, "Layer")
        for row in rows(section)
        if not number(cells_of(row).get("Visible"), 1.0)
    }
    reader.children(master.contents, Matrix(a=size, d=-size), 0)
    return reader.finished()


@dataclass(slots=True)
class _Reader:
    styles: Styles
    images: Mapping[str, Callable[[Part], bytes]]
    effort: Budget
    notes: list[str] = field(default_factory=list)
    hidden: set[str] = field(default_factory=set)  # names of hidden layers
    shapes: list[PictureShape | _Arc] = field(default_factory=list)
    places: list[PicturePoint] = field(default_factory=list)
    areas: Areas = field(default_factory=Areas)
    count: int = 0

    def warn(self, what: str) -> None:
        if what not in self.notes:
            self.notes.append(what)

    # --- shapes ------------------------------------------------------------------------

    def children(self, parent: Element, place: Matrix, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise ImageError("nested too deeply")
        for shape in parent.iterfind("Shapes/Shape"):
            cells = cells_of(shape)
            if shape.get("Del") in {"1", "true"} or shape.get("Type") == "Guide":
                continue
            layers = {name.strip() for name in cells.get("LayerMember", "").split(";")} - {""}
            if layers and layers <= self.hidden:  # visible if at least one of its layers is
                self.warn("shape on a hidden layer")
                continue
            self.shape(shape, cells, place @ _own_place(cells), depth)

    def shape(self, shape: Element, cells: Cells, place: Matrix, depth: int) -> None:
        if shape.get("Master") or shape.get("MasterShape"):
            self.warn("a part that repeats another master")
        for section in sections(shape, "Connection"):
            for row in rows(section):
                self.point(row, place)
        mode = number(cells.get("DisplayMode"), 2.0)
        is_group = shape.find("Shapes") is not None
        if is_group and mode in {HIDDEN, BEHIND}:
            if mode == BEHIND:
                self.own(shape, cells, place)
            self.children(shape, place, depth + 1)
            return
        self.children(shape, place, depth + 1)
        self.own(shape, cells, place)

    def own(self, shape: Element, cells: Cells, place: Matrix) -> None:
        """Draw the geometry, images and text of the shape itself, without its members."""
        size = number(cells.get("Width")), number(cells.get("Height"))
        paths = []
        for section in sections(shape, "Geometry"):
            limits = Limits(MAX_POINTS - self.count, self.effort)
            path = read_path(section, place, size, self.warn, limits)
            if path is not None:
                self.count += sum(map(len, path.parts))
                paths.append(path)
            if self.count > MAX_POINTS:
                raise ImageError("the image is too complex")
        self.paths(paths, self.look(shape), place)
        for foreign in shape.iterfind("ForeignData"):
            self.image(foreign, cells, place)
        self.text(shape, cells, place)

    def image(self, foreign: Element, cells: Cells, place: Matrix) -> None:
        """Add an image; the shape acts as a window that may crop it."""
        kind = foreign.get("ForeignType", "")[:30]
        read = self.images.get(relation(foreign))
        if kind != "Bitmap" or read is None:
            self.warn(f"image {kind}".strip())
            return
        if any(number(cells.get(name), usual) != usual for name, usual in EFFECTS.items()):
            self.warn("effects of an image")
        width, height = number(cells.get("Width")), number(cells.get("Height"))
        left, bottom = number(cells.get("ImgOffsetX")), number(cells.get("ImgOffsetY"))
        wide = number(cells.get("ImgWidth"), width)
        high = number(cells.get("ImgHeight"), height)
        # From here on the y axis points down from the top of the shape.
        top = height - bottom - high
        part = seen_part((left, top, left + wide, top + high), (0.0, 0.0, width, height))
        if part is None:
            return
        seen = Matrix(
            wide * (part[2] - part[0]),
            0.0,
            0.0,
            -high * (part[3] - part[1]),
            left + part[0] * wide,
            height - top - part[1] * high,
        )
        try:
            self.shapes.append(placed_image(read(part), place @ seen))
        except ImageError as exc:
            self.warn(str(exc))

    def point(self, row: Element, place: Matrix) -> None:
        cells = cells_of(row)
        x, y = place.at(number(cells.get("X")), number(cells.get("Y")))
        self.places.append(PicturePoint(name=row.get("N", "").strip(), x=x, y=y))

    # --- colours -----------------------------------------------------------------------

    def look(self, shape: Element) -> _Look:
        line = self.styles.cells(shape, "LineStyle")
        fill = self.styles.cells(shape, "FillStyle")
        dash = number(line.get("LinePattern"), 1.0)
        if dash not in {0, SOLID}:
            self.warn("dashed line")
        if number(line.get("BeginArrow")) or number(line.get("EndArrow")):
            self.warn("arrow")
        if number(line.get("Rounding")):
            self.warn("rounded corners")
        if number(fill.get("ShdwPattern")):
            self.warn("shadow")
        if line.get("LineWeight") == THEMED:
            self.warn(THEME)
        width = number(line.get("LineWeight"), 0.01) * MM_PER_INCH
        color = self.color(line.get("LineColor", "0"), BLACK)
        return _Look(
            on_paper(color, 1 - _part(line.get("LineColorTrans"))) if dash else None,
            round(max(THINNEST, width), 3),
            self.fill(fill),
        )

    def fill(self, cells: Mapping[str, str]) -> str | None:
        pattern = number(cells.get("FillPattern"), 1.0)
        if not pattern:
            return None
        if pattern != SOLID or number(cells.get("FillGradientEnabled")):
            self.warn("fill pattern")
        is_hatched = SOLID < pattern < FIRST_GRADIENT
        color = self.color(cells.get("FillBkgnd" if is_hatched else "FillForegnd", "1"), WHITE)
        return on_paper(color, 1 - _part(cells.get("FillForegndTrans")))

    def color(self, text: str, otherwise: str) -> str:
        found = self.styles.color(text)
        if found is None:
            self.warn(THEME)
        return found or otherwise

    # --- lines -------------------------------------------------------------------------

    def paths(self, paths: list[Path], look: _Look, place: Matrix) -> None:
        """Fill the areas of a shape together, then draw its lines; inner areas are holes."""
        filled = [path for path in paths if path.has_fill and look.fill is not None]
        areas = [part for path in filled for part in path.parts if len(part) >= len("abc")]
        if len(areas) == 1 and len(paths) == 1 and len(paths[0].parts) == 1:
            path = paths[0]
            whole = path.circle is not None or areas[0][0] == areas[0][-1]
            if whole:  # a single shape instead of an area and a separate outline
                self.outline(path, look, place, look.fill)
                return
        for area, is_hole in self.areas.outer_first(areas, even_odd=True):
            fill = WHITE if is_hole else look.fill or WHITE
            self.shapes.append(PictureLine(points=tuple(area), width=0.0, color=fill, fill=fill))
        for path in paths:
            self.outline(path, look, place, None)

    def outline(self, path: Path, look: _Look, place: Matrix, fill: str | None) -> None:
        has_line = path.has_line and look.line is not None
        if not has_line and fill is None:
            return
        # An invisible line gets the fill colour, as in the SVG import.
        width, color = (look.width, look.line) if has_line else (0.0, fill)
        color = color or BLACK
        if path.circle is not None:
            x, y, radius = path.circle
            if radius > 0:
                circle = PictureCircle(x=x, y=y, radius=radius, width=width, color=color, fill=fill)
                self.shapes.append(circle)
            return
        for part in path.parts:
            line = PictureLine(points=tuple(part), width=width, color=color, fill=fill)
            arc = _round_arc(path, place, width, color) if fill is None else None
            self.shapes.append(line if arc is None else _Arc(arc, line))

    # --- text --------------------------------------------------------------------------

    def text(self, shape: Element, cells: Cells, place: Matrix) -> None:
        element = shape.find("Text")
        text = "" if element is None else "".join(element.itertext())
        if element is None or not text.strip() or number(cells.get("HideText")):
            return
        block = self.styles.cells(shape, "TextStyle")
        width = number(cells.get("TxtWidth"), number(cells.get("Width")))
        height = number(cells.get("TxtHeight"), number(cells.get("Height")))
        here = place @ _text_place(cells, width, height)
        is_mirrored = here.a * here.d - here.b * here.c > 0
        angle = 0.0
        if abs(here.b) > 1e-6 * here.scale or (here.a < 0 and not is_mirrored):
            angle = round(math.degrees(math.atan2(here.b, here.a)), ANGLE_DIGITS)
        if number(block.get("TextDirection")):
            self.warn("vertical text")
            return
        if angle and is_mirrored:
            self.warn("mirrored and turned text")
            return
        is_flipped = number(cells.get("FlipX")) or number(cells.get("FlipY"))
        if is_mirrored or is_flipped:  # Visio does not mirror the letters
            self.warn("text of a mirrored shape may stand elsewhere")
        formats = _formats(element)
        if len(formats) > 1:
            self.warn("several formats in one text")
        letters = self.styles.cells(shape, "TextStyle", "Character", formats[0])
        size = number(letters.get("Size"), 8 / 72) * MM_PER_INCH
        color = self.color(letters.get("Color", "0"), BLACK)
        if size <= 0:
            return
        if len(text) > MAX_LETTERS:
            self.warn("a very long text")
            return
        x, y = here.at(width / 2, height / 2)
        across, down = width * here.scale / 2, height * here.scale / 2
        sides = {
            name: number(block.get(f"{name}Margin")) * MM_PER_INCH
            for name in ("Left", "Right", "Top", "Bottom")
        }
        left, right = x - across + sides["Left"], x + across - sides["Right"]
        top, bottom = y - down + sides["Top"], y + down - sides["Bottom"]
        lines = _lines(text, size, right - left)
        self.count += len(lines)
        paragraph = self.styles.cells(shape, "TextStyle", "Paragraph")
        align = {CENTRE: 0.5, RIGHT: 1.0}.get(int(number(paragraph.get("HorzAlign"), CENTRE)), 0.0)
        raised = {TOP: 0.0, BOTTOM: 1.0}.get(int(number(block.get("VerticalAlign"), MIDDLE)), 0.5)
        first = top + (bottom - top - len(lines) * LINE_STEP * size) * raised
        for order, line in enumerate(lines):
            if line:
                start = left + (right - left - text_width(line, size)) * align
                base = first + (order * LINE_STEP + BASELINE) * size
                start, base = turned((start, base), (x, y), angle)
                self.shapes.append(
                    PictureText(
                        x=round(start, 3),
                        y=round(base, 3),
                        text=line,
                        size=round(size, 3),
                        color=color,
                        angle=angle,
                    )
                )

    # --- result ------------------------------------------------------------------------

    def finished(self) -> Symbol:
        """Return the result, moved so that the picture starts at 0, 0."""
        if not any(map(_is_seen, self.shapes)):
            self.warn("there is nothing to draw")
            return Symbol(None, (), self.notes)
        boxes = [_box_of(shape) for shape in self.shapes]
        left, top = (round(min(box[at] for box in boxes), 3) for at in (0, 1))
        right, bottom = (round(max(box[at] for box in boxes), 3) for at in (2, 3))
        width, height = (round(max(SMALLEST, size), 3) for size in (right - left, bottom - top))
        shapes = tuple(
            _moved(
                shape if not isinstance(shape, _Arc) else shape.chosen((left, top, right, bottom)),
                -left,
                -top,
            )
            for shape in self.shapes
        )
        points = tuple(
            PicturePoint(name=item.name, x=round(item.x - left, 3), y=round(item.y - top, 3))
            for item in self.places
        )
        return Symbol(Picture(width=width, height=height, shapes=shapes), points, self.notes)


def _is_seen(shape: PictureShape | _Arc) -> bool:
    """Return True if a shape is visible on white, unlike e.g. a white background area."""
    if isinstance(shape, _Arc):
        shape = shape.pieces
    if isinstance(shape, PictureImage):
        return True
    if isinstance(shape, PictureText):
        return shape.color != WHITE
    fill = None if isinstance(shape, PictureArc) else shape.fill
    return fill not in {None, WHITE} or (shape.width > 0 and shape.color != WHITE)


def _own_place(cells: Cells) -> Matrix:
    """Return the matrix from the coordinates of a shape to those of its parent.

    Order according to [MS-VSDX] 2.2.3.2.1: move the pin to 0, 0, mirror, rotate counterclockwise,
    move the pin to its position.
    """
    width, height = number(cells.get("Width")), number(cells.get("Height"))
    pin = Matrix(
        e=-number(cells.get("LocPinX"), width / 2), f=-number(cells.get("LocPinY"), height / 2)
    )
    mirror = Matrix(
        a=-1.0 if number(cells.get("FlipX")) else 1.0, d=-1.0 if number(cells.get("FlipY")) else 1.0
    )
    angle = number(cells.get("Angle"))
    cos, sin = math.cos(angle), math.sin(angle)
    turn = Matrix(cos, sin, -sin, cos)
    return Matrix(e=number(cells.get("PinX")), f=number(cells.get("PinY"))) @ turn @ mirror @ pin


def _text_place(cells: Cells, width: float, height: float) -> Matrix:
    """Return the matrix from the text block to the shape."""
    usual = {
        "PinX": number(cells.get("Width")) / 2,
        "PinY": number(cells.get("Height")) / 2,
        "LocPinX": width / 2,
        "LocPinY": height / 2,
        "Angle": 0.0,
    }
    own = {name: str(number(cells.get(f"Txt{name}"), value)) for name, value in usual.items()}
    return _own_place(own)


def _formats(text: Element) -> list[str]:
    """Return the indexes of the character formats used in a text, in their order."""
    now = "0"
    pieces = [(now, text.text or "")]
    for part in text.iter():
        if part is text:
            continue
        if part.tag == "cp":
            now = part.get("IX", "0")
        pieces += [(now, part.text or ""), (now, part.tail or "")]
    found = [name for name, letters in pieces if letters.strip()]
    return list(dict.fromkeys(found))


def _lines(text: str, size: float, room: float) -> list[str]:
    """Break a text at line ends and between words; words are never split.

    Visio splits words that are wider than the shape. Here they stay whole, because pin numbers must
    remain readable even if they extend beyond the shape.
    """
    space = text_width(" ", size)
    found = []
    for paragraph in text.replace("\u2028", "\n").strip().splitlines():
        words: list[str] = []
        filled = 0.0
        for word in one_line(paragraph).split():
            width = text_width(word, size)
            if words and filled + space + width > room:
                found.append(" ".join(words))
                words, filled = [], 0.0
            words.append(word)
            filled += space + width if len(words) > 1 else width
        found.append(" ".join(words))
    return found


def _part(text: str | None) -> float:
    """Parse a transparency; 0.5 and 50 are equivalent."""
    value = number(text)
    return value / 100 if value > 1 else value


def _round_arc(path: Path, place: Matrix, width: float, color: str) -> PictureArc | None:
    """Return the arc of a path that consists of a single arc, else None."""
    if path.arc is None:
        return None
    arc = path.arc
    x, y = place.at(arc.x, arc.y)
    ends = [
        math.degrees(math.atan2(seen[1] - y, seen[0] - x))
        for seen in (path.parts[0][0], path.parts[0][-1])
    ]
    clockwise = (arc.sweep > 0) == (place.a * place.d - place.b * place.c > 0)
    turn = math.degrees(abs(arc.sweep))
    start, end = arc_angles(ends[0 if clockwise else 1], turn)
    radius = round(arc.radius * place.scale, 3)
    if radius <= 0:
        return None
    return PictureArc(
        x=x,
        y=y,
        radius=radius,
        start=start,
        end=end,
        width=width,
        color=color,
    )


def _box_of(shape: PictureShape | _Arc) -> Box:
    """Return the bounding box of a shape including its line width: left, top, right, bottom."""
    match shape:
        case _Arc():
            return _box_of(shape.pieces)
        case PictureText():
            width = text_width(shape.text, shape.size)
            box = (shape.x, shape.y - shape.size, shape.x + width, shape.y + shape.size / 3)
            return turned_box(box, (shape.x, shape.y), shape.angle)
        case PictureImage():
            box = (shape.x, shape.y, shape.x + shape.width, shape.y + shape.height)
            return turned_box(box, (shape.x, shape.y), shape.angle)
        case PictureLine():
            xs, ys = zip(*shape.points, strict=True)
            half = shape.width / 2
            return min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half
    reach = shape.radius + shape.width / 2
    return shape.x - reach, shape.y - reach, shape.x + reach, shape.y + reach


def _moved(shape: PictureShape, dx: float, dy: float) -> PictureShape:
    if isinstance(shape, PictureLine):
        points = tuple((round(x + dx, 3), round(y + dy, 3)) for x, y in shape.points)
        return shape.model_copy(update={"points": points})
    return shape.model_copy(update={"x": round(shape.x + dx, 3), "y": round(shape.y + dy, 3)})
