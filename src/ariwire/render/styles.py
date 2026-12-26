"""Dimensions in millimetres and colours used by the layout."""

from ariwire.core.colors import WIRE_COLORS, split_code

ROW = 6.0
PADDING = 2.0
MARGIN = 10.0
BLOCK_GAP = 10.0
LANE = 4.0
TITLE_SIZE = 5.0
TEXT_SIZE = 2.5

# Average character width relative to the text size. A fixed value instead of font metrics makes the
# drawing identical on every computer, on which the golden tests rely.
CHAR_WIDTH = 0.62

HEADER_FILL = "#e8edf2"
WIRE_WIDTH = 0.7
WIRE_OUTLINE = 1.0
STRIPE_DASH = (2.0, 2.0)
LABEL_LIFT = 1.0
MIN_CROSSING = 20.0
CROSSING_SLOPE = 0.6
UNKNOWN_COLOR = "#9e9e9e"


def text_width(text: str, size: float = TEXT_SIZE) -> float:
    """Estimate the width of a line of text."""
    return len(text) * size * CHAR_WIDTH


def wire_colors(code: str) -> tuple[str, str | None]:
    """Return base and stripe colour of a code: ``BN`` is plain, ``GNYE`` is green with yellow."""
    base, stripe = split_code(code)
    return WIRE_COLORS.get(base, UNKNOWN_COLOR), WIRE_COLORS.get(stripe)
