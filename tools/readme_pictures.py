"""Makes the example project and the pictures of the README.

``uv run python tools/readme_pictures.py`` writes ``examples/*.ariwire`` and
``docs/images/readme/*.png``. The windows are rendered off screen at 1.5 pixels per logical unit.
"""

import argparse
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from ariwire import services
from ariwire.app.canvas import DrawingView, fill_scene
from ariwire.app.grid import Grid
from ariwire.app.language import install_language
from ariwire.app.main_window import MainWindow
from ariwire.core.drawing import Drawing
from ariwire.core.model import Harness
from ariwire.core.parts import CableType, ConnectorType
from ariwire.core.picture import Picture
from ariwire.core.validation import validate
from ariwire.library.svg_picture import svg_to_picture

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
PICTURES = ROOT / "docs/images/readme"
SIZE = (1600, 1000)
BORDER = "#c8ccd1"  # separates a light window from the white page
PIXELS_PER_MM = 6
LANGUAGES = ("en", "ru")
SENSOR_PINS = ("1", "3", "4")
Pins = tuple[tuple[str, str, str, str], ...]  # number, signal, role, description


@dataclass(frozen=True)
class Words:
    """The texts of the example in one language."""

    file: str
    name: str
    description: str
    author: str
    notes: tuple[str, ...]
    change: str
    labels: tuple[str, str, str, str, str]
    types: tuple[str, str, str, str]
    cables: tuple[str, str]
    parts: tuple[str, str]
    signals: tuple[str, ...]


WORDS = {
    "en": Words(
        file="servo-axis.ariwire",
        name="Servo axis, sensor harness",
        description="Example project, all data are invented",
        author="A. Author",
        notes=(
            "Connect the shield of W1 at the controller only.",
            "Label both ends of each cable.",
        ),
        change="First issue",
        labels=("Controller", "Encoder", "Limit switch", "Home switch", "Supply 24 V"),
        types=(
            "D-Sub, 15 contacts", "Circular, 5 contacts", "Circular, 3 contacts",
            "Rectangular, 2 contacts",
        ),
        cables=("5 x 0.25 mm², shielded", "3 x 0.34 mm²"),
        parts=("Corrugated tube, 10 mm", "Heat shrink label"),
        signals=(
            "Channel A", "Channel B", "Zero pulse", "Supply", "Ground", "End of travel",
            "Reference point", "Sensor supply", "Cable shield", "Sensor ground",
        ),
    ),
    "ru": Words(
        file="servo-axis-ru.ariwire",
        name="Ось станка, жгут датчиков",
        description="Пример проекта, все данные придуманы",
        author="А. Автор",
        notes=(
            "Экран W1 соединить только со стороны контроллера.",
            "Маркировать оба конца кабелей.",
        ),
        change="Первый выпуск",
        labels=("Контроллер", "Энкодер", "Концевик", "Датчик нуля", "Питание 24 В"),
        types=(
            "D-Sub, 15 контактов", "Круглый, 5 контактов", "Круглый, 3 контакта",
            "Прямоугольный, 2 контакта",
        ),
        cables=("5 x 0,25 мм², экран", "3 x 0,34 мм²"),
        parts=("Гофра, 10 мм", "Термоусадочная бирка"),
        signals=(
            "Канал A", "Канал B", "Метка Z", "Питание", "Земля", "Конец хода",
            "Точка отсчёта", "Питание датчиков", "Экран кабеля", "Земля датчиков",
        ),
    ),
}  # fmt: skip


# --- the example -----------------------------------------------------------------------------


def face(width: float, height: float, body: str) -> Picture:
    """Return a picture of a connector from the elements of an SVG image."""
    head = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" '
        f'viewBox="0 0 {width} {height}" stroke-width="0.25" stroke="#000000">'
    )
    picture, issues = svg_to_picture(f"{head}{body}</svg>".encode(), "face.svg")
    if issues:
        raise SystemExit(issues)
    return picture


def contact(x: float, y: float, number: str = "", radius: float = 0.75) -> str:
    """Return a contact with its number above it."""
    text = (
        f'<text x="{x}" y="{y - radius - 0.45}" font-size="1.7" text-anchor="middle" '
        f'fill="#000000" stroke="none">{number}</text>'
    )
    circle = f'<circle cx="{x}" cy="{y}" r="{radius}" fill="#f2c14e" stroke-width="0.15"/>'
    return circle + (text if number else "")


def d_sub() -> Picture:
    """Return the face of a D-Sub connector with 8 and 7 contacts."""
    shell = (
        '<rect x="0.2" y="0.2" width="39.6" height="13.6" rx="1" fill="#dfe3e8"/>'
        '<circle cx="3.4" cy="7" r="1.5" fill="#ffffff"/><circle cx="36.6" cy="7" r="1.5" '
        'fill="#ffffff"/><path d="M7.2 1.6H32.8L31 12.4H9Z" fill="#ffffff"/>'
    )
    named = {1, 8, 9, 15}
    above = [contact(10.3 + 2.77 * at, 5.2, str(at + 1) if at + 1 in named else "")
             for at in range(8)]  # fmt: skip
    below = [contact(11.7 + 2.77 * at, 9.8, str(at + 9) if at + 9 in named else "")
             for at in range(7)]  # fmt: skip
    return face(40, 14, shell + "".join(above + below))


def circular(contacts: int) -> Picture:
    """Return the face of a round connector with a key and 3 or 5 contacts.

    With 3 contacts the numbers are 1, 3 and 4, as usual for sensors.
    """
    if contacts == len(SENSOR_PINS):
        places = dict(zip(SENSOR_PINS, ((5.4, 7), (10.6, 7), (8, 11.4)), strict=True))
    else:
        corners = ((5.6, 6.4), (10.4, 6.4), (10.4, 11.2), (5.6, 11.2), (8, 8.8))
        places = {str(number): place for number, place in enumerate(corners, 1)}
    shell = (
        '<circle cx="8" cy="8" r="7.8" fill="#dfe3e8"/><circle cx="8" cy="8" r="6.1" '
        'fill="#ffffff"/><path d="M7.2 1.98V3.2H8.8V1.98" fill="#dfe3e8"/>'
    )
    return face(16, 16, shell + "".join(
        contact(x, y, number) for number, (x, y) in places.items()
    ))  # fmt: skip


def power() -> Picture:
    """Return the face of a rectangular connector with two large contacts."""
    shell = (
        '<rect x="0.2" y="1.2" width="15.6" height="9.6" rx="0.8" fill="#dfe3e8"/>'
        '<rect x="6" y="0.2" width="4" height="1" fill="#dfe3e8"/>'
        '<rect x="1.7" y="3.6" width="5.4" height="5.4" fill="#ffffff"/>'
        '<rect x="8.9" y="3.6" width="5.4" height="5.4" fill="#ffffff"/>'
    )
    return face(16, 11, shell + contact(4.4, 6.9, "1", 1.1) + contact(11.6, 6.9, "2", 1.1))


def example(language: str) -> Harness:
    """Return the example in one language."""
    words = WORDS[language]
    about = words.signals
    controller: Pins = (
        ("1", "ENC_A", "in", about[0]), ("2", "ENC_B", "in", about[1]),
        ("3", "ENC_Z", "in", about[2]), ("4", "+5V", "pwr", about[3]),
        ("5", "GND", "gnd", about[4]), ("6", "LIMIT", "in", about[5]),
        ("7", "HOME", "in", about[6]), ("8", "+24V", "pwr", about[7]),
        ("9", "SHIELD", "", about[8]), ("10", "0V", "gnd", about[9]),
    )  # fmt: skip
    encoder: Pins = (
        ("1", "+5V", "pwr", about[3]), ("2", "ENC_A", "out", about[0]),
        ("3", "GND", "gnd", about[4]), ("4", "ENC_B", "out", about[1]),
        ("5", "ENC_Z", "out", about[2]),
    )  # fmt: skip
    limit: Pins = (("1", "+24V", "pwr", about[7]), ("3", "0V", "gnd", about[9]),
                   ("4", "LIMIT", "out", about[5]))  # fmt: skip
    home: Pins = (("1", "+24V", "pwr", about[7]), ("3", "0V", "gnd", about[9]),
                  ("4", "HOME", "out", about[6]))  # fmt: skip
    supply: Pins = (("1", "+24V", "pwr", about[7]), ("2", "0V", "gnd", about[9]))
    places = (("DSUB-15", "N1", controller), ("CIRC-5", "N3", encoder), ("CIRC-3", "N5", limit),
              ("CIRC-3", "N6", home), ("PWR-2", "N7", supply))  # fmt: skip
    pictures = (d_sub(), circular(5), circular(3), power())
    kinds: tuple[tuple[str, tuple[str, ...] | Pins], ...] = (
        ("DSUB-15", tuple(str(number) for number in range(1, 16))),
        ("CIRC-5", encoder),
        ("CIRC-3", SENSOR_PINS),
        ("PWR-2", supply),
    )
    joints = (
        ("W1:1", "X1.1", "X2.2"), ("W1:2", "X1.2", "X2.4"), ("W1:3", "X1.3", "X2.5"),
        ("W1:4", "X1.4", "X2.1"), ("W1:5", "X1.5", "X2.3"), ("W1:shield", "X1.9", "N3"),
        ("W2:3", "X1.6", "X3.4"), ("W2:1", "SP1", "X3.1"), ("W2:2", "SP2", "X3.3"),
        ("W3:3", "X1.7", "X4.4"), ("W3:1", "SP1", "X4.1"), ("W3:2", "SP2", "X4.3"),
        ("L1", "X5.1", "SP1"), ("L2", "X5.2", "SP2"), ("L3", "X1.8", "SP1"), ("L4", "X1.10", "SP2"),
    )  # fmt: skip
    segments = (("N1", "N2", 250), ("N2", "N3", 1800), ("N2", "N4", 900), ("N4", "N5", 300),
                ("N4", "N6", 450), ("N2", "N7", 400))  # fmt: skip
    issued = date(2026, 12, 26).isoformat()
    plain = {
        "name": words.name,
        "number": "AX-100",
        "revision": "A",
        "description": words.description,
        "author": words.author,
        "date": issued,
        "revisions": [
            {"revision": "A", "date": issued, "description": words.change, "author": words.author}
        ],
        "notes": words.notes,
        "connector_types": [
            {
                "part_number": number,
                "description": text,
                "pins": [pin_of(pin) for pin in pins],
                "picture": picture.model_dump(mode="json"),
            }
            for (number, pins), text, picture in zip(kinds, words.types, pictures, strict=True)
        ],
        "cable_types": [
            {
                "part_number": number,
                "description": text,
                "shielded": is_shielded,
                "outer_diameter_mm": diameter,
                "cores": [
                    {"id": str(at), "color": color, "area_mm2": area}
                    for at, color in enumerate(colors, 1)
                ],
            }
            for number, text, is_shielded, diameter, area, colors in (
                ("CABLE-5X0.25-SH", words.cables[0], True, 5.6, 0.25,
                 ("WH", "BN", "GN", "YE", "GY")),
                ("CABLE-3X0.34", words.cables[1], False, 4.4, 0.34, ("BN", "BU", "BK")),
            )
        ],
        "nodes": [{"id": f"N{at}"} for at in range(1, 8)],
        "segments": [
            {"id": f"S{at}", "start": start, "end": end, "length_mm": length}
            for at, (start, end, length) in enumerate(segments, 1)
        ],
        "connectors": [
            {
                "id": f"X{at}",
                "type": kind,
                "node": node,
                "label": label,
                "signals": [
                    {"pin": pin, "name": name, "role": role or None, "description": text}
                    for pin, name, role, text in pins
                ],
            }
            for at, ((kind, node, pins), label) in enumerate(
                zip(places, words.labels, strict=True), 1
            )
        ],
        "splices": [
            {"id": "SP1", "node": "N2", "label": "+24V"},
            {"id": "SP2", "node": "N2", "label": "0V"},
        ],
        "cables": [
            {"id": "W1", "type": "CABLE-5X0.25-SH"},
            {"id": "W2", "type": "CABLE-3X0.34"},
            {"id": "W3", "type": "CABLE-3X0.34"},
        ],
        "wires": [
            {"id": name, "color": color, "area_mm2": 0.75, "outer_diameter_mm": 2.4}
            for name, color in (("L1", "RD"), ("L2", "BU"), ("L3", "RD"), ("L4", "BU"))
        ],
        "connections": [
            {"id": f"C{at}", "conductor": conductor(what), "start": place(one), "end": place(two)}
            for at, (what, one, two) in enumerate(joints, 1)
        ],
        "accessories": [
            {"id": "A1", "kind": "conduit", "part_number": "TUBE-10", "quantity": 900, "unit": "mm",
             "description": words.parts[0], "target": {"segment": "S3"}},
            {"id": "A2", "kind": "label", "part_number": "LABEL-HS", "quantity": 6,
             "description": words.parts[1], "target": None},
        ],
        "drawing": {
            "look": 2,
            "language": language,
            "hide_unused_pins": True,
            "connection_table": True,
            "style": "sheet",
        },
    }  # fmt: skip
    return Harness.from_plain(plain, words.file)


def pin_of(pin: str | tuple[str, str, str, str]) -> dict[str, object]:
    """Return a contact of a type, with or without its usual signal."""
    if isinstance(pin, str):
        return {"number": pin}
    number, name, role, text = pin
    return {"number": number, "name": name, "role": role or None, "description": text}


def conductor(text: str) -> dict[str, object]:
    """Return a core, a shield or a loose wire."""
    cable, _, core = text.partition(":")
    if not core:
        return {"wire": cable}
    return {"shield": cable} if core == "shield" else {"cable": cable, "core": core}


def place(text: str) -> dict[str, str]:
    """Return a contact, a splice or a free end at a node."""
    name, _, pin = text.partition(".")
    if pin:
        return {"connector": name, "pin": pin}
    return {"node": name} if name.startswith("N") else {"splice": name}


# --- the pictures ----------------------------------------------------------------------------


def save(picture: Image.Image, name: str) -> None:
    """Write a PNG file with a thin border. A palette would change the wire colours."""
    framed = ImageOps.expand(picture.convert("RGB"), 2, BORDER)
    framed.save(PICTURES / f"{name}.png", optimize=True)


def converted(image: QPixmap | QImage) -> Image.Image:
    """Return an image of Qt as one of Pillow."""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    plain = QPixmap.fromImage(image) if isinstance(image, QImage) else image
    plain.save(buffer, "PNG")
    found = Image.open(BytesIO(buffer.data().data()))
    found.load()
    return found


def drawn(drawing: Drawing) -> Image.Image:
    """Return a drawing as the exporters show it."""
    size = (int(drawing.width * PIXELS_PER_MM), int(drawing.height * PIXELS_PER_MM))
    image = QImage(*size, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    scene = fill_scene(drawing)
    scene.render(painter, QRectF(image.rect()), scene.sceneRect())
    painter.end()
    return converted(image)


def grab(widget: QWidget, name: str) -> None:
    """Save a window as it is."""
    for _ in range(3):  # layouts settle in several steps
        QApplication.processEvents()
    save(converted(widget.grab()), name)


def width(window: MainWindow, properties: int) -> None:
    """Set the width of the panel with the properties."""
    window.resizeDocks([window.docks["properties"]], [properties], Qt.Orientation.Horizontal)


def columns(grid: Grid, *widths: int) -> None:
    """Set the widths of the first columns; the last one takes the rest."""
    for column, size in enumerate(widths):
        grid.view.setColumnWidth(column, size)


def zoom(view: DrawingView, *kinds: str) -> None:
    """Show the part of a drawing that has objects of these kinds."""
    QApplication.processEvents()
    area = QRectF()
    for item in view.scene().items():
        if (item.data(0) or ("",))[0] in kinds:
            area = area.united(item.sceneBoundingRect())
    view.fits = False
    view.fitInView(area.adjusted(-6, -12, 6, 6), Qt.AspectRatioMode.KeepAspectRatio)
    view.zoomed.emit()


def take(language: str, home: Path) -> None:
    """Take all pictures in one language."""
    project = EXAMPLES / WORDS[language].file
    workspace = services.open_workspace(home)
    harness = services.open_project(project)
    parts: list[ConnectorType | CableType] = [*harness.connector_types, *harness.cable_types]
    for part in parts:
        workspace, _ = services.save_part(workspace, home, part)
    for scheme in (Qt.ColorScheme.Light, Qt.ColorScheme.Dark):
        QGuiApplication.styleHints().setColorScheme(scheme)
        workspace = services.open_workspace(home)
        settings = {"theme": scheme.name.lower(), "language": language}
        workspace = services.change_settings(workspace, home, settings)
        window = MainWindow(workspace, home)
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.resize(*SIZE)
        window.show()
        window.open_project(project)
        window.resizeDocks([window.docks["problems"]], [90], Qt.Orientation.Vertical)
        if scheme is Qt.ColorScheme.Light:
            window.selection.set(("connectors", "X2"))
            width(window, 500)
            columns(window.properties.pinout.grid, 45, 80, 95, 120)
            grab(window, f"window-{language}")
            window.selection.set(("connections", "C9"))
            window.tabs.setCurrentWidget(window.connections)
            width(window, 330)
            columns(window.connections.grid, 60, 90, 150, 105, 75, 120, 100)
            grab(window, f"connections-{language}")
            save(drawn(services.draw(workspace, harness)), f"sheet-{language}")
        else:
            window.selection.set(("segments", "S3"))
            window.tabs.setCurrentWidget(window.topology)
            width(window, 400)
            zoom(window.topology, "connectors", "nodes", "segments")
            grab(window, f"topology-{language}")
        window.close()


def main() -> int:
    """Write the examples, then the pictures."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--language", choices=LANGUAGES, help="only one language")
    chosen = parser.parse_args().language
    if chosen is None:  # Qt keeps the translation, so every language needs a process
        return max(
            subprocess.run((sys.executable, __file__, "--language", name), check=False).returncode
            for name in LANGUAGES
        )
    EXAMPLES.mkdir(exist_ok=True)
    PICTURES.mkdir(parents=True, exist_ok=True)
    harness = example(chosen)
    if issues := validate(harness):
        raise SystemExit([issue.message for issue in issues])
    services.save_project(harness, EXAMPLES / WORDS[chosen].file)
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"  # the same pixels on every screen
    os.environ["QT_SCALE_FACTOR"] = "1.5"
    application = QApplication([])
    install_language(application, chosen)
    with tempfile.TemporaryDirectory() as folder:
        take(chosen, Path(folder))
    for path in sorted(PICTURES.glob(f"*-{chosen}.png")):
        print(f"{path.relative_to(ROOT).as_posix()}: {path.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
