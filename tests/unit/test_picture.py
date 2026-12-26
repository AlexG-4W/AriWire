"""Pictures of connectors: what a project may contain."""

import base64
import io
import math

import pytest
from PIL import Image as Pixels
from tests.photos import corner_colors
from tools.make_test_stencil import JPEG, png

from ariwire.core import raster
from ariwire.core.base import DataError
from ariwire.core.curves import ImageError, Matrix
from ariwire.core.drawing import Image, Layer, Text, crossed_frame, moved, turned_box
from ariwire.core.picture import (
    Picture,
    PictureArc,
    PictureImage,
    PictureText,
    arc_angles,
    drawn,
    placed_image,
)

ARC = {"kind": "arc", "x": 5, "y": 5, "radius": 3}


@pytest.mark.parametrize("angles", [(90, 0), (0, 0), (0, 361), (0, 720)])
def test_arc_that_formats_read_in_different_ways_is_refused(angles: tuple[float, float]) -> None:
    arc = {**ARC, "start": angles[0], "end": angles[1]}
    message = r"^a: shapes\.0\.arc: the end of an arc must be larger than its start"
    with pytest.raises(DataError, match=message):
        Picture.from_plain({"width": 10, "height": 10, "shapes": [arc]}, "a")


@pytest.mark.parametrize(
    ("start", "turn", "expected"),
    [
        (0, 90, (0, 90)),
        (90, 270, (90, 360)),
        (-90, 360, (-90, 270)),
        (12.34567, 360, (12.346, 372.346)),
        (10, 0.0000001, (10, 10.001)),
        (170, 20.0004, (170, 190)),
        (0, 360.0001, (0, 360)),
    ],
)
def test_arc_from_a_direction(start: float, turn: float, expected: tuple[float, float]) -> None:
    first, last = arc_angles(start, turn)
    assert (first, last) == pytest.approx(expected)
    PictureArc(x=0, y=0, radius=1, start=first, end=last)


def test_turned_text_keeps_its_angle_on_a_drawing() -> None:
    text = PictureText(x=2, y=3, text="X1", angle=270)
    [shape] = drawn(Picture(width=10, height=10, shapes=(text,)), 100, 200, 2)
    assert isinstance(shape, Text)
    assert (shape.x, shape.y, shape.size, shape.angle) == (104, 206, 5, 270)
    larger = moved(shape, 2, 1, 1)
    assert isinstance(larger, Text)
    assert (larger.x, larger.y, larger.angle) == (209, 413, 270)


@pytest.mark.parametrize(
    ("angle", "expected"),
    [
        (0, (10, 5, 30, 11)),
        (90, (9, 10, 15, 30)),
        (180, (-10, 9, 10, 15)),
        (270, (5, -10, 11, 10)),
        (-90, (5, -10, 11, 10)),
    ],
)
def test_box_around_a_turned_text(
    angle: float, expected: tuple[float, float, float, float]
) -> None:
    """The text starts at 10, 10, is 20 long and reaches from 5 above its baseline to 1 below."""
    assert turned_box((10, 5, 30, 11), (10, 10), angle) == pytest.approx(expected)


# --- images ----------------------------------------------------------------------------------


def photo_with_notes() -> bytes:
    """Return a photo whose Exif data tell where it was taken."""
    stream = io.BytesIO()
    notes = Pixels.Exif()
    notes[0x010E] = "SECRET PLACE"
    Pixels.new("RGB", (8, 8), "red").save(stream, "JPEG", exif=notes)
    return stream.getvalue()


@pytest.mark.parametrize("data", [png(8, 4), JPEG])
def test_image_survives_a_project_file(data: bytes) -> None:
    image = PictureImage.of(data, 1, 2, 30, 15)
    assert image.content() == data
    picture = Picture(width=40, height=20, shapes=(image,))
    again = Picture.from_plain(picture.model_dump(mode="json"), "a")
    assert again == picture


@pytest.mark.parametrize(
    "data",
    [
        "no base64!",
        "ю",
        "",
        base64.b64encode(b"GIF89a").decode(),
        base64.b64encode(png(8, 4)[:-3]).decode(),
        base64.b64encode(png(raster.SIDE + 1, 2)).decode(),
        base64.b64encode(photo_with_notes()).decode(),
    ],
)
def test_project_holds_no_other_images(data: str) -> None:
    image = {"kind": "image", "x": 0, "y": 0, "width": 1, "height": 1, "data": data}
    message = "a: shapes.0.image.data: not a PNG or JPEG image as a project keeps it"
    with pytest.raises(DataError) as caught:
        Picture.from_plain({"width": 10, "height": 10, "shapes": [image]}, "a")
    assert str(caught.value) == message, "and the data are not repeated in it"


def test_any_image_can_be_prepared_for_a_project() -> None:
    image = PictureImage.of(photo_with_notes(), 0, 0, 1, 1)
    assert b"SECRET" not in image.content()
    with pytest.raises(DataError, match=r"^the image is damaged$"):
        PictureImage.of(png(8, 4)[:99], 0, 0, 1, 1)


def test_long_data_are_not_in_a_description_of_an_image() -> None:
    image = PictureImage.of(png(8, 4), 0, 0, 1, 1)
    assert "iVBOR" not in repr(image)
    [shape] = drawn(Picture(width=1, height=1, shapes=(image,)), 0, 0, 1)
    assert "IHDR" not in repr(shape)


@pytest.mark.parametrize("angle", [0, 30, 90, 180, 200, 270, 359])
@pytest.mark.parametrize("flip", [(1, 1), (-1, 1), (1, -1), (-1, -1)])
def test_image_stands_where_its_matrix_puts_it(angle: float, flip: tuple[int, int]) -> None:
    turn = math.radians(angle)
    place = (
        Matrix(math.cos(turn), math.sin(turn), -math.sin(turn), math.cos(turn), 50, 60)
        @ Matrix(20 * flip[0], 0, 0, 10 * flip[1])
    )  # fmt: skip
    image = placed_image(png(8, 4, "RGWB"), place)
    assert (image.width, image.height) == pytest.approx((20, 10))
    assert 0 <= image.angle < 360
    corners = {(0, 0): "R", (1, 0): "G", (0, 1): "W", (1, 1): "B"}
    expected = {place.at(*corner): color for corner, color in corners.items()}
    found = corner_colors(image)
    assert len(found) == 4
    for (x, y), color in expected.items():
        near = min(found, key=lambda at: math.dist(at, (x, y)))
        assert math.dist(near, (x, y)) < 0.01
        assert found[near] == color


def test_image_that_is_not_mirrored_keeps_its_bytes() -> None:
    assert placed_image(JPEG, Matrix(20, 0, 0, 10)).content() == JPEG


@pytest.mark.parametrize(
    ("place", "message"),
    [
        (Matrix(20, 0, 5, 10), "leaning image"),
        (Matrix(0, 0, 0, 10), "the image has no size"),
        (Matrix(20, 0, 0, 0), "the image has no size"),
    ],
)
def test_image_that_cannot_be_placed(place: Matrix, message: str) -> None:
    with pytest.raises(ImageError, match=f"^{message}$"):
        placed_image(JPEG, place)


def test_image_on_a_drawing() -> None:
    image = PictureImage.of(JPEG, 2, 3, 4, 5).model_copy(update={"angle": 90.0})
    owner = ("connectors", "X1")
    [shape] = drawn(Picture(width=10, height=10, shapes=(image,)), 100, 200, 2, owner)
    assert shape == Image(104, 206, 8, 10, JPEG, 90, Layer.SYMBOL, owner)
    assert isinstance(shape, Image)
    assert shape.kind == "jpeg"
    assert Image(0, 0, 1, 1, png(2, 2)).kind == "png"
    # Turned by 90 degrees: right becomes down, and down becomes left.
    places = [(round(x, 6), round(y, 6)) for x, y in shape.corners()]
    assert places == [(104, 206), (104, 214), (94, 214), (94, 206)]
    again = moved(shape, 0.5, 1, 1)
    assert isinstance(again, Image)
    assert (again.x, again.y, again.width, again.height, again.angle) == (53, 104, 4, 5, 90)
    assert (again.data, again.owner) == (JPEG, owner)


def test_frame_in_place_of_an_image() -> None:
    owner = ("connectors", "X1")
    frame, *cross = crossed_frame(Image(10, 20, 4, 2, JPEG, owner=owner))
    assert frame.points == ((10, 20), (14, 20), (14, 22), (10, 22), (10, 20))
    assert [line.points for line in cross] == [((10, 20), (14, 22)), ((14, 20), (10, 22))]
    assert {(line.layer, line.owner) for line in (frame, *cross)} == {(Layer.SYMBOL, owner)}


def test_image_that_leans_a_little_is_refused() -> None:
    """A skew of three degrees is visible; a rounding error is not."""
    placed_image(JPEG, Matrix(20, 0, 0.001, 10))
    with pytest.raises(ImageError, match="leaning"):
        placed_image(JPEG, Matrix(20, 0, 0.5, 10))


def test_equal_images_are_in_the_memory_once() -> None:
    """A stencil may contain the same logo in hundreds of symbols."""
    data = PictureImage.of(png(8, 4), 0, 0, 1, 1).content()
    one, two = (placed_image(data, Matrix(size, 0, 0, size)) for size in (10, 20))
    assert one.data is two.data
    assert one.content() is two.content()
