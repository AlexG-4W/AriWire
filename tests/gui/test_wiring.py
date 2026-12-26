"""Wires are drawn on the schematic with the mouse."""

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu
from tests.gui.test_canvas import place_of

from ariwire.app.canvas import Drag, Grip
from ariwire.app.fields import TextEditor
from ariwire.app.main_window import MainWindow
from ariwire.core.drawing import Owner
from ariwire.core.edit import get, remove
from ariwire.core.model import CoreRef, FreeEnd, PinRef, ShieldRef, SpliceRef, WireRef

FIXTURES = Path(__file__).parents[1] / "fixtures"
LEFT, NONE = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
PLAIN = Qt.KeyboardModifier.NoModifier


@pytest.fixture
def drawn(window: MainWindow) -> MainWindow:
    window.resize(1400, 900)
    window.show()
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.do(
        "Look",
        lambda harness: harness.model_copy(
            update={"drawing": harness.drawing.model_copy(update={"look": 2})}
        ),
    )
    return window


def move(window: MainWindow, place: QPoint) -> None:
    port = window.view.viewport()
    event = QMouseEvent(
        QMouseEvent.Type.MouseMove,
        QPointF(place),
        QPointF(port.mapToGlobal(place)),
        NONE,
        LEFT,
        PLAIN,
    )
    QApplication.sendEvent(port, event)


def drag(window: MainWindow, start: QPoint, end: QPoint, *, release: bool = True) -> None:
    port = window.view.viewport()
    QTest.mousePress(port, LEFT, PLAIN, start)
    move(window, (start + end) / 2)
    move(window, end)
    if release:
        QTest.mouseRelease(port, LEFT, PLAIN, end)


def pin(window: MainWindow, connector: str, number: str) -> QPoint:
    return place_of(window.view, ("connectors", connector, number), number)


def test_wire_from_contact_to_contact(drawn: MainWindow) -> None:
    drag(drawn, pin(drawn, "X1", "1"), pin(drawn, "X2", "4"))
    connection = drawn.document.harness.connections[-1]
    assert connection.start == PinRef(connector="X1", pin="1")
    assert connection.end == PinRef(connector="X2", pin="4")
    assert connection.conductor == WireRef(wire="L5")
    assert drawn.selection.owner == ("connections", "C8")
    assert drawn.properties.sections[1].box.title() == "Wire L5", "its colour can be typed at once"


def test_wire_to_a_splice(drawn: MainWindow) -> None:
    drag(drawn, pin(drawn, "X1", "1"), place_of(drawn.view, ("splices", "SP1"), "SP1 GND"))
    assert drawn.document.harness.connections[-1].end == SpliceRef(splice="SP1")


def test_escape_forgets_the_wire(drawn: MainWindow) -> None:
    before = drawn.document.harness
    start, end = pin(drawn, "X1", "1"), pin(drawn, "X2", "4")
    drag(drawn, start, end, release=False)
    seen = drawn.view.grab().toImage()
    QTest.keyClick(drawn.view, Qt.Key.Key_Escape)
    assert drawn.view.grab().toImage() != seen
    QTest.mouseRelease(drawn.view.viewport(), LEFT, PLAIN, end)
    assert drawn.document.harness is before


def test_click_without_moving_only_selects(drawn: MainWindow) -> None:
    before = drawn.document.harness
    QTest.mouseClick(drawn.view.viewport(), LEFT, PLAIN, pin(drawn, "X1", "3"))
    assert drawn.selection.owner == ("connectors", "X1", "3")
    drag(drawn, pin(drawn, "X1", "3"), pin(drawn, "X1", "3") + QPoint(1, 1))
    assert drawn.document.harness is before


@pytest.mark.parametrize("title", ["Free end", "New splice", "N2 разветвление"])
def test_wire_dropped_on_nothing_asks_what_is_there(drawn: MainWindow, title: str) -> None:
    before = drawn.document.harness
    drag(drawn, pin(drawn, "X3", "1"), QPoint(4, 4))
    assert drawn.document.harness is before, "nothing happens without an answer"
    menu = drawn.editing.ends_menu
    [nodes] = menu.findChildren(QMenu)
    actions = {action.text(): action for action in (*menu.actions(), *nodes.actions())}
    if title not in actions:
        title = next(text for text in actions if text.startswith("N2"))
    actions[title].trigger()
    menu.close()
    harness = drawn.document.harness
    end = harness.connections[-1].end
    if title == "New splice":
        assert end == SpliceRef(splice="SP2")
        assert harness.splices[-1].node == "N4", "next to the first contact"
    elif title == "Free end":
        assert end == FreeEnd(node="N5")
        assert (harness.segments[-1].start, harness.segments[-1].end) == ("N4", "N5")
    else:
        assert end == FreeEnd(node="N2")


def test_cores_and_the_shield_can_be_chosen(drawn: MainWindow) -> None:
    box = drawn.conductor.box
    assert [box.itemText(number) for number in range(box.count())] == [
        "New wire",
        "W1:4",
        "W1:shield",
    ]
    drawn.conductor.put("W1")
    drag(drawn, pin(drawn, "X1", "1"), pin(drawn, "X2", "4"))
    assert drawn.document.harness.connections[-1].conductor == CoreRef(cable="W1", core="4")
    assert box.currentText() == "W1: all is used"
    before = drawn.document.harness
    drag(drawn, pin(drawn, "X1", "6"), pin(drawn, "X2", "6"))
    assert drawn.document.harness is before
    assert "W1: all is used" in drawn.statusBar().currentMessage()
    drawn.conductor.put("W1:shield")
    drag(drawn, pin(drawn, "X1", "6"), pin(drawn, "X2", "6"))
    last = drawn.document.harness.connections[-1]
    assert last.conductor == ShieldRef(shield="W1")


def test_wiring_starts_at_splices_and_shows_hidden_contacts(drawn: MainWindow) -> None:
    owner: Owner = ("splices", "SP1")
    before = drawn.document.harness
    drag(drawn, place_of(drawn.view, owner, "SP1 GND"), pin(drawn, "X1", "1"))
    assert drawn.document.harness.connections == before.connections
    drawn.do(
        "Hide",
        lambda harness: harness.model_copy(
            update={"drawing": harness.drawing.model_copy(update={"hide_unused_pins": True})}
        ),
    )
    with pytest.raises(AssertionError):
        pin(drawn, "X1", "4")
    drawn.actions_["wire"].trigger()
    pin(drawn, "X1", "4")
    drag(drawn, place_of(drawn.view, owner, "SP1 GND"), pin(drawn, "X1", "1"))
    assert drawn.document.harness.connections[-1].start == SpliceRef(splice="SP1")
    assert drawn.document.harness.drawing.hide_unused_pins, "only the view shows them"
    drawn.actions_["wire"].trigger()
    with pytest.raises(AssertionError):
        pin(drawn, "X1", "4")


# --- outdated drawings ---------------------------------------------------------------------


def test_drawing_that_has_moved_under_the_mouse_gives_no_wire(drawn: MainWindow) -> None:
    drawn.selection.set(("connectors", "X1"))
    QApplication.processEvents()
    rows = drawn.properties.sections[0].rows
    editor = next(row for row in rows if row.name == "label").editor
    assert isinstance(editor, TextEditor)
    line = editor.line
    line.setFocus()
    line.setText("A very long label that makes the whole drawing smaller " * 2)
    start, end = pin(drawn, "X1", "4"), pin(drawn, "X2", "4")
    count = len(drawn.document.harness.connections)
    port = drawn.view.viewport()
    hover = QMouseEvent(
        QMouseEvent.Type.MouseMove,
        QPointF(start),
        QPointF(port.mapToGlobal(start)),
        NONE,
        NONE,
        PLAIN,
    )
    QApplication.sendEvent(port, hover)
    drag(drawn, start, end)
    assert get(drawn.document.harness, "connectors", "X1").label.startswith("A very long")
    assert len(drawn.document.harness.connections) == count, "it would begin at another contact"
    assert drawn.selection.owner == ("connectors", "X1", "4"), "what the user has aimed at"
    assert "has changed under the mouse" in drawn.statusBar().currentMessage()
    drag(drawn, pin(drawn, "X1", "4"), pin(drawn, "X2", "4"))
    made = drawn.document.harness.connections[-1]
    assert (made.start, made.end) == (
        PinRef(connector="X1", pin="4"),
        PinRef(connector="X2", pin="4"),
    )


def test_old_drawing_takes_no_wires_and_no_segments(drawn: MainWindow) -> None:
    drawn.tabs.setCurrentWidget(drawn.topology)
    QApplication.processEvents()
    drawn.tabs.setCurrentWidget(drawn.view)
    segment = drawn.document.harness.segments[0].id
    drawn.do("Cut", lambda harness: remove(harness, "segments", segment))
    assert drawn.banner.isVisibleTo(drawn)
    before = drawn.document.harness
    drag(drawn, pin(drawn, "X1", "1"), pin(drawn, "X2", "1"))
    assert drawn.document.harness is before
    assert "older than the project" in drawn.statusBar().currentMessage()
    drawn.statusBar().clearMessage()
    drawn.editing.finish_topology_drag(
        Drag(("nodes", "N1"), Grip.LINE, QPoint(), QPointF(), QPointF(), target=("nodes", "N3"))
    )
    assert drawn.document.harness is before
    assert "older than the project" in drawn.statusBar().currentMessage()
