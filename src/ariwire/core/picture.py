"""A small vector picture of a connector, seen from the mating side.

It is stored inside the connector type, so a drawing does not need the original image
(docs/adr/0005-parts-inside-project.md). Coordinates are millimetres with the y axis pointing down.
"""

import base64
import math
from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from ariwire.core import raster
from ariwire.core.base import DataError, StrictModel
from ariwire.core.curves import ImageError, Matrix
from ariwire.core.drawing import (
    Arc,
    Circle,
    Image,
    Layer,
    Owner,
    Point,
    Polyline,
    Shape,
    Stroke,
    Text,
)

Positive = Annotated[float, Field(gt=0)]
NotNegative = Annotated[float, Field(ge=0)]
Color = Annotated[str, Field(pattern=r"^#[0-9a-f]{6}$")]
FULL_TURN = 360
ANGLE_DIGITS = 3
ROUNDING = 1e-6
LEAN = 1e-3  # tolerance for the right angle between the sides of an image


class PictureLine(StrictModel):
    """A line through two or more points; with ``fill`` it is a closed filled area."""

    kind: Literal["line"] = "line"
    points: Annotated[tuple[Point, ...], Field(min_length=2)]
    width: NotNegative = 0.25
    color: Color = "#000000"
    fill: Color | None = None


class PictureCircle(StrictModel):
    """A circle; ``x`` and ``y`` are its centre."""

    kind: Literal["circle"] = "circle"
    x: float
    y: float
    radius: Positive
    width: NotNegative = 0.25
    color: Color = "#000000"
    fill: Color | None = None


class PictureArc(StrictModel):
    """A circular arc, clockwise from ``start`` to ``end`` in degrees; 0 points right.

    ``end`` is larger than ``start``, by at most 360, because file formats interpret other angles
    differently.
    """

    kind: Literal["arc"] = "arc"
    x: float
    y: float
    radius: Positive
    start: float
    end: float
    width: NotNegative = 0.25
    color: Color = "#000000"

    @model_validator(mode="after")
    def _goes_forward(self) -> Self:
        if not 0 < self.end - self.start <= FULL_TURN + ROUNDING:
            raise DataError("the end of an arc must be larger than its start, by 360 at most")
        return self


def arc_angles(start: float, turn: float) -> tuple[float, float]:
    """Return start and end angle of a clockwise arc, in degrees.

    A very short arc keeps a minimum length, because equal angles would mean a full circle.
    """
    first = round(start, ANGLE_DIGITS)
    turn = min(max(round(turn, ANGLE_DIGITS), 10**-ANGLE_DIGITS), FULL_TURN)
    return first, round(first + turn, ANGLE_DIGITS)


class PictureText(StrictModel):
    """One line of text; ``y`` is the baseline.

    ``angle`` rotates it clockwise about ``x`` and ``y``, in degrees.
    """

    kind: Literal["text"] = "text"
    x: float
    y: float
    text: str
    size: Positive = 2.5
    color: Color = "#000000"
    angle: float = 0.0


class PictureImage(StrictModel):
    """An image that fills a rectangle; ``x`` and ``y`` are its top left corner.

    ``data`` is a PNG or JPEG file in base64: at most 1200 pixels wide and high, at most 500 000
    bytes, without metadata. ``angle`` rotates it clockwise about ``x`` and ``y``, in degrees.
    """

    kind: Literal["image"] = "image"
    x: float
    y: float
    width: Positive
    height: Positive
    data: Annotated[str, Field(json_schema_extra={"contentEncoding": "base64"}, repr=False)]
    angle: float = 0.0

    @field_validator("data")
    @classmethod
    def _is_kept_form(cls, text: str) -> str:
        if not _is_kept(text):
            raise DataError("not a PNG or JPEG image as a project keeps it")
        return text

    @classmethod
    def of(cls, data: bytes, x: float, y: float, width: float, height: float) -> Self:
        """Create an image from any PNG, JPEG or BMP file, reduced in size and without metadata."""
        try:
            kept = raster.prepared(data)
        except ImageError as exc:
            raise DataError(str(exc)) from exc
        return cls(x=x, y=y, width=width, height=height, data=_text(kept))

    def content(self) -> bytes:
        """Return the decoded file."""
        return _content(self.data)


@lru_cache(maxsize=64)  # a stencil may use one logo in hundreds of masters
def _is_kept(text: str) -> bool:
    try:
        return raster.is_kept(base64.b64decode(text, validate=True))
    except ValueError:
        return False


@lru_cache(maxsize=64)
def _text(data: bytes) -> str:
    return base64.b64encode(data).decode()


@lru_cache(maxsize=64)
def _content(data: str) -> bytes:
    """Cached, so that the canvas can recognize an image that it has already decoded."""
    return base64.b64decode(data)


@lru_cache(maxsize=16)
def _mirrored(data: bytes) -> bytes:
    return raster.prepared(data, is_mirrored=True)


def placed_image(data: bytes, place: Matrix) -> PictureImage:
    """Place an image where a matrix maps the unit square, with the y axis pointing down.

    ``data`` must be prepared already. For a mirrored image the pixels are changed, because file
    formats mirror differently. ImageError is raised for unsupported transformations.
    """
    width, height = math.hypot(place.a, place.b), math.hypot(place.c, place.d)
    if min(width, height) < 10**-ANGLE_DIGITS:
        raise ImageError("the image has no size")
    if abs(place.a * place.c + place.b * place.d) > LEAN * width * height:
        raise ImageError("leaning image")
    corner, along = (0.0, 0.0), (place.a, place.b)
    if place.a * place.d - place.b * place.c < 0:
        data = _mirrored(data)
        corner, along = (1.0, 0.0), (-place.a, -place.b)
    x, y = place.at(*corner)
    return PictureImage(
        x=x,
        y=y,
        width=round(width, ANGLE_DIGITS),
        height=round(height, ANGLE_DIGITS),
        data=_text(data),
        angle=round(math.degrees(math.atan2(along[1], along[0])), ANGLE_DIGITS) % FULL_TURN,
    )


class PicturePoint(StrictModel):
    """A connection point defined by the author of the picture; a hint for pin positions."""

    name: str = ""
    x: float
    y: float


PictureShape = Annotated[
    PictureLine | PictureCircle | PictureArc | PictureText | PictureImage,
    Field(discriminator="kind"),
]


class Picture(StrictModel):
    """Shapes on an area of the given size."""

    width: Positive
    height: Positive
    shapes: tuple[PictureShape, ...]


def drawn(picture: Picture, x: float, y: float, scale: float, owner: Owner = ()) -> Iterator[Shape]:
    """Return the picture as shapes of a drawing, with its top left corner at ``x`` and ``y``."""

    def at(point: Point) -> Point:
        return x + point[0] * scale, y + point[1] * scale

    for shape in picture.shapes:
        if isinstance(shape, PictureImage):
            yield Image(
                *at((shape.x, shape.y)),
                shape.width * scale,
                shape.height * scale,
                shape.content(),
                angle=shape.angle,
                layer=Layer.SYMBOL,
                owner=owner,
            )
            continue
        color = shape.color
        if isinstance(shape, PictureText):
            yield Text(
                *at((shape.x, shape.y)),
                shape.text,
                shape.size * scale,
                color=color,
                layer=Layer.SYMBOL,
                owner=owner,
                angle=shape.angle,
            )
            continue
        stroke = Stroke(color, shape.width * scale)
        match shape:
            case PictureLine():
                points = tuple(at(point) for point in shape.points)
                yield Polyline(points, stroke, Layer.SYMBOL, owner, shape.fill)
            case PictureCircle():
                place = at((shape.x, shape.y))
                radius = shape.radius * scale
                yield Circle(*place, radius, stroke, shape.fill, Layer.SYMBOL, owner)
            case PictureArc():
                place = at((shape.x, shape.y))
                radius = shape.radius * scale
                yield Arc(*place, radius, shape.start, shape.end, stroke, Layer.SYMBOL, owner)
