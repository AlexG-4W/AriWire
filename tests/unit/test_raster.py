"""Raster images: which ones a project keeps unchanged, and how the others are converted."""

import hashlib
import io
import struct
import time
import zlib
from typing import Any

import pytest
from PIL import Image, ImageChops, ImageOps
from tests.image_parts import (
    DISPLAY_P3,
    THUMBNAIL,
    USUAL,
    chunk,
    exif,
    segment,
    with_chunk,
    with_segment,
    without_segment,
)

from ariwire.core import raster
from ariwire.core.curves import ImageError
from ariwire.core.image_file import MOST_SCANS, MOST_SEGMENTS

RED, GREEN, BLUE = (200, 30, 30), (30, 160, 60), (30, 60, 200)


def saved(image: Image.Image, kind: str = "PNG", **options: Any) -> bytes:
    stream = io.BytesIO()
    image.save(stream, kind, **options)
    return stream.getvalue()


def opened(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def corners(width: int = 40, height: int = 20, mode: str = "RGB") -> Image.Image:
    """Return a white image with a red upper left and a blue lower right corner."""
    image = Image.new(mode, (width, height), "white")
    image.paste(RED, (0, 0, width // 4, height // 4))
    image.paste(BLUE, (width - width // 4, height - height // 4, width, height))
    return image


def near(one: Any, two: tuple[int, int, int]) -> bool:
    return all(abs(a - b) < 25 for a, b in zip(one[:3], two, strict=True))


def noise(width: int, height: int, mode: str = "RGB") -> Image.Image:
    """Return an image that cannot be compressed."""
    data = hashlib.shake_256(b"noise").digest(width * height * len(mode))
    return Image.frombytes(mode, (width, height), data)


@pytest.mark.parametrize(
    ("mode", "kind"),
    [("RGB", "PNG"), ("RGBA", "PNG"), ("L", "PNG"), ("P", "PNG"), ("RGB", "JPEG"), ("L", "JPEG")],
)
def test_image_that_fits_is_kept_byte_for_byte(mode: str, kind: str) -> None:
    data = saved(corners().convert(mode), kind)
    assert raster.prepared(data) == data
    assert raster.look(data) == (kind.lower(), 40, 20)


def test_bitmap_becomes_png_without_a_loss() -> None:
    found = raster.prepared(saved(corners(), "BMP"))
    assert raster.look(found) == ("png", 40, 20)
    assert opened(found).convert("RGB").tobytes() == corners().tobytes()


def test_large_image_becomes_smaller_in_the_same_proportions() -> None:
    found = raster.prepared(saved(corners(3000, 1000)))
    assert raster.look(found) == ("png", raster.SIDE, raster.SIDE // 3)
    assert near(opened(found).convert("RGB").getpixel((5, 5)), RED)


@pytest.mark.parametrize("mode", ["RGB", "RGBA"])
def test_heavy_image_fits_into_the_limit(mode: str) -> None:
    data = saved(noise(1100, 900, mode))
    assert len(data) > 2 * raster.MOST_BYTES
    found = raster.prepared(data)
    assert len(found) <= raster.MOST_BYTES
    kind, width, height = raster.look(found)
    assert width / height == pytest.approx(1100 / 900, abs=0.01)
    # A photo becomes JPEG, unless it has transparency.
    assert kind == ("jpeg" if mode == "RGB" else "png")


def test_alpha_that_hides_nothing_does_not_prevent_jpeg() -> None:
    image = noise(1100, 900)
    image.putalpha(255)
    assert raster.look(raster.prepared(saved(image)))[0] == "jpeg"


def test_nobody_learns_where_a_photo_was_taken() -> None:
    exif = Image.Exif()
    exif[0x010F] = "Secret camera"
    data = saved(corners(), "JPEG", exif=exif, comment=b"Secret comment", quality=90)
    assert b"Secret" in data
    found = raster.prepared(data)
    assert b"Secret" not in found
    assert opened(found).tobytes() == opened(data).tobytes(), "without another compression"

    from PIL.PngImagePlugin import PngInfo  # noqa: PLC0415 (used only here)

    notes = PngInfo()
    notes.add_text("Author", "Secret person")
    found = raster.prepared(saved(corners(), pnginfo=notes, exif=exif))
    assert b"Secret" not in found
    assert opened(found).tobytes() == corners().tobytes()


def test_photo_stands_upright() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # must be turned clockwise by 90 degrees to be upright
    found = raster.prepared(saved(corners(), "JPEG", exif=exif, quality=95))
    assert raster.look(found) == ("jpeg", 20, 40)
    image = opened(found)
    assert near(image.getpixel((17, 3)), RED)
    assert near(image.getpixel((2, 37)), BLUE)


def test_part_of_an_image_is_cut_out() -> None:
    found = raster.prepared(saved(corners()), part=(0.5, 0.5, 1.0, 1.0))
    assert raster.look(found) == ("png", 20, 10)
    assert opened(found).convert("RGB").getpixel((19, 9)) == BLUE
    assert raster.prepared(saved(corners()), part=(0, 0, 1, 1)) == saved(corners())
    with pytest.raises(ImageError, match="nothing is left"):
        raster.prepared(saved(corners()), part=(0.5, 0.5, 0.5, 1.0))


def test_image_is_mirrored() -> None:
    found = opened(raster.prepared(saved(corners()), is_mirrored=True)).convert("RGB")
    assert found.getpixel((39, 0)) == RED
    assert found.getpixel((0, 19)) == BLUE


@pytest.mark.parametrize("mode", ["1", "LA", "I;16", "CMYK"])
def test_rare_kinds_of_colours_are_understood(mode: str) -> None:
    image = corners().convert("I" if mode == "I;16" else mode)
    if mode == "I;16":
        image = Image.new("I;16", (40, 20), 65535)
    kind = "JPEG" if mode == "CMYK" else "PNG"
    found = raster.prepared(saved(image, kind))
    assert raster.prepared(found) == found, "the second time nothing changes"
    assert near(opened(found).convert("RGB").getpixel((20, 10)), (255, 255, 255))


def test_what_is_prepared_once_stays_so() -> None:
    exif = Image.Exif()
    exif[0x010F] = "Camera"
    for data in (
        saved(noise(1500, 1200), "JPEG", exif=exif),
        saved(noise(900, 900, "RGBA")),
        saved(corners(), "BMP"),
        saved(corners(), "JPEG", progressive=True),
    ):
        found = raster.prepared(data)
        assert raster.is_kept(found)
        assert raster.prepared(found) == found


def bomb(side: int) -> bytes:
    """Return a tiny file whose header claims a very large image."""
    head = chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
    return b"\x89PNG\r\n\x1a\n" + head + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "only PNG, JPEG and BMP"),
        (b"GIF89a" + bytes(50), "only PNG, JPEG and BMP"),
        (saved(corners(), "GIF"), "only PNG, JPEG and BMP"),
        (saved(corners(), "TIFF"), "only PNG, JPEG and BMP"),
        (b"<svg/>", "only PNG, JPEG and BMP"),
        (saved(corners())[:60], "the image is damaged"),
        (saved(corners(), "JPEG")[:200], "the image is damaged"),
        (b"\x89PNG\r\n\x1a\n", "the image is damaged"),
        (b"\xff\xd8\xff", "the image is damaged"),
        (b"BM" + bytes(60), "the image is damaged"),
        (bomb(60_000), "the image is too large"),
        (bomb(9_000), "the image is too large"),
        (bomb(500), "the image is damaged"),  # every CRC in it is correct
    ],
)
def test_wrong_images_are_explained(data: bytes, message: str) -> None:
    with pytest.raises(ImageError, match=message):
        raster.prepared(data)


def test_changed_byte_is_noticed_in_a_kept_png() -> None:
    data = bytearray(saved(corners()))
    data[len(data) // 2] ^= 1
    assert not raster.is_kept(bytes(data))


def test_data_behind_the_image_is_not_kept() -> None:
    extra = b"PK\x03\x04 hidden"
    for kind in ("PNG", "JPEG"):
        data = saved(corners(), kind)
        assert raster.is_kept(data)
        assert not raster.is_kept(data + extra)
        assert extra not in raster.prepared(data + extra)


def test_marks_inside_the_data_do_not_end_a_photo() -> None:
    plain = saved(noise(60, 60), "JPEG", quality=95, progressive=True)
    assert plain.count(b"\xff\xda") > 1, "a photo in several scans"
    assert raster.is_kept(plain)
    # A comment between two scans that contains the end-of-image marker.
    place = plain.rindex(b"\xff\xda")
    note = b"\xff\xfe" + struct.pack(">H", 14) + b"Secret \xff\xd9\xff\xd8 "[:12]
    found = raster.prepared(plain[:place] + note + plain[place:])
    assert found == plain


def test_kept_images_are_not_larger_than_allowed() -> None:
    assert raster.is_kept(saved(corners(raster.SIDE, 10)))
    assert not raster.is_kept(saved(corners(raster.SIDE + 1, 10)))
    assert not raster.is_kept(saved(corners(raster.SIDE + 1, 10), "JPEG"))
    assert not raster.is_kept(saved(corners(), "BMP"))
    assert not raster.is_kept(saved(corners().convert("CMYK"), "JPEG"))


def test_wrong_notes_print_nothing(recwarn: pytest.WarningsRecorder) -> None:
    notes = Image.Exif()
    notes[0x010E] = "a long text that is not where the notes say"
    data = saved(corners(), "JPEG", exif=notes)
    start = data.index(b"Exif")
    where = data.index(b"\x01\x0e", start) + 8  # skip tag, type and count; the offset follows
    wrong = data[:where] + b"\x00\xff\xff\xff" + data[where + 4 :]
    with pytest.warns(UserWarning, match="Truncated File Read"):
        opened(wrong).getexif().get(0x010E)
    recwarn.clear()
    assert b"Exif" not in raster.prepared(wrong)
    assert not recwarn.list


# --- metadata and hidden data --------------------------------------------------------------


TEXT_FOR_A_NUMBER = (0x0100, 2, 4, b"abc\0")  # ImageWidth


@pytest.mark.parametrize(
    "notes",
    [
        b"garbage of a broken camera",
        b"II",
        b"",
        b"II*\0\xff\xff\xff\xff",
        exif(6)[:-10],
        exif(99),
        exif(6).replace(b"\x12\x01\x03", b"\x12\x01\x02"),  # the type is text instead of a number
    ],
)
def test_wrong_notes_do_not_matter(notes: bytes) -> None:
    """Pillow reads Exif data in many places, with many kinds of errors."""
    for data in (
        with_segment(saved(corners(), "JPEG"), 0xE1, b"Exif\0\0" + notes),
        with_chunk(saved(corners()), b"eXIf", notes),
        with_chunk(saved(corners()), b"zTXt", b"Raw profile type exif\0\0" + zlib.compress(b"zz")),
    ):
        assert raster.look(raster.prepared(data))[1:] == (40, 20)
        assert raster.look(raster.prepared(data, (0, 0, 0.5, 1)))[1:] == (20, 20)


def test_photo_is_turned_whatever_stands_beside_it_in_the_notes() -> None:
    notes = b"Exif\0\0" + exif(6, TEXT_FOR_A_NUMBER)
    found = raster.prepared(with_segment(saved(corners(), "JPEG", quality=95), 0xE1, notes))
    assert raster.look(found) == ("jpeg", 20, 40)
    assert near(opened(found).getpixel((17, 3)), RED)


@pytest.mark.parametrize("orientation", range(1, 9))
@pytest.mark.parametrize("order", ["<", ">"])
def test_every_orientation(orientation: int, order: str) -> None:
    image = corners()
    image.paste(GREEN, (30, 0, 40, 5))  # makes all four corners different
    data = with_chunk(saved(image), b"eXIf", exif(orientation, order=order))
    expected = ImageOps.exif_transpose(opened(data))
    assert opened(raster.prepared(data)).convert("RGB").tobytes() == expected.tobytes()
    assert raster.look(data)[1:] == expected.size, "the size is that of the image as it is seen"


def test_nothing_is_hidden_in_a_jpeg() -> None:
    plain = saved(corners(), "JPEG")
    bare = without_segment(plain, 0xE0)
    small_copy = b"JFIF\0\1\2\0\0\1\0\1\4\4" + THUMBNAIL
    adobe = b"Adobe\0\x64\0\0\0\0\1"
    for mark, data, rest in (
        (0xE0, small_copy, segment(0xE0, small_copy[:12] + bytes(2))),
        (0xE0, b"JFXX\0\x13\4\4" + THUMBNAIL, b""),
        (0xE0, THUMBNAIL, b""),
        (0xEE, adobe + THUMBNAIL, segment(0xEE, adobe)),
        (0xEE, THUMBNAIL, b""),
        (0xE2, b"MPF\0" + THUMBNAIL, b""),
        (0xFE, THUMBNAIL, b""),
    ):
        given = with_segment(bare, mark, data)
        assert not raster.is_kept(given)
        found = raster.prepared(given)
        assert found == bare[:2] + rest + bare[2:]
        assert raster.is_kept(found)
    given = with_segment(plain, 0xE0, b"JFIF\0\1\2\0\0\1\0\1\0\0")
    assert raster.prepared(given).count(b"JFIF") == 1


@pytest.mark.parametrize("name", [b"gAMA", b"sRGB", b"cHRM", b"pHYs", b"sBIT", b"bKGD", b"tEXt"])
def test_nothing_is_hidden_in_the_small_parts_of_a_png(name: bytes) -> None:
    data = with_chunk(saved(corners()), name, THUMBNAIL)
    assert not raster.is_kept(data)
    assert raster.prepared(data) == saved(corners())


def test_numbers_about_colours_may_stay_in_a_project() -> None:
    """These chunks hold only a few numbers, so there is no room for hidden data."""
    plain = saved(corners())
    usual = with_chunk(plain, b"gAMA", struct.pack(">I", 45455))
    usual = with_chunk(usual, b"sRGB", b"\0")
    assert raster.is_kept(usual)
    assert raster.prepared(usual) == plain
    assert not raster.is_kept(with_chunk(usual, b"sRGB", b"\0")), "but only once"


def test_nothing_is_hidden_behind_the_pixels_of_a_png() -> None:
    plain = saved(corners())
    for given in (
        with_chunk(plain, b"IDAT", THUMBNAIL, before=b"IEND"),
        plain[: plain.index(b"IEND") - 4] + chunk(b"IEND", THUMBNAIL),
        with_more_lines(3),
    ):
        found = raster.prepared(given)
        assert THUMBNAIL not in found
        assert len(found) <= len(plain)
        assert opened(found).convert("RGB").tobytes() == corners().tobytes()
    assert not raster.is_kept(plain[: plain.index(b"IEND") - 4] + chunk(b"IEND", THUMBNAIL))


def with_more_lines(count: int) -> bytes:
    """Return a PNG image with more lines than its header declares."""
    image = corners()
    lines = b"".join(b"\0" + image.crop((0, y, 40, y + 1)).tobytes() for y in range(20))
    more = (b"\0" + bytes(range(120))) * count
    head = chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 20, 8, 2, 0, 0, 0))
    pixels = chunk(b"IDAT", zlib.compress(lines + more, 0))
    return b"\x89PNG\r\n\x1a\n" + head + pixels + chunk(b"IEND", b"")


@pytest.mark.parametrize("mode", ["1", "L", "P", "RGB", "RGBA", "LA"])
@pytest.mark.parametrize("size", [(1, 1), (3, 5), (40, 20), (9, 8)])
def test_usual_png_is_not_written_anew(mode: str, size: tuple[int, int]) -> None:
    data = saved(corners(40, 20).resize(size).convert(mode))
    assert raster.prepared(data) == data


def test_interlaced_png_is_not_written_anew() -> None:
    """Pillow cannot write interlaced files, so one of 1 × 1 pixels is built here."""
    head = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 1))
    data = b"\x89PNG\r\n\x1a\n" + head + chunk(b"IDAT", zlib.compress(b"\0\1\2\3"))
    data += chunk(b"IEND", b"")
    assert raster.prepared(data) == data


def test_wrong_sum_matters_only_in_the_image() -> None:
    data = with_chunk(saved(corners()), b"tEXt", b"Comment\0text")
    place = data.index(b"Comment")
    assert raster.prepared(data[:place] + b"c" + data[place + 1 :]) == saved(corners())
    place = data.index(b"IDAT") + 8
    with pytest.raises(ImageError, match="damaged"):
        raster.prepared(data[:place] + bytes([data[place] ^ 1]) + data[place + 1 :])


def test_part_that_may_be_there_only_once() -> None:
    data = saved(corners())
    head = data[16:29]
    with pytest.raises(ImageError, match="damaged"):
        raster.prepared(with_chunk(data, b"IHDR", head))
    assert not raster.is_kept(with_chunk(data, b"IHDR", head))


def test_photo_with_a_second_image_behind_it() -> None:
    """Many phones append a small preview or a gain map to the photo."""
    photo = corners(400, 300)
    stream = io.BytesIO()
    photo.save(stream, "MPO", save_all=True, append_images=[Image.new("RGB", (64, 48), GREEN)])
    data = stream.getvalue()
    assert Image.open(io.BytesIO(data)).format == "MPO"
    found = raster.prepared(data)
    assert raster.look(found) == ("jpeg", 400, 300)
    assert len(found) < len(data)
    assert opened(found).tobytes() == opened(data).tobytes(), "without another compression"


# --- colours -------------------------------------------------------------------------------


def test_colours_of_a_profile_become_the_usual_ones() -> None:
    image = Image.new("RGB", (64, 64), RED)
    for data in (
        saved(image, "JPEG", quality=95, icc_profile=DISPLAY_P3),
        saved(image, icc_profile=DISPLAY_P3),
        saved(image.convert("RGBA"), icc_profile=DISPLAY_P3),
        saved(image.quantize(4), icc_profile=DISPLAY_P3),
    ):
        found = raster.prepared(data)
        pixel: Any = opened(found).convert("RGB").getpixel((5, 5))
        assert near(pixel, (220, 0, 0)), "a photo program shows this red"
        assert raster.is_kept(found)
        assert b"acsp" not in found


def test_usual_profile_changes_nothing() -> None:
    plain = saved(corners(), "JPEG")
    assert raster.prepared(saved(corners(), "JPEG", icc_profile=USUAL)) == plain
    assert raster.prepared(saved(corners(), icc_profile=USUAL)) == saved(corners())


@pytest.mark.parametrize("profile", [b"no profile", DISPLAY_P3[:200], DISPLAY_P3[:-30]])
def test_damaged_profile_is_left_out(profile: bytes) -> None:
    assert raster.prepared(saved(corners(), "JPEG", icc_profile=profile)) == saved(
        corners(), "JPEG"
    )


def test_transparency_survives_a_profile() -> None:
    image = Image.new("RGBA", (8, 8), (*RED, 100))
    pixel: Any = opened(raster.prepared(saved(image, icc_profile=DISPLAY_P3))).getpixel((1, 1))
    assert pixel[3] == 100


def grey(depth: int, *, is_cut: bool) -> Any:
    """Return a pixel of the left half and one of the right half, whose grey is transparent."""
    most = (1 << depth) - 1
    left, right = most // 3 * 2, most // 3
    if depth == 16:
        right += 55
    bits = "".join(f"{level:0{depth}b}" for level in [left] * 8 + [right] * 8)
    line = b"\0" + int(bits, 2).to_bytes(2 * depth)
    head = chunk(b"IHDR", struct.pack(">IIBBBBB", 16, 4, depth, 0, 0, 0, 0))
    data = b"\x89PNG\r\n\x1a\n" + head + chunk(b"tRNS", struct.pack(">H", right))
    data += chunk(b"IDAT", zlib.compress(line * 4)) + chunk(b"IEND", b"")
    found = raster.decoded(raster.prepared(data, is_mirrored=is_cut)).convert("RGBA")
    places = ((15, 1), (0, 1)) if is_cut else ((0, 1), (15, 1))
    return [found.getpixel(place) for place in places]


@pytest.mark.parametrize("depth", [2, 4, 8, 16])
@pytest.mark.parametrize("is_cut", [False, True])
def test_grey_that_means_nothing(depth: int, is_cut: bool) -> None:
    seen, nothing = grey(depth, is_cut=is_cut)
    assert (seen[0], seen[3]) == (170, 255)
    assert nothing[3] == 0


def test_16_bits_of_a_colour_become_8() -> None:
    image = Image.new("I;16", (8, 8))
    levels = [0, 257, 128 * 257, 65535]
    for number, level in enumerate(levels):
        image.putpixel((number, 0), level)
    found = opened(raster.prepared(saved(image)))
    assert [found.getpixel((number, 0)) for number in range(4)] == [0, 1, 128, 255]


def test_half_transparent_stays_so() -> None:
    image = noise(1100, 900)
    image.putalpha(128)
    found = opened(raster.prepared(saved(image)))
    assert found.mode == "RGBA"
    assert found.getchannel("A").getextrema() == (128, 128)


def test_colour_that_means_nothing_but_is_not_there_is_forgotten() -> None:
    data = saved(corners(1500, 20), transparency=(1, 2, 3))
    assert "transparency" not in opened(raster.prepared(data)).info


def test_adobe_tells_that_the_colours_are_not_changed() -> None:
    """Without the Adobe segment, red, green and blue would be read as luma and chroma."""
    stream = io.BytesIO()
    corners().save(stream, "JPEG", quality=95, keep_rgb=True)
    data = stream.getvalue()
    if b"Adobe" not in data:
        data = with_segment(without_segment(data, 0xE0), 0xEE, b"Adobe\0\x64\0\0\0\0\0")
    found = raster.prepared(data)
    assert b"Adobe" in found
    assert near(opened(found).convert("RGB").getpixel((2, 2)), RED)


def test_photo_with_marks_to_start_again() -> None:
    """A decoder can resume at a restart marker after damaged data."""
    data = saved(noise(64, 64), "JPEG", restart_marker_blocks=2)
    assert b"\xff\xdd" in data
    assert b"\xff\xd3" in data
    assert raster.is_kept(data)
    assert raster.prepared(data) == data


def test_frame_of_a_jpeg_must_be_a_usual_one() -> None:
    data = saved(corners(), "JPEG")
    place = data.index(b"\xff\xc0")
    other = data[: place + 1] + b"\xc1" + data[place + 2 :]  # SOF1 allows more tables
    assert raster.is_kept(other)
    assert raster.prepared(other) == other
    assert not raster.is_kept(data[: place + 4] + b"\x0c" + data[place + 5 :]), "12 bits"
    assert not raster.is_kept(data[: place + 1] + b"\xc3" + data[place + 2 :]), "without a loss"


# --- limits --------------------------------------------------------------------------------


def test_scans_and_segments_are_counted() -> None:
    data = saved(noise(64, 64), "JPEG", progressive=True)
    place = data.rindex(b"\xff\xda")
    last = data[place:-2]
    many = data[:place] + last * MOST_SCANS + data[-2:]
    assert not raster.is_kept(many)
    with pytest.raises(ImageError, match="too complex"):
        raster.prepared(many)
    with pytest.raises(ImageError, match="too complex"):
        raster.prepared(data[:2] + segment(0xFE, b"") * (MOST_SEGMENTS + 1) + data[2:])


def test_large_image_with_many_scans_is_not_decoded() -> None:
    data = saved(Image.new("L", (6000, 6000)), "JPEG", progressive=True)
    place = data.rindex(b"\xff\xda")
    many = data[:place] + data[place:-2] * 40 + data[-2:]
    start = time.perf_counter()
    with pytest.raises(ImageError, match="too large"):
        raster.prepared(many)
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize(("side", "message"), [(7750, "too large"), (7740, "damaged")])
def test_most_pixels_of_one_image(side: int, message: str) -> None:
    with pytest.raises(ImageError, match=message):
        raster.prepared(bomb(side))


def test_images_of_a_file_share_a_budget() -> None:
    budget = raster.budget_of_a_file()
    budget.spend(raster.MOST_WORK_TOGETHER - 1000)
    raster.prepared(saved(corners()), budget=budget)
    with pytest.raises(ImageError, match=r"^the images in the file are too large$"):
        raster.prepared(saved(corners(), "BMP"), budget=budget)


# --- cropping and scaling ------------------------------------------------------------------


def test_cut_between_two_large_pixels() -> None:
    """If the cut were rounded to whole pixels, the whole image would shift."""
    found = opened(raster.prepared(saved(corners(4, 4)), (0.125, 0, 1, 1))).convert("RGB")
    share = sum(near(found.getpixel((x, 0)), RED) for x in range(found.width)) / found.width
    assert share == pytest.approx(0.125 / 0.875, abs=0.01)


@pytest.mark.parametrize("mode", ["RGB", "P"])
def test_smaller_image_mixes_its_colours(mode: str) -> None:
    image = Image.new("RGB", (2400, 8), "white")
    for x in range(0, 2400, 2):
        image.paste((0, 0, 0), (x, 0, x + 1, 8))
    found = opened(raster.prepared(saved(image.convert(mode)))).convert("L")
    levels = found.crop((10, 0, 1190, 4)).tobytes()
    assert 90 < min(levels) <= max(levels) < 170, "neither black nor white is left"


def test_photo_that_is_decoded_smaller_looks_the_same() -> None:
    """Decoding a JPEG at 1/2, 1/4 or 1/8 of its size is much faster than at full size."""
    image = corners(5000, 2500)
    small = opened(raster.prepared(saved(image, "JPEG", quality=95)))
    assert small.size == (raster.SIDE, raster.SIDE // 2)
    expected = image.resize(small.size, Image.Resampling.LANCZOS)
    apart = ImageChops.difference(small.convert("RGB"), expected).convert("L")
    assert sum(apart.histogram()[30:]) < small.width * small.height / 100
    part = opened(raster.prepared(saved(image, "JPEG", quality=95), (0, 0, 0.25, 0.25)))
    assert part.size == (raster.SIDE, raster.SIDE // 2), "a part keeps its own pixels"


def test_rounding_error_is_no_cut() -> None:
    """Programs write sizes with few digits; a photo with such a small difference is not cut."""
    whole = (0.0, 0.0, 1000.0, 1000.0)
    assert raster.seen_part(whole, (0.5, 0.0, 999.5, 1000.0)) == raster.WHOLE
    assert raster.seen_part(whole, (0.0, 0.0, 990.0, 1000.0)) == (0, 0, 0.99, 1)
    assert raster.seen_part(whole, (1000.0, 0.0, 1100.0, 1000.0)) is None


def test_wrong_sum_of_the_colours_is_noticed() -> None:
    """Only the CRC of the palette shows that one of its colours has changed."""
    data = saved(corners().quantize(4))
    place = data.index(b"PLTE") + 5
    with pytest.raises(ImageError, match="damaged"):
        raster.prepared(data[:place] + bytes([data[place] ^ 64]) + data[place + 1 :])
