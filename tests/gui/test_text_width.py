"""Compares the width table of the layout with the real Arial, read from its file by Qt."""

import os
from pathlib import Path

import pytest
from PySide6.QtGui import QRawFont
from pytestqt.qtbot import QtBot

from ariwire.core.fonts import fit, one_line, text_width

FONTS = Path(os.environ.get("WINDIR", "")) / "Fonts"
LETTERS = {
    "latin": "".join(map(chr, [*range(0x20, 0x7F), *range(0xC0, 0x180)])),
    "cyrillic": "".join(map(chr, range(0x400, 0x460))) + "Ґґ",
    "hebrew": "".join(map(chr, range(0x5D0, 0x5EB))) + "₪",
    "signs": "№–—«»°±²³µ×Ω·…",
}


# Arial is a part of Windows, where CI runs as well.
@pytest.mark.skipif(not (FONTS / "arial.ttf").exists(), reason="Arial is not installed")
@pytest.mark.parametrize("alphabet", LETTERS)
@pytest.mark.usefixtures("qtbot")
def test_expected_width_fits_plain_and_bold_letters(alphabet: str) -> None:
    fonts = [QRawFont(str(FONTS / file), 1000) for file in ("arial.ttf", "arialbd.ttf")]
    for letter in LETTERS[alphabet]:
        real = max(
            font.advancesForGlyphIndexes(font.glyphIndexesForString(letter))[0].x()
            for font in fonts
        )
        assert real <= text_width(letter, 1000) < real + 26, letter


def test_text_with_unknown_letters_has_a_width(qtbot: QtBot) -> None:
    assert text_width("漢", 10) == 10
    assert text_width("שָׁ", 10) == text_width("ש", 10)


def test_long_text_is_cut_to_the_width() -> None:
    assert fit("short", 2.5, 40) == "short"
    cut = fit("Очень длинное название сигнала", 2.5, 20)
    assert cut.startswith("Очень")
    assert cut.endswith("…")
    assert text_width(cut, 2.5) <= 20


def test_line_breaks_become_spaces() -> None:
    assert one_line("a\r\nb\x00c") == "a b c"
