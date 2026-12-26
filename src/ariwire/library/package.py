"""Reading of a parts library from a folder or a ZIP file.

Libraries may come from third parties, so their content is untrusted: ZIP files are read in memory
and never unpacked, sizes are limited, YAML cannot create objects or use aliases, and image paths
must stay inside the library.
"""

import tomllib
from collections import Counter
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Annotated, Any

from pydantic import Field

from ariwire.core.archive import is_too_large, open_archive, unpack
from ariwire.core.base import DataError, StrictModel
from ariwire.core.parts import (
    CableType,
    ConnectorType,
    LibraryConnector,
    LibraryManifest,
    PartsLibrary,
)
from ariwire.core.picture import Picture
from ariwire.core.safe_yaml import decode_text, load_yaml
from ariwire.library.pictures import read_picture

FORMAT_VERSION = 1
MANIFEST = "library.toml"
PART_SUFFIXES = {".yaml", ".yml"}

FileReaders = dict[str, Callable[[], bytes]]


class _Format(StrictModel):
    """The only field of ``library.toml`` that must be readable in every format version."""

    format_version: Annotated[int, Field(ge=1)] = 1


def read_library(path: Path) -> PartsLibrary:
    """Read a library folder or ZIP file; raises DataError if its content is invalid."""
    if path.is_dir():
        # rglob is not used, because it silently skips folders without access.
        files = {
            (folder / name).relative_to(path).as_posix(): folder / name
            for folder, _, names in path.walk(on_error=_stop)
            for name in names
        }
        _check_size(path.name, (item.stat().st_size for item in files.values()))
        contents: FileReaders = {name: item.read_bytes for name, item in files.items()}
        return _parse(path.name, _without_top_folder(contents))
    with open_archive(path) as archive:
        entries = [entry for entry in archive.infolist() if not entry.is_dir()]
        _check_size(path.name, (entry.file_size for entry in entries))
        readers: FileReaders = {
            entry.filename: partial(unpack, path.name, archive, entry) for entry in entries
        }
        return _parse(path.name, _without_top_folder(readers))


def _stop(error: OSError) -> None:
    raise error


def _without_top_folder(files: FileReaders) -> FileReaders:
    """Remove a single top-level folder, which Windows Explorer adds when packing a folder."""
    folders = {name.partition("/")[0] for name in files}
    if MANIFEST in files or len(folders) != 1:
        return files
    return {name.partition("/")[2]: read for name, read in files.items()}


def _check_size(source: str, sizes: Iterable[int]) -> None:
    if is_too_large(sizes):
        raise DataError(f"{source}: the library is too large")


def _parse(source: str, files: FileReaders) -> PartsLibrary:
    if MANIFEST not in files:
        raise DataError(f"{source}: no {MANIFEST}")
    text = _text(source, MANIFEST, files)
    manifest_data = _toml(text, f"{source}/{MANIFEST}")
    # Checked first, because a newer library may contain unknown fields.
    _check_version(source, _version(manifest_data, f"{source}/{MANIFEST}"))
    manifest = LibraryManifest.from_plain(manifest_data, f"{source}/{MANIFEST}")
    connectors = []
    images = {}
    pictures: dict[str, Picture | None] = {}
    warnings: list[str] = []
    for connector in _parts(source, "connectors", LibraryConnector, files):
        picture = None
        if connector.image is not None:
            if connector.image not in pictures:  # several types may share an image
                images[connector.image] = data = _image(source, connector.image, files)
                found, problems = _picture(data, f"{source}/{connector.image}")
                pictures[connector.image] = found
                warnings += problems
            picture = pictures[connector.image]
        connectors.append(ConnectorType(**dict(connector), picture=picture))
    cables = _parts(source, "cables", CableType, files)
    return PartsLibrary(manifest, tuple(connectors), tuple(cables), images, tuple(warnings))


def refuse_newer(folder: Path) -> None:
    """Raise DataError if a folder contains a library in a newer format.

    Writing to it would drop unknown fields. A damaged library is accepted, because writing to it
    may be the way to repair it.
    """
    path = folder / MANIFEST
    if not path.is_file():
        return
    try:
        version = _version(_toml(decode_text(path.read_bytes(), MANIFEST), MANIFEST), MANIFEST)
    except DataError:
        return
    _check_version(folder.name, version)


def _toml(text: str, source: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except (ValueError, RecursionError) as exc:  # invalid TOML, long numbers, deep nesting
        raise DataError(f"{source}: {exc}") from exc


def _version(manifest: dict[str, Any], source: str) -> int:
    """Return the format version without validating the other fields."""
    known = {name: value for name, value in manifest.items() if name in _Format.model_fields}
    return _Format.from_plain(known, source).format_version


def _check_version(source: str, version: int) -> None:
    if version > FORMAT_VERSION:
        raise DataError(
            f"{source}: made for a newer AriWire (library format {version}, "
            f"this version reads up to {FORMAT_VERSION})"
        )


def _picture(data: bytes, source: str) -> tuple[Picture | None, list[str]]:
    """Convert an image; a connector remains usable without its picture."""
    try:
        picture, issues = read_picture(data, source)
    except DataError as exc:
        return None, [str(exc)]
    return picture, [issue.message for issue in issues]


def _parts[T: (LibraryConnector, CableType)](
    source: str, folder: str, model: type[T], files: FileReaders
) -> list[T]:
    names = [name for name in files if _is_part(PurePosixPath(name), folder)]
    parts = []
    for name in sorted(names):
        data = load_yaml(_text(source, name, files), f"{source}/{name}")
        part = model.from_plain(data, f"{source}/{name}")
        _check_numbers(part, f"{source}/{name}")
        parts.append(part)
    return parts


def _check_numbers(part: LibraryConnector | CableType, where: str) -> None:
    if isinstance(part, LibraryConnector):
        kind, numbers = "pin", [pin.number for pin in part.pins]
    else:
        kind, numbers = "core", [core.id for core in part.cores]
    for number, count in Counter(numbers).items():
        if count > 1:
            raise DataError(f"{where}: {kind} {number} is defined more than once")


def _is_part(path: PurePosixPath, folder: str) -> bool:
    # File names are case-insensitive on Windows, so they are treated the same way here.
    return str(path.parent).lower() == folder and path.suffix.lower() in PART_SUFFIXES


def _text(source: str, name: str, files: FileReaders) -> str:
    return decode_text(files[name](), f"{source}/{name}")


def _image(source: str, name: str, files: FileReaders) -> bytes:
    if name not in files:  # also rejects absolute paths and "..", which are never in the list
        raise DataError(f"{source}: image {name} is not in the library")
    return files[name]()
