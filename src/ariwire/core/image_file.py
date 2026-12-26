"""Parsing of PNG, JPEG and BMP files without decoding them.

Image files may contain private metadata, such as GPS coordinates, comments or a thumbnail of the
uncropped photo. ``read`` extracts what is needed to show the image and drops the rest. All lengths
and numbers in the file are treated as untrusted.
"""

import re
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import islice

from ariwire.core.curves import ImageError

PNG, JPEG, BMP = b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"BM"
DAMAGED = "the image is damaged"

# PNG chunks. Ancillary chunks have a lowercase first letter; the HARMLESS ones contain only a few
# numbers about colours and resolution, with the given lengths, and need not be removed.
NEEDED = {b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"}
HARMLESS = {b"gAMA": {4}, b"sRGB": {1}, b"cHRM": {32}, b"pHYs": {9}, b"sBIT": {1, 2, 3, 4},
            b"bKGD": {1, 2, 6}}  # fmt: skip
MOST_CHUNKS = 50_000  # of 1 KB each in the largest accepted file
GREY, COLOUR, PALETTE, GREY_ALPHA, COLOUR_ALPHA = 0, 2, 3, 4, 6  # PNG colour types
SAMPLES = {GREY: 1, COLOUR: 3, PALETTE: 1, GREY_ALPHA: 2, COLOUR_ALPHA: 4}
PNG_HEAD, DEPTH = 13, 8  # length of IHDR in bytes; bits per sample
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2),
         (0, 1, 1, 2))  # fmt: skip
SMALL = 0x20  # bit 5 of an ASCII letter, set for lowercase

# JPEG markers.
START, MARK, END, SCAN = b"\xff\xd8", 0xFF, 0xD9, 0xDA
JFIF, EXIF, PROFILE, ADOBE = 0xE0, 0xE1, 0xE2, 0xEE
USUAL_FRAMES = {0xC0, 0xC1, 0xC2}
FRAMES = USUAL_FRAMES | {0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
ALONE = {0x01, *range(0xD0, 0xD8)}  # markers without data
TABLES = {0xC4, 0xDB, 0xDD}
FRAME_HEAD = ">4xBHHB"
NEXT_MARK = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
MOST_SEGMENTS = 5_000
MOST_SCANS = 100  # usually 1 or about 10; every scan covers the whole image
JFIF_NAME, ADOBE_NAME, EXIF_NAME = b"JFIF\0", b"Adobe", b"Exif\0\0"
PROFILE_NAME = b"ICC_PROFILE\0"
JFIF_LENGTH, ADOBE_LENGTH = 12, 12  # without the thumbnail that may follow

ORIENTATION, SHORT, UPRIGHT = 0x0112, 3, 1  # EXIF tag, type and default value of the orientation
ON_ITS_SIDE = 5  # orientations from this value on swap width and height
MOST_PROFILE = 4_000_000


@dataclass(frozen=True, slots=True)
class ImageFile:
    """Properties of an image that are known without decoding it."""

    kind: str  # png, jpeg or bmp
    width: int  # as stored, before the orientation is applied
    height: int
    plain: bytes  # the image without metadata, or the whole file if it is an unusual one
    is_usual: bool  # True if all common programs can show it
    scans: int = 1
    depth: int = DEPTH
    orientation: int = UPRIGHT
    profile: bytes = b""  # ICC profile

    @property
    def size(self) -> tuple[int, int]:
        """Width and height after the orientation is applied."""
        size = (self.width, self.height)
        return size if self.orientation < ON_ITS_SIDE else size[::-1]

    @property
    def work(self) -> int:
        """Number of pixels that a decoder processes; ten scans count as one more pass."""
        return self.width * self.height * (1 + self.scans // 10)


def read(data: bytes) -> ImageFile:
    """Parse a file; ImageError means an unsupported or damaged one."""
    if data.startswith(PNG):
        found = _png(data)
    elif data.startswith(JPEG):
        found = _jpeg(data)
    elif data.startswith(BMP):
        found = _bmp(data)
    else:
        raise ImageError("only PNG, JPEG and BMP images are taken over")
    if min(found.width, found.height) <= 0:
        raise ImageError(DAMAGED)
    return found


# --- PNG -------------------------------------------------------------------------------------


def _chunks(data: bytes) -> Iterator[tuple[bytes, bytes, bool]]:
    """Yield name, data and CRC validity of every chunk."""
    place = len(PNG)
    while place + 12 <= len(data):
        length = int.from_bytes(data[place : place + 4])
        end = place + 12 + length
        if end > len(data):
            return
        name, body = data[place + 4 : place + 8], data[place + 8 : end - 4]
        yield name, body, int.from_bytes(data[end - 4 : end]) == zlib.crc32(name + body)
        place = end


def _written(chunks: list[tuple[bytes, bytes]]) -> bytes:
    return PNG + b"".join(
        struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
        for name, body in chunks
    )


def _png(data: bytes) -> ImageFile:
    kept: list[tuple[bytes, bytes]] = []
    seen: dict[bytes, bytes] = {}  # chunks that may occur only once
    orientation, profile = UPRIGHT, b""
    for number, (name, body, is_right) in enumerate(_chunks(data)):
        if number > MOST_CHUNKS:
            raise ImageError("the image is too complex")
        if name not in NEEDED:
            if not name[0] & SMALL:  # unknown critical chunk
                raise ImageError(DAMAGED)
            if is_right and name == b"eXIf":
                orientation = _orientation(body)
            elif is_right and name == b"iCCP":
                profile = _unpacked_profile(body)
            continue
        if not is_right or (not kept and name != b"IHDR") or (name != b"IDAT" and name in seen):
            raise ImageError(DAMAGED)
        if name == b"IEND":
            break
        seen[name] = body
        kept.append((name, body))
    head = seen.get(b"IHDR", b"")
    if len(head) != PNG_HEAD or b"IDAT" not in seen:
        raise ImageError(DAMAGED)
    width, height, depth, colours = struct.unpack(">IIBB", head[:10])
    plain = _written([*kept, (b"IEND", b"")])
    is_usual = depth <= DEPTH and colours in SAMPLES
    return ImageFile("png", width, height, plain, is_usual, 1, depth, orientation, profile)


def is_harmless_png(data: bytes) -> bool:
    """Return True if a PNG file contains only the image and HARMLESS chunks."""
    found: list[bytes] = []
    length = len(PNG)
    for name, body, is_right in islice(_chunks(data), MOST_CHUNKS):
        lengths = HARMLESS.get(name)
        if not is_right or (name != b"IDAT" and name in found):
            return False
        if len(body) not in lengths if lengths is not None else name not in NEEDED:
            return False
        found.append(name)
        length += 12 + len(body)
        if name == b"IEND":
            return not body and found[0] == b"IHDR" and length == len(data)
    return False


def has_exact_pixels(file: ImageFile) -> bool:
    """Return True if the PNG pixel data has exactly the expected length, without extra data."""
    chunks = [(name, body) for name, body, _ in _chunks(file.plain)]
    head = chunks[0][1]
    colours, interlace = head[9], head[12]
    bits = SAMPLES.get(colours, 0) * file.depth
    passes = ADAM7 if interlace else ((0, 0, 1, 1),)
    expected = 0
    for left, top, across, down in passes:
        columns = -(-max(0, file.width - left) // across)
        rows = -(-max(0, file.height - top) // down)
        expected += rows * (1 + (columns * bits + 7) // 8) if columns else 0
    unpacker = zlib.decompressobj()
    try:
        packed = b"".join(body for name, body in chunks if name == b"IDAT")
        length = len(unpacker.decompress(packed, expected + 1))
    except zlib.error:
        return False
    return length == expected and unpacker.eof and not unpacker.unused_data


def _unpacked_profile(body: bytes) -> bytes:
    _, _, packed = body.partition(b"\0")
    try:  # the first byte is the compression method; only 0 (deflate) is defined
        unpacker = zlib.decompressobj()
        profile = unpacker.decompress(packed[1:], MOST_PROFILE)
    except zlib.error:
        return b""
    return profile if unpacker.eof else b""


# --- JPEG ------------------------------------------------------------------------------------


def _segments(data: bytes) -> Iterator[tuple[int, bytes]]:
    """Yield the markers of a JPEG file with their data, up to the end marker."""
    place = len(START)
    while place + 1 < len(data) and data[place] == MARK:
        mark = data[place + 1]
        if mark == MARK:  # fill byte
            place += 1
            continue
        end = place + 2
        if mark not in {END, *ALONE}:
            length = int.from_bytes(data[end : end + 2])
            end += max(length, 2)
            if mark == SCAN:  # followed by entropy-coded data without a length field
                found = NEXT_MARK.search(data, end)
                end = found.start() if found else len(data) + 1
            if end > len(data):
                return
        yield mark, data[place:end]
        if mark == END:
            return
        place = end


def _jpeg(data: bytes) -> ImageFile:
    kept: list[bytes] = [START]
    marks: list[int] = []
    frames: list[tuple[int, tuple[int, ...]]] = []
    profile: list[bytes] = []
    orientation = UPRIGHT
    for number, (mark, segment) in enumerate(_segments(data)):
        if number > MOST_SEGMENTS:
            raise ImageError("the image is too complex")
        body, part = segment[4:], segment
        if mark in FRAMES:
            if len(segment) <= struct.calcsize(FRAME_HEAD):
                raise ImageError(DAMAGED)
            frames.append((mark, struct.unpack_from(FRAME_HEAD, segment)))
        elif mark == EXIF and body.startswith(EXIF_NAME) and orientation == UPRIGHT:
            orientation = _orientation(body.removeprefix(EXIF_NAME))
        elif mark == PROFILE and body.startswith(PROFILE_NAME):
            profile.append(body.removeprefix(PROFILE_NAME))
        elif mark in {JFIF, ADOBE} and mark not in marks:
            part = _about_colours(mark, body)
        elif mark not in TABLES | {SCAN, END}:
            continue
        if mark not in {EXIF, PROFILE}:
            marks.append(mark)
            kept.append(part)
    if not frames:
        raise ImageError(DAMAGED)
    scans = marks.count(SCAN)
    if scans > MOST_SCANS:
        raise ImageError("the image is too complex")
    frame, (depth, height, width, colours) = frames[0]
    is_whole = bool(scans) and marks[-1] == END and len(frames) == 1
    is_usual = is_whole and frame in USUAL_FRAMES and depth == DEPTH and colours in {1, 3}
    # A truncated file is passed to the decoder unchanged, and its result is encoded again.
    plain = b"".join(kept) if is_whole else data
    joined = b"".join(part[2:] for part in sorted(profile, key=lambda part: part[:1]))
    joined = joined if len(joined) <= MOST_PROFILE else b""
    return ImageFile("jpeg", width, height, plain, is_usual, scans, depth, orientation, joined)


def _about_colours(mark: int, body: bytes) -> bytes:
    """Return a segment with colour information, without the data that may follow it."""
    if mark == JFIF and body.startswith(JFIF_NAME) and len(body) >= JFIF_LENGTH:
        body = body[:JFIF_LENGTH] + bytes(2)  # thumbnail size 0 x 0
    elif mark == ADOBE and body.startswith(ADOBE_NAME) and len(body) >= ADOBE_LENGTH:
        body = body[:ADOBE_LENGTH]
    else:
        return b""
    return struct.pack(">BBH", MARK, mark, len(body) + 2) + body


# --- BMP and EXIF ----------------------------------------------------------------------------


def _bmp(data: bytes) -> ImageFile:
    if len(data) < struct.calcsize("<14xIii"):
        raise ImageError(DAMAGED)
    (length,) = struct.unpack_from("<14xI", data)
    is_old = length == struct.calcsize("<IHHHH")
    width, height = struct.unpack_from("<18xHH" if is_old else "<18xii", data)
    return ImageFile("bmp", width, abs(height), data, is_usual=False)


def _orientation(notes: bytes) -> int:
    """Return the orientation from EXIF data; invalid data means upright."""
    order = {b"II*\0": "<", b"MM\0*": ">"}.get(notes[:4])
    if order is None:
        return UPRIGHT
    try:
        (place,) = struct.unpack_from(f"{order}I", notes, 4)
        (count,) = struct.unpack_from(f"{order}H", notes, place)
        for number in range(count):
            tag, kind, _, value = struct.unpack_from(f"{order}HHIH", notes, place + 2 + 12 * number)
            if tag == ORIENTATION and kind == SHORT:
                return value if value in range(1, 9) else UPRIGHT
    except struct.error:  # truncated EXIF data
        pass
    return UPRIGHT
