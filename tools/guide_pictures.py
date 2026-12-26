"""Makes the pictures of the user guide: ``uv run python tools/guide_pictures.py``.

It performs the steps of ``docs/user-guide.md`` in an off-screen window and stops at a step that
does not give the expected result.
"""

import sys
import tempfile
from io import BytesIO
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, QPoint, QPointF, QSignalBlocker, Qt
from PySide6.QtGui import QMouseEvent, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QWidget

from ariwire import services
from ariwire.app.canvas import DrawingView
from ariwire.app.fields import TextEditor
from ariwire.app.grid import Grid
from ariwire.app.language import install_language
from ariwire.app.main_window import MainWindow
from ariwire.app.properties import Row
from ariwire.app.questions import Questions
from ariwire.core.drawing import Owner

ROOT = Path(__file__).resolve().parent.parent
PICTURES = ROOT / "docs/images/guide"
SIZE = (1180, 720)
COLORS = 256  # a palette makes the files several times smaller
NAME = "Кабель стенда.ariwire"
Rows = tuple[tuple[str, str, str], ...]
STAND: Rows = (
    ("+24V", "питание", "Питание платы"),
    ("START", "выход", "Пуск"),
    ("READY", "вход", "Готовность"),
    ("GND", "земля", "Общий"),
)
BOARD: Rows = (
    ("+24V", "питание", "Питание платы"),
    ("START", "вход", "Пуск"),
    ("READY", "выход", "Готовность"),
    ("GND", "земля", "Общий"),
)
SHOWN_FOLDER = "D:\\Жгуты"  # shown instead of the temporary folder


class Files(Questions):
    """Replaces the native file dialog."""

    file: Path

    def file_to_save(self, title: str, name: str, filters: str) -> Path:
        """Return the prepared name."""
        return self.file


def main() -> int:
    """Go through the guide."""
    application = QApplication([])
    install_language(application, "ru")
    setattr(QDialog, "open", show_unseen)  # noqa: B010 (only in this tool)
    PICTURES.mkdir(parents=True, exist_ok=True)
    for old in PICTURES.glob("*.png"):
        old.unlink()
    with tempfile.TemporaryDirectory() as folder:
        # The folder is seen in the window for the export.
        projects = Path(folder) / "Жгуты"
        projects.mkdir()
        Guide(Path(folder), projects).go()
    for path in sorted(PICTURES.iterdir()):
        print(f"{path.relative_to(ROOT).as_posix()}: {path.stat().st_size // 1024} KB")
    return 0


def show_unseen(dialog: QDialog) -> None:
    """Show a dialog without a screen."""
    dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    dialog.show()


class Guide:
    """The steps of the guide; each one does what the text says and takes a picture."""

    def __init__(self, home: Path, projects: Path) -> None:
        workspace = services.open_workspace(home)
        workspace = services.change_settings(workspace, home, {"theme": "light", "language": "ru"})
        self.projects = projects
        self.window = MainWindow(workspace, home)
        self.window.questions = Files(self.window)
        self.window.questions.file = projects / NAME
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.window.resize(*SIZE)
        self.window.show()

    def go(self) -> None:
        """Do everything in the order of the guide."""
        self.start()
        self.add_connectors()
        self.fill_contacts()
        self.join_with_a_cable()
        self.set_the_length()
        self.make_the_sheet()
        self.save_and_export()

    def start(self) -> None:
        """An empty window, then a new project."""
        self.save("1-start")
        self.window.welcome_buttons["new"].click()

    def add_connectors(self) -> None:
        """Two connectors and a cable from the library."""
        window = self.window
        for _ in range(2):
            window.actions_["connector"].trigger()
            # Typed instead of set: the program must have cleared the previous text.
            QTest.keyClicks(window.library.search, "dsub")
            QTest.keyClick(window.library.search, Qt.Key.Key_Return)
        window.actions_["cable"].trigger()
        QTest.keyClicks(window.library.search, "4x0.5")
        window.library.add_button.click()
        harness = window.document.harness
        names = [item.id for item in harness.connectors] + [item.id for item in harness.cables]
        expect(names == ["X1", "X2", "W1"], f"there are {names}")
        window.selection.set(())
        self.save("2-library")
        window.left.setCurrentWidget(window.tree)

    def fill_contacts(self) -> None:
        """The label and the contacts of both connectors."""
        self.make_properties(430)
        for name, label, contacts in (("X2", "Плата", BOARD), ("X1", "Стенд", STAND)):
            self.click(self.window.view, ("connectors", name), name)
            self.fill("label", label)
            grid = self.window.properties.pinout.grid
            write(grid, contacts)
        self.save("3-contacts")
        self.make_properties(300)

    def join_with_a_cable(self) -> None:
        """Three cores at once, the fourth one with the mouse."""
        window = self.window
        dialog = window.editing.join_range()
        dialog.pins[0].setCurrentText("1")
        dialog.pins[1].setCurrentText("1")
        dialog.count.setValue(3)
        choose(dialog.cable, "W1")
        self.save("4-row", dialog)
        dialog.accept()
        window.actions_["wire"].trigger()
        choose(window.conductor.box, "W1:4")
        window.selection.set(())
        QApplication.processEvents()
        view = window.view
        start, end = (place_of(view, ("connectors", name, "4"), "4") for name in ("X1", "X2"))
        self.drag(start, end)
        window.actions_["wire"].trigger()
        expect(len(window.document.harness.connections) == 4, "a wire is not drawn")
        self.save("5-wires")

    def click(self, view: DrawingView, owner: Owner, text: str) -> None:
        """Click on an object where it has a text that begins like this."""
        QApplication.processEvents()  # the drawing may have to move first
        self.click_at(view, place_of(view, owner, text))
        expect(self.window.selection.owner[:2] == owner[:2], f"a click does not select {text}")

    def click_at(self, view: DrawingView, place: QPoint) -> None:
        """Click on a drawing."""
        QApplication.processEvents()
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=place)
        QApplication.processEvents()

    def drag(self, start: QPoint, end: QPoint) -> None:
        """Draw a wire with the mouse."""
        port = self.window.view.viewport()
        QTest.mousePress(port, Qt.MouseButton.LeftButton, pos=start)
        for place in ((start + end) / 2, end):
            event = QMouseEvent(
                QMouseEvent.Type.MouseMove,
                QPointF(place),
                QPointF(port.mapToGlobal(place)),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            QApplication.sendEvent(port, event)
        QTest.mouseRelease(port, Qt.MouseButton.LeftButton, pos=end)

    def set_the_length(self) -> None:
        """The segment on the tab with the topology."""
        window = self.window
        window.tabs.setCurrentWidget(window.topology)
        self.click(window.topology, ("segments", "S1"), "S1")
        self.fill("length_mm", "1,2 м")
        self.save("6-length")
        window.tabs.setCurrentWidget(window.view)

    def make_the_sheet(self) -> None:
        """The title block and the size of the sheet."""
        view = self.window.view
        # An empty place of the sheet: near its left edge, above the title block.
        self.click_at(view, view.mapFromScene(view.sceneRect().center()) - QPoint(150, -60))
        expect(not self.window.selection.owner, "a click on the empty sheet selects something")
        self.fill("name", "Кабель стенда")
        self.fill("number", "ТЕСТ-001")
        self.fill("author", "Иванов")
        drawing = self.window.document.harness.drawing
        expect(drawing.style == "sheet", "a new project has no title block")
        self.save("7-sheet")

    def save_and_export(self) -> None:
        """The project and the drawing in PDF."""
        window = self.window
        window.actions_["save"].trigger()
        dialog = window.output.export()
        dialog.format.put("drawing/pdf")
        dialog.folder.setText(str(self.projects))
        order = dialog.order()
        with QSignalBlocker(dialog.folder):
            dialog.folder.setText(SHOWN_FOLDER)
            dialog.shown.setText(str(Path(SHOWN_FOLDER) / order.path.name))
            self.save("8-export", dialog)
            dialog.folder.setText(str(self.projects))
        dialog.accept()
        window.exports.wait()
        QApplication.processEvents()
        for path in (self.projects / NAME, (self.projects / NAME).with_suffix(".pdf")):
            expect(path.is_file(), f"{path.name} is not written")
        expect(not window.issues, f"there are problems: {window.issues}")
        window.close()

    # --- hands -----------------------------------------------------------------------------

    def make_properties(self, width: int) -> None:
        """Move the border between the drawing and the properties."""
        panel = self.window.docks["properties"]
        self.window.resizeDocks([panel], [width], Qt.Orientation.Horizontal)

    def rows(self) -> list[Row]:
        """Return the fields of the properties."""
        return [row for section in self.window.properties.sections for row in section.rows]

    def fill(self, name: str, text: str) -> None:
        """Type into a field of the properties."""
        editor = next(row.editor for row in self.rows() if row.name == name)
        if not isinstance(editor, TextEditor):
            raise TypeError(name)
        editor.line.setText(text)
        QTest.keyClick(editor.line, Qt.Key.Key_Return)

    def save(self, name: str, widget: QWidget | None = None) -> None:
        """Save the window or a dialog as it is now."""
        for _ in range(3):
            QApplication.processEvents()
        self.window.statusBar().clearMessage()
        save_picture((widget or self.window).grab(), PICTURES / f"{name}.png")


def write(grid: Grid, rows: Rows) -> None:
    """Fill the table of contacts without the clipboard."""
    cells = {
        (row, column): text
        for row, texts in enumerate(rows)
        for column, text in enumerate(texts, start=1)
    }
    expect(grid.change(cells), grid.message.text())


def expect(is_done: object, text: str) -> None:
    """Stop if a step of the guide has failed."""
    if not is_done:
        raise SystemExit(f"the guide is wrong: {text}")


def choose(box: QComboBox, text: str) -> None:
    """Choose the first line that has ``text``."""
    number = box.findText(text, Qt.MatchFlag.MatchContains)
    expect(number >= 0, f"there is no {text}")
    box.setCurrentIndex(number)
    box.activated.emit(number)


def place_of(view: DrawingView, owner: Owner, text: str) -> QPoint:
    """Return the point of the view where a text of an object is."""
    for item in view.scene().items():
        if (item.data(0) or ()) == owner and getattr(item, "text", str)().startswith(text):
            return view.mapFromScene(item.sceneBoundingRect().center())
    raise AssertionError(owner)


def save_picture(pixmap: QPixmap, path: Path) -> None:
    """Write a small PNG file."""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buffer, "PNG")
    with Image.open(BytesIO(buffer.data().data())) as picture:
        few = picture.convert("RGB").quantize(COLORS, dither=Image.Dither.NONE)
        few.save(path, optimize=True)


if __name__ == "__main__":
    sys.exit(main())
