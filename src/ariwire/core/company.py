"""Company data for the title block."""

from dataclasses import dataclass

from ariwire.core.picture import Picture


@dataclass(frozen=True, slots=True)
class Company:
    """Name and logo from the user settings."""

    name: str = ""
    logo: Picture | None = None
