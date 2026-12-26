"""Raster images in the form stored in a project: PNG or JPEG, limited in size, no metadata.

Photos may contain GPS coordinates, and stencils may contain images of 5000 pixels. An untrusted
image is therefore converted once, when it is added. Images in a project are only checked, which is
fast and does not need Pillow (docs/adr/0016-pillow.md).
"""

import io
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from ariwire.core.curves import Budget, ImageError
from ariwire.core.image_file import DEPTH, UPRIGHT, ImageFile, has_exact_pixels, is_harmless_png
from ariwire.core.image_file import read as read_file

if TYPE_CHECKING:
    from PIL.Image import Image

SIDE = 1200  # pixels; 600 dpi for a picture that is 50 mm wide on the drawing
MOST_BYTES = 500_000
MOST_GIVEN_BYTES = 40_000_000  # of a source file
MOST_GIVEN_PIXELS = 60_000_000
MOST_WORK = 2 * MOST_GIVEN_PIXELS
# For all images of a file, about five seconds.
MOST_WORK_TOGETHER = 250_000_000
Part = tuple[float, float, float, float]  # left, top, right, bottom; the whole image is 0, 0, 1, 1
Edges = tuple[float, float, float, float]  # left, top, right, bottom in any unit
WHOLE: Part = (0.0, 0.0, 1.0, 1.0)
QUALITY = 90
SMALLER = 0.8
NEARLY = 0.002  # relative to the size; smaller crops are rounding errors
FINE = 600  # pixels; from this size on a crop may be rounded to whole pixels
ON_AN_EDGE = 0.05  # of a pixel
SAME_COLOUR = 3  # of 255


def budget_of_a_file() -> Budget:
    """Return the work limit for all images of one untrusted file."""
    return Budget(MOST_WORK_TOGETHER, "the images in the file are too large")


def look(data: bytes) -> tuple[str, int, int]:
    """Return ``png``, ``jpeg`` or ``bmp``, and width and height after orientation."""
    file = read_file(data)
    return (file.kind, *file.size)


def is_kept(data: bytes) -> bool:
    """Return True if an image can be stored in a project unchanged."""
    if len(data) > MOST_BYTES:
        return False
    try:
        file = read_file(data)
    except ImageError:
        return False
    is_plain = is_harmless_png(data) if file.kind == "png" else file.plain == data
    return is_plain and file.is_usual and max(file.width, file.height) <= SIDE


def seen_part(image: Edges, field: Edges) -> Part | None:
    """Return the part of an image inside a rectangle, or None if there is none."""
    left, top, right, bottom = image
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return None
    part = (
        max(0.0, (field[0] - left) / width),
        max(0.0, (field[1] - top) / height),
        min(1.0, (field[2] - left) / width),
        min(1.0, (field[3] - top) / height),
    )
    if part[0] >= part[2] or part[1] >= part[3]:
        return None
    is_whole = all(abs(one - two) < NEARLY for one, two in zip(part, WHOLE, strict=True))
    return WHOLE if is_whole else part


def prepared(
    data: bytes, part: Part = WHOLE, *, is_mirrored: bool = False, budget: Budget | None = None
) -> bytes:
    """Convert an image to the form stored in a project; ImageError states why this fails.

    ``part`` is the visible part. An image that already meets the limits is not compressed again.
    """
    if len(data) > MOST_GIVEN_BYTES:
        raise ImageError("the image is too large")
    file = read_file(data)
    if file.width * file.height > MOST_GIVEN_PIXELS or file.work > MOST_WORK:
        raise ImageError("the image is too large")
    if budget is not None:
        budget.spend(file.work)
    with _guarded():
        return _prepared(file, part, is_mirrored=is_mirrored)


def decoded(data: bytes) -> "Image":
    """Return the decoded image; raises ImageError if it is damaged."""
    with _guarded():
        return _decoded(read_file(data))


@contextmanager
def _guarded() -> Iterator[None]:
    """Convert all errors of Pillow to ImageError and suppress its warnings."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            yield
        except ImageError:
            raise
        except Exception as exc:  # every format raises its own errors
            raise ImageError("the image is damaged") from exc


def _decoded(file: ImageFile, most: float = 0.0) -> "Image":
    """Decode a file; a larger JPEG may be reduced in size, but not below ``most`` pixels."""
    from PIL import Image  # noqa: PLC0415 (Pillow is only needed for images)

    image: Image.Image = Image.open(io.BytesIO(file.plain), formats=(file.kind.upper(),))
    if most and most < max(image.size):  # decoding at 1/2, 1/4 or 1/8 is much faster
        scale = most / max(image.size)
        image.draft(None, (round(image.width * scale), round(image.height * scale)))
    image.load()
    level = image.info.get("transparency")
    if file.kind == "png" and file.depth != DEPTH and image.mode != "P" and level is not None:
        # The transparent colour is given in the bit depth of the file, not in 8 bits.
        is_one = isinstance(level, int)
        levels = [_in_8_bits(value, file.depth) for value in ((level,) if is_one else level)]
        if image.mode != "1":
            image.info["transparency"] = levels[0] if is_one else tuple(levels)
    if image.mode.startswith("I"):  # 16-bit greyscale
        info = image.info
        image = image.convert("I").point(lambda value: value * (1 / 257) + 0.5).convert("L")
        image.info = info
    return image


def _in_8_bits(level: int, depth: int) -> int:
    """Convert a PNG sample to 8 bits in the same way as Pillow converts the pixels."""
    if depth < DEPTH:
        return level * 255 // ((1 << depth) - 1)
    return int(level * (1 / 257) + 0.5)


def _prepared(file: ImageFile, part: Part, *, is_mirrored: bool) -> bytes:
    is_photo = file.kind == "jpeg"
    is_untouched = part == WHOLE and not is_mirrored and file.orientation == UPRIGHT
    if is_untouched and is_kept(file.plain) and (is_photo or has_exact_pixels(file)):
        image = _decoded(file)  # raises ImageError if the image is damaged
        if not file.profile or _in_srgb(image, file.profile) is image:
            return file.plain
    seen = max(
        (part[2] - part[0]) * file.size[0],
        (part[3] - part[1]) * file.size[1],
    )
    longest = SIDE / seen * max(file.size) if is_photo and seen > SIDE else 0.0
    image = _upright(_decoded(file, longest), file.orientation)
    image = _changed(image, part, is_mirrored=is_mirrored)
    if max(image.size) > SIDE:
        image = _resized(image, SIDE / max(image.size))
    if file.profile:
        image = _in_srgb(image, file.profile)
    return _saved(image, is_photo=is_photo)


def _upright(image: "Image", orientation: int) -> "Image":
    """Apply the EXIF orientation."""
    from PIL.Image import Transpose  # noqa: PLC0415 (Pillow is only needed for images)

    turns = {
        2: Transpose.FLIP_LEFT_RIGHT,
        3: Transpose.ROTATE_180,
        4: Transpose.FLIP_TOP_BOTTOM,
        5: Transpose.TRANSPOSE,
        6: Transpose.ROTATE_270,
        7: Transpose.TRANSVERSE,
        8: Transpose.ROTATE_90,
    }
    return image.transpose(turns[orientation]) if orientation in turns else image


def _changed(image: "Image", part: Part, *, is_mirrored: bool) -> "Image":
    """Crop and mirror an image and convert its colour mode."""
    from PIL.Image import Transpose  # noqa: PLC0415 (Pillow is only needed for images)

    if part != WHOLE:
        image = _cut(image, part)
    if is_mirrored:
        image = image.transpose(Transpose.FLIP_LEFT_RIGHT)
    has_alpha = image.mode in {"LA", "PA", "RGBA", "RGBa"} or "transparency" in image.info
    if has_alpha:
        image = image.convert("RGBA")
        lowest, _ = image.getchannel("A").getextrema()
        has_alpha = lowest != 255  # noqa: PLR2004 (fully opaque)
    if not has_alpha and image.mode not in {"L", "P", "CMYK"}:
        image = image.convert("L" if image.mode == "1" else "RGB")
    return image


def _cut(image: "Image", part: Part) -> "Image":
    """Crop an image, resampling it if an edge lies between large pixels."""
    from PIL.Image import Resampling  # noqa: PLC0415 (Pillow is only needed for images)

    left, top, right, bottom = (min(1.0, max(0.0, edge)) for edge in part)
    info = image.info
    times = []
    for pixels, edges in ((image.width, (left, right)), (image.height, (top, bottom))):
        is_between = any(abs(edge * pixels - round(edge * pixels)) > ON_AN_EDGE for edge in edges)
        times.append(-(-FINE // pixels) if is_between and pixels < FINE else 1)
    if times != [1, 1]:
        size = (image.width * times[0], image.height * times[1])
        image = image.resize(size, Resampling.NEAREST)
        image.info = info
    box = (
        round(left * image.width),
        round(top * image.height),
        round(right * image.width),
        round(bottom * image.height),
    )
    if box[0] >= box[2] or box[1] >= box[3]:
        raise ImageError("nothing is left of the image")
    return image.crop(box)


def _in_srgb(image: "Image", profile: bytes) -> "Image":
    """Return an image converted from its ICC profile to sRGB, or unchanged if there is no
    difference.
    """
    from PIL import Image, ImageCms  # noqa: PLC0415 (Pillow is only needed for images)

    if image.mode in {"P", "PA", "LA"}:
        has_alpha = image.mode != "P" or "transparency" in image.info
        plain = image.convert("RGBA" if has_alpha else "RGB")
    else:
        plain = image
    mode = "RGBA" if plain.mode == "RGBA" else "RGB"
    try:
        given = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        usual = ImageCms.createProfile("sRGB")
        if plain.mode != "CMYK":
            steps = range(0, 256, 51)
            some = Image.new("RGB", (len(steps) ** 2, len(steps)))
            some.putdata([(red, green, blue) for red in steps for green in steps for blue in steps])
            some = some.convert("L") if plain.mode == "L" else some
            seen = ImageCms.profileToProfile(some, given, usual, outputMode="RGB")
            if seen is None or _is_near(some.convert("RGB"), seen):
                return image
        found = ImageCms.profileToProfile(plain, given, usual, outputMode=mode)
    except (ImageCms.PyCMSError, OSError, TypeError, ValueError):
        return image  # invalid profile, or one for a different colour mode
    return image if found is None else found


def _is_near(one: "Image", two: "Image") -> bool:
    from PIL import ImageChops  # noqa: PLC0415 (Pillow is only needed for images)

    apart = ImageChops.difference(one, two).convert("RGB").tobytes()
    return max(apart, default=0) <= SAME_COLOUR  # fmt: skip


def _saved(image: "Image", *, is_photo: bool) -> bytes:
    """Return a file within the size limit: PNG, or JPEG for photos and large images."""
    if image.mode == "CMYK":
        image = image.convert("RGB")
    while True:
        image.info = {}  # otherwise Pillow writes some of the metadata again
        if image.mode == "RGBA" or not is_photo:
            found = _written(image, "PNG", optimize=True)
            if len(found) <= MOST_BYTES:
                return found
        if image.mode != "RGBA":  # JPEG has no transparency
            colours = image if image.mode == "L" else image.convert("RGB")
            found = _written(colours, "JPEG", quality=QUALITY)
            if len(found) <= MOST_BYTES:
                return found
        image = _resized(image, SMALLER)


def _resized(image: "Image", scale: float) -> "Image":
    from PIL.Image import Resampling  # noqa: PLC0415 (Pillow is only needed for images)

    if image.mode == "P":  # interpolated colours are not in the palette
        image = image.convert("RGB")
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Resampling.LANCZOS)


def _written(image: "Image", kind: str, **options: int) -> bytes:
    stream = io.BytesIO()
    image.save(stream, kind, **options)
    return stream.getvalue()
