"""The plugin API. Plugins may import only this module and ``ariwire.core``.

Versioning (docs/plugin-api.md): a new ``add_*`` method in ``Registry`` is a compatible change,
because AriWire implements it. A new member in any class that a *plugin* implements breaks existing
plugins. Until 1.0 a breaking change raises the minor number.

Attributes are declared as properties so that both plain class attributes and frozen dataclasses
satisfy the protocols.
"""

from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from ariwire.core.company import Company
from ariwire.core.drawing import Drawing
from ariwire.core.model import Harness
from ariwire.core.parts import ForeignLibrary
from ariwire.core.validation import Issue

PLUGIN_API_VERSION = (0, 1)


class Extension(Protocol):
    """Common members of all extensions: a stable id for scripts and a title for menus."""

    @property
    def id(self) -> str: ...

    @property
    def title(self) -> str: ...


class FileExtension(Extension, Protocol):
    """An extension that handles files; suffixes are lower case and include the dot."""

    @property
    def suffixes(self) -> tuple[str, ...]: ...


class Importer(FileExtension, Protocol):
    """Reads a harness from a foreign format, for example WireViz YAML.

    The issues describe what could not be imported.
    """

    def load(self, path: Path) -> tuple[Harness, Iterable[Issue]]: ...


class Exporter(FileExtension, Protocol):
    """Writes harness data, for example a BOM. It receives the model, not the drawing."""

    def export(self, harness: Harness, path: Path) -> None: ...


class DrawingExporter(FileExtension, Protocol):
    """Writes a finished drawing, for example SVG, DXF or PDF."""

    def export(self, drawing: Drawing, path: Path) -> None: ...


class Validator(Extension, Protocol):
    """Adds checks to the built-in rules. It runs only on a harness without errors."""

    def validate(self, harness: Harness) -> Iterable[Issue]: ...


class DrawingStyle(Extension, Protocol):
    """Adds a frame, a title block or notes to a finished layout."""

    def apply(self, drawing: Drawing, harness: Harness, company: Company) -> Drawing: ...


class LibrarySource(FileExtension, Protocol):
    """Reads connector and cable types from a foreign format, for example .vssx.

    The issues describe what could not be imported.
    """

    def read(self, path: Path) -> tuple[ForeignLibrary, Iterable[Issue]]: ...


class Inspector(FileExtension, Protocol):
    """Describes the structure of a foreign file without its content, e.g. for bug reports."""

    def inspect(self, path: Path, *, names: bool) -> Iterable[str]:
        """Return lines of text; object names are included only if ``names`` is true."""


class Registry(Protocol):
    """The interface through which a plugin registers its extensions."""

    def add_importer(self, importer: Importer) -> None: ...
    def add_exporter(self, exporter: Exporter) -> None: ...
    def add_drawing_exporter(self, exporter: DrawingExporter) -> None: ...
    def add_validator(self, validator: Validator) -> None: ...
    def add_style(self, style: DrawingStyle) -> None: ...
    def add_library_source(self, source: LibrarySource) -> None: ...
    def add_inspector(self, inspector: Inspector) -> None: ...


class Plugin(Protocol):
    """The object that an ``ariwire.plugins`` entry point refers to."""

    @property
    def name(self) -> str: ...

    @property
    def requires_api(self) -> str:
        """Supported API versions, for example ``">=0.1,<0.2"``."""

    def register(self, registry: Registry) -> None: ...
