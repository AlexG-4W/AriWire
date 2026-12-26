"""Atomic writing of files."""

import os
from pathlib import Path
from uuid import uuid4

from ariwire.core.base import DataError


def replace_file(path: Path, data: bytes) -> None:
    """Write a file atomically; an existing file is kept until the new one is complete."""
    if not path.parent.is_dir():
        raise DataError(f"{path.parent}: there is no such folder")
    # A short name, because Windows limits paths to 259 characters unless long paths are enabled.
    temporary = path.parent / f"~{uuid4().hex[:6]}"
    try:
        stream = temporary.open("xb")
    except PermissionError as exc:
        raise DataError(f"{path.parent}: there is no right to write into this folder") from exc
    with stream:
        try:
            stream.write(data)
            # Without fsync Windows may write the new name before the data, and a power failure in
            # between would leave an empty file.
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temporary.replace(path)  # fails on Windows while another program holds the file
        except PermissionError as exc:
            raise DataError(
                f"{path.name}: open in another program or read-only; "
                "close it or choose another name"
            ) from exc
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)
