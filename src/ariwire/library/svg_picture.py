"""Conversion of an SVG image to a Picture: lines, circles, arcs and texts in millimetres.

The image is untrusted: entities are forbidden and the size is limited. Unsupported content is
reported as an issue. Curves are approximated by line segments.
"""

import base64
import binascii
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from xml.etree.ElementTree import Element, ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from pydantic import ValidationError

from ariwire.core.base import DataError, describe_errors
from ariwire.core.colors import on_paper
from ariwire.core.curves import ArcPart, Areas, Budget, Curve, ImageError, Matrix
from ariwire.core.drawing import Box, Point, turned
from ariwire.core.fonts import one_line, text_width
from ariwire.core.picture import (
    ANGLE_DIGITS,
    Picture,
    PictureArc,
    PictureCircle,
    PictureImage,
    PictureLine,
    PictureShape,
    PictureText,
    arc_angles,
    placed_image,
)
from ariwire.core.raster import WHOLE, budget_of_a_file, is_kept, look, prepared, seen_part
from ariwire.core.units import MM_PER_UNIT
from ariwire.core.validation import Issue, Severity
from ariwire.library.clip import clip_area, clip_line, is_inside
from ariwire.library.svg_path import NUMBER, SvgPath, number

MAX_BYTES = 500_000  # without embedded images
MAX_BYTES_WITH_IMAGES = 60_000_000
MAX_POINTS = 50_000
MAX_DEPTH = 40
SVG = "{http://www.w3.org/2000/svg}"
PIXEL = 25.4 / 96
UNITS = MM_PER_UNIT | {"px": PIXEL, "": PIXEL, "pt": 25.4 / 72, "pc": 25.4 / 6}
SILENT = {"", "defs", "title", "desc", "metadata", "namedview"}
# Unsupported properties; the value "none" means that they are not used.
IGNORED = ("clip-path", "mask", "filter", "marker-start", "marker-mid", "marker-end")
LENGTH = re.compile(rf"\s*({NUMBER.pattern})\s*([a-z]*)\s*")
CONTENT = re.compile(rb"base64,[A-Za-z0-9+/=\s]+")
DATA = re.compile(r"\s*data:image/(?:png|jpe?g)\s*;\s*base64\s*,(.*)", re.DOTALL | re.IGNORECASE)
LINK = "{http://www.w3.org/1999/xlink}href"
CALL = re.compile(r"(\w+)\s*\(([^)]*)\)")
COLORS = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000",
    "blue": "#0000ff", "yellow": "#ffff00", "gray": "#808080", "grey": "#808080",
    "silver": "#c0c0c0", "orange": "#ffa500", "brown": "#a52a2a", "pink": "#ffc0cb",
    "purple": "#800080", "violet": "#ee82ee", "navy": "#000080", "cyan": "#00ffff",
    "magenta": "#ff00ff", "lime": "#00ff00", "maroon": "#800000", "olive": "#808000",
    "teal": "#008080", "gold": "#ffd700", "lightgray": "#d3d3d3", "lightgrey": "#d3d3d3",
    "darkgray": "#a9a9a9", "darkgrey": "#a9a9a9", "currentcolor": "#000000",
}  # fmt: skip


def svg_to_picture(data: bytes, source: str) -> tuple[Picture, list[Issue]]:
    """Convert an image; ``source`` names it in errors and issues."""
    is_heavy = len(data) > MAX_BYTES_WITH_IMAGES or len(CONTENT.sub(b"", data)) > MAX_BYTES
    if is_heavy:
        raise DataError(f"{source}: the image is too large")
    try:
        root = fromstring(data)
    except (ParseError, DefusedXmlException, ValueError, LookupError) as exc:
        raise DataError(f"{source}: not a readable SVG image: {exc}") from exc
    if _name(root) != "svg":
        raise DataError(f"{source}: not an SVG image")
    if _length_of_texts(root) > MAX_BYTES:  # text can imitate an embedded image in the check above
        raise DataError(f"{source}: the image is too large")
    try:
        return _Reader(source).picture(root)
    except ImageError as exc:
        raise DataError(f"{source}: {exc}") from None
    except (OverflowError, ZeroDivisionError) as exc:
        raise DataError(f"{source}: a number is too large or too small") from exc
    except ValidationError as exc:
        raise DataError(f"{source}: {describe_errors(exc)}") from exc


def _length_of_texts(root: Element) -> int:
    """Return the total length of all texts and attributes except embedded images."""
    return sum(
        len(element.text or "")
        + len(element.tail or "")
        + sum(
            len(value)
            for name, value in element.items()
            if not (_name(element) == "image" and name in {"href", LINK} and DATA.match(value))
        )
        for element in root.iter()
    )


@dataclass(frozen=True, slots=True)
class _Style:
    """Properties that an element inherits from its parents."""

    stroke: str | None = None
    fill: str | None = "#000000"
    width: float = 1.0
    font: float = 16.0
    anchor: str = "start"
    even_odd: bool = False
    is_visible: bool = True
    # Opacities; colours are blended with the white background.
    fill_part: float = 1.0
    stroke_part: float = 1.0
    group_part: float = 1.0

    @property
    def fill_color(self) -> str | None:
        """Fill colour blended with white."""
        return on_paper(self.fill, self.fill_part * self.group_part)

    @property
    def stroke_color(self) -> str | None:
        """Stroke colour blended with white."""
        return on_paper(self.stroke, self.stroke_part * self.group_part)


@dataclass(slots=True)
class _Letter:
    """One character of a text; the position is set only if the image specifies it."""

    sign: str
    style: _Style
    x: float | None = None
    y: float | None = None
    dx: float = 0.0
    dy: float = 0.0


@dataclass(slots=True)
class _Reader:
    source: str
    issues: list[Issue] = field(default_factory=list)
    shapes: list[PictureShape] = field(default_factory=list)
    points: int = 0
    areas: Areas = field(default_factory=Areas)
    budget: Budget = field(default_factory=budget_of_a_file)
    field: Box = (0.0, 0.0, 0.0, 0.0)  # visible area in millimetres
    view: tuple[float, float] = (0.0, 0.0)  # size of the current viewport in user units

    def picture(self, root: Element) -> tuple[Picture, list[Issue]]:
        box = _view_box(root)
        width = self.length(root.get("width"))
        height = self.length(root.get("height"))
        across, down = box[2:] if box else (100.0, 100.0)
        if width is None:
            width = across * PIXEL if height is None or not box else height * across / down
        if height is None:
            height = width * down / across if box else down * PIXEL
        if width <= 0 or height <= 0:
            raise ImageError("the image has no size")
        self.field = (0.0, 0.0, round(width, 3), round(height, 3))
        place = self.fitted(root, box or (0.0, 0.0, width / PIXEL, height / PIXEL), width, height)
        for element in root.iter():
            if _name(element) == "style":  # often inside defs, which is not drawn
                self.warn("style")
        self.children(root, place, self.style(root, _Style()), 0)
        picture = Picture(width=round(width, 3), height=round(height, 3), shapes=tuple(self.shapes))
        return picture, self.issues

    def fitted(self, element: Element, box: Box, width: float, height: float) -> Matrix:
        """Return the matrix that maps the view box of an element to its viewport."""
        x, y, across, down = box
        self.view = (across, down)
        if element.get("preserveAspectRatio", "").strip().startswith("none"):
            wide, high = width / across, height / down
        else:
            wide = high = min(width / across, height / down)
        # Centred, as in the default preserveAspectRatio of SVG.
        left, top = (width - across * wide) / 2, (height - down * high) / 2
        return Matrix(wide, 0, 0, high, left - x * wide, top - y * high)

    def inner_field(self, element: Element) -> Matrix:
        """Return the matrix of a nested ``svg`` element."""
        value, (across, down) = partial(self.measure, element), self.view
        corner = Matrix(e=value("x", across, 0.0), f=value("y", down, 0.0))
        box = _view_box(element)
        width, height = value("width", across, across), value("height", down, down)
        if box is None or width <= 0 or height <= 0:
            return corner
        return corner @ self.fitted(element, box, width, height)

    def window(self, element: Element, place: Matrix, view: tuple[float, float]) -> Box:
        """Return the visible area of a nested ``svg`` element."""
        if element.get("overflow", _css(element).get("overflow")) in {"visible", "auto"}:
            return self.field
        if place.b or place.c:  # rotated: the viewport is not an axis-aligned box
            return self.field
        value = partial(self.measure, element)
        x, y = value("x", view[0], 0.0), value("y", view[1], 0.0)
        right = x + value("width", view[0], view[0])
        bottom = y + value("height", view[1], view[1])
        (x, y), (right, bottom) = place.at(x, y), place.at(right, bottom)
        left, top, end, below = self.field
        return (
            max(left, min(x, right)),
            max(top, min(y, bottom)),
            min(end, max(x, right)),
            min(below, max(y, bottom)),
        )

    def measure(self, element: Element, key: str, whole: float, otherwise: float) -> float:
        """Return a length in user units; ``whole`` corresponds to 100 %."""
        text = element.get(key, "").strip()
        if text.endswith("%") and (part := LENGTH.fullmatch(text[:-1])):
            return whole * number(part[1]) / 100
        size = LENGTH.fullmatch(text)
        return _pixels(size) if size else otherwise

    def warn(self, what: str) -> None:
        issue = Issue(
            Severity.WARNING, "not-imported", self.source, f"{self.source}: {what}: not imported"
        )
        if issue not in self.issues:
            self.issues.append(issue)

    def length(self, text: str | None) -> float | None:
        """Return a length in millimetres, or None for a percentage or a missing value."""
        found = LENGTH.fullmatch(text or "")
        if found is None or found[2] not in UNITS:
            return None
        return number(found[1]) * UNITS[found[2]]

    # --- elements ----------------------------------------------------------------------

    def children(self, parent: Element, place: Matrix, style: _Style, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise ImageError("nested too deeply")
        for element in parent:
            name = _name(element)
            if name in SILENT or "none" in (element.get("display"), _css(element).get("display")):
                continue
            own = self.style(element, style)
            here = place @ self.transform(element.get("transform", ""))
            if name == "svg":
                view, whole = self.view, self.field
                inner = here @ self.inner_field(element)
                self.field = self.window(element, here, view)
                if self.field[0] < self.field[2] and self.field[1] < self.field[3]:
                    self.children(element, inner, own, depth + 1)
                self.view, self.field = view, whole
            elif name in {"g", "a", "switch"}:
                self.children(element, here, own, depth + 1)
            elif name == "text":
                self.text(element, here, own)
            elif name in {"path", "line", "polyline", "polygon", "rect", "circle", "ellipse"}:
                self.geometry(name, element, here, own)
            elif name == "image":
                self.image(element, here, own)
            else:
                self.warn(name)

    def style(self, element: Element, parent: _Style) -> _Style:
        values = {name: value for name, value in element.items() if value.strip()} | _css(element)
        for name in IGNORED:
            if values.get(name, "none") != "none":
                self.warn(name)
        if any(_numbers(values.get("stroke-dasharray", ""))):
            self.warn("stroke-dasharray")
        style = parent
        if "stroke" in values:
            style = replace(style, stroke=self.color(values["stroke"], style.stroke))
        if "fill" in values:
            style = replace(style, fill=self.color(values["fill"], style.fill))
        if found := LENGTH.fullmatch(values.get("stroke-width", "")):
            style = replace(style, width=_pixels(found))
        if found := LENGTH.fullmatch(values.get("font-size", "")):
            style = replace(style, font=_pixels(found))
        if "fill-rule" in values:
            style = replace(style, even_odd=values["fill-rule"] == "evenodd")
        if "visibility" in values:
            style = replace(style, is_visible=values["visibility"] == "visible")
        return replace(
            style,
            anchor=values.get("text-anchor", style.anchor),
            fill_part=_part(values.get("fill-opacity"), style.fill_part),
            stroke_part=_part(values.get("stroke-opacity"), style.stroke_part),
            group_part=style.group_part * _part(values.get("opacity"), 1.0),
        )

    def color(self, text: str, inherited: str | None) -> str | None:
        text = text.strip().lower()
        if text in {"none", "transparent", "inherit"}:
            return inherited if text == "inherit" else None
        found = _color(text)
        if found is None:
            self.warn(f"colour {text[:30]}")
            return "#000000" if inherited is None else inherited
        return found

    def transform(self, text: str) -> Matrix:
        result = Matrix()
        for name, values in CALL.findall(text):
            numbers = _numbers(values)
            match name, numbers:
                case "matrix", [a, b, c, d, e, f]:
                    step = Matrix(a, b, c, d, e, f)
                case "translate", [x, *rest]:
                    step = Matrix(e=x, f=rest[0] if rest else 0.0)
                case "scale", [x, *rest]:
                    step = Matrix(a=x, d=rest[0] if rest else x)
                case "rotate", [angle, *rest]:
                    x, y = rest if len(rest) == len("xy") else (0.0, 0.0)
                    turn = math.radians(angle)
                    cos, sin = math.cos(turn), math.sin(turn)
                    step = Matrix(e=x, f=y) @ Matrix(cos, sin, -sin, cos) @ Matrix(e=-x, f=-y)
                case "skewX", [angle]:
                    step = Matrix(c=math.tan(math.radians(angle)))
                case "skewY", [angle]:
                    step = Matrix(b=math.tan(math.radians(angle)))
                case _:
                    raise ImageError(f"wrong transform {name}")
            result = result @ step
        return result

    # --- shapes ------------------------------------------------------------------------

    def geometry(self, name: str, element: Element, place: Matrix, style: _Style) -> None:
        if not style.is_visible or (style.stroke_color is None and style.fill_color is None):
            return

        def value(key: str) -> float:
            found = LENGTH.fullmatch(element.get(key, ""))
            return _pixels(found) if found else 0.0

        curve = SvgPath(max(place.scale, 1e-9))
        match name:
            case "line":
                curve.move(value("x1"), value("y1"))
                curve.line(value("x2"), value("y2"))
            case "polyline" | "polygon":
                numbers = _numbers(element.get("points", ""))
                for order, point in enumerate(zip(numbers[::2], numbers[1::2], strict=False)):
                    (curve.line if order else curve.move)(*point)
                if name == "polygon":
                    curve.close()
            case "rect":
                curve.rect(value("x"), value("y"), value("width"), value("height"), value("rx"))
            case "circle" | "ellipse":
                x, y = value("cx"), value("cy")
                rx = value("r") or value("rx")
                ry = value("r") or value("ry")
                if rx <= 0 or ry <= 0:
                    return
                if rx == ry and place.keeps_circles:
                    self.circle(place, (x, y), rx, style)
                    return
                curve.ellipse(x, y, rx, ry)
            case "path":
                curve.path(element.get("d", ""))
                arc = curve.only_arc if place.keeps_circles else None
                if arc and style.fill_color is None and self.arc(place, arc, style):
                    return
        self.lines(curve, place, style)

    def lines(self, curve: Curve, place: Matrix, style: _Style) -> None:
        self.points += sum(len(points) for points in curve.parts)
        if self.points > MAX_POINTS:
            raise ImageError("the image is too complex")
        parts = [[place.at(*point) for point in points] for points in curve.parts]
        parts = [points for points in parts if len(points) >= len(("start", "end"))]
        if style.fill_color is None:
            for points in parts:
                self.outline(points, place, style)
            return
        for points, is_hole in self.areas.outer_first(parts, even_odd=style.even_odd):
            # Holes are drawn white because the page background is white.
            self.area(points, place, style, "#ffffff" if is_hole else style.fill_color)

    def area(self, points: list[Point], place: Matrix, style: _Style, fill: str) -> None:
        width, color = _pen(style, place)
        if is_inside(points, self.field):
            line = PictureLine(points=tuple(points), width=width, color=color, fill=fill)
            self.shapes.append(line)
            return
        left = clip_area(points, self.field)
        if len(left) >= len("abc"):
            self.shapes.append(PictureLine(points=tuple(left), width=0.0, color=color, fill=fill))
        self.outline(points, place, style)

    def outline(self, points: list[Point], place: Matrix, style: _Style) -> None:
        if style.stroke_color is None:
            return
        width, color = _pen(style, place)
        pieces = [points]
        if not is_inside(points, self.field):
            pieces = clip_line(points, self.field)
        for piece in pieces:
            self.shapes.append(PictureLine(points=tuple(piece), width=width, color=color))

    def is_far_inside(self, x: float, y: float, radius: float) -> bool:
        """Return True if the full circle lies inside the visible area."""
        return is_inside([(x - radius, y - radius), (x + radius, y + radius)], self.field)

    def circle(self, place: Matrix, middle: Point, radius: float, style: _Style) -> None:
        width, color = _pen(style, place)
        x, y = place.at(*middle)
        size = round(radius * place.scale, 3)
        if not self.is_far_inside(x, y, size):
            curve = Curve(max(place.scale, 1e-9))
            curve.ellipse(*middle, radius, radius)
            self.lines(curve, place, style)
            return
        self.points += 1
        self.shapes.append(
            PictureCircle(x=x, y=y, radius=size, width=width, color=color, fill=style.fill_color)
        )

    def arc(self, place: Matrix, arc: ArcPart, style: _Style) -> bool:
        """Add an unclipped arc; return False if it must be clipped."""
        width, color = _pen(style, place)
        x, y = place.at(arc.x, arc.y)
        size = round(arc.radius * place.scale, 3)
        if not self.is_far_inside(x, y, size):
            return False
        ends = [
            math.degrees(math.atan2(seen[1] - y, seen[0] - x))
            for seen in (
                place.at(arc.x + arc.radius * math.cos(angle), arc.y + arc.radius * math.sin(angle))
                for angle in (arc.start, arc.start + arc.sweep)
            )
        ]
        clockwise = (arc.sweep > 0) == (place.a * place.d - place.b * place.c > 0)
        turn = math.degrees(abs(arc.sweep))
        start, end = arc_angles(ends[0 if clockwise else 1], turn)
        self.points += 1
        self.shapes.append(
            PictureArc(
                x=x,
                y=y,
                radius=size,
                start=start,
                end=end,
                width=width,
                color=color,
            )
        )
        return True

    def image(self, element: Element, place: Matrix, style: _Style) -> None:
        """Add an embedded image; links to external files are not followed."""
        found = DATA.fullmatch(element.get("href") or element.get(LINK) or "")
        if found is None:
            self.warn("image")
            return
        if not style.is_visible or style.group_part <= 0:
            return
        if style.group_part < 1:
            self.warn("transparency of an image")
        try:
            data = base64.b64decode("".join(found[1].split()), validate=True)
            shape = self.fitted_image(element, data, place)
        except (ImageError, binascii.Error) as exc:
            self.warn(str(exc) if isinstance(exc, ImageError) else "the image is damaged")
            return
        if shape is None:
            self.warn("image outside the picture")
            return
        self.points += 1
        self.shapes.append(shape)

    def fitted_image(self, element: Element, data: bytes, place: Matrix) -> PictureImage | None:
        """Fit an image into its box and crop it; return None if no part of it is visible."""
        value = partial(self.measure, element)
        _, across, down = look(data)
        x, y = value("x", self.view[0], 0.0), value("y", self.view[1], 0.0)
        width = value("width", self.view[0], value("height", self.view[1], down) * across / down)
        height = value("height", self.view[1], width * down / across)
        box = (x, y, x + width, y + height)
        full = _photo_box(element.get("preserveAspectRatio", ""), box, across / down)
        field = box
        is_upright = place.b == place.c == 0 != place.a * place.d
        if is_upright:  # crop at the edge of the visible area
            left, right = sorted((edge - place.e) / place.a for edge in self.field[::2])
            top, bottom = sorted((edge - place.f) / place.d for edge in self.field[1::2])
            field = (max(x, left), max(y, top), min(box[2], right), min(box[3], bottom))
        part = seen_part(full, field)
        if part is None:
            return None
        if part != WHOLE or not is_kept(data):
            data = prepared(data, part, budget=self.budget)
        wide, high = full[2] - full[0], full[3] - full[1]
        left, top = full[0] + part[0] * wide, full[1] + part[1] * high
        seen = Matrix(wide * (part[2] - part[0]), 0, 0, high * (part[3] - part[1]), left, top)
        shape = placed_image(data, place @ seen)
        corners = [turned(corner, (shape.x, shape.y), shape.angle) for corner in _corners(shape)]
        return shape if is_inside(corners, _wider(self.field)) else None

    # --- texts -------------------------------------------------------------------------

    def text(self, element: Element, place: Matrix, style: _Style) -> None:
        letters: list[_Letter] = []
        self.letters(element, style, letters)
        if not "".join(letter.sign for letter in letters).strip():
            return
        is_level = abs(place.b) <= 1e-6 * place.scale and place.a > 0
        is_mirrored = place.a * place.d - place.b * place.c <= 0
        if not is_level and (is_mirrored or not place.keeps_circles):
            self.warn("mirrored or slanted text")
            return
        x = y = 0.0
        for group in _split(letters, lambda _, letter: letter.x is None and letter.y is None):
            x = x if group[0].x is None else group[0].x
            y = y if group[0].y is None else group[0].y
            shift = {"middle": 0.5, "end": 1.0}.get(group[0].style.anchor, 0.0)
            x -= shift * sum(text_width(letter.sign, letter.style.font) for letter in group)
            for run in _split(group, _same_run):
                x, y = x + run[0].dx, y + run[0].dy
                text = "".join(letter.sign for letter in run)
                self.run(text, place, (x, y), run[0].style)
                x += text_width(text, run[0].style.font)

    def letters(self, element: Element, style: _Style, found: list[_Letter]) -> None:
        """Collect the characters of a text and its children together with their positions."""
        if element.get("rotate"):
            self.warn("turned letters")
        first = len(found)
        _add_letters(element.text, style, found)
        for part in element:
            name = _name(part)
            if name in {"tspan", "a"} and "none" not in (part.get("display"),):
                self.letters(part, self.style(part, style), found)
            elif name not in SILENT:
                self.warn(name)
            _add_letters(part.tail, style, found)
        places = [_numbers(element.get(key, "")) for key in ("x", "y", "dx", "dy")]
        for place, letter in enumerate(found[first:]):
            x, y, dx, dy = (values[place] if place < len(values) else None for values in places)
            letter.x = x if letter.x is None else letter.x
            letter.y = y if letter.y is None else letter.y
            letter.dx += dx or 0.0
            letter.dy += dy or 0.0

    def run(self, text: str, place: Matrix, start: Point, style: _Style) -> None:
        """Add a run of text with one style."""
        text = one_line(text)
        lead = text_width(text[: len(text) - len(text.lstrip())], style.font)
        text, size = text.strip(), style.font * place.scale
        if not text or not style.is_visible or style.fill_color is None:
            return
        x, y = place.at(start[0] + lead, start[1])
        angle = round(math.degrees(math.atan2(place.b, place.a)), ANGLE_DIGITS)
        middle = (x + text_width(text, size) / 2, y - size / 3)
        if not is_inside([turned(middle, (x, y), angle)], self.field):
            self.warn("text outside the image")
            return
        self.points += 1
        self.shapes.append(
            PictureText(
                x=x, y=y, text=text, size=round(size, 3), color=style.fill_color, angle=angle
            )
        )


def _add_letters(text: str | None, style: _Style, found: list[_Letter]) -> None:
    """Append characters; consecutive white space becomes a single space."""
    for sign in text or "":
        if not sign.isspace():
            found.append(_Letter(sign, style))
        elif found and found[-1].sign != " ":
            found.append(_Letter(" ", style))


def _same_run(before: _Letter, letter: _Letter) -> bool:
    return letter.style == before.style and not letter.dx and not letter.dy


def _split(
    letters: list[_Letter], belongs: Callable[[_Letter, _Letter], bool]
) -> list[list[_Letter]]:
    """Split a sequence wherever ``belongs`` is False for two neighbouring characters."""
    parts: list[list[_Letter]] = []
    for letter in letters:
        if parts and belongs(parts[-1][-1], letter):
            parts[-1].append(letter)
        else:
            parts.append([letter])
    return parts


def _view_box(element: Element) -> Box | None:
    box = _numbers(element.get("viewBox", ""))
    if not box:
        return None
    if len(box) != len("xywh") or min(box[2:]) <= 0:
        raise ImageError("wrong viewBox")
    return box[0], box[1], box[2], box[3]


def _part(text: str | None, otherwise: float) -> float:
    """Parse an opacity from 0 to 1 or a percentage."""
    found = _numbers(text or "")
    if not found:
        return otherwise
    return min(1.0, max(0.0, found[0] / (100 if "%" in (text or "") else 1)))


def _photo_box(rule: str, box: Box, ratio: float) -> Box:
    """Return the box of an uncropped image; ``rule`` is preserveAspectRatio, e.g. xMidYMid meet."""
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    words = rule.split() or ["xMidYMid"]
    if words[0] == "none" or width <= 0 or height <= 0:
        return box
    is_cut = "slice" in words
    wide = max(width, height * ratio) if is_cut else min(width, height * ratio)
    high = wide / ratio
    parts = {"Min": 0.0, "Mid": 0.5, "Max": 1.0}
    x = left + (width - wide) * parts.get(words[0][1:4], 0.5)
    y = top + (height - high) * parts.get(words[0][5:8], 0.5)
    return x, y, x + wide, y + high


def _corners(shape: PictureImage) -> list[Point]:
    right, bottom = shape.x + shape.width, shape.y + shape.height
    return [(shape.x, shape.y), (right, shape.y), (right, bottom), (shape.x, bottom)]


def _wider(field: Box) -> Box:
    """Return an area enlarged by a tolerance for rounding errors."""
    small = 0.01
    return field[0] - small, field[1] - small, field[2] + small, field[3] + small


def _name(element: Element) -> str:
    """Return the name of an SVG element; an empty string for comments and foreign namespaces."""
    tag = element.tag if isinstance(element.tag, str) else "{}"
    return "" if tag.removeprefix(SVG).startswith("{") else tag.removeprefix(SVG)


def _color(text: str) -> str | None:
    if re.fullmatch(r"#[0-9a-f]{6}", text):
        return text
    if re.fullmatch(r"#[0-9a-f]{3}", text):
        return "#" + "".join(2 * digit for digit in text[1:])
    if found := re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", text):
        return "#" + "".join(f"{min(255, int(part)):02x}" for part in found.groups())
    return COLORS.get(text)


def _css(element: Element) -> dict[str, str]:
    pairs = (part.partition(":") for part in element.get("style", "").split(";"))
    return {name.strip(): value.strip() for name, _, value in pairs if value.strip()}


def _numbers(text: str) -> list[float]:
    return [number(item) for item in NUMBER.findall(text)]


def _pixels(found: re.Match[str]) -> float:
    """Convert a length to user units."""
    return number(found[1]) * (UNITS[found[2]] / PIXEL if found[2] in UNITS else 1.0)


def _pen(style: _Style, place: Matrix) -> tuple[float, str]:
    if style.stroke_color is None:
        return 0.0, style.fill_color or "#000000"
    return round(style.width * place.scale, 3), style.stroke_color
