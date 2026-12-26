"""Files are written in the background; the last choice is remembered."""

import stat
import threading
from pathlib import Path

import pytest
from pypdf import PdfReader
from pytestqt.qtbot import QtBot
from tests.gui.conftest import Answers

from ariwire import services
from ariwire.app.export_dialog import ExportDialog
from ariwire.app.main_window import MainWindow
from ariwire.core.edit import change_drawing
from ariwire.core.validation import Issue

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture
def opened(window: MainWindow) -> MainWindow:
    window.open_example()
    return window


def export(window: MainWindow, qtbot: QtBot, folder: Path, **choices: object) -> ExportDialog:
    dialog = window.output.export()
    for name in ("format", "view"):
        if name in choices:
            getattr(dialog, name).put(choices[name])
    dialog.folder.setText(str(folder))
    dialog.accept()
    qtbot.waitUntil(lambda: not window.exports.is_working, timeout=30_000)
    return dialog


@pytest.mark.parametrize("suffix", ["pdf", "svg", "dxf"])
def test_every_format_is_written(
    opened: MainWindow, qtbot: QtBot, tmp_path: Path, suffix: str
) -> None:
    export(opened, qtbot, tmp_path, format=f"drawing/{suffix}")
    path = tmp_path / f"Example_ test bench cable.{suffix}"
    assert path.stat().st_size > 1000
    assert str(path) in opened.statusBar().currentMessage()


def test_view_and_tables_are_only_for_the_file(
    opened: MainWindow, qtbot: QtBot, tmp_path: Path, home: Path
) -> None:
    before = opened.document.harness
    dialog = opened.output.export()
    dialog.format.put("drawing/pdf")
    dialog.view.put("topology")
    dialog.tables["connection_table"].setChecked(True)
    dialog.folder.setText(str(tmp_path))
    dialog.name.setText("жгут.pdf")
    dialog.accept()
    qtbot.waitUntil(lambda: not opened.exports.is_working, timeout=30_000)
    text = PdfReader(tmp_path / "жгут.pdf").pages[0].extract_text()
    assert "Topology · not to scale" in text
    assert "Connections" in text
    assert opened.document.harness is before

    settings = services.open_workspace(home).settings
    assert settings.export_view == "topology"
    again = opened.output.export()
    assert again.format.take() == "drawing/pdf"
    assert again.view.take() == "topology"
    assert again.tables["connection_table"].isChecked()
    assert not again.tables["pinout_table"].isChecked()
    assert again.folder.text() == str(tmp_path)


def test_existing_file_is_replaced_only_with_permission(
    opened: MainWindow, answers: Answers, qtbot: QtBot, tmp_path: Path
) -> None:
    path = tmp_path / "Example_ test bench cable.svg"
    path.write_text("old", encoding="utf-8")
    dialog = export(opened, qtbot, tmp_path, format="drawing/svg")
    assert dialog.isVisible()
    assert path.read_text(encoding="utf-8") == "old"
    answers.confirm_answer = True
    dialog.accept()
    qtbot.waitUntil(lambda: not opened.exports.is_working, timeout=30_000)
    assert path.read_text(encoding="utf-8") != "old"


def test_missing_values_are_named(opened: MainWindow, tmp_path: Path) -> None:
    dialog = opened.output.export()
    dialog.folder.clear()
    assert "Choose a folder" in dialog.message.text()
    assert not dialog.export_button.isEnabled()
    dialog.folder.setText(str(tmp_path / "missing"))
    assert "There is no folder" in dialog.message.text()
    dialog.folder.setText(str(tmp_path))
    dialog.name.clear()
    assert "Write a file name" in dialog.message.text()


def test_failure_is_told(
    opened: MainWindow, answers: Answers, qtbot: QtBot, tmp_path: Path
) -> None:
    folder = tmp_path / "Example_ test bench cable.svg"
    folder.mkdir()
    answers.confirm_answer = True
    export(opened, qtbot, tmp_path, format="drawing/svg")
    assert answers.asked[-1][:2] == ("failure", "Cannot export")


def test_harness_with_errors_is_not_exported(window: MainWindow) -> None:
    window.open_project(FIXTURES / "broken/invalid-unknown-pin.ariwire")
    for name in ("export", "preview", "print"):
        assert not window.actions_[name].isEnabled()
        assert "Correct the errors first" in window.actions_[name].toolTip()


def start_export(window: MainWindow, folder: Path, name: str) -> None:
    dialog = window.output.export()
    dialog.format.put("drawing/svg")
    dialog.folder.setText(str(folder))
    dialog.name.setText(name)
    dialog.accept()


def test_exports_wait_for_each_other_and_for_nothing_else(
    opened: MainWindow, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()

    def slow(_: object, __: object, path: Path, **___: object) -> list[Issue]:
        gate.wait(5)
        path.write_text("done", encoding="utf-8")
        return []

    monkeypatch.setattr(services, "render_to_file", slow)
    for number in range(3):
        start_export(opened, tmp_path, f"{number}.svg")
    opened.background.run(lambda: None, lambda _: None, lambda _: None)  # as a redraw does
    gate.set()
    qtbot.waitUntil(lambda: not opened.exports.is_working, timeout=30_000)
    assert sorted(path.name for path in tmp_path.glob("*.svg")) == ["0.svg", "1.svg", "2.svg"]


def test_window_does_not_close_under_an_export(
    opened: MainWindow, answers: Answers, tmp_path: Path
) -> None:
    answers.confirm_answer = True
    (tmp_path / "bad.svg").mkdir()
    start_export(opened, tmp_path, "good.svg")
    start_export(opened, tmp_path, "bad.svg")
    assert opened.close()
    assert (tmp_path / "good.svg").exists()
    assert answers.asked[-1][:2] == ("failure", "Cannot export")


def test_tables_of_the_project_are_exported(
    opened: MainWindow, qtbot: QtBot, tmp_path: Path, home: Path
) -> None:
    opened.do("Table", lambda harness: change_drawing(harness, look=2, connection_table=True))
    dialog = opened.output.export()
    assert dialog.tables["connection_table"].isChecked()
    assert not dialog.tables["pinout_table"].isChecked()
    dialog.reject()
    export(opened, qtbot, tmp_path, format="drawing/pdf")
    [path] = tmp_path.glob("*.pdf")
    assert "Connections" in PdfReader(path).pages[0].extract_text()
    remembered = services.open_workspace(home).settings.export_tables
    assert remembered == (), "other projects do not get the tables of this one"


# --- tables and settings -------------------------------------------------------------------


def test_every_table_gets_a_file_of_its_own(opened: MainWindow, tmp_path: Path) -> None:
    dialog = opened.output.export()
    dialog.folder.setText(str(tmp_path))
    names = []
    for key in ("bom", "cut-list", "labels", "continuity"):
        dialog.format.put(f"data/{key}-excel")
        dialog.format.edited.emit()
        names.append(Path(dialog.shown.text()).name)
    base = "Example_ test bench cable"
    assert names == [
        f"{base} - bill of materials.xlsx",
        f"{base} - cut list.xlsx",
        f"{base} - labels.xlsx",
        f"{base} - continuity test.xlsx",
    ]
    dialog.format.put("drawing/pdf")
    dialog.view.put("topology")
    dialog.view.edited.emit()
    assert Path(dialog.shown.text()).name == f"{base} - topology.pdf"
    dialog.name.setText("mine")
    dialog.view.put("schematic")
    dialog.view.edited.emit()
    assert Path(dialog.shown.text()).name == "mine.pdf", "the user has chosen this name"
    dialog.close()


def test_settings_that_cannot_be_written_do_not_stop_the_export(
    opened: MainWindow, qtbot: QtBot, tmp_path: Path, home: Path
) -> None:
    settings = home / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    settings.chmod(stat.S_IREAD)
    try:
        export(opened, qtbot, tmp_path, format="drawing/svg")
        assert (tmp_path / "Example_ test bench cable.svg").is_file()
    finally:
        settings.chmod(stat.S_IWRITE | stat.S_IREAD)


def test_tables_of_an_old_project_come_into_the_file(
    window: MainWindow, qtbot: QtBot, tmp_path: Path
) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    assert window.document.harness.drawing.look == 1
    dialog = window.output.export()
    dialog.format.put("drawing/svg")
    dialog.tables["connection_table"].setChecked(True)
    dialog.folder.setText(str(tmp_path))
    dialog.accept()
    qtbot.waitUntil(lambda: not window.exports.is_working, timeout=30_000)
    assert ">Connections<" in (tmp_path / "branched.svg").read_text(encoding="utf-8")
    assert window.document.harness.drawing.look == 1
