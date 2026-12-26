"""Access to the cells of a shape, including inherited styles and the colour table."""

import re
from collections import ChainMap
from collections.abc import Iterator, Mapping
from xml.etree.ElementTree import Element

from ariwire.core.curves import ImageError

LARGEST = 1e6
COLOR = re.compile(r"#[0-9a-f]{6}")
# Built-in colours by index; a document may define further ones.
COLORS = tuple(
    f"#{code}"
    for code in (
        *("000000", "ffffff", "ff0000", "00ff00", "0000ff", "ffff00", "ff00ff", "00ffff"),
        *("800000", "008000", "000080", "808000", "800080", "008080", "c0c0c0", "e6e6e6"),
        *("cdcdcd", "b3b3b3", "9a9a9a", "808080", "666666", "4d4d4d", "333333", "1a1a1a"),
    )
)
LONGEST_INDEX = 9  # digits
NOTHING = "No Formula"  # the cell was explicitly cleared
THEMED = "Themed"  # the value is defined only by the theme

Cells = dict[str, str]


def cells_of(element: Element | None) -> Cells:
    """Return the values of the cells directly below an element."""
    if element is None:
        return {}
    return {
        cell.get("N", ""): cell.get("V", "")
        for cell in element.iterfind("Cell")
        if cell.get("F") != NOTHING
    }


def formulas_of(element: Element) -> Cells:
    """Return the formulas of the cells."""
    return {cell.get("N", ""): cell.get("F", "") for cell in element.iterfind("Cell")}


def sections(element: Element, name: str) -> Iterator[Element]:
    """Return the sections with a name in their order."""
    found = [item for item in element.iterfind("Section") if item.get("N") == name]
    return iter(sorted(filter(_is_left, found), key=_order))


def rows(section: Element) -> list[Element]:
    """Return the rows of a section in their order."""
    return sorted(filter(_is_left, section.iterfind("Row")), key=_order)


def _is_left(element: Element) -> bool:
    return element.get("Del") not in {"1", "true"}


def _order(element: Element) -> int:
    index = element.get("IX", "")
    return int(index) if index.isascii() and index.isdigit() and len(index) <= LONGEST_INDEX else 0


def number(text: str | None, otherwise: float = 0.0) -> float:
    """Parse a number; cell values are always in inches and radians, regardless of the unit."""
    if not text or text == THEMED:
        return otherwise
    try:
        value = float(text)
    except ValueError:
        raise ImageError(f"{text[:30]} is not a number") from None
    if not abs(value) <= LARGEST:  # also rejects NaN
        raise OverflowError
    return value


class Styles:
    """Resolves cells that a shape inherits from its style and the parents of that style."""

    def __init__(self, document: Element) -> None:
        self._styles = {
            style.get("ID", ""): style for style in document.iterfind("StyleSheets/StyleSheet")
        }
        self._known: dict[tuple[str, str, str], Cells] = {}
        self._colors = dict(enumerate(COLORS))
        for entry in document.iterfind("Colors/ColorEntry"):
            index, color = entry.get("IX", ""), entry.get("RGB", "").lower()
            if index.isascii() and index.isdigit() and COLOR.fullmatch(color):
                self._colors.setdefault(int(index[:LONGEST_INDEX]), color)

    def cells(
        self, shape: Element, kind: str, section: str = "", row: str = ""
    ) -> Mapping[str, str]:
        """Return the cells of a shape merged with those of its style.

        ``kind`` is LineStyle, FillStyle or TextStyle. With a ``section`` the cells are those of one
        row, e.g. of a character format: the one with the index ``row``, or the first one.
        """
        key = (shape.get(kind, ""), kind, section)
        if key not in self._known:
            self._known[key] = self._behind(*key)
        return ChainMap(_own(shape, section, row), self._known[key])

    def _behind(self, name: str, kind: str, section: str) -> Cells:
        chain: list[Element] = []
        while (style := self._styles.get(name)) is not None and style not in chain:
            chain.append(style)
            name = style.get(kind, "")
        found: Cells = {}
        for style in reversed(chain):
            found |= _own(style, section)
        return found

    def color(self, text: str) -> str | None:
        """Return a colour, or None if it is defined only by the theme."""
        text = text.strip().lower()
        if COLOR.fullmatch(text):
            return text
        if text.isascii() and text.isdigit():
            return self._colors.get(int(text[:LONGEST_INDEX]), COLORS[0])
        return None


def _own(element: Element, section: str, wanted: str = "") -> Cells:
    if not section:
        return cells_of(element)
    found = [row for item in sections(element, section) for row in rows(item)]
    chosen = (row for row in found if row.get("IX", "0") == wanted)
    return cells_of(next(chosen, found[0] if found else None))
