"""Moving blocks on the schematic and editing nodes and segments on the topology."""

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QGraphicsRectItem
from pytestqt.qtbot import QtBot
from tests.gui.test_canvas import place_of
from tests.gui.test_wiring import LEFT, PLAIN, move

from ariwire.app import main_window
from ariwire.app.canvas import DrawingView
from ariwire.app.fields import TextEditor
from ariwire.app.main_window import MainWindow
from ariwire.core.edit import change_drawing, get, rename
from ariwire.core.index import HarnessIndex
from ariwire.core.topology import connection_length_mm
from ariwire.render.schematic import places

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture(params=["", "sheet"])
def schematic(request: pytest.FixtureRequest, window: MainWindow) -> MainWindow:
    """Without and with a sheet, on which the schematic is smaller and at another place."""
    window.resize(1400, 900)
    window.show()
    window.open_project(FIXTURES / "projects/branched.ariwire")
    style = str(request.param)
    window.do("Look", lambda harness: change_drawing(harness, look=2, style=style, sheet="A4"))
    return window


@pytest.fixture
def topology(window: MainWindow) -> MainWindow:
    window.resize(1400, 900)
    window.show()
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.tabs.setCurrentWidget(window.topology)
    return window


def drag(window: MainWindow, view: DrawingView, start: QPoint, end: QPoint) -> None:
    QTest.mousePress(view.viewport(), LEFT, PLAIN, start)
    seen, window.view = window.view, view
    move(window, (start + end) / 2)
    move(window, end)
    window.view = seen
    QTest.mouseRelease(view.viewport(), LEFT, PLAIN, end)


def test_block_goes_where_it_is_dropped(schematic: MainWindow) -> None:
    view = schematic.view
    start = place_of(view, ("connectors", "X3"), "X3 Питание")
    before = view.mapToScene(start)
    zoom = view.transform().m11()
    drag(schematic, view, start, start + QPoint(0, 90))
    after = view.mapToScene(place_of(view, ("connectors", "X3"), "X3 Питание"))
    harness = schematic.document.harness
    assert all(item.position for item in harness.connectors)
    assert all(item.position for item in harness.splices)
    assert schematic.document.stack.undoText() == "Move X3"
    if not harness.drawing.style:  # a sheet centres the whole schematic again
        assert after.y() - before.y() == pytest.approx(90 / zoom, abs=1)
    found = places(harness)
    assert found["X3"].y > found["X2"].y


def test_block_gets_a_column_of_its_own(schematic: MainWindow) -> None:
    view = schematic.view
    start = place_of(view, ("connectors", "X3"), "X3 Питание")
    port = view.viewport().rect()
    drag(schematic, view, start, QPoint(port.right() - 3, start.y()))
    found = places(schematic.document.harness)
    assert found["X3"].column == 2
    schematic.actions_["arrange"].trigger()
    assert all(item.position is None for item in schematic.document.harness.connectors)
    assert not schematic.actions_["arrange"].isEnabled()


def test_block_of_the_old_look_stays(window: MainWindow) -> None:
    window.show()
    window.open_project(FIXTURES / "projects/branched.ariwire")
    before = window.document.harness
    start = place_of(window.view, ("connectors", "X1"))
    drag(window, window.view, start, start + QPoint(0, 80))
    assert window.document.harness is before


# --- topology ------------------------------------------------------------------------------


def node(window: MainWindow, name: str) -> QPoint:
    """Return the centre of the circle of a node in view coordinates."""
    items = [item for item in window.topology.scene().items() if item.data(0) == ("nodes", name)]
    circle = min(items, key=lambda item: abs(item.boundingRect().width() - 3.5))
    return window.topology.mapFromScene(circle.sceneBoundingRect().center())


def test_nodes_are_joined_and_added(topology: MainWindow) -> None:
    drag(topology, topology.topology, node(topology, "N1"), node(topology, "N3"))
    segment = topology.document.harness.segments[-1]
    assert {segment.start, segment.end} == {"N1", "N3"}
    assert topology.selection.owner == ("segments", segment.id)
    before = topology.document.harness
    drag(topology, topology.topology, node(topology, "N1"), node(topology, "N3"))
    assert topology.document.harness is before
    assert "already joined" in topology.statusBar().currentMessage()
    drag(topology, topology.topology, node(topology, "N3"), QPoint(5, 5))
    harness = topology.document.harness
    assert harness.nodes[-1].id == "N5"
    assert (harness.segments[-1].start, harness.segments[-1].end) == ("N3", "N5")


def test_connector_is_moved_to_another_node(topology: MainWindow) -> None:
    start = place_of(topology.topology, ("connectors", "X3"), "X3 Питание")
    before = topology.document.harness
    drag(topology, topology.topology, start, QPoint(5, 5))
    assert topology.document.harness is before
    assert "Drop it on a node" in topology.statusBar().currentMessage()
    drag(topology, topology.topology, start, node(topology, "N1"))
    assert get(topology.document.harness, "connectors", "X3").node == "N1"


def test_length_is_typed_after_a_double_click(topology: MainWindow) -> None:
    def length(name: str) -> float | None:
        harness = topology.document.harness
        connection = get(harness, "connections", name)
        return connection_length_mm(HarnessIndex(harness), connection)

    assert length("C1") == 550
    place = place_of(topology.topology, ("segments", "S1"), "S1 · 300 mm")
    QTest.mouseDClick(topology.topology.viewport(), LEFT, PLAIN, place)
    topology.selection.set(("segments", "S1"))
    topology.open_object(("segments", "S1"))
    row = next(row for row in topology.properties.sections[0].rows if row.name == "length_mm")
    assert isinstance(row.editor, TextEditor)
    row.editor.line.setText("40 cm")
    QTest.keyClick(row.editor.line, Qt.Key.Key_Return)
    assert length("C1") == 650
    assert any("400" in text for text in shown(topology))


def shown(window: MainWindow) -> list[str]:
    return [getattr(item, "text", str)() for item in window.topology.scene().items()]


def test_segment_is_split(topology: MainWindow) -> None:
    assert not topology.actions_["split"].isEnabled()
    assert "Select a segment first" in topology.actions_["split"].toolTip()
    topology.selection.set(("segments", "S1"))
    topology.actions_["split"].trigger()
    assert topology.selection.owner == ("nodes", "N5")
    assert [item.length_mm for item in topology.document.harness.segments[:2]] == [150, 150]


def pull(window: MainWindow, name: str, down: int) -> float:
    """Drag a block down by ``down`` pixels; return the expected shift in schematic millimetres."""
    view = window.view
    start = place_of(view, ("connectors", name), f"{name} Питание")
    header = next(
        item
        for item in view.scene().items()
        if item.data(0) == ("connectors", name) and isinstance(item, QGraphicsRectItem)
    )
    size = header.mapRectToScene(header.rect()).width() / places(window.shown(view))[name].width
    zoom = view.transform().m11()
    drag(window, view, start, start + QPoint(0, down))
    return down / zoom / size


@pytest.mark.parametrize("tables", [False, True])
def test_block_goes_as_far_as_the_mouse(schematic: MainWindow, tables: bool) -> None:
    schematic.do("Table", lambda harness: change_drawing(harness, pinout_table=tables))
    before = places(schematic.document.harness)["X3"].y
    wanted = pull(schematic, "X3", 60)
    after = places(schematic.document.harness)["X3"].y
    assert after - before == pytest.approx(wanted, abs=0.6)


def test_table_row_and_block_are_marked_apart(schematic: MainWindow) -> None:
    schematic.do("Table", lambda harness: change_drawing(harness, pinout_table=True))
    view = schematic.view
    block, *rows = view.areas_of(("connectors", "X3"))
    assert rows, "the rows of the table"
    assert all(not block.intersects(row) for row in rows)
    assert block.height() < view.scene().height() / 2


def test_block_on_an_old_drawing_does_not_move(schematic: MainWindow) -> None:
    broken = schematic.document.harness.model_copy(update={"connector_types": ()})
    schematic.do("Break", lambda _: broken)
    start = place_of(schematic.view, ("connectors", "X3"), "X3 Питание")
    drag(schematic, schematic.view, start, start + QPoint(0, 60))
    assert schematic.document.harness is broken
    assert "older than the project" in schematic.statusBar().currentMessage()


def test_block_waits_for_its_drawing(
    schematic: MainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main_window, "LARGE", 1)
    start = place_of(schematic.view, ("connectors", "X3"), "X3 Питание")
    schematic.do("Rename", lambda harness: rename(harness, "connectors", "X3", "X33"))
    renamed = schematic.document.harness
    drag(schematic, schematic.view, start, start + QPoint(0, 60))
    assert schematic.document.harness is renamed
    qtbot.waitUntil(lambda: not schematic.background.is_working)
    start = place_of(schematic.view, ("connectors", "X33"), "X33 Питание")
    drag(schematic, schematic.view, start, start + QPoint(0, 60))
    assert schematic.document.stack.undoText() == "Move X33"
