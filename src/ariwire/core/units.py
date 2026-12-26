"""Conversion of units; no other module converts them."""

import math
import re
from dataclasses import dataclass
from decimal import Decimal

from ariwire.core.base import DataError

_AWG_36_DIAMETER_MM = 0.127
_AWG_RATIO = 92.0
_AWG_STEPS = 39.0


# Millimetres per unit; the keys are the display names.
MM_PER_UNIT = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8}
_UNIT_WORDS = MM_PER_UNIT | {"мм": 1.0, "см": 10.0, "м": 1000.0, '"': 25.4, "'": 304.8}
MOST_DIGITS = 9
_LARGEST = 1e300
_NUMBER = re.compile(r"(\d+(?:[.,]\d*)?|[.,]\d+)\s*(.*)")
_AWG_SIZE = r"([1-4]/0|0{2,4}|\d{1,2})"
_AWG = re.compile(rf"(?:awg\s*{_AWG_SIZE}|{_AWG_SIZE}\s*awg)", re.IGNORECASE)
_AREA_WORDS = {"", "mm2", "mm²", "мм2", "мм²"}


def countable(value: float) -> float:
    """Return the value; raise DataError if it is too large for sums and nanometres."""
    if value > _LARGEST:
        raise DataError("the number is too large")
    return value


def parse_awg(text: str) -> int | None:
    """Parse ``AWG 20``; ``2/0 AWG`` and ``00 AWG`` give -1. None if the text is not an AWG size."""
    found = _AWG.fullmatch(text.strip())
    if found is None:
        return None
    size = found[1] or found[2]
    if size.endswith("/0"):
        return 1 - int(size[0])
    return int(size) or 1 - len(size)


def awg_to_mm2(awg: int) -> float:
    """Return the cross-section of a solid AWG wire (ASTM B258 formula)."""
    diameter = _AWG_36_DIAMETER_MM * math.pow(_AWG_RATIO, (36 - awg) / _AWG_STEPS)
    return math.pi / 4 * diameter**2


def mm2_to_awg(area_mm2: float) -> int:
    """Return the AWG size closest to a cross-section."""
    diameter = math.sqrt(4 * area_mm2 / math.pi)
    return round(36 - _AWG_STEPS * math.log(diameter / _AWG_36_DIAMETER_MM, _AWG_RATIO))


def number_text(value: float | None) -> str:
    """Return a number without a trailing ``.0``; an empty string for None."""
    if value is None:
        return ""
    if value == int(value):
        return str(int(value))
    text = repr(value)
    return format(Decimal(text), "f") if "e" in text else text


def parse_length(text: str) -> float | None:
    """Parse a length such as ``300``, ``30 cm`` or ``12 in`` to mm; an empty text returns None."""
    return _positive(_millimetres(text)) if text.strip() else None


def parse_extra(text: str) -> float:
    """Parse an extra length; an empty text is 0."""
    return _millimetres(text) if text.strip() else 0.0


def _millimetres(text: str) -> float:
    value, unit = _split(text)
    if (unit or "mm").lower() not in _UNIT_WORDS:
        known = ", ".join(MM_PER_UNIT)
        raise DataError(f"unknown unit of length {unit} (use {known})")
    return round(countable(value * _UNIT_WORDS[(unit or "mm").lower()]), 6)


@dataclass(frozen=True, slots=True)
class LengthUnit:
    """Unit in which lengths are displayed and entered; the model uses millimetres only."""

    name: str = "mm"

    def text(self, mm: float | None) -> str:
        """Return a length without the unit, with enough digits to restore the value."""
        if mm is None:
            return ""
        size = MM_PER_UNIT[self.name]
        texts = (number_text(round(mm / size, digits)) for digits in range(MOST_DIGITS))
        return next(
            (text for text in texts if round(float(text) * size, 3) == round(mm, 3)),
            number_text(mm / size),
        )

    def parse(self, text: str) -> float | None:
        """Parse a length; a number without a unit is in this unit."""
        length = parse_length(self._with_unit(text))
        return None if length is None else round(length, 3) or length

    def parse_extra(self, text: str) -> float:
        """Parse an extra length, which may be 0."""
        return round(parse_extra(self._with_unit(text)), 3)

    def _with_unit(self, text: str) -> str:
        text = text.strip()
        return f"{text} {self.name}" if re.fullmatch(r"[\d.,]+", text) else text


def parse_area(text: str) -> float | None:
    """Parse a cross-section such as ``0.5`` or ``AWG 20`` to mm²; an empty text returns None."""
    if not text.strip():
        return None
    if (awg := parse_awg(text)) is not None:
        return round(awg_to_mm2(awg), 3)
    value, unit = _split(text)
    if unit.lower() not in _AREA_WORDS:
        raise DataError(f"unknown unit of cross-section {unit} (use mm² or AWG)")
    return _positive(value)


def _split(text: str) -> tuple[float, str]:
    found = _NUMBER.fullmatch(text.strip())
    if not found:
        raise DataError(f"{text.strip()} is not a positive number")
    return float(found[1].replace(",", ".")), found[2]


def _positive(value: float) -> float:
    if not value > 0 or not math.isfinite(value):
        raise DataError("the value must be greater than zero")
    return value
