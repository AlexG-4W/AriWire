"""Tells which colour is seen at which corner of an image."""

import io
from typing import Any

from PIL import Image as Pixels

from ariwire.core.drawing import Image
from ariwire.core.picture import Picture, PictureImage, drawn

NAMES: dict[Any, str] = {
    (200, 30, 30): "R",
    (30, 160, 60): "G",
    (30, 60, 200): "B",
    (255, 255, 255): "W",
}  # the colours of tools.make_test_stencil.png


def corner_colors(image: PictureImage) -> dict[tuple[float, float], str]:
    """Return the colour at every corner of an image as placed in its picture."""
    [shape] = drawn(Picture(width=1, height=1, shapes=(image,)), 0, 0, 1)
    assert isinstance(shape, Image)
    pixels = Pixels.open(io.BytesIO(shape.data)).convert("RGB")
    right, bottom = pixels.width - 1, pixels.height - 1
    places = ((0, 0), (right, 0), (right, bottom), (0, bottom))
    return {
        (round(x, 3) + 0.0, round(y, 3) + 0.0): _name(pixels.getpixel(place))
        for (x, y), place in zip(shape.corners(), places, strict=True)
    }


def _name(color: Any) -> str:
    near = {
        name for known, name in NAMES.items()
        if all(abs(one - two) < 25 for one, two in zip(known, color, strict=True))
    }  # fmt: skip
    [found] = near
    return found
