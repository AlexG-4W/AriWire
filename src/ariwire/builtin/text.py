"""Text preparation for formats that place glyphs in visual order: DXF and PDF."""

import re
import unicodedata

from bidi import get_display

# Control characters, surrogates and noncharacters, which cannot be shown in a line of text.
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]")
BREAKS = re.compile(r"\s*[\r\n\t\x0b\x0c\x85\u2028\u2029]+\s*")


def one_line(text: str) -> str:
    """Replace line breaks with a space and other control characters with U+FFFD."""
    return CONTROL.sub("\ufffd", BREAKS.sub(" ", text))


def visual(text: str) -> str:
    """Return the text in visual order, from left to right; Hebrew, for example, is reversed."""
    line = one_line(text)
    return str(get_display(line, base_dir="R" if is_from_right(line) else "L")) if line else line


def is_from_right(text: str) -> bool:
    """Return True for a right-to-left line; the first strong character decides, as in Qt."""
    kinds = (unicodedata.bidirectional(letter) for letter in text)
    return next((kind for kind in kinds if kind in {"L", "R", "AL"}), "L") != "L"
