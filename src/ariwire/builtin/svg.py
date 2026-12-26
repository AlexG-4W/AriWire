"""SVG export; the reference example for a DrawingExporter."""

import base64
import re
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from ariwire.builtin.text import is_from_right
from ariwire.core.drawing import (
    Arc,
    Circle,
    Drawing,
    Image,
    Polyline,
    Rect,
    Stroke,
    Text,
)
from ariwire.plugins.api import Registry

XLINK = "http://www.w3.org/1999/xlink"
FONT = "Arial, 'Liberation Sans', sans-serif"
# Characters outside these ranges are invalid in XML 1.0, even when escaped.
FORBIDDEN = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


class SvgExporter:
    """SVG in millimetres; the output is reproducible."""

    id = "svg"
    title = "SVG"
    suffixes = (".svg",)

    def export(self, drawing: Drawing, path: Path) -> None:
        """Write the drawing to a file."""
        path.write_text(to_svg(drawing), encoding="utf-8", newline="\n")


class SvgPlugin:
    """Registers the SVG exporter."""

    name = "SVG"
    requires_api = ">=0.1,<0.2"

    def register(self, registry: Registry) -> None:
        """Register the exporter; called once at program start."""
        registry.add_drawing_exporter(SvgExporter())


plugin = SvgPlugin()


def to_svg(drawing: Drawing) -> str:
    """Return the drawing as SVG text."""
    width, height = _number(drawing.width), _number(drawing.height)
    root = ET.Element(
        "svg",
        {
            "xmlns": "http://www.w3.org/2000/svg",
            "width": f"{width}mm",
            "height": f"{height}mm",
            "viewBox": f"0 0 {width} {height}",
            "font-family": FONT,
        },
    )
    ET.SubElement(root, "title").text = drawing.title
    ET.SubElement(root, "rect", {"width": width, "height": height, "fill": "#ffffff"})
    known = _repeated_images(root, drawing)
    for shape in drawing.shapes:
        if isinstance(shape, Image):
            _add_image(root, shape, known.get(shape.data))
        else:
            _add(root, shape)
    ET.indent(root)
    return FORBIDDEN.sub("\ufffd", ET.tostring(root, encoding="unicode")) + "\n"


def _number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _stroke(stroke: Stroke) -> dict[str, str]:
    attributes = {"stroke": stroke.color, "stroke-width": _number(stroke.width)}
    if stroke.dash:
        attributes["stroke-dasharray"] = " ".join(_number(value) for value in stroke.dash)
    return attributes


def _turn(shape: Text | Image) -> str:
    return f"rotate({_number(shape.angle)} {_number(shape.x)} {_number(shape.y)})"


def _repeated_images(root: ET.Element, drawing: Drawing) -> dict[bytes, str]:
    """Define images that occur more than once in ``defs`` and return their ids."""
    images = Counter(shape.data for shape in drawing.shapes if isinstance(shape, Image))
    names: dict[bytes, str] = {}
    for data, count in images.items():
        if count > 1:
            names[data] = f"image-{len(names) + 1}"
            place = root.find("defs")
            place = ET.SubElement(root, "defs") if place is None else place
            size = {"id": names[data], "width": "1", "height": "1"}
            ET.SubElement(place, "image", size | _content(data))
    return names


def _content(data: bytes) -> dict[str, str]:
    kind = Image(0, 0, 1, 1, data).kind
    return {
        "preserveAspectRatio": "none",
        # Many programs support only the SVG 1.1 form of this attribute.
        "xmlns:xlink": XLINK,
        "xlink:href": f"data:image/{kind};base64,{base64.b64encode(data).decode()}",
    }


def _add_image(root: ET.Element, shape: Image, name: str | None) -> None:
    if name is not None:
        place = f"translate({_number(shape.x)} {_number(shape.y)})"
        if shape.angle:
            place += f" rotate({_number(shape.angle)})"
        place += f" scale({_number(shape.width)} {_number(shape.height)})"
        link = {"xmlns:xlink": XLINK, "xlink:href": f"#{name}"}
        ET.SubElement(root, "use", {"transform": place, **link})
        return
    attributes = {
        "x": _number(shape.x),
        "y": _number(shape.y),
        "width": _number(shape.width),
        "height": _number(shape.height),
    }
    if shape.angle:
        attributes["transform"] = _turn(shape)
    ET.SubElement(root, "image", attributes | _content(shape.data))


def _add(root: ET.Element, shape: Polyline | Rect | Text | Circle | Arc) -> None:
    match shape:
        case Polyline():
            points = " ".join(f"{_number(x)},{_number(y)}" for x, y in shape.points)
            name = "polygon" if shape.fill else "polyline"
            fill = shape.fill or "none"
            ET.SubElement(root, name, {"points": points, "fill": fill, **_stroke(shape.stroke)})
        case Circle():
            circle = {
                "cx": _number(shape.x),
                "cy": _number(shape.y),
                "r": _number(shape.radius),
                "fill": shape.fill or "none",
            }
            ET.SubElement(root, "circle", circle | _stroke(shape.stroke))
        case Arc():
            # Two halves, because SVG draws nothing if an arc starts and ends at the same point.
            middle = (shape.start + shape.end) / 2
            places = [shape.point(angle) for angle in (shape.start, middle, shape.end)]
            first, *others = (f"{_number(x)},{_number(y)}" for x, y in places)
            radius = _number(shape.radius)
            path = f"M{first}" + "".join(f"A{radius},{radius} 0 0 1 {point}" for point in others)
            ET.SubElement(root, "path", {"d": path, "fill": "none", **_stroke(shape.stroke)})
        case Rect():
            box = {
                "x": _number(shape.x),
                "y": _number(shape.y),
                "width": _number(shape.width),
                "height": _number(shape.height),
                "fill": shape.fill or "none",
            }
            ET.SubElement(root, "rect", box | _stroke(shape.stroke))
        case Text():
            attributes = {
                "x": _number(shape.x),
                "y": _number(shape.y),
                "font-size": _number(shape.size),
                "fill": shape.color,
            }
            if shape.bold:
                attributes["font-weight"] = "bold"
            if shape.angle:
                attributes["transform"] = _turn(shape)
            if is_from_right(shape.text):  # otherwise browsers split "24V" after Hebrew letters
                attributes["unicode-bidi"] = "plaintext"
            ET.SubElement(root, "text", attributes).text = shape.text
