"""PDF export: a single page with embedded Arial."""

import os
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ariwire.builtin.text import visual
from ariwire.core.base import DataError
from ariwire.core.curves import ImageError
from ariwire.core.drawing import (
    Arc,
    Circle,
    Drawing,
    Image,
    Point,
    Polyline,
    Rect,
    Stroke,
    Text,
    crossed_frame,
)
from ariwire.core.image_file import read
from ariwire.core.raster import decoded
from ariwire.plugins.api import Registry

if TYPE_CHECKING:
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

MM = 72 / 25.4  # PDF points per millimetre
FONTS = {"AriWire": "arial.ttf", "AriWire-Bold": "arialbd.ttf"}


class PdfExporter:
    """A page of the size of the drawing; the output is reproducible."""

    id = "pdf"
    title = "PDF"
    suffixes = (".pdf",)

    def export(self, drawing: Drawing, path: Path) -> None:
        """Write the drawing to a file."""
        # reportlab is slow to import, and plugins are loaded at every program start.
        from reportlab.pdfbase import pdfmetrics  # noqa: PLC0415 (slow import)
        from reportlab.pdfbase.ttfonts import TTFont  # noqa: PLC0415 (slow import)
        from reportlab.pdfgen.canvas import Canvas  # noqa: PLC0415 (slow import)

        for name, file in FONTS.items():
            pdfmetrics.registerFont(TTFont(name, str(_font(file))))
        size = (drawing.width * MM, drawing.height * MM)
        canvas = Canvas(str(path), pagesize=size, invariant=1)
        canvas.setTitle(drawing.title)
        canvas.setCreator("AriWire")
        _Page(canvas, drawing).draw()
        canvas.showPage()
        canvas.save()


class PdfPlugin:
    """Registers the PDF exporter."""

    name = "PDF"
    requires_api = ">=0.1,<0.2"

    def register(self, registry: Registry) -> None:
        """Register the exporter; called once at program start."""
        registry.add_drawing_exporter(PdfExporter())


plugin = PdfPlugin()


def font_folders() -> list[Path]:
    """Return the folders that may contain Arial: system, user, Linux and macOS."""
    folders = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"]
    if local := os.environ.get("LOCALAPPDATA"):
        folders.append(Path(local) / "Microsoft/Windows/Fonts")
    folders.append(Path("/usr/share/fonts/truetype/msttcorefonts"))
    folders.append(Path("/System/Library/Fonts/Supplemental"))
    return folders


def _font(file: str) -> Path:
    for folder in font_folders():
        for name in (file, "Arial.ttf" if file == FONTS["AriWire"] else "Arial Bold.ttf"):
            if (folder / name).is_file():
                return folder / name
    raise DataError(f"the font Arial ({file}) is not installed, and PDF needs it")


class _Page:
    def __init__(self, canvas: "Canvas", drawing: Drawing) -> None:
        self.canvas = canvas
        self.drawing = drawing
        self.images: dict[bytes, ImageReader | None] = {}  # decoded once and embedded once

    def up(self, x: float, y: float) -> Point:
        """Convert to PDF coordinates: points, with the y axis pointing up."""
        return x * MM, (self.drawing.height - y) * MM

    def draw(self) -> None:
        for shape in self.drawing.shapes:
            if isinstance(shape, Text):
                self.text(shape)
            elif not isinstance(shape, Image):
                self.lines(shape)
            elif not self.image(shape):
                for line in crossed_frame(shape):
                    self.lines(line)

    def lines(self, shape: Polyline | Rect | Circle | Arc) -> None:
        fill = None if isinstance(shape, Arc) else shape.fill
        line = self.pen(shape.stroke)
        if fill:
            self.canvas.setFillColor(_color(fill))
        if not line and not fill:
            return
        path = self.canvas.beginPath()
        match shape:
            case Polyline():
                first, *others = (self.up(*point) for point in shape.points)
                path.moveTo(*first)
                for point in others:
                    path.lineTo(*point)
                if fill:
                    path.close()
            case Rect():
                corner = self.up(shape.x, shape.y + shape.height)
                path.rect(*corner, shape.width * MM, shape.height * MM)
            case Circle():
                path.circle(*self.up(shape.x, shape.y), shape.radius * MM)
            case Arc():
                x, y = self.up(shape.x, shape.y)
                radius = shape.radius * MM
                box = (x - radius, y - radius, x + radius, y + radius)
                # Drawing angles run clockwise, PDF angles counterclockwise.
                sweep: Any = shape.end - shape.start  # the type stubs allow only int
                start: Any = -shape.end
                path.arc(*box, startAng=start, extent=sweep)
        self.canvas.drawPath(path, stroke=int(line), fill=int(bool(fill)))

    def image(self, shape: Image) -> bool:
        """Draw an image; return False if it cannot be decoded."""
        if shape.data not in self.images:
            self.images[shape.data] = _readable(shape.data)
        reader = self.images[shape.data]
        if reader is None:
            return False
        self.canvas.saveState()
        self.canvas.translate(*self.up(shape.x, shape.y))
        self.canvas.rotate(-shape.angle)  # PDF angles run counterclockwise
        width, height = shape.width * MM, shape.height * MM
        self.canvas.drawImage(reader, 0, -height, width, height, mask="auto")
        self.canvas.restoreState()
        return True

    def pen(self, stroke: Stroke) -> bool:
        """Set the pen; return False for zero width, which PDF would draw as a hairline."""
        if stroke.width <= 0:
            return False
        self.canvas.setStrokeColor(_color(stroke.color))
        self.canvas.setLineWidth(stroke.width * MM)
        self.canvas.setDash([length * MM for length in stroke.dash])
        return True

    def text(self, shape: Text) -> None:
        self.canvas.setFillColor(_color(shape.color))
        self.canvas.setFont("AriWire-Bold" if shape.bold else "AriWire", shape.size * MM)
        place = self.up(shape.x, shape.y)
        if not shape.angle:
            self.canvas.drawString(*place, visual(shape.text))
            return
        self.canvas.saveState()
        self.canvas.translate(*place)
        self.canvas.rotate(-shape.angle)  # PDF angles run counterclockwise
        self.canvas.drawString(0, 0, visual(shape.text))
        self.canvas.restoreState()


def _readable(data: bytes) -> "ImageReader | None":
    """Return an image for reportlab, or None if it is damaged."""
    from reportlab.lib.utils import ImageReader  # noqa: PLC0415 (only needed for images)

    try:
        photo = decoded(data)
    except ImageError:
        return None
    if "transparency" in photo.info:  # colour-key transparency, which reportlab ignores
        return ImageReader(photo.convert("RGBA"))
    return ImageReader(BytesIO(read(data).plain))  # without metadata, which may be damaged


def _color(code: str) -> tuple[float, float, float]:
    number = int(code.removeprefix("#"), 16)
    return (number >> 16) / 255, (number >> 8 & 255) / 255, (number & 255) / 255
