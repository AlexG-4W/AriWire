"""Import of Visio stencils without Visio: every master becomes a connector type with a picture.

Implemented from the public format specification [MS-VSDX]; contains no code from other readers.
Unsupported content is reported as an issue, and missing data is not guessed: a type with an unknown
number of pins gets a single pin named ``?``.
"""

import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from ariwire.builtin.visio.inspection import described
from ariwire.builtin.visio.package import Master, Package
from ariwire.builtin.visio.settings import (
    ShapeData,
    StencilSettings,
    load_settings,
    points_in,
    settings_file,
)
from ariwire.builtin.visio.sheet import Styles
from ariwire.builtin.visio.symbol import Symbol, read_symbol
from ariwire.core.archive import open_archive
from ariwire.core.base import DataError, describe_errors
from ariwire.core.curves import ImageError
from ariwire.core.fonts import one_line
from ariwire.core.parts import ConnectorType, ForeignLibrary, Pin
from ariwire.core.validation import Issue, Severity
from ariwire.plugins.api import Registry

SUFFIXES = (".vssx", ".vssm", ".vss")  # .vss is listed only to show a conversion hint
OLD_FORMAT = bytes.fromhex("d0cf11e0a1b11ae1")
UNKNOWN = "?"  # pin of a type whose pins are unknown
MAX_CONTACTS = 5_000
COUNT = re.compile(r"(\d{1,4})(?:\.0*)?", re.ASCII)
THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+", re.ASCII)  # 1,000 is a number, not a list


@contextmanager
def _opened(path: Path) -> Iterator[Package]:
    try:
        with path.open("rb") as stream:
            is_old = stream.read(len(OLD_FORMAT)) == OLD_FORMAT
    except OSError as exc:
        raise DataError(f"{path.name}: cannot be read: {exc.strerror}") from exc
    if is_old:
        raise DataError(
            f"{path.name}: the old format of Visio or a protected file; "
            "open it in Visio and save it as .vssx"
        )
    with open_archive(path) as archive:
        yield Package(archive, path.name)


class StencilSource:
    """Converts the masters of a stencil to connector types."""

    id = "visio"
    title = "Visio stencil (.vssx)"
    suffixes = SUFFIXES

    def read(self, path: Path) -> tuple[ForeignLibrary, Iterable[Issue]]:
        """Read a stencil; the issues list what could not be imported."""
        settings, is_known = load_settings(path)
        with _opened(path) as package:
            reader = _Reader(path.name, settings, Styles(package.document))
            for master in package.masters():
                reader.add(master)
            for name in package.shortcuts:
                reader.warn("a reference to another stencil, left out", name)
        if not reader.connectors:
            raise DataError(f"{path.name}: there are no masters in the stencil")
        if not is_known:
            reader.tell_guesses(settings_file(path).name)
        library = ForeignLibrary(
            path.stem, path.stem, connectors=tuple(reader.connectors), source=path.name
        )
        return library, reader.issues()


class _Reader:
    """Collects the types; the same remark about several masters becomes one issue."""

    def __init__(self, source: str, settings: StencilSettings, styles: Styles) -> None:
        self.source = source
        self.settings = settings
        self.styles = styles
        self.connectors: list[ConnectorType] = []
        self.remarks: dict[str, list[str]] = {}  # remark -> names of the masters
        self.used: dict[tuple[str, str], None] = {}  # (role, name of the field used for it)

    def warn(self, what: str, master: str) -> None:
        self.remarks.setdefault(what, []).append(master)

    def issues(self) -> list[Issue]:
        """Return the remarks in the order of their first occurrence."""
        found = []
        for what, masters in self.remarks.items():
            message = f"{self.source}: {what}: {', '.join(masters)}"
            found.append(Issue(Severity.WARNING, "visio.not-imported", self.source, message))
        return found

    def add(self, master: Master) -> None:
        """Add the type of a master, or a remark if it is skipped."""
        name = master.name or f"master {master.number}"
        if master.is_hidden:
            self.warn("hidden, left out", name)
            return
        try:
            symbol = read_symbol(master, self.styles)
        except (ImageError, OverflowError, ZeroDivisionError, ValidationError) as exc:
            reason = describe_errors(exc) if isinstance(exc, ValidationError) else str(exc)
            self.warn(f"without a picture, {reason or 'a number is too large'}", name)
            symbol = Symbol()
        for note in symbol.notes:
            self.warn(f"not imported, {note}", name)
        data = ShapeData(master.contents)
        for field in data.repeated:
            self.warn("several values of one field, the first one is used", f"{name} ({field})")
        self.connectors.append(self.type_of(name, data, symbol, points_in(master.contents)))

    def type_of(self, name: str, data: ShapeData, symbol: Symbol, points: int) -> ConnectorType:
        """Return the type; ``points`` includes connection points that the picture does not show."""
        fields = self.settings.fields
        taken = {role: data.take(getattr(fields, role)) for role in type(fields).model_fields}
        for role, (field, _) in taken.items():
            if field:
                self.used[role, field] = None
        number = one_line(taken["part_number"][1]).strip()
        if not number:
            self.warn("no part number, the name of the master is used", name)
            number = name
        known = {field for field, _ in taken.values()}
        for field in data.names:
            if field not in known:
                self.warn(f"not imported, field {field}", name)
        return ConnectorType(
            part_number=self.free_number(number, name),
            manufacturer=one_line(taken["manufacturer"][1]).strip(),
            description=one_line(taken["description"][1]).strip(),
            pins=self.pins(name, taken["contacts"][1], points),
            picture=symbol.picture,
            points=symbol.points,
        )

    def free_number(self, number: str, name: str) -> str:
        """Return a unique part number, because a stencil may contain a part more than once."""
        present = {part.part_number for part in self.connectors}
        if number not in present:
            return number
        found, copy = f"{number} ({name})", 2
        while found in present:
            found = f"{number} ({name}, {copy})"
            copy += 1
        self.warn("the part number is there already, another one is used", found)
        return found

    def pins(self, name: str, text: str, points: int) -> tuple[Pin, ...]:
        """Return the pins from their number or from a list of names."""
        numbers = _numbers(text)
        if text and not numbers:
            self.warn("the contacts are not understood", f"{name} ({one_line(text)[:50]})")
        if not numbers and self.settings.contacts_from_points and 0 < points <= MAX_CONTACTS:
            numbers = [str(number) for number in range(1, points + 1)]
        if not numbers:
            what = f"the contacts are not known, there is one called {UNKNOWN}"
            self.warn(what, f"{name} (connection points: {points})" if points else name)
            numbers = [UNKNOWN]
        return tuple(Pin(number=number) for number in numbers)

    def tell_guesses(self, settings: str) -> None:
        """List the fields that were matched only by their usual names."""
        for role, field in self.used:
            self.warn(f"a guess that the file {settings} can correct", f"{role} = {field}")


def _numbers(text: str) -> list[str]:
    """Return pin numbers: "3" gives 1, 2, 3, and "1; 2; A1" is a list."""
    text = one_line(text).strip()
    if found := COUNT.fullmatch(text):
        count = int(found[1])
        return [str(number) for number in range(1, count + 1)] if count <= MAX_CONTACTS else []
    names = [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]
    is_list = 1 < len(names) <= MAX_CONTACTS and len(set(names)) == len(names)
    return names if is_list and not THOUSANDS.fullmatch(text) else []


class StencilInspector:
    """Describes the structure of a stencil without its content, so the text can be shared."""

    id = "visio"
    title = "Visio stencil (.vssx)"
    suffixes = SUFFIXES

    def inspect(self, path: Path, *, names: bool) -> Iterable[str]:
        """Return a description of the masters; ``names`` includes their names."""
        with _opened(path) as package:
            return list(described(package, names=names))


class VisioPlugin:
    """Registers the stencil reader and inspector."""

    name = "Visio"
    requires_api = ">=0.1,<0.2"

    def register(self, registry: Registry) -> None:
        """Register the plugins; called once at program start."""
        registry.add_library_source(StencilSource())
        registry.add_inspector(StencilInspector())


plugin = VisioPlugin()
