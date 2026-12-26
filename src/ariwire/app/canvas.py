"""Shows a Drawing in a QGraphicsScene. One scene unit is one millimetre."""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum, auto

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFocusEvent,
    QFont,
    QFontMetricsF,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QResizeEvent,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QWidget,
)

from ariwire.core.curves import ImageError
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
    crossed_frame,
)
from ariwire.core.raster import look

# Qt rounds small font sizes such as 2.5 units, so text is laid out at this size and scaled down.
FONT_PIXELS = 100
MOST_PIXELS = 100_000_000  # limit for all images of a drawing together; 400 MB at 4 bytes per pixel


@dataclass(frozen=True, slots=True)
class Photos:
    """Decoded images of a drawing, keyed by file content.

    If the images exceed MOST_PIXELS in total, all of them are halved until they fit.
    """

    smaller: int = 0  # number of halvings
    found: Mapping[bytes, QPixmap] = field(default_factory=dict)
    pixels: Mapping[bytes, int] = field(default_factory=dict)  # per original file


OWNER = 0  # item data key that holds the harness object an item belongs to
MM_PER_INCH = 25.4
LEAST_ZOOM, MOST_ZOOM, ZOOM_STEP = 0.05, 40.0, 1.25
TOUCH = 1.0  # mm; shapes closer than this belong to the same block
REACH = 4  # px; tolerance for hitting thin wires
REVEAL_MARGIN = 60
SAME_MOMENT = 0.25  # s; a press this soon after a redraw was aimed at the previous drawing
LINES = {"connections", "cables", "wires", "segments"}
HOVER_COLOR, SELECTION_COLOR = "#ff9800", "#0a6ed1"


class Grip(Enum):
    """Effect of dragging an object."""

    LINE = auto()
    MOVE = auto()


@dataclass(slots=True)
class Drag:
    """A drag in progress: an object being moved or a new line being drawn."""

    owner: Owner
    grip: Grip
    pressed: QPoint
    start: QPointF
    end: QPointF
    is_moving: bool = False
    target: Owner = ()
    place: QPoint = field(default_factory=QPoint)  # in screen coordinates
    width: float = 0.0  # of the dragged block in the scene


class DrawingView(QGraphicsView):
    """Shows one drawing, fitted to the window until the user zooms or pans."""

    picked = Signal(object)  # owner under a click, or an empty tuple
    activated = Signal(object)  # the same for a double click
    zoomed = Signal()
    dragged = Signal(object)  # a finished Drag
    disturbed = Signal()  # a drag was not started, because the drawing changed under the mouse

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setMouseTracking(True)
        self.setAcceptDrops(False)  # the main window handles dropped files and types
        self.viewport().setAcceptDrops(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.fits = True  # follow the window size until the user zooms
        self.selected: Owner = ()
        self._hovered: Owner = ()
        self._areas: dict[Owner, list[QRectF]] = {}
        self._photos = Photos()
        self._drag_from: QPoint | None = None
        # Set by the window: returns how an object reacts to dragging, or None if it is fixed.
        self.grip: Callable[[Owner], Grip | None] = lambda _: None
        self._drag: Drag | None = None
        # A mouse press first moves the focus, which commits a typed text and may replace the
        # drawing before the press event arrives. The following fields detect this case.
        self._mouse: QPoint | None = None
        self._aim: Owner = ()  # owner under the mouse in the previous drawing
        self._redrawn = float("-inf")
        self._has_come = False  # the current press has also given the view the focus
        self._is_late = False

    # --- the drawing -------------------------------------------------------------------

    def show_drawing(self, drawing: Drawing) -> None:
        """Replace the drawing and keep the zoom and the visible position."""
        previous = self.scene()
        self._aim = () if self._mouse is None else self.owner_at(self._mouse)
        self._redrawn = time.monotonic()
        middle = self.mapToScene(self.viewport().rect().center())
        self._photos = _photos_of(drawing, self._photos)  # decoding is the slowest step
        self.setScene(fill_scene(drawing, self, self._photos))
        self._areas.clear()
        if previous is not None:
            previous.deleteLater()  # it is a child of the view and would stay in memory
        self._hovered = ()
        if self.fits:
            self.fit()
        else:
            self._set_margins()
            self.centerOn(middle)

    def clear(self) -> None:
        """Remove the drawing."""
        previous = self.scene()
        self._photos = Photos()
        self.setScene(None)
        self._areas.clear()
        if previous is not None:
            previous.deleteLater()

    def _set_margins(self) -> None:
        """Extend the scene rectangle so that any corner of the sheet can be centred."""
        if self.scene() is not None:
            sheet = self.scene().sceneRect()
            self.setSceneRect(sheet.adjusted(-sheet.width(), -sheet.height(), *_size(sheet)))

    # --- zoom --------------------------------------------------------------------------

    @property
    def zoom(self) -> float:
        """Zoom factor; 1 is the real size of the sheet."""
        return self.transform().m11() / (self.logicalDpiX() / MM_PER_INCH)

    def set_zoom(self, zoom: float) -> None:
        """Set the zoom factor, limited to LEAST_ZOOM..MOST_ZOOM."""
        if self.scene() is None:
            return
        self.fits = False
        self._set_margins()
        factor = min(MOST_ZOOM, max(LEAST_ZOOM, zoom)) / self.zoom
        self.scale(factor, factor)
        self.zoomed.emit()

    def fit(self) -> None:
        """Fit the whole sheet and keep it fitted when the window is resized."""
        self.fits = True
        if self.scene() is not None:
            self.setSceneRect(self.scene().sceneRect())
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self.zoomed.emit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Fit the drawing again, unless the user has zoomed."""
        super().resizeEvent(event)
        if self.fits:
            self.fit()

    def wheelEvent(self, event: QWheelEvent) -> None:
        """Zoom with Ctrl, scroll without it."""
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(self.zoom * ZOOM_STEP ** (event.angleDelta().y() / 120))
            event.accept()
        else:
            super().wheelEvent(event)

    # --- objects -----------------------------------------------------------------------

    def owner_at(self, place: QPoint) -> Owner:
        """Return the object at a view position; thin wires are hit within REACH pixels."""
        if self.scene() is None:
            return ()
        exact = self.items(place)
        near = self.items(QRect(place - QPoint(REACH, REACH), QSize(2 * REACH, 2 * REACH)))
        for item in [*exact, *near]:
            owner: Owner = item.data(OWNER) or ()
            # Exact hits come first: the background of a block must win over a wire next to it.
            if owner and owner[0] != "harness":
                return owner
        return ()

    def set_selected(self, owner: Owner) -> None:
        """Highlight an object on the drawing."""
        self.selected = owner
        self.viewport().update()

    def reveal(self, owner: Owner) -> None:
        """Scroll until an object is visible."""
        area = self._area(owner)
        if area.isValid():
            self.ensureVisible(area, REVEAL_MARGIN, REVEAL_MARGIN)

    def _area(self, owner: Owner) -> QRectF:
        if owner[:1] in {(kind,) for kind in LINES}:
            area = QRectF()
            for item in self._items_of(owner):
                area = area.united(item.sceneBoundingRect())
            return area
        return next(iter(self.areas_of(owner)), QRectF())

    def areas_of(self, owner: Owner) -> list[QRectF]:
        """Return the areas of an object from top to bottom, e.g. its block and table rows."""
        if owner not in self._areas:
            areas: list[QRectF] = []
            for item in self._items_of(owner):
                area = item.sceneBoundingRect().adjusted(*_around(TOUCH))
                while near := [other for other in areas if other.intersects(area)]:
                    areas = [other for other in areas if other not in near]
                    for other in near:
                        area = area.united(other)
                areas.append(area)
            places = [area.adjusted(*_around(-TOUCH)) for area in areas]
            self._areas[owner] = sorted(places, key=lambda area: (area.top(), area.left()))
        return self._areas[owner]

    def _area_at(self, owner: Owner, place: QPointF) -> QRectF:
        found = (area for area in self.areas_of(owner) if area.contains(place))
        return next(found, self._area(owner))

    def _width(self, owner: Owner, place: QPointF) -> float:
        """Return the width of the block's rectangles; text widths depend on the font and are
        ignored.
        """
        block = self._area_at(owner, place)
        area = QRectF()
        for item in self._items_of(owner):
            if isinstance(item, QGraphicsRectItem) and block.intersects(item.sceneBoundingRect()):
                area = area.united(item.mapRectToScene(item.rect()))
        return area.width()

    def _items_of(self, owner: Owner) -> list[QGraphicsItem]:
        if not owner or self.scene() is None:
            return []
        # Pins have longer owners than their connector, so they match its prefix. If the view does
        # not show a pin, its connector is used instead.
        for wanted in (owner, owner[:2]):
            size = len(wanted)
            items = self.scene().items()
            if found := [item for item in items if (item.data(OWNER) or ())[:size] == wanted]:
                return found
        return []

    def drawBackground(self, painter: QPainter, rect: QRectF | QRect) -> None:
        """Draw the sheet; it is white in every theme."""
        painter.fillRect(rect, self.palette().color(self.backgroundRole()).darker(108))
        if self.scene() is not None:
            painter.fillRect(self.scene().sceneRect(), QColor("white"))

    def drawForeground(self, painter: QPainter, rect: QRectF | QRect) -> None:
        """Highlight the selected and the hovered object and the current drag."""
        if (drag := self._drag) is not None and drag.is_moving:
            painter.setPen(QPen(QColor(HOVER_COLOR), 0.8, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if drag.grip is Grip.LINE:
                painter.drawLine(drag.start, drag.end)
            else:
                area = self._area_at(drag.owner, drag.start)
                painter.drawRect(area.translated(drag.end - drag.start))
        marks = ((self._hovered, HOVER_COLOR), (self.selected, SELECTION_COLOR))
        for owner, color in marks:
            if owner:
                self._mark(painter, owner, QColor(color))

    def _mark(self, painter: QPainter, owner: Owner, color: QColor) -> None:
        soft = QColor(color)
        soft.setAlphaF(0.35)
        is_line = owner[0] in LINES
        for item in self._items_of(owner):
            if is_line and isinstance(item, QGraphicsPathItem):
                painter.setPen(QPen(soft, item.pen().widthF() + 1.6))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(item.path())
            elif is_line:
                painter.fillRect(item.sceneBoundingRect(), soft)  # keeps the label readable
        if not is_line:
            painter.setPen(QPen(color, 0.8))
            soft.setAlphaF(0.10)
            painter.setBrush(soft)
            for area in self.areas_of(owner):
                painter.drawRect(area)

    # --- the mouse ---------------------------------------------------------------------

    def focusInEvent(self, event: QFocusEvent) -> None:
        """Note whether the focus came from a mouse press, see ``mousePressEvent``."""
        self._has_come = event.reason() == Qt.FocusReason.MouseFocusReason
        super().focusInEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Select an object and start a drag; the middle button pans the sheet."""
        if event.button() == Qt.MouseButton.MiddleButton:
            self._drag_from = event.position().toPoint()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            if self.fits:
                self.fits = False
                self._set_margins()
            return
        place = event.position().toPoint()
        owner = self.owner_at(place)
        is_redrawn = self._has_come and time.monotonic() - self._redrawn < SAME_MOMENT
        self._has_come = False
        if is_redrawn and self._aim != owner:
            # The press was aimed at the previous drawing, so a wire would start at the wrong pin.
            self._is_late = True
            self.picked.emit(self._aim if self._items_of(self._aim) else ())
            return
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self.picked.emit(owner)
        grip = self.grip(owner) if owner else None
        if event.button() == Qt.MouseButton.LeftButton and grip is not None:
            start = self.mapToScene(place)
            self._drag = Drag(owner, grip, place, start, start)
            return
        super().mousePressEvent(event)

    def _move_drag(self, drag: "Drag", place: QPoint) -> None:
        drag.end = self.mapToScene(place)
        far = (place - drag.pressed).manhattanLength()
        if not drag.is_moving and far >= QApplication.startDragDistance():
            drag.is_moving = True
            is_line = drag.grip is Grip.LINE
            shape = Qt.CursorShape.CrossCursor if is_line else Qt.CursorShape.SizeAllCursor
            self.viewport().setCursor(shape)
        self.viewport().update()

    def cancel_drag(self) -> bool:
        """Cancel the current drag; return False if there is none."""
        if self._drag is None:
            return False
        self._drag = None
        self.viewport().unsetCursor()
        self.viewport().update()
        return True

    def _finish_drag(self, drag: "Drag", place: QPoint) -> None:
        self.cancel_drag()
        if drag.is_moving:
            drag.target = self.owner_at(place)
            drag.place = self.viewport().mapToGlobal(place)
            drag.width = self._width(drag.owner, drag.start)
            self.dragged.emit(drag)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Escape cancels the current drag."""
        if event.key() == Qt.Key.Key_Escape and self.cancel_drag():
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Pan the sheet, update the drag or highlight the hovered object."""
        place = event.position().toPoint()
        self._mouse = place
        if self._is_late:
            self._is_late = False
            if event.buttons() & Qt.MouseButton.LeftButton:
                self.disturbed.emit()
        if self._drag_from is not None:
            step = place - self._drag_from
            self._drag_from = place
            for bar, change in (
                (self.horizontalScrollBar(), step.x()),
                (self.verticalScrollBar(), step.y()),
            ):
                bar.setValue(bar.value() - change)
            return
        if self._drag is not None:
            self._move_drag(self._drag, place)
        owner = self.owner_at(place)
        if owner != self._hovered:
            self._hovered = owner
            self.viewport().update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Finish panning or the current drag."""
        if event.button() == Qt.MouseButton.MiddleButton:
            self._drag_from = None
            self.viewport().unsetCursor()
            return
        if self._drag is not None and event.button() == Qt.MouseButton.LeftButton:
            self._finish_drag(self._drag, event.position().toPoint())
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Report the double-clicked object."""
        self.activated.emit(self.owner_at(event.position().toPoint()))

    def leaveEvent(self, event: QEvent) -> None:
        """Clear the hover highlight."""
        self._hovered = ()
        self._mouse = None
        self.viewport().update()
        super().leaveEvent(event)


def _size(rect: QRectF) -> tuple[float, float]:
    return rect.width(), rect.height()


def _photos_of(drawing: Drawing, known: Photos) -> Photos:
    """Return the images of a drawing; those already decoded are taken from ``known``."""
    files = list(dict.fromkeys(item.data for item in drawing.shapes if isinstance(item, Image)))
    pixels = {
        data: known.pixels[data] if data in known.pixels else _pixels_of(data) for data in files
    }
    smaller = 0
    while sum(pixels.values()) > MOST_PIXELS << 2 * smaller:
        smaller += 1
    present = known.found if known.smaller == smaller else {}
    return Photos(
        smaller,
        {data: present[data] if data in present else _photo(data, smaller) for data in files},
        pixels,
    )


def _pixels_of(data: bytes) -> int:
    try:
        _, width, height = look(data)
    except ImageError:  # unreadable images are drawn as a crossed frame
        return 0
    return width * height


def _photo(data: bytes, smaller: int) -> QPixmap:
    image = QImage.fromData(data)
    if smaller and not image.isNull():
        size = QSize(max(1, image.width() >> smaller), max(1, image.height() >> smaller))
        smooth = Qt.TransformationMode.SmoothTransformation
        image = image.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
    return QPixmap.fromImage(image)


def fill_scene(
    drawing: Drawing, parent: QObject | None = None, photos: Photos | None = None
) -> QGraphicsScene:
    """Create a scene with all shapes of the drawing; ``photos`` holds already decoded images."""
    photos = _photos_of(drawing, photos or Photos())
    scene = QGraphicsScene(0, 0, drawing.width, drawing.height, parent)
    item: QGraphicsItem
    for shape in drawing.shapes:
        match shape:
            case Polyline():
                path = QPainterPath(QPointF(*shape.points[0]))
                for point in shape.points[1:]:
                    path.lineTo(QPointF(*point))
                if shape.fill:
                    path.closeSubpath()
                item = scene.addPath(path, _pen(shape.stroke), _brush(shape.fill))
            case Circle():
                size = 2 * shape.radius
                corner = (shape.x - shape.radius, shape.y - shape.radius)
                item = scene.addEllipse(*corner, size, size, _pen(shape.stroke), _brush(shape.fill))
            case Arc():
                box = QRectF(shape.x, shape.y, 0, 0).adjusted(*_around(shape.radius))
                # Qt measures angles counterclockwise.
                path = QPainterPath()
                path.arcMoveTo(box, -shape.start)
                path.arcTo(box, -shape.start, shape.start - shape.end)
                item = scene.addPath(path, _pen(shape.stroke))
            case Rect():
                frame = (shape.x, shape.y, shape.width, shape.height)
                item = scene.addRect(*frame, _pen(shape.stroke), _brush(shape.fill))
            case Text():
                item = _add_text(scene, shape)
            case Image():
                item = _add_image(scene, shape, photos.found[shape.data])
        item.setData(OWNER, shape.owner)
    return scene


def _add_image(scene: QGraphicsScene, shape: Image, photo: QPixmap) -> QGraphicsItem:
    if photo.isNull():  # unreadable image: a crossed frame marks its place
        path, lines = QPainterPath(), crossed_frame(shape)
        for line in lines:
            path.addPolygon(QPolygonF([QPointF(*point) for point in line.points]))
        return scene.addPath(path, _pen(lines[0].stroke))
    item = scene.addPixmap(photo)
    item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
    item.setShapeMode(QGraphicsPixmapItem.ShapeMode.BoundingRectShape)  # include transparent parts
    scale = (shape.width / photo.width(), shape.height / photo.height())
    # The scale must be applied before the rotation: setRotation() would do it the other way round
    # and skew images with unequal scale factors.
    item.setTransform(QTransform.fromScale(*scale) * QTransform().rotate(shape.angle))
    item.setPos(shape.x, shape.y)
    return item


def _around(radius: float) -> tuple[float, float, float, float]:
    return -radius, -radius, radius, radius


def _brush(fill: str | None) -> QBrush:
    return QBrush(QColor(fill)) if fill else QBrush()


def _pen(stroke: Stroke) -> QPen:
    if stroke.width <= 0:
        return QPen(Qt.PenStyle.NoPen)  # a zero-width pen would be drawn as a hairline
    pen = QPen(QColor(stroke.color), stroke.width)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    if stroke.dash:
        pen.setDashPattern([length / stroke.width for length in stroke.dash])
    return pen


def _add_text(scene: QGraphicsScene, shape: Text) -> QGraphicsItem:
    font = QFont("Arial")
    font.setPixelSize(FONT_PIXELS)
    font.setBold(shape.bold)
    scale = shape.size / FONT_PIXELS
    item = scene.addSimpleText(shape.text, font)
    item.setBrush(QColor(shape.color))
    item.setScale(scale)
    ascent = QFontMetricsF(font).ascent()
    item.setTransformOriginPoint(0, ascent)  # rotate about the start of the baseline
    item.setPos(shape.x, shape.y - ascent)
    item.setRotation(shape.angle)
    return item
