"""Lengths and cross-sections as users type them."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ariwire.core.base import DataError
from ariwire.core.units import (
    MM_PER_UNIT,
    LengthUnit,
    number_text,
    parse_area,
    parse_extra,
    parse_length,
)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("", None),
        (" ", None),
        ("300", 300.0),
        ("12,5", 12.5),
        ("30 cm", 300.0),
        ("1.5m", 1500.0),
        ("30 см", 300.0),
        ("2 IN", 50.8),
        ('2"', 50.8),
        (".5", 0.5),
    ],
)
def test_length(text: str, value: float | None) -> None:
    assert parse_length(text) == value


@pytest.mark.parametrize(
    ("text", "value"),
    [("", None), ("0,75", 0.75), ("0.5 mm²", 0.5), ("0.5 мм2", 0.5), ("AWG 20", 0.518)],
)
def test_area(text: str, value: float | None) -> None:
    assert parse_area(text) == value
    assert parse_area("20awg") == 0.518


@pytest.mark.parametrize(
    "text", ["abc", "-3", "0", "1 2", "3 parsec", "1e5", "9" * 305, "9" * 400, "nan"]
)
def test_wrong_length_is_explained(text: str) -> None:
    with pytest.raises(DataError):
        parse_length(text)


def test_wrong_area_is_explained() -> None:
    with pytest.raises(DataError, match="unknown unit of cross-section sq"):
        parse_area("5 sq")


@pytest.mark.parametrize("value", [300.0, 0.1, 1234567.25, 0.518, 1e7])
def test_shown_number_is_read_back(value: float) -> None:
    text = number_text(value)
    assert parse_length(text) == value
    assert "e" not in text
    assert not text.endswith(".0")


def test_unknown_number_is_shown_as_nothing() -> None:
    assert number_text(None) == ""


@pytest.mark.parametrize(
    ("unit", "mm", "text"),
    [("mm", 300.0, "300"), ("cm", 355.0, "35.5"), ("m", 1500.0, "1.5"), ("in", 50.8, "2")],
)
def test_length_in_the_unit_of_the_user(unit: str, mm: float, text: str) -> None:
    assert LengthUnit(unit).text(mm) == text
    assert LengthUnit(unit).parse(text) == mm
    assert LengthUnit(unit).parse("10 cm") == 100, "a written unit wins"
    assert LengthUnit(unit).parse("") is None
    assert LengthUnit(unit).text(None) == ""


@given(st.integers(1, 10**9).map(lambda n: n / 1000), st.sampled_from(sorted(MM_PER_UNIT)))
def test_shown_length_is_read_back(mm: float, unit: str) -> None:
    assert LengthUnit(unit).parse(LengthUnit(unit).text(mm)) == mm


@pytest.mark.parametrize("text", ["", " ", "0", "0,0", "0 cm"])
def test_extra_length_may_be_nothing(text: str) -> None:
    assert parse_extra(text) == 0
    assert LengthUnit("cm").parse_extra(text) == 0


def test_extra_length_has_units_too() -> None:
    assert LengthUnit("cm").parse_extra("2") == 20
    assert parse_extra("2 cm") == 20
    for text in ("-1", "much", "1 parsec"):
        with pytest.raises(DataError):
            parse_extra(text)


@pytest.mark.parametrize(
    ("text", "area"), [("AWG 0", 53.5), ("AWG 00", 67.4), ("2/0 AWG", 67.4), ("4/0 AWG", 107.2)]
)
def test_thick_wires_have_several_zeros(text: str, area: float) -> None:
    assert parse_area(text) == pytest.approx(area, rel=0.01)
