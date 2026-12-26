"""Lookup of connector and cable types by part number across several libraries."""

import logging
from collections import Counter
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path

from ariwire.core.base import DataError
from ariwire.core.parts import CableType, ConnectorType, PartsLibrary
from ariwire.library.package import read_library

log = logging.getLogger(__name__)


class PartsCatalog:
    """Libraries in priority order: the first one that has a part number wins."""

    def __init__(self, libraries: Iterable[PartsLibrary] = ()) -> None:
        self.libraries = tuple(libraries)

    def find(self, text: str = "") -> list[tuple[ConnectorType | CableType, str]]:
        """Return the types that contain every word of a text, with the ids of their libraries."""
        words = text.casefold().split()
        found: dict[tuple[bool, str], tuple[ConnectorType | CableType, str]] = {}
        for library in self.libraries:
            parts: list[ConnectorType | CableType] = [*library.connectors, *library.cables]
            for part in parts:
                key = (isinstance(part, ConnectorType), part.part_number)
                found.setdefault(key, (part, library.manifest.id))
        texts = (
            (item, " ".join((item[0].part_number, item[0].manufacturer, item[0].description)))
            for item in found.values()
        )
        return sorted(
            (item for item, seen in texts if all(word in seen.casefold() for word in words)),
            key=lambda item: item[0].part_number.casefold(),
        )

    def connector(self, part_number: str) -> ConnectorType | None:
        """Return a connector type, or None if it is not found."""
        found = (part for library in self.libraries for part in library.connectors)
        return next((part for part in found if part.part_number == part_number), None)

    def cable(self, part_number: str) -> CableType | None:
        """Return a cable type, or None if it is not found."""
        found = (part for library in self.libraries for part in library.cables)
        return next((part for part in found if part.part_number == part_number), None)


def load_catalog(folders: Iterable[Path], first: str = "") -> tuple[PartsCatalog, list[str]]:
    """Load all libraries in the folders; invalid ones are skipped and reported.

    In every folder the library named ``first`` takes precedence.
    """
    libraries: list[PartsLibrary] = []
    problems: list[str] = []
    places: dict[str, str] = {}  # library id -> path

    def attempt(action: Callable[[], None]) -> None:
        try:
            action()
        except (DataError, OSError) as exc:
            log.debug("a library is skipped", exc_info=True)
            problems.append(str(exc))

    def load(path: Path) -> None:
        # Names with a leading dot belong to tools such as git; other files are not libraries.
        if not path.name.startswith(".") and (path.suffix.lower() == ".zip" or path.is_dir()):
            library = read_library(path)
            libraries.append(library)
            name = library.manifest.id
            if first := places.get(name):
                raise DataError(
                    f"{path.name}: the library {name} is already loaded from {first}, "
                    "its parts come first"
                )
            places[name] = path.name
            for parts in (library.connectors, library.cables):
                for number, count in Counter(part.part_number for part in parts).items():
                    if count > 1:
                        problems.append(
                            f"{path.name}: {number} is in several files, only the first one is used"
                        )

    def load_all(folder: Path) -> None:
        places.clear()  # a user library may replace a built-in one with the same id
        found = folder.iterdir() if folder.is_dir() else ()
        for path in sorted(found, key=lambda path: (path.name != first, path)):
            attempt(partial(load, path))

    for folder in folders:
        attempt(partial(load_all, folder))
    return PartsCatalog(libraries), problems
