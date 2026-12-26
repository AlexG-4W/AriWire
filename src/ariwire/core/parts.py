"""Catalogue parts: connector and cable types, and the content of a parts library."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, Field

from ariwire.core.base import Identifier, StrictModel
from ariwire.core.picture import Picture, PicturePoint
from ariwire.core.units import countable

PositiveNumber = Annotated[float, Field(gt=0), AfterValidator(countable)]
NotNegativeNumber = Annotated[float, Field(ge=0), AfterValidator(countable)]


class PinRole(StrEnum):
    """Function of a pin, seen from the device that the connector belongs to."""

    IN = "in"
    OUT = "out"
    IO = "io"  # bidirectional: CAN, I2C, USB
    PWR = "pwr"
    GND = "gnd"


class Pin(StrictModel):
    """One pin position of a connector type."""

    number: Identifier
    name: str = ""
    role: PinRole | None = None
    description: str = ""


class LibraryConnector(StrictModel):
    """A connector as stored in a library file; its picture is a separate image file."""

    part_number: Identifier
    manufacturer: str = ""
    description: str = ""
    pins: Annotated[tuple[Pin, ...], Field(min_length=1)]
    image: str | None = None
    points: tuple[PicturePoint, ...] = ()


class ConnectorType(LibraryConnector):
    """A connector from a catalogue with everything that a drawing needs."""

    picture: Picture | None = None


class Core(StrictModel):
    """One conductor inside a cable type."""

    id: Identifier
    color: str = ""
    area_mm2: PositiveNumber | None = None


class CableType(StrictModel):
    """A multi-core cable from a catalogue."""

    part_number: Identifier
    manufacturer: str = ""
    description: str = ""
    shielded: bool = False
    outer_diameter_mm: PositiveNumber | None = None
    cores: Annotated[tuple[Core, ...], Field(min_length=1)]


class AccessoryKind(StrEnum):
    """Kind of an accessory."""

    TERMINAL = "terminal"
    SEAL = "seal"
    BACKSHELL = "backshell"
    CONDUIT = "conduit"
    LABEL = "label"
    TIE = "tie"
    OTHER = "other"


# Parts of a whole connector are crimped on each of its pins that has a wire.
AT_THE_END = (AccessoryKind.TERMINAL, AccessoryKind.SEAL)


class Unit(StrEnum):
    """Unit of a quantity."""

    PIECES = "pcs"
    MILLIMETRES = "mm"


class LibraryManifest(StrictModel):
    """The ``library.toml`` file."""

    id: Identifier
    name: Identifier
    version: Identifier
    format_version: int
    source: str = ""
    license: Identifier


@dataclass(frozen=True, slots=True)
class ForeignLibrary:
    """The result of reading a parts library of another program.

    AriWire converts it to its own library format, including the images; the picture of a connector
    is in its ``picture`` field.
    """

    id: str
    name: str
    connectors: tuple[ConnectorType, ...] = ()
    cables: tuple[CableType, ...] = ()
    version: str = "1"
    source: str = ""
    license: str = "not specified"


@dataclass(frozen=True, slots=True)
class PartsLibrary:
    """A loaded parts library; it contains only data and no executable code."""

    manifest: LibraryManifest
    connectors: tuple[ConnectorType, ...] = ()
    cables: tuple[CableType, ...] = ()
    images: Mapping[str, bytes] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
