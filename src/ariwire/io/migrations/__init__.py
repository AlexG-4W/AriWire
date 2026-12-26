"""Migrations of old project files, one step per schema version.

To change the schema, raise SCHEMA_VERSION, add ``v1_to_v2.py`` with a function that takes and
returns the raw dictionary, and register it here under the old version.
"""

from collections.abc import Callable, Mapping
from typing import Any

from ariwire.core.base import DataError
from ariwire.io.migrations import v1_to_v2

RawProject = dict[str, Any]
Migration = Callable[[RawProject], RawProject]

MIGRATIONS: Mapping[int, Migration] = {1: v1_to_v2.upgrade}


def migrate(
    data: RawProject, target: int, migrations: Mapping[int, Migration] = MIGRATIONS
) -> RawProject:
    """Apply every step from the version in ``data`` up to ``target``."""
    for version in range(data["schema_version"], target):
        step = migrations[version]  # a missing step is a programming error, not a file error
        try:
            data = {**step(data), "schema_version": version + 1}
        # Old files are not validated yet, so a step may fail on any content.
        except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError) as exc:
            reason = f"{type(exc).__name__}: {exc}"
            raise DataError(f"cannot be converted from schema {version}: {reason}") from exc
    return data
