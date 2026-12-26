"""Mapping of Shape Data fields to the properties of a type.

The format does not define the meaning of the fields; every stencil author chooses the names. The
defaults below are common names. A file next to the stencil, ``name.vssx.toml`` for ``name.vssx``,
overrides them.
"""

import re
import tomllib
from pathlib import Path
from xml.etree.ElementTree import Element

from ariwire.builtin.visio.sheet import cells_of, rows, sections
from ariwire.core.base import DataError, StrictModel
from ariwire.core.fonts import one_line
from ariwire.core.safe_yaml import decode_text

Names = tuple[str, ...]
UNNAMED = re.compile(r"Row_\d+")


class Fields(StrictModel):
    """Field names per property; the first one with a value is used."""

    part_number: Names = (
        *("PartNumber", "Part No", "PN", "MPN", "Article"),
        *("Артикул", "Обозначение", "Каталожный номер"),
    )
    manufacturer: Names = ("Manufacturer", "Vendor", "Производитель", "Изготовитель")
    description: Names = ("Description", "Описание", "Наименование")
    contacts: Names = (
        *("Contacts", "Pins", "PinCount", "NumberOfPins", "NumberOfContacts", "Ways"),
        *("Контакты", "Число контактов", "Количество контактов", "Контактов"),
    )


class StencilSettings(StrictModel):
    """Contents of the settings file."""

    fields: Fields = Fields()
    # Use the number of connection points if no field gives the number of pins.
    contacts_from_points: bool = False


def settings_file(stencil: Path) -> Path:
    """Return the path of the settings file of a stencil."""
    return stencil.with_name(f"{stencil.name}.toml")


def load_settings(stencil: Path) -> tuple[StencilSettings, bool]:
    """Return the settings of a stencil and whether they come from a file."""
    path = settings_file(stencil)
    if not path.is_file():
        return StencilSettings(), False
    text = decode_text(path.read_bytes(), path.name)
    try:
        data = tomllib.loads(text)
    except (ValueError, RecursionError) as exc:
        raise DataError(f"{path.name}: {exc}") from exc
    return StencilSettings.from_plain(data, path.name), True


def plain(name: str) -> str:
    """Normalize a name for comparison: case, spaces and punctuation are ignored."""
    return "".join(sign for sign in name.casefold() if sign.isalnum())


def points_in(contents: Element) -> int:
    """Return the number of connection points in all shapes."""
    shapes = contents.iter("Shape")
    return sum(len(rows(found)) for shape in shapes for found in sections(shape, "Connection"))


class ShapeData:
    """The Shape Data fields of a master; fields of outer shapes take precedence."""

    def __init__(self, contents: Element) -> None:
        self.names: list[str] = []
        self.repeated: list[str] = []  # fields with different values in several shapes
        self._values: dict[str, tuple[str, str]] = {}  # normalized name -> (name, value)
        level = contents.findall("Shapes/Shape")
        while level:
            for shape in level:
                for section in sections(shape, "Property"):
                    for row in rows(section):
                        self._add(row)
            level = [inner for shape in level for inner in shape.iterfind("Shapes/Shape")]

    def _add(self, row: Element) -> None:
        cells = cells_of(row)
        name, value = row.get("N", "").strip(), cells.get("Value", "").strip()
        label = one_line(cells.get("Label", "")).strip()
        # Visio names a field Row_1 if its author entered only a label.
        shown = label if label and (not name or UNNAMED.fullmatch(name)) else name
        if not value or not shown:
            return
        if shown not in self.names:
            self.names.append(shown)
        for key in filter(None, map(plain, (name, label))):
            present = self._values.setdefault(key, (shown, value))
            if present[1] != value and shown not in self.repeated:
                self.repeated.append(shown)

    def take(self, wanted: Names) -> tuple[str, str]:
        """Return the name and value of the first wanted field that is filled."""
        found = (self._values.get(plain(name)) for name in wanted)
        return next(filter(None, found), ("", ""))
