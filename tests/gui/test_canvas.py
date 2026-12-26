"""Shapes on the canvas of the window."""

from pathlib import Path

import pytest
from PySide6.QtCore import QByteArray, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPixmap, QWheelEvent
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsEllipseItem,
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
)
from pytestqt.qtbot import QtBot
from tools.make_test_stencil import JPEG, png

from ariwire import services
from ariwire.app import canvas
from ariwire.app.canvas import DrawingView, fill_scene
from ariwire.builtin.svg import to_svg
from ariwire.core.drawing import (
    Arc,
    Circle,
    Drawing,
    Image,
    Owner,
    Polyline,
    Rect,
    Stroke,
    Text,
    turned,
)

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.usefixtures("qtbot")
def test_circle_arc_and_filled_area() -> None:
    thin = Stroke(width=0.0)
    drawing = Drawing(
        "T",
        100,
        100,
        (
            Circle(50, 40, 10, thin, "#ff0000"),
            Arc(50, 40, 10, 0, 90, thin),
            Polyline(((0, 0), (10, 0), (10, 10)), thin, fill="#00ff00"),
        ),
    )
    scene = fill_scene(drawing)
    area, arc, circle = scene.items()  # topmost first
    assert isinstance(circle, QGraphicsEllipseItem)
    box = circle.rect()
    assert (box.x(), box.y(), box.width(), box.height()) == (40, 30, 20, 20)
    assert circle.brush().color().name() == "#ff0000"
    assert isinstance(arc, QGraphicsPathItem)
    # From the right (0 degrees) clockwise to the bottom (90 degrees): y goes down.
    path = arc.path()
    start, end = path.pointAtPercent(0), path.pointAtPercent(1)
    assert (start.x(), start.y()) == pytest.approx((60, 40), abs=0.01)
    assert (end.x(), end.y()) == pytest.approx((50, 50), abs=0.01)
    assert isinstance(area, QGraphicsPathItem)
    assert area.brush().color().name() == "#00ff00"


@pytest.fixture
def view(qtbot: QtBot, workspace: services.Workspace) -> DrawingView:
    harness = services.open_project(FIXTURES / "projects/branched.ariwire")
    result = DrawingView()
    qtbot.addWidget(result)
    result.resize(900, 600)
    result.show()
    result.show_drawing(services.draw(workspace, services.with_options(harness, look=2)))
    return result


def place_of(view: DrawingView, owner: Owner, text: str = "") -> QPoint:
    """Return the centre of a shape of an object in view coordinates."""
    for item in view.scene().items():
        if (item.data(0) or ()) == owner and (not text or getattr(item, "text", str)() == text):
            return view.mapFromScene(item.sceneBoundingRect().center())
    raise AssertionError(owner)


@pytest.mark.parametrize("size", [(600, 400), (500, 1200), (200, 150)])
def test_drawing_fits_a_small_view(view: DrawingView, size: tuple[int, int]) -> None:
    view.resize(*size)
    QApplication.processEvents()
    box = view.mapFromScene(view.scene().sceneRect()).boundingRect()
    area = view.viewport().rect()
    part = max(box.width() / area.width(), box.height() / area.height())
    assert part == pytest.approx(1, abs=0.05)


def test_click_tells_what_is_there(view: DrawingView) -> None:
    picked: list[Owner] = []
    view.picked.connect(picked.append)
    left = Qt.MouseButton.LeftButton
    QTest.mouseClick(view.viewport(), left, pos=place_of(view, ("connectors", "X2"), "X2 Плата"))
    QTest.mouseClick(view.viewport(), left, pos=place_of(view, ("connectors", "X1", "3"), "TXD"))
    QTest.mouseClick(view.viewport(), left, pos=QPoint(3, 3))
    assert picked == [("connectors", "X2"), ("connectors", "X1", "3"), ()]


def test_thin_wire_is_hit_from_a_few_pixels_away(qtbot: QtBot) -> None:
    owner = ("connections", "C1")
    line = Polyline(((10, 50), (90, 50)), Stroke(width=0.1), owner=owner)
    view = DrawingView()
    qtbot.addWidget(view)
    view.resize(400, 400)
    view.show_drawing(Drawing("T", 100, 100, (line,)))
    middle = view.mapFromScene(QPointF(50, 50))
    assert view.owner_at(middle) == owner
    assert view.owner_at(middle + QPoint(0, 3)) == owner
    assert view.owner_at(middle + QPoint(0, 12)) == ()


def test_wire_under_the_mouse_is_marked_up_to_both_ends(view: DrawingView) -> None:
    before = view.grab().toImage()
    place = place_of(view, ("connections", "C6"), "L3 RD 0.75 mm² 450 mm")
    move = QMouseEvent(
        QMouseEvent.Type.MouseMove,
        QPointF(place),
        view.viewport().mapToGlobal(QPointF(place)),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view.viewport(), move)
    after = view.grab().toImage()
    assert after != before
    # The mark is an area around the whole wire: check just beside both of its ends.
    wire = next(
        item
        for item in view.scene().items()
        if isinstance(item, QGraphicsPathItem) and item.data(0) == ("connections", "C6")
    )
    for part in (0.02, 0.98):
        point = view.mapFromScene(wire.path().pointAtPercent(part))
        beside = [point + QPoint(dx, dy) for dx in range(-4, 5) for dy in range(-4, 5)]
        scale = after.devicePixelRatio()
        assert any(
            after.pixel(int(p.x() * scale), int(p.y() * scale))
            != before.pixel(int(p.x() * scale), int(p.y() * scale))
            for p in beside
        )


def wheel(view: DrawingView, place: QPoint, steps: int, *, ctrl: bool) -> None:
    keys = Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier
    event = QWheelEvent(
        QPointF(place),
        view.viewport().mapToGlobal(QPointF(place)),
        QPoint(),
        QPoint(0, 120 * steps),
        Qt.MouseButton.NoButton,
        keys,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(view.viewport(), event)


def test_wheel_with_ctrl_zooms_and_keeps_the_choice(view: DrawingView) -> None:
    zoom = view.zoom
    wheel(view, QPoint(300, 200), 2, ctrl=True)
    assert view.zoom == pytest.approx(zoom * 1.25**2)
    view.resize(700, 500)
    QApplication.processEvents()
    assert view.zoom == pytest.approx(zoom * 1.25**2), "the user has chosen the zoom"
    wheel(view, QPoint(300, 200), -1, ctrl=False)
    assert view.zoom == pytest.approx(zoom * 1.25**2)
    view.set_zoom(1e9)
    assert view.zoom == pytest.approx(40)


def test_middle_button_moves_the_sheet(view: DrawingView) -> None:
    view.set_zoom(2.0)
    start = view.mapToScene(QPoint(100, 100))
    middle = Qt.MouseButton.MiddleButton
    QTest.mousePress(view.viewport(), middle, pos=QPoint(300, 300))
    move = QMouseEvent(
        QMouseEvent.Type.MouseMove,
        QPointF(250, 280),
        view.viewport().mapToGlobal(QPointF(250, 280)),
        Qt.MouseButton.NoButton,
        middle,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view.viewport(), move)
    QTest.mouseRelease(view.viewport(), middle, pos=QPoint(250, 280))
    now = view.mapFromScene(start)
    assert (now.x(), now.y()) == pytest.approx((50, 80), abs=2)


def test_selected_object_is_brought_into_view(view: DrawingView) -> None:
    view.set_zoom(3.0)
    view.reveal(("connectors", "X3"))
    area = view.viewport().rect()
    assert area.contains(place_of(view, ("connectors", "X3"), "X3 Питание"))
    view.reveal(("connectors", "X1"))
    assert area.contains(place_of(view, ("connectors", "X1"), "X1 Стенд"))


def test_shape_without_a_pen_has_no_line(qtbot: QtBot) -> None:
    drawing = Drawing("T", 10, 10, (Rect(1, 1, 5, 5, Stroke(width=0), "#ff0000"), Text(1, 1, "a")))
    scene = fill_scene(drawing)
    pens = [item.pen() for item in scene.items() if isinstance(item, QGraphicsRectItem)]
    assert [pen.style() for pen in pens] == [Qt.PenStyle.NoPen]


@pytest.mark.parametrize(
    ("angle", "middle"), [(0, (1, -1)), (90, (1, 1)), (180, (-1, 1)), (270, (-1, -1))]
)
def test_turned_text_goes_clockwise_around_its_start(
    qtbot: QtBot, angle: float, middle: tuple[int, int]
) -> None:
    drawing = Drawing("T", 100, 100, (Text(50, 50, "ABCDEF", 5, angle=angle),))
    scene = fill_scene(drawing)
    [item] = scene.items()
    box = item.sceneBoundingRect()
    # Before the rotation, the centre of the letters is to the right of the start and above it.
    seen = (box.center().x() - 50, box.center().y() - 50)
    assert tuple(1 if value > 0 else -1 for value in seen) == middle
    is_upright = angle % 180 != 0
    assert (box.height() > 2 * box.width()) == is_upright
    assert max(abs(value) for value in seen) == pytest.approx(max(box.width(), box.height()) / 2)


def seen(drawing: Drawing, *places: tuple[float, float]) -> list[str]:
    """Render a sheet at 10 pixels per millimetre and return its colours at some points."""
    image = QImage(int(drawing.width * 10), int(drawing.height * 10), QImage.Format.Format_RGB32)
    image.fill(QColor("#cccccc"))
    painter = QPainter(image)
    fill_scene(drawing).render(painter, QRectF(image.rect()))
    painter.end()
    return [image.pixelColor(round(x * 10), round(y * 10)).name() for x, y in places]


@pytest.mark.usefixtures("qtbot")
@pytest.mark.parametrize("angle", [0, 30, 90, 180, 200])
@pytest.mark.parametrize("size", [(16, 8), (16, 20)])
def test_photo_is_in_its_place(angle: float, size: tuple[float, float]) -> None:
    """The aspect ratio may differ from that of the file; a rotation must not skew the photo."""
    width, height = size
    photo = Image(40, 40, width, height, png(8, 4, "RGWB"), angle=angle)
    # One millimetre inside every corner, then one millimetre outside.
    inner = [(1, 1), (width - 1, 1), (1, height - 1), (width - 1, height - 1)]
    outer = [(-1, 1), (width + 1, 1), (1, height + 1), (width - 1, -1)]
    places = [turned((40 + x, 40 + y), (40, 40), angle) for x, y in (*inner, *outer)]
    found = seen(Drawing("T", 80, 80, (photo,)), *places)
    assert found[:4] == ["#c81e1e", "#1ea03c", "#ffffff", "#1e3cc8"]
    assert found[4:] == ["#cccccc"] * 4


@pytest.mark.usefixtures("qtbot")
def test_photo_can_be_seen_through_but_is_hit_everywhere() -> None:
    owner = ("connectors", "X1")
    drawing = Drawing("T", 50, 50, (Image(10, 10, 8, 4, png(8, 4, "R  B"), owner=owner),))
    assert seen(drawing, (11, 11), (17, 11)) == ["#c81e1e", "#cccccc"]
    scene = fill_scene(drawing)
    [item] = scene.items(QPointF(17, 11))
    assert item.data(0) == owner


@pytest.mark.usefixtures("qtbot")
def test_damaged_photo_becomes_a_frame() -> None:
    owner = ("connectors", "X1")
    image = Image(10, 10, 8, 4, b"no image", angle=90, owner=owner)
    scene = fill_scene(Drawing("T", 50, 50, (image,)))
    [frame] = scene.items()
    assert isinstance(frame, QGraphicsPathItem)
    box = frame.path().boundingRect()
    assert (box.x(), box.y(), box.width(), box.height()) == pytest.approx((6, 10, 4, 8))
    assert frame.data(0) == owner


def test_photo_is_read_only_once(qtbot: QtBot) -> None:
    def pixmap(view: DrawingView) -> QPixmap:
        [item] = view.scene().items()
        assert isinstance(item, QGraphicsPixmapItem)
        return item.pixmap()

    view = DrawingView()
    qtbot.addWidget(view)
    view.show_drawing(Drawing("T", 50, 50, (Image(10, 10, 8, 4, png(8, 4)),)))
    first = pixmap(view).cacheKey()
    view.show_drawing(Drawing("T", 50, 50, (Image(20, 10, 8, 4, png(8, 4)),)))
    assert pixmap(view).cacheKey() == first
    view.show_drawing(Drawing("T", 50, 50, (Image(20, 10, 8, 4, JPEG),)))
    assert pixmap(view).size().width() == 16
    view.show_drawing(Drawing("T", 50, 50, (Image(10, 10, 8, 4, png(8, 4)),)))
    assert pixmap(view).cacheKey() != first, "what is not shown any more is not kept"


@pytest.mark.usefixtures("qtbot")
def test_svg_file_looks_like_the_window() -> None:
    """An image used once is embedded in place; one used several times is shared by ``<use>``."""
    photo = png(8, 4, "RGWB")
    images = [Image(20, 20, 16, 8, photo), Image(60, 40, 16, 20, photo, angle=120)]
    for shapes in ([images[0]], [images[1]], images):
        drawing = Drawing("T", 80, 80, tuple(shapes))
        places = [
            turned((shape.x + x, shape.y + y), (shape.x, shape.y), shape.angle)
            for shape in shapes
            for x in (1, shape.width - 1)
            for y in (1, shape.height - 1)
        ]
        image = QImage(800, 800, QImage.Format.Format_RGB32)
        image.fill(QColor("#cccccc"))
        painter = QPainter(image)
        QSvgRenderer(QByteArray(to_svg(drawing).encode())).render(painter)
        painter.end()
        found = [image.pixelColor(round(x * 10), round(y * 10)).name() for x, y in places]
        assert found == seen(drawing, *places)
        assert found[:4] == ["#c81e1e", "#ffffff", "#1ea03c", "#1e3cc8"]


def test_very_many_photos_are_kept_smaller(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    """Decoded, 400 photos of a 2 MB project would take 1.5 GB of memory."""
    monkeypatch.setattr(canvas, "MOST_PIXELS", 2 * 16 * 16)
    files = [png(16, 16, colors) for colors in ("RGWB", "BGWR", "WWRR")]
    view = DrawingView()
    qtbot.addWidget(view)

    def widths(count: int) -> list[int]:
        shapes = tuple(Image(20 * at, 10, 16, 8, data) for at, data in enumerate(files[:count]))
        view.show_drawing(Drawing("T", 80, 80, shapes))
        items = [item for item in view.scene().items() if isinstance(item, QGraphicsPixmapItem)]
        assert all(item.sceneBoundingRect().width() == pytest.approx(16) for item in items)
        return [item.pixmap().width() for item in items]

    assert widths(2) == [16, 16]
    assert widths(3) == [8, 8, 8]
    assert widths(1) == [16]


@pytest.mark.usefixtures("qtbot")
def test_photo_is_drawn_smoothly() -> None:
    scene = fill_scene(Drawing("T", 50, 50, (Image(10, 10, 8, 4, JPEG),)))
    [item] = scene.items()
    assert isinstance(item, QGraphicsPixmapItem)
    assert item.transformationMode() == Qt.TransformationMode.SmoothTransformation
