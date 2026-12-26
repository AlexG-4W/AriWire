"""Registry of the extensions provided by plugins."""

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ariwire.core.base import DataError
from ariwire.plugins.api import (
    DrawingExporter,
    DrawingStyle,
    Exporter,
    Extension,
    FileExtension,
    Importer,
    Inspector,
    LibrarySource,
    Validator,
)


class PluginError(Exception):
    """A plugin cannot be used."""


class PluginRegistry:
    """The implementation of ``ariwire.plugins.api.Registry``.

    ``plugin`` is the name of the plugin that fills this registry, for error messages.
    """

    def __init__(self, plugin: str = "") -> None:
        self._plugin = plugin
        self._owners: dict[int, str] = {}
        self.importers: dict[str, Importer] = {}
        self.exporters: dict[str, Exporter] = {}
        self.drawing_exporters: dict[str, DrawingExporter] = {}
        self.validators: dict[str, Validator] = {}
        self.styles: dict[str, DrawingStyle] = {}
        self.library_sources: dict[str, LibrarySource] = {}
        self.inspectors: dict[str, Inspector] = {}

    def add_importer(self, importer: Importer) -> None:
        """Register an importer."""
        _add_for_files(self.importers, importer)

    def add_exporter(self, exporter: Exporter) -> None:
        """Register an exporter of harness data."""
        _add_for_files(self.exporters, exporter)

    def add_drawing_exporter(self, exporter: DrawingExporter) -> None:
        """Register an exporter of finished drawings."""
        _add_for_files(self.drawing_exporters, exporter)

    def add_validator(self, validator: Validator) -> None:
        """Register additional checks."""
        _add(self.validators, validator)

    def add_style(self, style: DrawingStyle) -> None:
        """Register a drawing style."""
        _add(self.styles, style)

    def add_library_source(self, source: LibrarySource) -> None:
        """Register a reader for foreign parts libraries."""
        _add_for_files(self.library_sources, source)

    def add_inspector(self, inspector: Inspector) -> None:
        """Register an inspector for foreign files."""
        _add_for_files(self.inspectors, inspector)

    def kinds(self) -> dict[str, dict[str, Any]]:
        """Return the extensions by kind and id."""
        return {name: items for name, items in vars(self).items() if not name.startswith("_")}

    def plugin_of(self, extension: Extension) -> str:
        """Return the name of the plugin that registered an extension."""
        return self._owners.get(id(extension)) or extension.title

    def shared_suffixes(self) -> list[str]:
        """Report file suffixes that several extensions support; the first one is used."""
        problems = []
        for items in (
            self.importers,
            self.drawing_exporters,
            self.library_sources,
            self.inspectors,
        ):
            users: dict[str, list[str]] = {}
            for extension in items.values():
                for suffix in extension.suffixes:
                    users.setdefault(suffix, []).append(extension.id)
            problems += [
                f"several plugins are for {suffix} files ({', '.join(names)}), {names[0]} is used"
                for suffix, names in users.items()
                if len(names) > 1
            ]
        return problems

    def merge(self, other: "PluginRegistry") -> None:
        """Take over all extensions of another registry, or none if an id is already used."""
        mine = self.kinds()
        for kind, theirs in other.kinds().items():
            for taken in mine[kind].keys() & theirs.keys():
                raise PluginError(f"id {taken!r} is already used by another plugin")
        for kind, theirs in other.kinds().items():
            mine[kind].update(theirs)
            self._owners.update((id(item), other._plugin) for item in theirs.values())


def _add[T: Extension](target: dict[str, T], item: T) -> None:
    """Add an extension; an invalid one raises PluginError and is not added."""
    for field in ("id", "title"):
        if not isinstance(getattr(item, field, None), str):
            raise PluginError(f"an extension has no {field}")
    if item.id in target:
        raise PluginError(f"id {item.id!r} is already used by another plugin")
    target[item.id] = item


def _add_for_files[T: FileExtension](target: dict[str, T], item: T) -> None:
    suffixes = getattr(item, "suffixes", None)
    if not isinstance(suffixes, tuple | list) or not all(
        isinstance(suffix, str) and suffix.startswith(".") and suffix == suffix.lower()
        for suffix in suffixes
    ):
        name = getattr(item, "id", None)
        raise PluginError(f"id {name!r} has wrong suffixes, expected for example ('.csv',)")
    _add(target, item)


def for_suffix[T: FileExtension](items: Iterable[T], path: Path, action: str) -> T:
    """Return the extension for the suffix of a file; DataError lists the supported ones."""
    candidates = list(items)
    suffix = path.suffix.lower()
    for item in candidates:
        if suffix in item.suffixes:
            return item
    known = ", ".join(sorted(suffix for item in candidates for suffix in item.suffixes))
    raise DataError(f"{path.name}: no plugin to {action} this file (available: {known or 'none'})")
