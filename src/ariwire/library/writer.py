"""Serialization of types to library files; the caller writes them to the disk."""

import math
from xml.sax.saxutils import escape, quoteattr

from ariwire.core.parts import CableType, ConnectorType, LibraryManifest
from ariwire.core.picture import (
    Picture,
    PictureArc,
    PictureCircle,
    PictureImage,
    PictureLine,
    PictureShape,
    PictureText,
)
from ariwire.core.raster import look

# Characters that Windows forbids in file names.
FORBIDDEN = '<>:"/\\|?*'
PORTS = {f"{name}{number}" for name in ("com", "lpt") for number in range(10)}
RESERVED = {"con", "prn", "aux", "nul", *PORTS}
LONGEST_NAME = 80
HALF_TURN = 180
LAST_SHORT = 0xFFFF  # larger code points need the 8-digit escape

MANIFEST_TEXT = """\
# Types made in the window of AriWire. The folder can be given to other people.
id = "my-parts"
name = "My parts"
version = "1"
format_version = 1
license = "not specified"
"""


def manifest_text(manifest: LibraryManifest) -> str:
    """Return the text of ``library.toml``."""
    values = {name: value for name, value in manifest if value != ""}
    lines = [
        f"{name} = {value if isinstance(value, int) else _quoted(value)}"
        for name, value in values.items()
    ]
    return "\n".join(lines) + "\n"


def file_name(part_number: str) -> str:
    """Return a file name without suffix that is valid on Windows for any part number."""
    name = "".join(
        "_" if sign in FORBIDDEN or not sign.isprintable() else sign for sign in part_number
    )
    name = name[:LONGEST_NAME].strip(" .") or "part"
    return f"_{name}" if name.partition(".")[0].lower() in RESERVED else name


def part_text(part: ConnectorType | CableType) -> str:
    """Return a type as YAML with one pin per line."""
    lines = [f"part_number: {_quoted(part.part_number)}"]
    lines += [
        f"{name}: {_quoted(value)}"
        for name, value in (("manufacturer", part.manufacturer), ("description", part.description))
        if value
    ]
    if isinstance(part, ConnectorType):
        if part.image:
            lines.append(f"image: {_quoted(part.image)}")
        lines.append("pins:")
        for pin in part.pins:
            values = {
                "number": pin.number,
                "name": pin.name,
                "role": str(pin.role or ""),
                "description": pin.description,
            }
            lines.append(_line({name: text for name, text in values.items() if text}))
        if part.points:
            lines.append("points:")
        for point in part.points:
            name = {"name": point.name} if point.name else {}
            rest = f"x: {point.x!r}, y: {point.y!r}"
            lines.append(_line(name, f", {rest}" if name else rest))
    else:
        if part.shielded:
            lines.append("shielded: true")
        if part.outer_diameter_mm is not None:
            lines.append(f"outer_diameter_mm: {part.outer_diameter_mm!r}")
        lines.append("cores:")
        for core in part.cores:
            line = {"id": core.id, **({"color": core.color} if core.color else {})}
            area = "" if core.area_mm2 is None else f", area_mm2: {core.area_mm2!r}"
            lines.append(_line(line, area))
    return "\n".join(lines) + "\n"


def _line(values: dict[str, str], rest: str = "") -> str:
    inner = ", ".join(f"{name}: {_quoted(value)}" for name, value in values.items())
    return f"  - {{ {inner}{rest} }}"


def _quoted(text: str) -> str:
    """Return a text in double quotes, so that YAML does not read pin numbers as numbers."""
    signs = []
    for sign in text:
        if sign in '"\\':
            signs.append(f"\\{sign}")
        elif sign.isprintable():
            signs.append(sign)
        else:
            code = ord(sign)
            signs.append(f"\\u{code:04x}" if code <= LAST_SHORT else f"\\U{code:08x}")
    return f'"{"".join(signs)}"'


def picture_svg(picture: Picture) -> str:
    """Return a picture as an SVG image that is read back unchanged."""
    size = f'width="{picture.width!r}mm" height="{picture.height!r}mm"'
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" {size} '
        f'viewBox="0 0 {picture.width!r} {picture.height!r}">'
    ]
    lines += [f"  {_shape(shape)}" for shape in picture.shapes]
    return "\n".join([*lines, "</svg>"]) + "\n"


def _shape(shape: PictureShape) -> str:
    if isinstance(shape, PictureImage):
        place = f'x="{shape.x!r}" y="{shape.y!r}"'
        place += f' width="{shape.width!r}" height="{shape.height!r}"'
        if shape.angle:
            place += f' transform="rotate({shape.angle!r} {shape.x!r} {shape.y!r})"'
        kind, _, _ = look(shape.content())
        return (
            f'<image {place} preserveAspectRatio="none" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'xlink:href="data:image/{kind};base64,{shape.data}"/>'
        )
    if isinstance(shape, PictureText):
        place = f'x="{shape.x!r}" y="{shape.y!r}" font-size="{shape.size!r}"'
        if shape.angle:
            place += f' transform="rotate({shape.angle!r} {shape.x!r} {shape.y!r})"'
        return f"<text {place} fill={quoteattr(shape.color)}>{escape(shape.text)}</text>"
    fill = (None if isinstance(shape, PictureArc) else shape.fill) or "none"
    pen = f'fill="{fill}"'
    if shape.width > 0:
        pen += f' stroke="{shape.color}" stroke-width="{shape.width!r}"'
    match shape:
        case PictureCircle():
            return f'<circle cx="{shape.x!r}" cy="{shape.y!r}" r="{shape.radius!r}" {pen}/>'
        case PictureLine():
            points = " L".join(f"{x!r} {y!r}" for x, y in shape.points)
            return f'<path d="M{points}" {pen}/>'
        case PictureArc():
            ends = [
                (
                    shape.x + shape.radius * math.cos(math.radians(angle)),
                    shape.y + shape.radius * math.sin(math.radians(angle)),
                )
                for angle in (shape.start, shape.end)
            ]
            large = int((shape.end - shape.start) % 360 > HALF_TURN)
            start, end = (f"{x:.6f} {y:.6f}" for x, y in ends)
            if start == end:  # SVG draws nothing if an arc starts and ends at the same point
                place = f'cx="{shape.x!r}" cy="{shape.y!r}"'
                return f'<circle {place} r="{shape.radius!r}" {pen}/>'
            radius = f"{shape.radius!r} {shape.radius!r}"
            return f'<path d="M{start} A{radius} 0 {large} 1 {end}" {pen}/>'
