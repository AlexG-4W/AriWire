"""The ``.ariwire`` project file: JSON with a format name and a schema version."""

import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field

from ariwire.core.base import DataError, StrictModel
from ariwire.core.model import Harness
from ariwire.io.files import replace_file
from ariwire.io.migrations import migrate

SCHEMA_VERSION = 2


class ProjectFile(StrictModel):
    """The complete content of a project file."""

    format: Literal["ariwire"]
    schema_version: Annotated[int, Field(ge=SCHEMA_VERSION, le=SCHEMA_VERSION)]
    harness: Harness


def loads(text: str, source: str = "project") -> Harness:
    """Parse a project, migrating older schema versions."""
    try:
        data: Any = json.loads(text, object_pairs_hook=_without_repeats)
    except json.JSONDecodeError as exc:
        raise DataError(f"{source}: not valid JSON: {exc}") from exc
    except DataError as exc:
        raise DataError(f"{source}: {exc}") from exc
    except RecursionError as exc:
        raise DataError(f"{source}: nested too deeply") from exc
    except ValueError as exc:  # Python refuses to convert more than 4300 digits
        raise DataError(f"{source}: a number is too long") from exc
    if not isinstance(data, dict) or data.get("format") != "ariwire":
        raise DataError(f"{source}: not an AriWire project")
    version = data.get("schema_version")
    if type(version) is not int or version < 1:
        raise DataError(f"{source}: schema_version must be a whole number starting from 1")
    if version > SCHEMA_VERSION:
        raise DataError(
            f"{source}: made by a newer AriWire (schema {version}, "
            f"this version reads up to {SCHEMA_VERSION})"
        )
    try:
        data = migrate(data, SCHEMA_VERSION)
    except DataError as exc:
        raise DataError(f"{source}: {exc}") from exc
    return ProjectFile.from_plain(data, source).harness


def _without_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate keys, because JSON would silently keep only the last value."""
    data = {}
    for key, value in pairs:
        if key in data:
            raise DataError(f'the key "{key}" is repeated')
        data[key] = value
    return data


def dumps(harness: Harness) -> str:
    """Serialize a project; the output is reproducible."""
    data = ProjectFile(format="ariwire", schema_version=SCHEMA_VERSION, harness=harness).model_dump(
        mode="json"
    )
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def load(path: Path) -> Harness:
    """Read a project file."""
    try:
        text = path.read_text(encoding="utf-8-sig")  # Windows editors may add a BOM
    except UnicodeDecodeError as exc:
        raise DataError(f"{path.name}: not UTF-8 text") from exc
    return loads(text, path.name)


def save(harness: Harness, path: Path) -> None:
    """Write a project file atomically; an existing file stays intact on failure."""
    replace_file(path, dumps(harness).encode())
