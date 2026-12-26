"""Long checks with random data: ``uv run python tools/fuzz.py [--seed N] [--count N]``.

First it damages input files. Only two results are allowed: the file is read, or the user
gets a clear error. Then it runs the property tests with many examples.
"""

import argparse
import contextlib
import copy
import faulthandler
import io
import json
import random
import re
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PIL import Image as Pixels
from PIL import ImageCms

from ariwire.builtin.dxf import DxfExporter
from ariwire.builtin.pdf import PdfExporter
from ariwire.builtin.sheet import SheetStyle
from ariwire.builtin.svg import to_svg
from ariwire.builtin.visio import StencilInspector, StencilSource
from ariwire.builtin.wireviz import WireVizImporter
from ariwire.core.base import DataError
from ariwire.core.company import Company
from ariwire.core.diff import diff
from ariwire.core.drawing import Drawing, Image
from ariwire.core.edit import change_harness
from ariwire.core.model import DrawingOptions, Harness
from ariwire.core.picture import PictureImage, drawn
from ariwire.core.raster import is_kept
from ariwire.core.report import bom_report, continuity_report, cut_report, label_report
from ariwire.core.search import find
from ariwire.core.validation import Severity, has_errors, validate
from ariwire.io import project_file
from ariwire.library.package import read_library
from ariwire.library.svg_picture import svg_to_picture
from ariwire.render.build import build_drawing

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = [
    *sorted((ROOT / "tests/fixtures").glob("projects*/*.ariwire")),
    ROOT / "tests/fixtures/photos/photo.ariwire",
    ROOT / "src/ariwire/data/examples/example.ariwire",
]
LIBRARY = ROOT / "src/ariwire/data/libraries/generic"
MAX_SECONDS = 5
MAX_BYTES = 1024**3
FILE_FORMATS_EVERY = 20  # PDF and DXF take longer than all other steps together
VIEWS = (
    {"look": 1},
    {"look": 2, "pinout_table": True, "connection_table": True, "language": "ru"},
    {"look": 2, "hide_unused_pins": True, "sheet": "A3"},
    {"look": 2, "view": "topology"},
)
COMPRESSIONS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA)
STRANGE: tuple[Any, ...] = (
    None, True, 0, -1, 1.5, 1e308, -1e308, 10**400, "", " ", "0", "N1", "X1", "\u0000", "\ud800",
    "\u202eabc", "я" * 5000, [], [[]], {}, {"id": "N1"}, {"wire": "L1"}, {"splice": "SP1"},
)  # fmt: skip
TEXTS = (
    "", " ", "\n", "\t", "'", '"', "[", "]", "{", "}", ":", "- ", "#", "&a ", "*a", "!!int ",
    "!!binary ", "2024-13-45", "0x", "1e999", ".nan", "~", "%", "\x00", "\ufeff", "---\n", "<<: ",
    "[" * 2000, "1" * 5000, "<g>" * 50, "&lt;", "1e400", "A1 1 0 0 1 1e200 0", "C",
    "0x" + "f" * 5000, "x = 0x" + "f" * 5000 + "\n",
)  # fmt: skip
CELLS = (
    "", "0", "-1", "1", "1e6", "-1e6", "1e-300", "1e300", "1.#INF", "nan", "inf", "Themed", "abc",
    "#ff0000", "24", "99999999999999999999", "0;1", "٣", "²", "POLYLINE(0,0,1)", "POLYLINE(,)",
    "Ellipse", "ArcTo", "MoveTo", "EllipticalArcTo", "RelCubBezTo", "Group", "Geometry", "Property",
    "../../x", "rId1", "Hidden", "Name",
)  # fmt: skip


def damage_bytes(source: random.Random, data: bytes) -> bytes:
    """Change, remove or repeat a few random bytes."""
    result = bytearray(data)
    for _ in range(source.randint(1, 5)):
        at = source.randrange(len(result) + 1)
        match source.randrange(4):
            case 0:
                result[at : at + 1] = bytes([source.randrange(256)])
            case 1:
                del result[at : at + source.randint(1, 20)]
            case 2:
                result[at:at] = result[at : at + source.randint(1, 50)]
            case 3:
                del result[at if source.random() < 0.1 else len(result) :]
    return bytes(result)


def damage_text(source: random.Random, text: str) -> bytes:
    """Insert a strange text somewhere, or damage bytes."""
    if source.random() < 0.3:
        return damage_bytes(source, text.encode())
    at = source.randrange(len(text) + 1)
    return (text[:at] + source.choice(TEXTS) + text[at + source.randrange(8) :]).encode()


def damage_cells(source: random.Random, text: str) -> bytes:
    """Put strange values into the cells of a Visio part, or damage the text."""
    if source.random() < 0.2:
        return damage_text(source, text)
    places = [found.span(1) for found in re.finditer(r'="([^"]*)"', text)]
    for start, end in sorted(source.sample(places, min(len(places), 3)), reverse=True):
        value = source.choice(CELLS)
        text = text[:start] + value + text[end:]
    return text.encode()


def damage_values(source: random.Random, data: Any) -> Any:
    """Return JSON data with one value replaced, removed or repeated somewhere inside."""
    if not isinstance(data, dict | list) or not data or source.random() < 0.05:
        return copy.deepcopy(source.choice(STRANGE))
    pairs = list(data.items()) if isinstance(data, dict) else list(enumerate(data))
    at = source.randrange(len(pairs))
    key, value = pairs[at]
    match source.randrange(12):
        case 0:
            del pairs[at]
        case 1:
            pairs.append((key, value))
        case _:
            pairs[at] = (key, damage_values(source, value))
    return dict(pairs) if isinstance(data, dict) else [value for _, value in pairs]


def read_project(source: random.Random, data: bytes, folder: Path, old: Harness) -> None:
    """Open, check and compare a project, and create every output of it."""
    path = folder / "a.ariwire"
    path.write_bytes(data)
    harness = project_file.load(path)
    diff(old, harness)
    diff(harness, old)
    find(harness, "1")
    if has_errors(validate(harness)):
        return
    for make in (bom_report, cut_report, continuity_report):
        make(harness)
    drawings = []
    for view in VIEWS:
        seen = change_harness(harness, drawing=DrawingOptions.model_validate(view))
        drawing = build_drawing(seen)
        drawings += [drawing, SheetStyle().apply(drawing, seen, Company("TEST"))]
    for drawing in drawings:
        to_svg(drawing)
    if source.randrange(FILE_FORMATS_EVERY) == 0:
        drawing = source.choice(drawings)
        PdfExporter().export(drawing, folder / "a.pdf")
        DxfExporter().export(drawing, folder / "a.dxf")
    label_report(harness)  # must be last: a wrong template raises a clear error


def read_archive(data: bytes, folder: Path) -> None:
    """Read a library from a ZIP file."""
    path = folder / "a.zip"
    path.write_bytes(data)
    read_library(path)


def read_wireviz(source: random.Random, data: bytes, folder: Path) -> None:
    """Import, save and use a file; an imported harness must have no errors."""
    path = folder / "a.yml"
    path.write_bytes(data)
    harness, _ = WireVizImporter().load(path)
    errors = [issue for issue in validate(harness) if issue.severity is Severity.ERROR]
    if errors:
        raise AssertionError(errors)
    read_project(source, project_file.dumps(harness).encode(), folder, harness)


def read_image(data: bytes) -> None:
    """Convert an SVG image and draw it."""
    picture, _ = svg_to_picture(data, "a.svg")
    shapes = tuple(drawn(picture, 0, 0, 1))
    to_svg(Drawing("T", picture.width, picture.height, shapes))


def read_stencil(data: bytes, folder: Path) -> None:
    """Describe a stencil, read it and draw every picture."""
    path = folder / "a.vssx"
    path.write_bytes(data)
    list(StencilInspector().inspect(path, names=True))
    library, _ = StencilSource().read(path)
    for part in library.connectors:
        if part.picture is not None:
            shapes = tuple(drawn(part.picture, 0, 0, 1))
            to_svg(Drawing("T", part.picture.width, part.picture.height, shapes))


def read_photo(data: bytes, folder: Path) -> None:
    """Convert an image for a type, and write the unconverted image into every format."""
    box = (0.0, 0.0, 30.0, 20.0)
    with contextlib.suppress(DataError):
        content = PictureImage.of(data, *box).content()
        if not is_kept(content):
            raise AssertionError("a prepared image cannot be kept")
    drawing = Drawing("T", 50, 50, (Image(*box, data, angle=30),))
    to_svg(drawing)
    PdfExporter().export(drawing, folder / "a.pdf")


def with_right_sums(data: bytes) -> bytes:
    """Return a damaged PNG file with the CRC of every chunk corrected."""
    found, place = bytearray(data), 8
    while data.startswith(b"\x89PNG") and place + 12 <= len(data):
        end = place + 8 + int.from_bytes(data[place : place + 4])
        if end + 4 <= len(data):
            found[end : end + 4] = zlib.crc32(data[place + 4 : end]).to_bytes(4)
        place = end + 4
    return bytes(found)


def photos_for_damage() -> list[bytes]:
    """Return images of all kinds and sizes, with and without metadata."""
    colours = Pixels.linear_gradient("L").resize((300, 200))
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    notes = Pixels.Exif()
    notes[0x0112], notes[0x010E] = 6, "notes"  # turned by 90 degrees
    found = []
    for mode, kind, options in (
        ("RGB", "PNG", {}),
        ("RGBA", "PNG", {"dpi": (96, 96)}),
        ("P", "PNG", {"bits": 4}),
        ("I;16", "PNG", {}),
        ("RGB", "JPEG", {"exif": notes}),
        ("L", "JPEG", {"progressive": True}),
        ("CMYK", "JPEG", {}),
        ("RGB", "BMP", {}),
        ("RGB", "PNG", {"exif": notes, "icc_profile": profile}),
        ("RGB", "JPEG", {"exif": notes, "icc_profile": profile}),
    ):
        stream = io.BytesIO()
        colours.convert(mode).save(stream, kind, **options)
        found.append(stream.getvalue())
    return found


def parts_of(name: str) -> dict[str, bytes]:
    """Return the files inside a stencil of the test fixtures."""
    with zipfile.ZipFile(ROOT / f"tests/fixtures/stencils/synthetic-{name}.vssx") as archive:
        return {part: archive.read(part) for part in archive.namelist()}


def packed(files: dict[str, bytes], compression: int = zipfile.ZIP_STORED) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return data.getvalue()


def peak_memory() -> int:
    """Return the peak memory use of the process in bytes."""
    if sys.platform == "win32":
        import ctypes  # noqa: PLC0415 (only on Windows)
        from ctypes import wintypes  # noqa: PLC0415 (only on Windows)

        # PROCESS_MEMORY_COUNTERS: two DWORDs, cb and PageFaultCount, then sizes, of which
        # PeakWorkingSetSize is the first.
        counters = (ctypes.c_size_t * 9)()
        ctypes.cast(counters, ctypes.POINTER(wintypes.DWORD))[0] = ctypes.sizeof(counters)
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        function = kernel.K32GetProcessMemoryInfo
        function.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD)
        function(kernel.GetCurrentProcess(), counters, ctypes.sizeof(counters))
        return int(counters[1])
    import resource  # noqa: PLC0415 (only on other systems)

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024


def run(name: str, count: int, seed: int, attempt: Callable[[random.Random], None]) -> int:
    """Run one kind of damage and return the number of failures."""
    results: Counter[str] = Counter()
    slowest = (0.0, 0)
    for number in range(count):
        source = random.Random(f"{name} {seed} {number}")  # noqa: S311 (not for security)
        faulthandler.dump_traceback_later(MAX_SECONDS, exit=True)  # a hang stops the run
        start = time.perf_counter()
        try:
            attempt(source)
            results["read"] += 1
        except (DataError, OSError):
            results["clear error"] += 1
        except Exception:  # any other exception is a failure
            results["FAILURE"] += 1
            if results["FAILURE"] <= 3:
                print(f"{name}: seed {seed}, attempt {number}")
                print("".join(traceback.format_exc().splitlines(keepends=True)[-6:]))
        faulthandler.cancel_dump_traceback_later()
        slowest = max(slowest, (time.perf_counter() - start, number))
    if not results["read"]:
        print(f"{name}: nothing was read, so the attempts prove nothing")
        results["FAILURE"] += 1
    print(f"{name}: {dict(results)}, slowest {slowest[0]:.2f} s (attempt {slowest[1]})", flush=True)
    return results["FAILURE"]


def main() -> int:
    """Run everything; the exit code is 0 only if nothing has failed."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--count", type=int, default=10_000, help="attempts of every kind")
    parser.add_argument("--files-only", action="store_true", help="without property tests")
    arguments = parser.parse_args()
    projects = [(path.read_bytes(), project_file.load(path)) for path in PROJECTS]
    good = {
        path.relative_to(LIBRARY).as_posix(): path.read_bytes()
        for path in sorted(LIBRARY.rglob("*"))
        if path.is_file()
    }
    parts = [name for name in good if name.endswith(".yaml")]
    foreign = [
        path.read_text(encoding="utf-8")
        for path in sorted((ROOT / "tests/fixtures/wireviz").glob("*.yml"))
    ]
    image = (ROOT / "tests/fixtures/libraries/pictured/images/round-4.svg").read_text("utf-8")
    symbols, photographed = map(parts_of, ("geometry", "photos"))
    stencils = [
        packed(parts, compression)
        for parts in (symbols, photographed)
        for compression in COMPRESSIONS
    ]
    photos = photos_for_damage()
    archives = [packed(good, compression) for compression in COMPRESSIONS]
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        for exporter in (PdfExporter(), DxfExporter()):  # load their libraries before timing starts
            exporter.export(Drawing("T", 10, 10, ()), folder / "first")

        def with_damaged(source: random.Random, file: str) -> None:
            files = {**good, file: damage_text(source, good[file].decode())}
            read_archive(packed(files), folder)

        def with_damaged_part(source: random.Random) -> None:
            file = source.choice(list(symbols))
            files = {**symbols, file: damage_cells(source, symbols[file].decode())}
            read_stencil(packed(files), folder)

        def with_damaged_photo(source: random.Random) -> None:
            file = source.choice([name for name in photographed if "/media/" in name])
            photo = damage_bytes(source, source.choice(photos))
            if source.random() < 0.5:
                photo = with_right_sums(photo)
            read_stencil(packed({**photographed, file: photo}), folder)
            read_photo(photo, folder)

        def with_damaged_bytes(source: random.Random) -> None:
            data, harness = source.choice(projects)
            read_project(source, damage_bytes(source, data), folder, harness)

        def with_damaged_values(source: random.Random) -> None:
            data, harness = source.choice(projects)
            damaged = json.dumps(damage_values(source, json.loads(data))).encode()
            read_project(source, damaged, folder, harness)

        kinds: dict[str, Callable[[random.Random], None]] = {
            "project, bytes": with_damaged_bytes,
            "project, values": with_damaged_values,
            "library.toml": lambda source: with_damaged(source, "library.toml"),
            "yaml": lambda source: with_damaged(source, source.choice(parts)),
            "wireviz": lambda source: read_wireviz(
                source, damage_text(source, source.choice(foreign)), folder
            ),
            "svg": lambda source: read_image(damage_text(source, image)),
            "stencil, bytes": lambda source: read_stencil(
                damage_bytes(source, source.choice(stencils)), folder
            ),
            "stencil, cells": with_damaged_part,
            "photo": with_damaged_photo,
            "zip": lambda source: read_archive(
                damage_bytes(source, source.choice(archives)), folder
            ),
        }
        failures = sum(
            run(kind, arguments.count, arguments.seed, attempt) for kind, attempt in kinds.items()
        )
    peak = peak_memory()
    print(f"peak memory {peak / 1024**2:.0f} MB, seed {arguments.seed}")
    if arguments.files_only:
        return int(bool(failures or peak > MAX_BYTES))
    command = (sys.executable, "-m", "pytest", "-q", "tests/property", "--hypothesis-profile=long")
    properties = subprocess.run(command, cwd=ROOT, check=False).returncode
    return int(bool(failures or peak > MAX_BYTES or properties))


if __name__ == "__main__":
    sys.exit(main())
