"""The sheet style: size, frame, title block, changes and notes."""

from datetime import date

import pytest
from tests.samples import busy_harness
from tools.make_test_stencil import JPEG

from ariwire.builtin.sheet import SHEETS, SheetStyle, _bounds
from ariwire.core.company import Company
from ariwire.core.drawing import Circle, Drawing, Image, Layer, Polyline, Rect, Text
from ariwire.core.edit import change_harness
from ariwire.core.fonts import SMALLEST_TEXT
from ariwire.core.model import Harness, Revision
from ariwire.core.picture import Picture, PictureCircle, PictureText
from ariwire.render.build import build_drawing

NOBODY = Company()


def on_sheet(harness: Harness, company: Company = NOBODY, **options: object) -> Drawing:
    drawing = harness.drawing.model_copy(update={"look": 2, "style": "sheet", **options})
    harness = harness.model_copy(update={"drawing": drawing})
    return SheetStyle().apply(build_drawing(harness), harness, company)


@pytest.fixture
def full(branched: Harness) -> Harness:
    return change_harness(
        branched,
        customer="Test customer",
        author="Test author",
        checked_by="Test checker",
        date=date(2026, 12, 25),
        description="Test description",
        revisions=tuple(
            Revision(
                revision=str(number),
                date=date(2026, 12, number),
                author="A",
                description=f"R{number}",
            )
            for number in range(1, 13)
        ),
        notes=("First note.", "Second note, " * 20),
    )


def texts(drawing: Drawing) -> list[str]:
    return [shape.text for shape in drawing.shapes if isinstance(shape, Text)]


def test_title_block_has_every_field(full: Harness) -> None:
    drawing = on_sheet(full, Company("Test company"))
    found = texts(drawing)
    for value in (
        "Тестовый жгут RS-232", "AW-0001", "A", "A4", "Test customer", "Test author",
        "Test checker", "2026-12-25", "Test description", "not to scale", "Test company",
    ):  # fmt: skip
        assert value in found, value
    assert (drawing.width, drawing.height) == SHEETS["A4"]
    russian = texts(on_sheet(full, language="ru"))
    assert {"Разработал", "Проверил", "без масштаба", "Примечания"} <= set(russian)


def test_heading_is_not_repeated(branched: Harness) -> None:
    assert not [text for text in texts(on_sheet(branched)) if "rev. A" in text]


def test_only_the_latest_changes_are_shown(full: Harness) -> None:
    found = texts(on_sheet(full))
    assert "R12" in found
    assert "R5" in found
    assert "R4" not in found
    assert "earlier changes: 4" in found, "nobody should think that these are all"


def test_notes_get_a_larger_sheet_or_tell_how_much_is_missing(branched: Harness) -> None:
    harness = change_harness(branched, notes=tuple(f"Note {number}" for number in range(1, 31)))
    drawing = on_sheet(harness)
    found = texts(drawing)
    assert drawing.width > SHEETS["A4"][0]
    assert {f"{number}. Note {number}" for number in range(1, 31)} <= set(found)
    small = texts(on_sheet(harness, sheet="A4"))
    shown = sum(". Note " in text for text in small)
    assert 0 < shown < 30
    assert f"… more lines in the project: {30 - shown}" in small


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("number", "AW-0001-2026-DOOR-LEFT-AND-RIGHT"),
        ("revision", "REV-2026-12-25"),
        ("name", "A harness with a long name for the door on the left side of the test stand"),
    ],
)
def test_long_values_become_smaller_and_stay_whole(
    branched: Harness, field: str, value: str
) -> None:
    drawing = on_sheet(change_harness(branched, **{field: value}))
    assert value in " ".join(texts(drawing))
    left, _, right, _ = _bounds(drawing.shapes)
    assert 0 <= left < right <= drawing.width


def test_small_letters_of_a_picture_do_not_change_the_sheet(branched: Harness) -> None:
    picture = Picture(width=20, height=10, shapes=(PictureText(x=5, y=5, text="1", size=0.8),))
    types = tuple(item.model_copy(update={"picture": picture}) for item in branched.connector_types)
    pictured = branched.model_copy(update={"connector_types": types})
    assert on_sheet(pictured).width == SHEETS["A4"][0]


def test_everything_is_inside_the_frame(full: Harness) -> None:
    logo = Picture(width=10, height=5, shapes=(PictureCircle(x=5, y=2.5, radius=2.5),))
    company = Company("Very long name of a company " * 5, logo)
    for harness in (full, busy_harness(), Harness(name="Empty"), Harness(name="Long " * 60)):
        for sheet in (None, "A4", "A0"):
            drawing = on_sheet(harness, company, sheet=sheet)
            frame = next(shape for shape in drawing.shapes if shape.layer is Layer.FRAME)
            assert isinstance(frame, Rect)
            left, top, right, bottom = _bounds(drawing.shapes)
            assert left >= frame.x - 0.01
            assert top >= frame.y - 0.01
            assert right <= frame.x + frame.width + 0.01
            assert bottom <= frame.y + frame.height + 0.01


def test_drawing_does_not_touch_the_band_below(full: Harness) -> None:
    for harness in (full, busy_harness()):
        drawing = on_sheet(harness)
        own = [shape for shape in drawing.shapes if shape.layer is not Layer.FRAME]
        band = [
            shape
            for shape in drawing.shapes
            if shape.layer is Layer.FRAME and not (isinstance(shape, Rect) and shape.height > 100)
        ]
        assert _bounds(own)[3] < _bounds(band)[1]


def test_smallest_sheet_with_readable_texts_is_chosen(branched: Harness) -> None:
    assert on_sheet(branched).width == 297
    drawing = on_sheet(busy_harness(), hide_unused_pins=True)
    own = [
        shape for shape in drawing.shapes if shape.layer is Layer.TEXT and isinstance(shape, Text)
    ]
    assert min(shape.size for shape in own) >= SMALLEST_TEXT
    smaller = {width: name for name, (width, _) in SHEETS.items() if width < drawing.width}
    for name in smaller.values():
        forced = on_sheet(busy_harness(), hide_unused_pins=True, sheet=name)
        small = [shape.size for shape in forced.shapes if isinstance(shape, Text) and shape.owner]
        assert min(small) < SMALLEST_TEXT


def test_turned_text_stays_inside_the_frame(branched: Harness) -> None:
    long = Text(0, 0, "a text that goes up " * 5, angle=270, layer=Layer.TEXT)
    drawing = SheetStyle().apply(Drawing("T", 10, 10, (long,)), branched, Company())
    text = drawing.shapes[0]
    assert isinstance(text, Text)
    left, top, right, bottom = _bounds((text,))
    assert bottom - top > 10 * (right - left)
    assert (left, top) > (20, 10)
    assert bottom < drawing.height - 50, "above the title block"


def test_photo_stays_inside_the_frame(branched: Harness) -> None:
    """A turned photo extends to the left of its corner, where there is no other shape."""
    options = branched.drawing.model_copy(update={"look": 2, "style": "sheet"})
    photo = Image(0, 0, 500, 40, JPEG, angle=120)
    drawing = SheetStyle().apply(
        Drawing("T", 10, 10, (photo,)), change_harness(branched, drawing=options), NOBODY
    )
    [found] = [shape for shape in drawing.shapes if isinstance(shape, Image)]
    frame = next(shape for shape in drawing.shapes if isinstance(shape, Rect))
    xs, ys = zip(*found.corners(), strict=True)
    left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
    assert _bounds([found]) == pytest.approx((left, top, right, bottom))
    assert frame.x <= left < right <= frame.x + frame.width
    assert frame.y <= top < bottom <= frame.y + frame.height


def test_drawing_is_never_made_larger(branched: Harness) -> None:
    drawing = on_sheet(branched, sheet="A0")
    sizes = {shape.size for shape in drawing.shapes if isinstance(shape, Text) and shape.owner}
    assert sizes == {2.5}


def test_logo_keeps_its_proportions(branched: Harness) -> None:
    logo = Picture(width=100, height=10, shapes=(PictureCircle(x=50, y=5, radius=5),))
    drawing = on_sheet(branched, Company("", logo))
    [circle] = [shape for shape in drawing.shapes if isinstance(shape, Circle)]
    assert circle.radius == pytest.approx(5 * 57 / 100)


def test_wires_keep_their_shape_and_owner(branched: Harness) -> None:
    drawing = on_sheet(branched)
    owners = {shape.owner for shape in drawing.shapes if isinstance(shape, Polyline)}
    assert ("connections", "C1") in owners
