"""Reading of connector pictures from all supported image formats."""

import base64
import hashlib

from ariwire.core import raster
from ariwire.core.base import DataError
from ariwire.core.curves import ImageError
from ariwire.core.picture import Picture, PictureImage
from ariwire.core.validation import Issue
from ariwire.library.svg_picture import PIXEL, svg_to_picture

PHOTOS = (".png", ".jpg", ".jpeg")
SUFFIXES = (".svg", *PHOTOS)


KNOWN = 200  # cached images of at most 500 KB each
_known: dict[bytes, bytes] = {}  # SHA-256 of the source file -> prepared image


def _prepared(data: bytes) -> bytes:
    """Prepare an image; cached, because libraries are read again after every change."""
    key = hashlib.sha256(data).digest()
    found = _known.get(key)
    if found is None:
        found = raster.prepared(data)
        if len(_known) >= KNOWN:
            _known.clear()
        _known[key] = found
    return found


def read_picture(data: bytes, source: str) -> tuple[Picture, list[Issue]]:
    """Read an image; the suffix of the file name ``source`` selects the format."""
    name = source.lower()
    if name.endswith(".svg"):
        return svg_to_picture(data, source)
    if not name.endswith(PHOTOS):
        raise DataError(f"{source}: only SVG, PNG and JPEG images are drawn")
    try:
        _, across, down = raster.look(data)  # original size, before it is reduced
        kept = data if raster.is_kept(data) else _prepared(data)
    except ImageError as exc:
        raise DataError(f"{source}: {exc}") from exc
    width, height = round(across * PIXEL, 3), round(down * PIXEL, 3)
    text = base64.b64encode(kept).decode()
    photo = PictureImage(x=0, y=0, width=width, height=height, data=text)
    return Picture(width=width, height=height, shapes=(photo,)), []
