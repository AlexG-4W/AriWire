"""Access to untrusted ZIP files, in memory only."""

import zipfile
from collections.abc import Iterable
from pathlib import Path

from ariwire.core.base import DataError

MAX_FILES = 10_000
MAX_TOTAL_BYTES = 200 * 1024 * 1024
ENCRYPTED = 1  # bit 0 of the general purpose flags


def open_archive(path: Path) -> zipfile.ZipFile:
    """Open a ZIP file; the caller closes it."""
    try:
        return zipfile.ZipFile(path)
    except OSError:
        raise
    except Exception as exc:  # zipfile has no common base class for its errors
        raise DataError(f"{path.name}: not a ZIP file or a damaged one") from exc


def unpack(source: str, archive: zipfile.ZipFile, entry: zipfile.ZipInfo) -> bytes:
    """Return the content of one entry; it never exceeds the size stated in the archive."""
    if entry.flag_bits & ENCRYPTED:
        raise DataError(f"{source}: ZIP files with a password are not supported")
    try:
        return archive.read(entry)
    except Exception as exc:  # every compression method raises its own errors
        raise DataError(f"{source}/{entry.filename}: cannot be unpacked: {exc}") from exc


def is_too_large(sizes: Iterable[int]) -> bool:
    """Return True if the number of files or their total size exceeds the limits."""
    found = list(sizes)
    return len(found) > MAX_FILES or sum(found) > MAX_TOTAL_BYTES
