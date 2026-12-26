"""User settings, stored in ``settings.json`` in the user folder."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from ariwire.core.base import DataError, StrictModel
from ariwire.core.model import ExtraPlace
from ariwire.core.safe_yaml import decode_text
from ariwire.io.files import replace_file

FILE = "settings.json"


class UserSettings(StrictModel):
    """All settings have defaults, so the file may be missing or incomplete."""

    company: str = ""
    logo: str = ""  # path of an SVG image
    author: str = ""  # for new projects
    drawing_language: Literal["window", "en", "ru"] = "window"  # for new projects
    recent: tuple[str, ...] = ()  # project paths, the latest first
    language: Literal["system", "en", "ru"] = "system"  # of the user interface
    theme: Literal["system", "light", "dark"] = "system"
    length_unit: Literal["mm", "cm", "m", "in"] = "mm"  # in the user interface only
    sheet: Literal["A4", "A3", "A2", "A1", "A0"] | None = None  # for new projects
    label_template: str = ""  # for new projects
    extra_place: ExtraPlace = ExtraPlace.CONNECTOR  # for new projects
    project_folder: str = ""
    export_folder: str = ""
    # Settings of the last export, used as defaults for the next one.
    export_format: str = "drawing/pdf"
    export_view: Literal["schematic", "topology"] = "schematic"
    export_tables: tuple[Literal["pinout_table", "connection_table"], ...] = ()


@dataclass(frozen=True, slots=True)
class SettingsFile:
    """Content of the settings file.

    A newer version of AriWire may use the same folder. Its unknown fields and values are kept in
    ``unknown``: they are ignored with a warning and written back unchanged.
    """

    settings: UserSettings = field(default_factory=UserSettings)
    unknown: Mapping[str, Any] = field(default_factory=dict)
    problems: tuple[str, ...] = ()


def read_settings(folder: Path) -> SettingsFile:
    """Read the settings known to this version; DataError if the file is not a JSON object."""
    path = folder / FILE
    if not path.is_file():
        return SettingsFile()
    try:
        data = json.loads(decode_text(path.read_bytes(), FILE))
    except (ValueError, RecursionError) as exc:  # also raised for numbers with thousands of digits
        raise DataError(f"{FILE}: not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        UserSettings.from_plain(data, FILE)  # always raises a DataError with a description
    known, unknown, problems = {}, {}, []
    for name, value in data.items():
        try:
            UserSettings.from_plain({name: value}, FILE)
        except DataError as exc:
            unknown[name] = value
            problems.append(str(exc))
        else:
            known[name] = value
    return SettingsFile(UserSettings.from_plain(known, FILE), unknown, tuple(problems))


def load_settings(folder: Path) -> UserSettings:
    """Return the settings known to this version."""
    return read_settings(folder).settings


def save_settings(
    settings: UserSettings, folder: Path, unknown: Mapping[str, Any] | None = None
) -> None:
    """Write the settings together with the ``unknown`` ones of another version."""
    folder.mkdir(parents=True, exist_ok=True)
    data = {**settings.model_dump(mode="json"), **(unknown or {})}
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    replace_file(folder / FILE, text.encode())
