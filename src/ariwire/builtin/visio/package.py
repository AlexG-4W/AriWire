"""Access to a Visio file, a ZIP archive of XML parts that refer to each other.

Implemented from the public format specification [MS-VSDX]. Files are untrusted: they are read in
memory with size limits, and XML must not refer to external entities.
"""

import posixpath
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from functools import partial
from xml.etree.ElementTree import Element, ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

from ariwire.core.archive import is_too_large, unpack
from ariwire.core.base import DataError
from ariwire.core.curves import Budget, ImageError
from ariwire.core.fonts import one_line
from ariwire.core.raster import MOST_GIVEN_BYTES, Part, budget_of_a_file, prepared

MAX_XML = 10 * 1024 * 1024  # per part; a typical master has less than 100 KB
MAX_ALL_XML = 100 * 1024 * 1024  # all parts together, without images
MAX_ALL_IMAGES = 200 * 1024 * 1024
MAX_EFFORT = 10_000_000  # work limit for spline evaluation, a few seconds
MAX_SHAPES = 50_000  # per master
MAX_MASTERS = 5_000


@dataclass(frozen=True, slots=True)
class Master:
    """One master of a stencil as stored in the file."""

    number: int
    name: str
    is_hidden: bool
    page: Element
    contents: Element
    # By relationship id; returns a part of an image in the form that a project stores.
    images: Mapping[str, Callable[[Part], bytes]]
    effort: Budget  # shared by all curves of the stencil


class Package:
    """The parts of a Visio file."""

    def __init__(self, archive: zipfile.ZipFile, source: str) -> None:
        self.source = source
        self._archive = archive
        self._size = 0  # total size of the parts read so far
        self._image_size = 0  # the same for images
        self._pixels = budget_of_a_file()
        self._ready: dict[tuple[str, Part], bytes | ImageError] = {}
        self._effort = Budget(MAX_EFFORT)
        self.shortcuts: list[str] = []  # references to other stencils, filled by masters()
        entries = [entry for entry in archive.infolist() if not entry.is_dir()]
        if is_too_large(entry.file_size for entry in entries):
            raise DataError(f"{source}: the file is too large")
        # Part names are case-insensitive, and some programs rely on it.
        self._entries = {entry.filename.lower(): entry for entry in entries}
        documents = self._targets("", "document")
        if not documents:
            raise DataError(f"{source}: it is not a Visio file")
        self._document_name = next(iter(documents.values()))
        self.document = self._xml(self._document_name)

    def masters(self) -> Iterator[Master]:
        """Yield the masters one by one."""
        for name in self._targets(self._document_name, "masters").values():
            parts = self._targets(name, "master")
            root = self._xml(name)
            self.shortcuts += [_name(item) for item in root.findall("MasterShortcut")]
            listed = root.findall("Master")
            if len(listed) > MAX_MASTERS:
                raise DataError(f"{self.source}: the file is too large")
            for number, master in enumerate(listed, 1):
                target = relation(master)
                page = master.find("PageSheet")
                contents = self._xml(parts[target]) if target in parts else Element("Nothing")
                if sum(1 for _ in contents.iter("Shape")) > MAX_SHAPES:
                    raise DataError(f"{self.source}: the part {parts[target]} is too large")
                yield Master(
                    number,
                    _name(master),
                    master.get("Hidden") in {"1", "true"},
                    Element("PageSheet") if page is None else page,
                    contents,
                    self._images(parts.get(target, "")),
                    self._effort,
                )

    def _images(self, name: str) -> dict[str, Callable[[Part], bytes]]:
        found = self._targets(name, "image") if name else {}
        return {reference: partial(self._image, image) for reference, image in found.items()}

    def _image(self, name: str, part: Part) -> bytes:
        """Return a part of an image; ImageError concerns this image only.

        Results are cached, because the same logo may occur in every master.
        """
        key = (name.lower(), part)
        if key not in self._ready:
            try:
                self._ready[key] = prepared(self._unpacked(name), part, budget=self._pixels)
            except ImageError as exc:
                self._ready[key] = exc
        found = self._ready[key]
        if isinstance(found, ImageError):
            raise ImageError(str(found))
        return found

    def _unpacked(self, name: str) -> bytes:
        entry = self._entries.get(name.lower())
        if entry is None:
            raise ImageError("the image is missing")
        if entry.file_size > MOST_GIVEN_BYTES:
            raise ImageError("the image is too large")
        self._image_size += entry.file_size
        if self._image_size > MAX_ALL_IMAGES:
            raise ImageError("the images in the file are too large")
        return unpack(self.source, self._archive, entry)

    def _xml(self, name: str) -> Element:
        """Return the root element of a part with namespaces removed."""
        entry = self._entries.get(name.lower())
        if entry is None:
            raise DataError(f"{self.source}: the part {name} is missing")
        self._size += entry.file_size
        if entry.file_size > MAX_XML or self._size > MAX_ALL_XML:
            raise DataError(f"{self.source}: the part {name} is too large")
        data = unpack(self.source, self._archive, entry)
        try:
            root: Element = fromstring(data)
        except (ParseError, DefusedXmlException, ValueError, LookupError) as exc:
            raise DataError(f"{self.source}/{name}: not readable XML: {exc}") from exc
        for element in root.iter():
            element.tag = element.tag.rpartition("}")[2]
        return root

    def _targets(self, name: str, kind: str) -> dict[str, str]:
        """Return the targets of a part's relationships of one kind, by relationship id."""
        folder, _, file = name.rpartition("/")
        path = posixpath.join(folder, "_rels", f"{file}.rels")
        if path.lower() not in self._entries:
            return {}
        found = {}
        for item in self._xml(path).findall("Relationship"):
            is_inside = item.get("TargetMode") != "External"
            if is_inside and item.get("Type", "").rpartition("/")[2] == kind:
                target = posixpath.join("/", folder, item.get("Target", ""))
                found[item.get("Id", "")] = posixpath.normpath(target).lstrip("/")
        return found


def _name(element: Element) -> str:
    return one_line(element.get("Name") or element.get("NameU") or "").strip()


def relation(element: Element) -> str:
    """Return the ``r:id`` of an element's reference, regardless of the namespace prefix."""
    return next(
        (
            value
            for reference in element.iterfind("Rel")
            for key, value in reference.items()
            if key.rpartition("}")[2] == "id"
        ),
        "",
    )
