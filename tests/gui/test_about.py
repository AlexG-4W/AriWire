"""The program icon and the About window with the licences."""

from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from ariwire import about
from ariwire.app import icons
from ariwire.app.main_window import MainWindow

# Extra pixels per column: the Windows 11 style elides text in a cell of the width it asks for.
# Measured with this window at 100, 150 and 200 % scaling; the offscreen style does not show it.
NEEDED = 6


def test_about_is_in_the_help_menu(window: MainWindow) -> None:
    assert window.actions_["about"] in window.menus["help"].actions()
    window.actions_["about"].trigger()
    assert about.version() in window.about_dialog.title.text()


def test_every_library_shows_its_licence(window: MainWindow) -> None:
    dialog = window.open_about()
    table = dialog.table
    libraries = about.libraries()
    rows = [
        [item.text() if (item := table.item(row, column)) else "" for column in range(3)]
        for row in range(table.rowCount())
    ]
    assert rows == [[item.name, item.version, item.licence] for item in libraries]
    for row, library in enumerate(libraries):
        table.setCurrentCell(row, 0)
        assert dialog.text.toPlainText().strip() == library.text.strip(), library.name


def test_no_name_is_cut(window: MainWindow) -> None:
    table = window.open_about().table
    for column in range(2):
        assert table.columnWidth(column) >= table.sizeHintForColumn(column) + NEEDED


def test_the_keyboard_is_enough(window: MainWindow, qtbot: QtBot) -> None:
    dialog = window.open_about()
    assert dialog.text.isReadOnly()
    assert dialog.text.toPlainText(), "the first library is chosen"
    with qtbot.waitSignal(dialog.finished):
        dialog.buttons.rejected.emit()


def test_the_program_has_an_icon(window: MainWindow, qapp: QApplication) -> None:
    assert window.isWindow()
    assert not qapp.windowIcon().isNull()
    for size in icons.PROGRAM_SIZES:
        image = icons.program_image(size)
        assert (image.width(), image.height()) == (size, size)
        colors = {image.pixel(x, y) for x in range(size) for y in range(size)}
        assert len(colors) > 3, f"size {size} is empty"
