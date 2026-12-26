"""Puts Exif data, colour profiles and other parts into image files, valid and invalid ones."""

import struct
import zlib

THUMBNAIL = b"A small copy of the photo as it was before".ljust(48)


def chunk(name: bytes, data: bytes) -> bytes:
    """Return a PNG chunk with a correct CRC."""
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def with_chunk(png: bytes, name: bytes, data: bytes, *, before: bytes = b"IDAT") -> bytes:
    """Insert a chunk into a PNG file, in front of the first chunk with the name ``before``."""
    place = png.index(before) - 4
    return png[:place] + chunk(name, data) + png[place:]


def segment(mark: int, data: bytes) -> bytes:
    """Return a JPEG segment."""
    return struct.pack(">BBH", 0xFF, mark, len(data) + 2) + data


def with_segment(jpeg: bytes, mark: int, data: bytes) -> bytes:
    """Insert a segment at the beginning of a JPEG file."""
    return jpeg[:2] + segment(mark, data) + jpeg[2:]


def without_segment(jpeg: bytes, mark: int) -> bytes:
    """Remove the first segment of a kind from a JPEG file."""
    start = jpeg.index(bytes((0xFF, mark)))
    return jpeg[:start] + jpeg[start + 2 + int.from_bytes(jpeg[start + 2 : start + 4]) :]


def exif(orientation: int, *before: tuple[int, int, int, bytes], order: str = "<") -> bytes:
    """Return Exif data with the orientation after the entries ``before``.

    An entry is a tag, a type, a count and the four bytes of the value.
    """
    entries = [*before, (0x0112, 3, 1, struct.pack(f"{order}HH", orientation, 0))]
    found = b"".join(struct.pack(f"{order}HHI4s", *entry) for entry in entries)
    head = b"II*\0" if order == "<" else b"MM\0*"
    return head + struct.pack(f"{order}IH", 8, len(entries)) + found + bytes(4)


def profile(*primaries: tuple[float, float, float], gamma: float = 2.2) -> bytes:
    """Return the ICC profile of a display with these XYZ values for red, green and blue."""

    def fixed(*values: float) -> bytes:
        return b"".join(struct.pack(">i", round(value * 65536)) for value in values)

    white = (0.9642, 1.0, 0.8249)
    curve = b"curv" + struct.pack(">4xIH2x", 1, round(gamma * 256))
    name = b"desc" + struct.pack(">4xI", 5) + b"Test\0" + bytes(79)
    tags = [
        (b"desc", name),
        (b"cprt", b"text\0\0\0\0none\0\0\0\0"),
        (b"wtpt", b"XYZ \0\0\0\0" + fixed(*white)),
    ]
    for letter, colour in zip((b"r", b"g", b"b"), primaries, strict=True):
        tags.append((letter + b"XYZ", b"XYZ \0\0\0\0" + fixed(*colour)))
        tags.append((letter + b"TRC", curve))
    table, body = struct.pack(">I", len(tags)), b""
    for tag, data in tags:
        table += tag + struct.pack(">II", 132 + 12 * len(tags) + len(body), len(data))
        body += data
    head = b"\0\0\0\0\2\x10\0\0mntrRGB XYZ " + bytes(12) + b"acsp" + bytes(28) + fixed(*white)
    whole = head + bytes(48) + table + body
    return struct.pack(">I", len(whole) + 4) + whole


DISPLAY_P3 = profile(
    (0.51512, 0.2412, -0.00105), (0.29198, 0.69225, 0.04189), (0.1571, 0.06657, 0.78407)
)
USUAL = profile(  # the primaries of sRGB
    (0.43607, 0.22249, 0.01392), (0.38515, 0.71687, 0.09708), (0.14307, 0.06061, 0.7141)
)
