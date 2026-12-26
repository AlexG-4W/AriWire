"""Saves pictures of the window and of every test drawing in ``build/screens/``.

``uv run python tools/screenshots.py``. The windows are not shown on the screen.
"""

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtWidgets import QApplication, QDialog

from ariwire import services
from ariwire.app.canvas import fill_scene
from ariwire.app.language import install_language
from ariwire.app.main_window import MainWindow
from ariwire.core.drawing import Drawing

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = sorted((ROOT / "tests/fixtures").glob("projects*/*.ariwire"))
SCREENS = ROOT / "build/screens"
SIZES = ((1024, 640), (1366, 768), (1920, 1080))
PIXELS_PER_MM = 6
BROKEN = ROOT / "tests/fixtures/broken/invalid-unknown-pin.ariwire"


def save_drawing(drawing: Drawing, path: Path) -> None:
    """Save a drawing as a PNG picture."""
    scene = fill_scene(drawing)
    size = (int(drawing.width * PIXELS_PER_MM), int(drawing.height * PIXELS_PER_MM))
    image = QImage(*size, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    scene.render(painter, QRectF(), scene.sceneRect())
    painter.end()
    image.save(str(path))


def save_window(window: MainWindow, name: str) -> None:
    """Save the window as it is now."""
    QApplication.processEvents()
    window.grab().save(str(SCREENS / f"{name}.png"))


def new_window(workspace: services.Workspace, home: Path, size: tuple[int, int]) -> MainWindow:
    """Open a window without a screen."""
    window = MainWindow(workspace, home)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.resize(*size)
    window.show()
    return window


def save_states(workspace: services.Workspace, home: Path) -> None:
    """Save the window in both themes and three sizes."""
    for scheme in (Qt.ColorScheme.Light, Qt.ColorScheme.Dark):
        QGuiApplication.styleHints().setColorScheme(scheme)
        workspace = services.change_settings(workspace, home, {"theme": scheme.name.lower()})
        for size in SIZES:
            save_window_states(workspace, home, size, f"window-{scheme.name.lower()}-{size[0]}")


def save_window_states(
    workspace: services.Workspace, home: Path, size: tuple[int, int], name: str
) -> None:
    """Save one window in all its states and then its dialogs."""
    window = new_window(workspace, home, size)
    save_window(window, f"{name}-empty")
    window.open_example()
    window.selection.set(("connectors", "X1", "3"))
    save_window(window, f"{name}-connector")
    window.selection.set(("connections", "C6"))
    window.left.setCurrentWidget(window.library)
    save_window(window, f"{name}-wire")
    window.tabs.setCurrentWidget(window.connections)
    save_window(window, f"{name}-connections")
    window.tabs.setCurrentWidget(window.topology)
    save_window(window, f"{name}-topology")
    if size == SIZES[1]:
        save_dialogs(window, name)
    window.open_project(BROKEN)
    save_window(window, f"{name}-errors")
    window.close()


def save_dialogs(window: MainWindow, name: str) -> None:
    """Save every dialog; they are shown without a screen."""
    part = window.library.part()
    for title, make in (
        ("range", window.editing.join_range),
        ("type", lambda: window.parts.edit_part(part) if part else None),
        ("settings", window.open_settings),
        ("export", window.output.export),
    ):
        dialog = make()
        if dialog is not None:
            QApplication.processEvents()
            dialog.grab().save(str(SCREENS / f"{name}-dialog-{title}.png"))
            dialog.close()


def show_unseen(dialog: QDialog) -> None:
    """Show a dialog without a screen."""
    dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    dialog.show()


def main() -> int:
    """Save all pictures."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--language", choices=("en", "ru"), default="en")
    arguments = parser.parse_args()
    application = QApplication([])
    install_language(application, arguments.language)
    setattr(QDialog, "open", show_unseen)  # noqa: B010 (only in this tool)
    shutil.rmtree(SCREENS, ignore_errors=True)
    SCREENS.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as folder:
        save_all(Path(folder))
    application.processEvents()
    for path in sorted(SCREENS.iterdir()):
        print(path.relative_to(ROOT).as_posix())
    return 0


def save_all(home: Path) -> None:
    """Save the drawings and the windows; ``home`` replaces ``%APPDATA%\\AriWire``."""
    workspace = services.open_workspace(home)
    save_states(workspace, home)
    for project in PROJECTS:
        harness = services.open_project(project)
        save_drawing(services.draw(workspace, harness), SCREENS / f"{project.stem}.png")
        new = services.with_options(harness, look=2, hide_unused_pins=True, language="ru")
        save_drawing(services.draw(workspace, new), SCREENS / f"{project.stem}-look2.png")
        window = new_window(workspace, home, SIZES[1])
        window.open_project(project)
        save_window(window, f"{project.stem}-window")
        window.close()


if __name__ == "__main__":
    sys.exit(main())
