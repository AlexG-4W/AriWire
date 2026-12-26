"""Toolbar icons and the program icon, defined as inline SVG."""

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

SIZE = 24
SHAPES = {
    "new": "<path d='M6 3h8l4 4v14H6z M14 3v4h4 M9 14h6 M12 11v6'/>",
    "open": "<path d='M3 19V6h6l2 2h8v3 M3 19l3-8h16l-3 8z'/>",
    "save": "<path d='M4 4h13l3 3v13H4z M8 4v5h8V4 M7 20v-7h10v7'/>",
    "undo": "<path d='M8 5L4 9l4 4 M4 9h10a5 5 0 0 1 0 10h-4'/>",
    "redo": "<path d='M16 5l4 4-4 4 M20 9H10a5 5 0 0 0 0 10h4'/>",
    "connector": "<path d='M5 5h9v14H5z M14 9h5 M14 15h5 M8 9h2 M8 15h2'/>",
    "cable": "<path d='M2 9h5 M2 12h5 M2 15h5 M7 7h10v10H7z M17 9h5 M17 12h5 M17 15h5'/>",
    "wire": (
        "<path d='M3 17h5l8-10h5'/><circle cx='3' cy='17' r='1.6'/><circle cx='21' cy='7' r='1.6'/>"
    ),
    "splice": "<path d='M3 12h18 M12 12l7 7'/><circle cx='12' cy='12' r='2.6'/>",
    "export": "<path d='M12 3v11 M8 10l4 4 4-4 M4 17v4h16v-4'/>",
    "fit": "<path d='M4 9V4h5 M20 9V4h-5 M4 15v5h5 M20 15v5h-5 M8 8h8v8H8z'/>",
    "search": "<circle cx='10' cy='10' r='6'/><path d='M15 15l6 6'/>",
    "delete": "<path d='M5 7h14 M9 7V4h6v3 M7 7l1 13h8l1-13 M10 11v6 M14 11v6'/>",
    "print": "<path d='M7 8V3h10v5 M4 8h16v9h-3 M7 17H4V8 M7 14h10v7H7z'/>",
}

# Two connectors and three wires, two of which cross.
PROGRAM = """\
<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'>
<rect x='1' y='1' width='30' height='30' rx='6' fill='#20303f'/>
<g fill='none' stroke-width='2.6'>
<path d='M10 9.5h12' stroke='#e5484d'/>
<path d='M10 16h4c3 0 2 6.5 5 6.5h3' stroke='#f5c542'/>
<path d='M10 22.5h3c3 0 2-6.5 5-6.5h4' stroke='#4cb782'/>
</g>
<rect x='4.5' y='6' width='6' height='20' rx='1.5' fill='#f4f6f8'/>
<rect x='21.5' y='6' width='6' height='20' rx='1.5' fill='#f4f6f8'/>
</svg>"""
PROGRAM_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def program_image(size: int) -> QImage:
    """Return the program icon as a square image; ``size`` is in pixels."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    QSvgRenderer(QByteArray(PROGRAM.encode())).render(painter)
    painter.end()
    return image


def program_icon() -> QIcon:
    """Return the program icon in all window sizes."""
    result = QIcon()
    for size in PROGRAM_SIZES:
        result.addPixmap(QPixmap.fromImage(program_image(size)))
    return result


def icon(name: str, color: QColor) -> QIcon:
    """Return an icon in the given colour, with a faded version for disabled actions."""
    result = QIcon()
    pale = QColor(color)
    pale.setAlphaF(0.35)
    for mode, shade in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, pale)):
        for scale in (1, 2):
            result.addPixmap(_picture(name, shade, SIZE * scale, scale), mode)
    return result


def _picture(name: str, color: QColor, size: int, scale: int) -> QPixmap:
    svg = (
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' "
        f"stroke='{color.name()}' stroke-width='1.7' stroke-linecap='round' "
        f"stroke-linejoin='round' opacity='{color.alphaF():.2f}'>{SHAPES[name]}</svg>"
    )
    pixmap = QPixmap(QSize(size, size))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap
