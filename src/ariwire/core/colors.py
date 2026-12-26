"""Colour codes of conductors according to IEC 60757; the only such list in the program."""

# Code and the colour used on the drawing.
WIRE_COLORS = {
    "BK": "#1a1a1a",
    "BN": "#7b4a1e",
    "RD": "#d32f2f",
    "OG": "#f57c00",
    "YE": "#fdd835",
    "GN": "#2e7d32",
    "BU": "#1565c0",
    "VT": "#7b1fa2",
    "GY": "#8d8d8d",
    "WH": "#ffffff",
    "PK": "#f48fb1",
    "GD": "#b8860b",
    "TQ": "#26c6da",
    "SR": "#c0c0c0",
}
_LENGTH = 2


def split_code(code: str) -> tuple[str, str]:
    """Split a code into base and stripe: ``GNYE`` is GN and YE, ``BN`` has no stripe."""
    code = code.upper()
    return code[:_LENGTH], code[_LENGTH:]


def is_known(code: str) -> bool:
    """Return True if a code is one listed colour or a combination of two."""
    base, stripe = split_code(code)
    return base in WIRE_COLORS and (not stripe or stripe in WIRE_COLORS)


def on_paper(color: str | None, part: float) -> str | None:
    """Blend a colour with white according to its opacity; None if it is fully transparent."""
    if color is None or part <= 0:
        return None
    parts = (int(color[start : start + 2], 16) for start in (1, 3, 5))
    return "#" + "".join(f"{round(255 - (255 - value) * part):02x}" for value in parts)
