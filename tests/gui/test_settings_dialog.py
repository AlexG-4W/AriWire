"""The settings are saved and take effect at once."""

from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QPalette
from tests.gui.conftest import Answers

from ariwire import services
from ariwire.app import main_window
from ariwire.app.fields import ChoiceEditor, TextEditor
from ariwire.app.language import SCHEMES, set_theme
from ariwire.app.main_window import MainWindow
from ariwire.app.settings_dialog import SettingsDialog
from ariwire.core.edit import get

FIXTURES = Path(__file__).parents[1] / "fixtures"


def put(dialog: SettingsDialog, **values: object) -> None:
    for name, value in values.items():
        editor = dialog.editors[name]
        if isinstance(editor, TextEditor):
            editor.line.setText(str(value))
        else:
            editor.put(value)


def test_new_projects_begin_with_the_settings(window: MainWindow, home: Path) -> None:
    dialog = window.open_settings()
    put(dialog, author="Тест Т.", company="Test", drawing_language="ru", sheet="A3")
    dialog.accept()
    window.new_project()
    harness = window.document.harness
    assert harness.author == "Тест Т."
    assert (harness.drawing.language, harness.drawing.sheet) == ("ru", "A3")
    assert services.open_workspace(home).settings.company == "Test"
    assert window.workspace.company.name == "Test"


@pytest.mark.parametrize("language", ["en", "ru"])
def test_new_drawing_speaks_the_language_of_the_window(window: MainWindow, language: str) -> None:
    dialog = window.open_settings()
    put(dialog, language=language)
    dialog.accept()
    window.new_project()
    assert window.document.harness.drawing.language == language


def test_theme_changes_at_once(window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> None:
    themes: list[str] = []  # the offscreen platform has no theme
    monkeypatch.setattr(main_window, "set_theme", themes.append)
    for theme in ("dark", "light"):
        dialog = window.open_settings()
        put(dialog, theme=theme)
        dialog.accept()
    assert themes == ["dark", "light"]
    for name in SCHEMES:
        set_theme(name)


def test_sheet_is_white_and_icons_are_seen_in_a_dark_window(window: MainWindow) -> None:
    window.show()
    window.open_example()
    light = icon_color(window)
    palette = window.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#202020"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#f0f0f0"))
    window.setPalette(palette)
    picture = window.view.grab().toImage()
    middle = picture.pixelColor(picture.width() // 2, picture.height() // 3)
    assert middle.name() == "#ffffff"
    assert icon_color(window) != light


def icon_color(window: MainWindow) -> str:
    """Return the colour of the first opaque pixel of an icon."""
    picture = window.actions_["new"].icon().pixmap(48, 48).toImage()
    points = [
        picture.pixelColor(x, y) for x in range(picture.width()) for y in range(picture.height())
    ]
    return next(point.name() for point in points if point.alpha() == 255)


def test_lengths_are_shown_and_typed_in_the_chosen_unit(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    dialog = window.open_settings()
    put(dialog, length_unit="cm")
    dialog.accept()
    window.selection.set(("segments", "S1"))
    row = next(row for row in window.properties.sections[0].rows if row.name == "length_mm")
    assert isinstance(row.editor, TextEditor)
    assert row.editor.line.text() == "30"
    row.editor.line.setText("12.5")
    row.editor.edited.emit()
    assert get(window.document.harness, "segments", "S1").length_mm == 125
    window.tabs.setCurrentWidget(window.connections)
    grid = window.connections.grid
    assert [column.title for column in grid.model.columns[-2:]] == ["Extra, cm", "Cut length, cm"]
    assert grid.model.rows[0][7] == "37.5"
    grid.change({(0, 6): "2"})
    assert window.document.harness.connections[0].extra_length_mm == 20
    segments = window.tree.tree.topLevelItem(5)
    first = segments.child(0) if segments is not None else None
    assert first is not None
    assert first.text(0) == "S1 · 12.5 cm"


def test_only_changed_settings_are_written(window: MainWindow, home: Path) -> None:
    dialog = window.open_settings()
    assert dialog.values() == {}
    dialog.accept()
    assert not (home / "settings.json").exists()


def test_logo_and_folders_are_chosen(window: MainWindow, answers: Answers, tmp_path: Path) -> None:
    logo = tmp_path / "logo.svg"
    logo.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9">'
        '<rect width="9" height="9"/></svg>',
        encoding="utf-8",
    )
    answers.file, answers.folder_answer = logo, tmp_path
    dialog = window.open_settings()
    dialog._choose_logo("logo")
    dialog._choose_folder("project_folder")
    dialog.accept()
    assert window.workspace.company.logo is not None
    assert window.folder() == str(tmp_path)
    answers.file = None
    window.choose_project()
    assert answers.asked[-1][2] == str(tmp_path), "the dialog begins there"


def test_failure_to_save_is_explained(window: MainWindow, home: Path) -> None:
    (home / "settings.json").mkdir()
    dialog = window.open_settings()
    put(dialog, author="A")
    dialog.accept()
    assert dialog.isVisible()
    assert dialog.message.text().startswith("⚠")


@pytest.mark.parametrize("name", ["language", "theme", "length_unit", "sheet", "extra_place"])
def test_every_choice_can_be_saved(window: MainWindow, name: str) -> None:
    dialog = window.open_settings()
    editor = dialog.editors[name]
    assert isinstance(editor, ChoiceEditor)
    for number in range(editor.box.count()):
        editor.box.setCurrentIndex(number)
        services.change_settings(window.workspace, window.home, {name: editor.take()})


def test_label_with_an_unknown_field_is_not_saved(window: MainWindow) -> None:
    dialog = window.open_settings()
    put(dialog, label_template="{сигнал}")
    dialog.accept()
    assert "no field сигнал" in dialog.message.text()
    assert window.workspace.settings.label_template == ""
