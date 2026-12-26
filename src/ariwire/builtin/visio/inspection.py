"""Description of the structure of a stencil without its content.

The text can be attached to a bug report about a confidential stencil. It contains the names of data
fields, but no values, texts, dimensions, positions, file names or images.
"""

from collections import Counter
from collections.abc import Iterator
from xml.etree.ElementTree import Element

from ariwire.builtin.visio.package import Master, Package
from ariwire.builtin.visio.sheet import cells_of, number, rows, sections
from ariwire.core.curves import ImageError
from ariwire.core.fonts import one_line

TYPES = ("text", "list", "number", "yes or no", "open list", "date", "duration", "money")
# Cells that change the appearance of a shape, and their description.
SPECIAL = {
    "FlipX": "mirrored",
    "FlipY": "mirrored",
    "Angle": "turned",
    "TxtAngle": "turned text",
    "Rounding": "rounded",
    "BeginArrow": "arrow",
    "EndArrow": "arrow",
}


def described(package: Package, *, names: bool) -> Iterator[str]:
    """Return the lines of the description."""
    masters = list(package.masters())
    styles = len(package.document.findall("StyleSheets/StyleSheet"))
    yield f"masters: {len(masters)}, styles: {styles}"
    for master in masters:
        hidden = " (hidden)" if master.is_hidden else ""
        yield f"master {master.number}{f' {master.name}' if names else ''}{hidden}"
        for title, text in _master(master):
            if text:
                yield f"  {title}: {text}"


def _master(master: Master) -> Iterator[tuple[str, str]]:
    shapes = list(master.contents.iter("Shape"))
    yield "shapes", _counted(shape.get("Type", "Shape") for shape in shapes)
    yield "fields", ", ".join(dict.fromkeys(line for shape in shapes for line in _fields(shape)))
    yield (
        "geometry",
        _counted(
            row.get("T", "?")
            for shape in shapes
            for section in sections(shape, "Geometry")
            for row in rows(section)
        ),
    )
    points = [
        row
        for shape in shapes
        for section in sections(shape, "Connection")
        for row in rows(section)
    ]
    named = sum(1 for row in points if row.get("N"))
    yield "connection points", f"{len(points)}, with names: {named}" if points else ""
    yield "texts", str(sum(shape.find("Text") is not None for shape in shapes) or "")
    yield (
        "images",
        _counted(
            " ".join(filter(None, (image.get("ForeignType"), image.get("CompressionType"))))
            for shape in shapes
            for image in shape.iterfind("ForeignData")
        ),
    )
    yield "special", _counted(word for shape in shapes for word in _special(shape))
    page = cells_of(master.page)
    if page.get("PageScale") != page.get("DrawingScale"):
        yield "scale", "not 1:1"


def _counted(words: Iterator[str]) -> str:
    return ", ".join(f"{word} {count}" for word, count in Counter(map(_short, words)).items())


def _short(text: str) -> str:
    return one_line(text)[:60]


def _fields(shape: Element) -> Iterator[str]:
    """Return the names of the data fields, their types and whether they are filled."""
    for section in sections(shape, "Property"):
        for row in rows(section):
            cells = cells_of(row)
            name, label = _short(row.get("N", "")), _short(cells.get("Label", ""))
            kind = cells.get("Type", "0")
            known = kind.isascii() and kind.isdigit() and int(kind[:3]) < len(TYPES)
            word = TYPES[int(kind[:3])] if known else "?"
            shown = f'{name} "{label}"' if label and label != name else name
            yield f"{shown} [{word}, {'filled' if cells.get('Value') else 'empty'}]"


def _special(shape: Element) -> Iterator[str]:
    cells = cells_of(shape)
    if shape.get("Master") or shape.get("MasterShape"):
        yield "repeats another master"
    if cells.get("LayerMember"):
        yield "on a layer"
    for name, word in SPECIAL.items():
        try:
            is_used = bool(number(cells.get(name)))
        except (ImageError, OverflowError):  # invalid value
            is_used = True
        if is_used:
            yield word
