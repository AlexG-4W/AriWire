"""Types from the libraries: search, adding, user-defined types, updating."""

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QGraphicsSimpleTextItem, QTreeWidgetItem
from tests.gui.conftest import Answers
from tests.gui.test_properties import row
from tools.make_test_stencil import JPEG

from ariwire import services
from ariwire.app.library_panel import MIME
from ariwire.app.main_window import MainWindow
from ariwire.app.type_editor import TypeEditor
from ariwire.core import archive
from ariwire.core.base import DataError
from ariwire.core.edit import get
from ariwire.core.parts import CableType, ConnectorType, Pin, PinRole
from ariwire.core.picture import Picture, PictureCircle, PictureImage, PicturePoint
from ariwire.core.pinout import change_pins
from ariwire.library.pictures import SUFFIXES

FIXTURES = Path(__file__).parents[1] / "fixtures"


def entries(window: MainWindow) -> list[QTreeWidgetItem]:
    tree = window.library.tree
    groups = [tree.topLevelItem(place) for place in range(tree.topLevelItemCount())]
    found = [group.child(row) for group in groups if group for row in range(group.childCount())]
    return [item for item in found if item is not None]


def listed(window: MainWindow) -> list[str]:
    return [item.text(0).split(" · ")[0] for item in entries(window)]


def test_type_is_found_by_any_words(window: MainWindow) -> None:
    assert listed(window) == ["DSUB-9", "TERMINAL-2", "CABLE-4X0.5-SHIELDED"]
    window.library.search.setText("block term")
    assert listed(window) == ["TERMINAL-2"]
    part = window.library.part()
    assert part is not None
    assert part.part_number == "TERMINAL-2"
    assert "Library: generic" in window.library.source.text()
    assert window.library.preview.scene().items()
    window.library.search.setText("nothing like this")
    assert listed(window) == []
    assert not window.library.add_button.isEnabled()


def test_enter_in_the_search_adds_the_type(window: MainWindow) -> None:
    window.new_project()
    window.actions_["connector"].trigger()
    window.library.search.setText("dsub")
    QTest.keyClick(window.library.search, Qt.Key.Key_Return)
    harness = window.document.harness
    assert [item.id for item in harness.connectors] == ["X1"]
    assert harness.connector_types[0] == window.workspace.catalog.connector("DSUB-9")
    assert window.selection.owner == ("connectors", "X1")
    window.actions_["cable"].trigger()
    window.library.add_button.click()
    assert [item.type for item in window.document.harness.cables] == ["CABLE-4X0.5-SHIELDED"]
    assert window.document.stack.count() == 2


def test_type_is_dropped_on_the_drawing(window: MainWindow) -> None:
    window.new_project()
    data = window.library.tree.mimeData([entries(window)[1]])
    assert json.loads(bytes(data.data(MIME).data())) == ["connector", "TERMINAL-2"]
    button, keys = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    action = Qt.DropAction.CopyAction
    enter = QDragEnterEvent(QPointF(5, 5).toPoint(), action, data, button, keys)
    enter.ignore()
    window.dragEnterEvent(enter)
    assert enter.isAccepted()
    window.dropEvent(QDropEvent(QPointF(5, 5), action, data, button, keys))
    assert [item.type for item in window.document.harness.connectors] == ["TERMINAL-2"]
    assert not window.view.acceptDrops(), "the drawing would keep the type for itself"
    assert not window.view.viewport().acceptDrops()


def test_type_that_is_gone_is_not_accepted(window: MainWindow) -> None:
    data = QMimeData()
    data.setData(MIME, json.dumps(["cable", "NO SUCH"]).encode())
    window.new_project()
    event = QDropEvent(
        QPointF(5, 5),
        Qt.DropAction.CopyAction,
        data,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    window.dropEvent(event)
    assert window.document.harness.cables == ()


def test_splice_node_and_part_are_added_at_the_selected_place(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.selection.set(("connectors", "X3"))
    window.actions_["splice"].trigger()
    assert window.selection.owner == ("splices", "SP2")
    assert get(window.document.harness, "splices", "SP2").node == "N4"
    window.actions_["node"].trigger()
    segment = window.document.harness.segments[-1]
    assert (segment.start, segment.end) == ("N4", "N5")
    window.selection.set(("segments", "S1"))
    window.actions_["part"].trigger()
    assert window.document.harness.accessories[0].target.segment == "S1"  # type: ignore[union-attr]


# --- user-defined types --------------------------------------------------------------------


def fill(editor: TypeEditor, text: str) -> None:
    QGuiApplication.clipboard().setText(text)
    editor.grid.view.setCurrentIndex(editor.grid.model.index(0, 0))
    editor.grid.paste()


def test_new_connector_goes_into_the_library_of_the_user(window: MainWindow, home: Path) -> None:
    window.new_project()
    editor = window.parts.new_part("connector")
    assert not editor.save_button.isEnabled()
    assert "Write the part number" in editor.message.text()
    editor.number.setText("TEST/5")
    assert "Fill the table" in editor.message.text()
    fill(editor, "A1\tRXD\tвход\tFrom the board\nNO\tTXD\tout\t\n")
    assert editor.message.text() == ""
    editor.load_picture(FIXTURES / "libraries/pictured/images/round-4.svg")
    editor.accept()

    expected = (
        Pin(number="A1", name="RXD", role=PinRole.IN, description="From the board"),
        Pin(number="NO", name="TXD", role=PinRole.OUT),
    )
    folder = home / "libraries/my-parts"
    assert {path.relative_to(folder).as_posix() for path in folder.rglob("*.*")} == {
        "library.toml",
        "connectors/TEST_5.yaml",
        "images/TEST_5.svg",
    }
    again = services.open_workspace(home)
    assert again.problems == ()
    part = again.catalog.connector("TEST/5")
    assert part is not None
    assert part.pins == expected
    assert part.picture is not None
    assert "TEST/5" in listed(window)
    window.library.search.setText("TEST/5")
    window.library.add_button.click()
    assert window.document.harness.connector_types == (part,)


def test_changed_type_of_a_foreign_library_becomes_an_own_one(
    window: MainWindow, home: Path
) -> None:
    window.open_example()
    part = window.workspace.catalog.connector("TERMINAL-2")
    assert part is not None
    editor = window.parts.edit_part(part)
    editor.grid.change({(0, 1): "PLUS"})
    editor.in_project.setChecked(True)
    editor.accept()
    changed = services.open_workspace(home).catalog.connector("TERMINAL-2")
    assert changed is not None
    assert changed.pins[0].name == "PLUS"
    assert get(window.document.harness, "connector_types", "TERMINAL-2") == changed
    assert window.document.stack.undoText() == "Change the type TERMINAL-2"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("1\tA\n1\tB", "1 is in the table twice"),
        ("1\tA\n\tB", "Row 2 has no number"),
    ],
)
def test_wrong_table_of_contacts_cannot_be_saved(
    window: MainWindow, text: str, message: str
) -> None:
    editor = window.parts.new_part("connector")
    editor.number.setText("T")
    fill(editor, text)
    assert message in editor.message.text()
    assert not editor.save_button.isEnabled()


def test_wrong_cell_is_refused_at_once(window: MainWindow) -> None:
    editor = window.parts.new_part("connector")
    assert not editor.grid.change({(0, 2): "sideways"})
    assert "unknown role" in editor.grid.message.text()
    cable = window.parts.new_part("cable")
    assert not cable.grid.change({(0, 2): "thick"})
    assert "not a positive number" in cable.grid.message.text()


def test_cable_with_numbered_cores(window: MainWindow) -> None:
    editor = window.parts.new_part("cable")
    editor.number.setText("TEST-CABLE")
    editor.count.setValue(3)
    editor.fill()
    editor.grid.change({(0, 1): "RD", (0, 2): "AWG 20", (2, 2): "0,5"})
    editor.shielded.setChecked(True)
    editor.outer.setText("thick")
    assert "not a positive number" in editor.message.text()
    editor.outer.setText("7,2")
    editor.accept()
    part = window.workspace.catalog.cable("TEST-CABLE")
    assert isinstance(part, CableType)
    assert part.shielded
    assert part.outer_diameter_mm == 7.2
    again = window.parts.edit_part(part).part()
    assert again == part, "nothing is lost when the type is edited"
    assert [(core.id, core.color, core.area_mm2) for core in part.cores] == [
        ("1", "RD", 0.518),
        ("2", "", None),
        ("3", "", 0.5),
    ]


def test_numbering_keeps_the_other_cells(window: MainWindow) -> None:
    editor = window.parts.new_part("connector")
    fill(editor, "7\tA\n8\tB\n9\tC")
    editor.count.setValue(2)
    editor.fill()
    assert [row[:2] for row in editor.grid.model.rows] == [("1", "A"), ("2", "B"), ("", "")]


def test_failure_to_save_keeps_what_was_typed(window: MainWindow, home: Path) -> None:
    (home / "libraries").write_text("a file stands where the folder should be", encoding="utf-8")
    editor = window.parts.new_part("connector")
    editor.number.setText("T")
    editor.count.setValue(2)
    editor.fill()
    editor.accept()
    assert editor.isVisible()
    assert editor.message.text().startswith("⚠")


def test_two_numbers_with_one_file_name_do_not_replace_each_other(
    workspace: services.Workspace, home: Path
) -> None:
    for number in ("A/1", "A:1", "A/1"):
        part = ConnectorType(part_number=number, description=number, pins=(Pin(number="1"),))
        workspace, saved = services.save_part(workspace, home, part)
        assert saved == part
    folder = home / "libraries/my-parts/connectors"
    assert sorted(path.name for path in folder.iterdir()) == ["A_1-2.yaml", "A_1.yaml"]


def test_picture_that_is_not_an_image_is_explained(window: MainWindow, tmp_path: Path) -> None:
    editor = window.parts.new_part("connector")
    path = tmp_path / "a.svg"
    path.write_text("not an image", encoding="utf-8")
    editor.load_picture(path)
    assert "not a readable SVG image" in editor.picture_label.text()
    editor.load_picture(FIXTURES / "libraries/pictured/images/round-4.svg")
    assert editor.no_picture_button.isEnabled()
    editor.remove_picture()
    assert not editor.no_picture_button.isEnabled()


# --- updating ------------------------------------------------------------------------------


def test_differences_are_shown_before_an_update(window: MainWindow, answers: Answers) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.selection.set(("connectors", "X3"))
    update = window.actions_["update_type"]
    if update.isEnabled():  # the fixture may already differ from the library
        answers.confirm_answer = True
        update.trigger()
        answers.asked.clear()
        answers.confirm_answer = False
    assert not update.isEnabled()
    assert "The library has the same type" in update.toolTip()

    part = window.workspace.catalog.connector("TERMINAL-2")
    assert part is not None
    longer = part.model_copy(update={"pins": (*part.pins[1:], Pin(number="3", name="PE"))})
    window.workspace, _ = services.save_part(window.workspace, window.home, longer)
    window.selection.set(())
    window.selection.set(("connectors", "X3"))
    before = window.document.harness
    update.trigger()
    [(_, title, text, _)] = answers.asked
    assert title == "Update TERMINAL-2 from the library?"
    assert "pin 1 is gone" in text
    assert "pin 3 is new: PE" in text
    assert "These wires and parts lose their contact: C6: X3.1" in text
    assert window.document.harness is before
    answers.confirm_answer = True
    update.trigger()
    updated = get(window.document.harness, "connector_types", "TERMINAL-2")
    assert [pin.number for pin in updated.pins] == ["2", "3"]


def test_types_that_are_in_no_library_cannot_be_updated(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/minimal.ariwire")
    window.selection.set(("connectors", "X1"))
    assert "is in no library" in window.actions_["update_type"].toolTip()
    window.selection.set(())
    assert "Select a connector or a cable" in window.actions_["update_type"].toolTip()


def typed(description: str) -> ConnectorType:
    return ConnectorType(part_number="ABC", description=description, pins=(Pin(number="1"),))


def test_own_type_wins_over_other_libraries(window: MainWindow, home: Path) -> None:
    services.save_part(window.workspace, home, typed("company"))
    (home / "libraries/my-parts").rename(home / "libraries/company")
    window.workspace = services.open_workspace(home)
    window.workspace, saved = services.save_part(window.workspace, home, typed("own"))
    assert saved.description == "own"
    found = services.open_workspace(home).catalog.connector("ABC")
    assert found is not None
    assert found.description == "own"


def test_project_with_another_version_of_the_type_is_told(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    own = get(window.document.harness, "connector_types", "DSUB-9")
    window.parts.add_part(own)
    assert "The project has another" not in window.statusBar().currentMessage()
    window.parts.add_part(own.model_copy(update={"pins": own.pins[:5]}))
    assert "The project has another DSUB-9" in window.statusBar().currentMessage()
    assert len(window.document.harness.connectors) == 5


def test_type_that_breaks_wires_is_not_changed_without_a_question(
    window: MainWindow, answers: Answers, home: Path
) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    before = window.document.harness
    editor = window.parts.edit_part(get(before, "connector_types", "DSUB-9"))
    editor.grid.change({(row, column): "" for row in range(4, 9) for column in range(4)})
    editor.in_project.setChecked(True)
    editor.accept()
    assert answers.asked[-1][:2] == ("confirm", "Change DSUB-9 in the project?")
    assert "C3: X1.5" in answers.asked[-1][2]
    assert editor.isVisible()
    assert window.document.harness is before
    assert not (home / "libraries/my-parts/connectors").exists(), "nothing is saved"
    answers.confirm_answer = True
    editor.accept()
    assert len(get(window.document.harness, "connector_types", "DSUB-9").pins) == 4


def test_other_type_that_breaks_wires_is_a_question(window: MainWindow, answers: Answers) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    before = window.document.harness
    window.selection.set(("connectors", "X1"))
    editor = row(window, "type").editor
    editor.put("TERMINAL-2")
    editor.edited.emit()
    asked = answers.asked[-1]
    assert asked[:2] == ("confirm", "Change the type of X1 to TERMINAL-2?")
    assert "C2: X1.3, C3: X1.5" in asked[2]
    assert window.document.harness is before
    assert editor.take() == "DSUB-9", "the field shows what is true"


def test_signals_go_when_the_type_has_no_contact_for_them(
    window: MainWindow, answers: Answers
) -> None:
    answers.confirm_answer = True
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.do("Signal", lambda harness: change_pins(harness, "X1", {"7": {"name": "RTS"}}))
    window.selection.set(("connectors", "X1"))
    editor = row(window, "type").editor
    editor.put("TERMINAL-2")
    editor.edited.emit()
    changed = get(window.document.harness, "connectors", "X1")
    assert changed.type == "TERMINAL-2"
    assert {signal.pin for signal in changed.signals} <= {"1", "2"}
    assert "X1.7: RTS" in window.statusBar().currentMessage()


def test_typed_table_is_not_lost_with_escape(window: MainWindow, answers: Answers) -> None:
    window.open_example()
    untouched = window.parts.new_part("connector")
    untouched.reject()
    cable = window.parts.new_part("cable")
    cable.outer.setText("7")
    cable.reject()
    assert answers.asked[-1][:2] == ("confirm", "Close without saving?")
    answers.asked.clear()
    assert not untouched.isVisible()
    assert answers.asked == []
    editor = window.parts.new_part("connector")
    editor.number.setText("T")
    editor.grid.change({(0, 0): "1"})
    QTest.keyClick(editor, Qt.Key.Key_Escape)
    assert editor.isVisible()
    assert answers.asked[-1][:2] == ("confirm", "Close without saving?")
    answers.confirm_answer = True
    editor.reject()
    assert not editor.isVisible()


def test_shield_is_only_for_cables(window: MainWindow) -> None:
    window.show()
    window.open_example()
    assert not window.parts.new_part("connector").shielded.isVisible()
    assert window.parts.new_part("cable").shielded.isVisible()
    assert not window.parts.new_part("connector").outer.isVisible()


def test_difference_from_the_library_is_seen_in_the_properties(window: MainWindow) -> None:
    window.open_example()
    part = window.workspace.catalog.connector("TERMINAL-2")
    assert part is not None
    name = window.parts.add_part(part)
    facts = [label.text() for label, _ in window.properties.sections[0].facts]
    assert "the same type" in facts
    other = part.model_copy(update={"description": "Changed"})
    window.workspace, _ = services.save_part(window.workspace, window.home, other)
    window.selection.set(())
    window.selection.set(("connectors", name))
    facts = [label.text() for label, _ in window.properties.sections[0].facts]
    assert any("description: " in text and "Changed" in text for text in facts)


def test_points_stay_with_their_picture(window: MainWindow, tmp_path: Path) -> None:
    window.open_example()
    picture = Picture(width=5, height=5, shapes=(PictureCircle(x=2.5, y=2.5, radius=2),))
    points = (PicturePoint(name="1", x=1.0, y=1.0),)
    part = typed("with a picture").model_copy(update={"picture": picture, "points": points})
    editor = window.parts.edit_part(part)
    editor.about.setText("Changed")
    kept = editor.part()
    assert isinstance(kept, ConnectorType)
    assert (kept.picture, kept.points) == (picture, points)
    editor.remove_picture()
    without = editor.part()
    assert isinstance(without, ConnectorType)
    assert (without.picture, without.points) == (None, ())


# --- saving types and their pictures -------------------------------------------------------


def test_new_type_with_a_taken_number_is_a_question(window: MainWindow, answers: Answers) -> None:
    window.open_example()

    def make(*names: str) -> TypeEditor:
        editor = window.parts.new_part("connector")
        editor.number.setText("A-10")
        editor.grid.change({(row, 1): name for row, name in enumerate(names)})
        editor.fill()
        editor.accept()
        return editor

    make("S1", "S2", "S3")
    assert answers.asked == []
    second = make("X")
    assert answers.asked[-1][:2] == ("confirm", "Replace A-10 in the library?")
    assert second.isVisible(), "nothing that was typed is lost"
    kept = window.workspace.catalog.connector("A-10")
    assert kept is not None
    assert len(kept.pins) == 3
    changed = window.parts.edit_part(kept)
    changed.about.setText("About")
    answers.asked.clear()
    changed.accept()
    assert answers.asked == [], "the user changes this very type"


def test_numbering_keeps_pasted_contacts(window: MainWindow) -> None:
    window.open_example()
    editor = window.parts.new_part("connector")
    editor.grid.view.setCurrentIndex(editor.grid.model.index(0, 1))
    QGuiApplication.clipboard().setText("\r\n".join(f"SIG{number}" for number in range(1, 38)))
    editor.grid.paste()
    editor.fill_button.click()
    assert [row[:2] for row in editor._rows] == [[str(n), f"SIG{n}"] for n in range(1, 38)]


def test_another_version_in_the_project_is_not_changed_silently(
    window: MainWindow, answers: Answers
) -> None:
    window.open_project(FIXTURES / "projects/branched.ariwire")
    present = get(window.document.harness, "connector_types", "TERMINAL-2")
    turned = tuple(
        pin.model_copy(update={"number": number})
        for pin, number in zip(present.pins, ("2", "1"), strict=True)
    )
    other = present.model_copy(update={"pins": turned})
    window.workspace, saved = services.save_part(window.workspace, window.home, other)
    editor = window.parts.edit_part(saved)
    editor.about.setText("Only the description")
    before = window.document.harness
    editor.accept()
    [(_, title, text, _)] = answers.asked
    assert title == "Change TERMINAL-2 in the project?"
    assert "pin 1:" in text, "the contacts change too"
    assert window.document.harness is before


def test_new_picture_forgets_the_points_of_the_old_one(window: MainWindow) -> None:
    window.open_example()
    image = FIXTURES / "libraries/pictured/images/round-4.svg"
    editor = window.parts.new_part("connector")
    editor._points = (PicturePoint(x=1.0, y=1.0),)
    editor.load_picture(image)
    editor.number.setText("T")
    editor.grid.change({(0, 0): "1"})
    part = editor.part()
    assert isinstance(part, ConnectorType)
    assert part.picture is not None
    assert part.points == ()


def test_photo_becomes_the_picture_of_a_type(
    window: MainWindow, home: Path, tmp_path: Path, answers: Answers
) -> None:
    window.new_project()
    editor = window.parts.new_part("connector")
    path = tmp_path / "Фото.JPG"
    path.write_bytes(JPEG)
    answers.file = path
    editor.picture_button.click()
    assert editor.picture_label.text() == ""
    editor.number.setText("T")
    editor.grid.change({(0, 0): "1"})
    editor.accept()
    assert "data:image/jpeg" in (home / "libraries/my-parts/images/T.svg").read_text("utf-8")
    saved = window.workspace.catalog.connector("T")
    assert saved is not None
    assert saved.picture is not None
    [photo] = saved.picture.shapes
    assert isinstance(photo, PictureImage)
    assert photo.content() == JPEG, "nothing is compressed for the second time"


def test_dialog_offers_every_kind_of_picture(window: MainWindow, answers: Answers) -> None:
    editor = window.parts.new_part("connector")
    editor.picture_button.click()
    [(_, _, _, filters)] = answers.asked
    assert all(f"*{suffix}" in filters for suffix in SUFFIXES)


def test_what_a_picture_has_not_brought_over_is_told(window: MainWindow, tmp_path: Path) -> None:
    path = tmp_path / "a.svg"
    path.write_text("<svg><use/><rect width='9' height='9'/></svg>", encoding="utf-8")
    editor = window.parts.new_part("connector")
    editor.load_picture(path)
    assert editor.picture_label.text() == "⚠ a.svg: use: not imported"


def photographed(number: str) -> ConnectorType:
    photo = PictureImage.of(JPEG, 0, 0, 9, 9)
    picture = Picture(width=9, height=9, shapes=(photo,))
    return ConnectorType(part_number=number, pins=(Pin(number="1"),), picture=picture)


def test_picture_that_is_removed_does_not_stay_in_the_library(
    workspace: services.Workspace, home: Path
) -> None:
    """A library folder may be shared, as its ``library.toml`` says, so nothing may be left over."""
    folder = home / "libraries/my-parts"
    for number in ("A", "B"):
        workspace, _ = services.save_part(workspace, home, photographed(number))
    for number in ("A", "B"):  # B refers to the picture of A, as in a file edited by hand
        plain = photographed(number).model_copy(update={"picture": None})
        path = folder / "connectors/B.yaml"
        if number == "A":
            path.write_text(path.read_text("utf-8").replace("B.svg", "A.svg"), encoding="utf-8")
        workspace, saved = services.save_part(workspace, home, plain)
        assert isinstance(saved, ConnectorType)
        assert saved.picture is None
        if number == "A":
            assert (folder / "images/A.svg").is_file(), "another type still shows it"
    assert workspace.problems == ()


def test_picture_of_one_type_is_removed_with_it(workspace: services.Workspace, home: Path) -> None:
    workspace, _ = services.save_part(workspace, home, photographed("A"))
    image = home / "libraries/my-parts/images/A.svg"
    assert image.is_file()
    services.save_part(workspace, home, photographed("A").model_copy(update={"picture": None}))
    assert not image.exists()


def test_library_that_is_full_refuses_a_type(
    workspace: services.Workspace, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A library over the limit is not loaded, so all its types would be missing after a restart."""
    workspace, _ = services.save_part(workspace, home, photographed("A"))
    folder = home / "libraries/my-parts"
    size = sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
    monkeypatch.setattr(archive, "MAX_TOTAL_BYTES", size + 100)
    with pytest.raises(DataError, match=r"^my-parts: the library is too large$"):
        services.save_part(workspace, home, photographed("B"))
    assert sorted(path.name for path in folder.rglob("*.*")) == ["A.svg", "A.yaml", "library.toml"]
    smaller = photographed("A").model_copy(update={"picture": None})
    workspace, _ = services.save_part(workspace, home, smaller)
    assert workspace.catalog.connector("A") is not None


def test_preview_speaks_the_language_of_the_window(window: MainWindow) -> None:
    window._change_settings({"language": "ru"})
    window.library.search.setText("4x0.5")
    scene = window.library.preview.scene()
    texts = {item.text() for item in scene.items() if isinstance(item, QGraphicsSimpleTextItem)}
    assert {"Жила", "Цвет"} <= texts


def test_roles_of_a_saved_type_have_the_words_of_the_list(
    window: MainWindow, workspace: services.Workspace, home: Path
) -> None:
    """The table of a new type and that of an opened one must look the same."""
    pins = tuple(Pin(number=str(at), role=role) for at, role in enumerate(PinRole, 1))
    part = ConnectorType(part_number="T", pins=(*pins, Pin(number="9")))
    editor = window.parts.edit_part(part)
    assert editor is not None
    roles = [row[2] for row in editor.grid.model.rows if row[0]]
    assert roles == [*(editor.grid.model.columns[2].choices), ""]
    found = editor.part()
    assert isinstance(found, ConnectorType)
    assert found.pins == part.pins, "the words are read back as the same roles"
