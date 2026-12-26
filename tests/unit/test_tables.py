"""Rows of the tables and their place under the schematic."""

import pytest
from tests.samples import busy_harness

from ariwire.builtin.sheet import _bounds
from ariwire.core import edit
from ariwire.core.drawing import Drawing, Layer, Polyline, Rect, Text
from ariwire.core.fonts import text_width
from ariwire.core.index import HarnessIndex
from ariwire.core.model import (
    Connection,
    FreeEnd,
    Harness,
    PinRef,
    PinSignal,
    Splice,
    SpliceRef,
    Wire,
    WireRef,
)
from ariwire.core.report import cut_report
from ariwire.core.tables import connection_rows, end_name, pin_rows
from ariwire.render.build import build_drawing
from ariwire.render.tables import MOST_ROWS


def draw(harness: Harness, **options: object) -> Drawing:
    drawing = harness.drawing.model_copy(update={"look": 2, **options})
    return build_drawing(harness.model_copy(update={"drawing": drawing}))


def cells(drawing: Drawing, start: str) -> list[list[str]]:
    """Return the texts of the table whose title begins with ``start``."""
    texts = [shape for shape in drawing.shapes if isinstance(shape, Text)]
    title = next(shape for shape in reversed(texts) if shape.text.startswith(start) and shape.bold)
    rows: dict[float, list[Text]] = {}
    right = min(
        (
            shape.x
            for shape in texts
            if shape.y == title.y and shape.x > title.x and shape.layer is Layer.TEXT
        ),
        default=drawing.width,
    )
    for shape in texts:
        if title.x <= shape.x < right and title.y < shape.y < title.y + 200:
            rows.setdefault(round(shape.y, 2), []).append(shape)
    return [
        [text.text for text in sorted(row, key=lambda text: text.x)]
        for _, row in sorted(rows.items())
    ]


def test_pinout_tells_where_every_contact_goes(branched: Harness) -> None:
    index = HarnessIndex(branched)
    rows = {row.pin: row for row in pin_rows(index, index.connectors["X2"])}
    assert len(rows) == 9
    assert (rows["2"].signal, rows["2"].role) == ("RXD", "in")
    assert [(end_name(end), wire) for _, end, wire in rows["2"].joined] == [("X1.3", "W1:2")]
    assert [end_name(end) for _, end, _ in rows["5"].joined] == ["SP1"]
    assert [end_name(end) for _, end, _ in rows["7"].joined] == ["X2.8"], "a loop"
    assert rows["1"].joined == ()


def test_connections_have_everything_for_the_workshop(shielded: Harness) -> None:
    rows = connection_rows(HarnessIndex(shielded))
    first, _, shield, free = rows
    assert (first.conductor, first.color, first.area_mm2, first.length_mm) == (
        "W1:1",
        "WH",
        None,
        500,
    )
    assert first.part == "TEST-CABLE-3"
    assert shield.is_shield
    assert end_name(free.end) == "free (N2)"


def test_names_of_ends() -> None:
    assert end_name(PinRef(connector="X1", pin="2")) == "X1.2"
    assert end_name(SpliceRef(splice="SP1")) == "SP1"
    assert end_name(FreeEnd(node="N1"), "свободный") == "свободный (N1)"


def test_every_table_has_its_own_switch(branched: Harness) -> None:
    def titles(**options: object) -> list[str]:
        shapes = draw(branched, **options).shapes
        return [
            shape.text
            for shape in shapes
            if isinstance(shape, Text) and shape.bold and not shape.owner and shape.size == 2.5
        ]

    assert titles() == []
    assert titles(pinout_table=True)[0] == "X1 · Стенд · DSUB-9"
    assert titles(pinout_table=True).count("Pin") == 3
    assert titles(connection_table=True)[0] == "Connections"


def test_contents_of_the_drawn_tables(branched: Harness) -> None:
    first = branched.connectors[0]
    signals = (PinSignal(pin="1", name="SHIELD", description="Экран кабеля"), *first.signals)
    connectors = (first.model_copy(update={"signals": signals}), *branched.connectors[1:])
    harness = branched.model_copy(update={"connectors": connectors})
    pinout = cells(draw(harness, pinout_table=True), "X1 ·")
    assert pinout[:3] == [
        ["Pin", "Signal", "Role", "Description", "Goes to"],
        ["1", "SHIELD", "Экран кабеля"],
        ["2", "RXD", "in", "X2.3"],
    ]
    table = cells(draw(branched, connection_table=True, language="ru"), "Соединения")
    assert table[0] == ["Откуда", "Куда", "Провод", "Цвет", "мм²", "Длина, мм"]
    assert table[1] == ["X1.2", "X2.3", "W1:1", "WH", "0.5", "550"]
    assert len(table) == 8


def test_unknown_length_is_not_zero(branched: Harness) -> None:
    segments = (branched.segments[0].model_copy(update={"length_mm": None}), *branched.segments[1:])
    drawing = draw(branched.model_copy(update={"segments": segments}), connection_table=True)
    assert cells(drawing, "Connections")[1][-1] == "?"


def test_unused_pins_are_left_out_together_with_the_schematic(branched: Harness) -> None:
    drawing = draw(branched, pinout_table=True, hide_unused_pins=True)
    assert [row[0] for row in cells(drawing, "X1 ·")] == ["Pin", "2", "3", "5", "9"]


def test_long_table_is_cut_into_parts_with_headers() -> None:
    drawing = draw(busy_harness(), connection_table=True)
    titles = [
        shape.text
        for shape in drawing.shapes
        if isinstance(shape, Text) and shape.text.startswith("Connections")
    ]
    assert titles == ["Connections (1/2)", "Connections (2/2)"]
    assert len(cells(drawing, "Connections (1/2)")) == MOST_ROWS + 1
    assert len(cells(drawing, "Connections (2/2)")) == 21


@pytest.mark.parametrize("sample", ["branched", "busy"])
def test_tables_do_not_cover_anything(sample: str, request: pytest.FixtureRequest) -> None:
    harness = busy_harness() if sample == "busy" else request.getfixturevalue(sample)
    plain = draw(harness)
    full = draw(harness, pinout_table=True, connection_table=True)
    assert full.shapes[: len(plain.shapes)] == plain.shapes, "the schematic itself is the same"
    boxes = [shape for shape in full.shapes[len(plain.shapes) :] if isinstance(shape, Rect)]
    assert min(box.y for box in boxes) >= plain.height
    assert max(box.x + box.width for box in boxes) <= full.width
    assert max(box.y + box.height for box in boxes) <= full.height
    corners = {(round(box.x, 3), round(box.y, 3)) for box in boxes}
    assert len(corners) == len(boxes)
    assert not [shape for shape in full.shapes[len(plain.shapes) :] if isinstance(shape, Polyline)]
    for text in full.shapes[len(plain.shapes) :]:
        if isinstance(text, Text) and text.owner:
            [box] = [
                box
                for box in boxes
                if box.x < text.x < box.x + box.width and box.y < text.y < box.y + box.height
            ]
            assert text.x + text_width(text.text, text.size) <= box.x + box.width


def test_harness_without_connections_has_no_empty_table() -> None:
    drawing = draw(Harness(name="Empty"), pinout_table=True, connection_table=True)
    assert len(drawing.shapes) == 1


def test_contact_with_many_wires_shows_all_of_them(shielded: Harness) -> None:
    first = shielded.connections[0]
    numbers = range(1, 21)
    harness = shielded.model_copy(
        update={
            "wires": tuple(Wire(id=f"L{number}") for number in numbers),
            "splices": tuple(Splice(id=f"SPLICE{number}", node="N1") for number in numbers),
            "connections": tuple(
                Connection(
                    id=f"C{number}",
                    conductor=WireRef(wire=f"L{number}"),
                    start=first.start,
                    end=SpliceRef(splice=f"SPLICE{number}"),
                )
                for number in numbers
            ),
        }
    )
    drawing = draw(harness, pinout_table=True)
    words = " ".join(shape.text for shape in drawing.shapes if isinstance(shape, Text)).split()
    assert [number for number in numbers if f"SPLICE{number}," in words] == list(numbers[:-1])
    assert "…" not in " ".join(words)
    _, _, right, bottom = _bounds(drawing.shapes)
    assert right <= drawing.width
    assert bottom <= drawing.height


def test_long_name_keeps_its_contact(branched: Harness) -> None:
    name = "PANEL-UPRAVLENIYA-NASOSOM-LEVAYA-STOYKA-XP1"
    harness = edit.rename(branched, "connectors", "X1", name)
    rows = cells(draw(harness, connection_table=True), "Connections")
    text = "".join("".join(row) for row in rows)
    for pin in "2359":
        assert f"XP1.{pin}" in text, "the fitter would not know the contact"
    assert "…" not in text


@pytest.mark.parametrize(
    ("length", "shown"),
    [(1_500_000.0, "1500000"), (100_000.5, "100000.5"), (12_345.67, "12345.67")],
)
def test_one_length_is_written_the_same_everywhere(
    branched: Harness, length: float, shown: str
) -> None:
    harness = edit.change(branched, "segments", "S1", length_mm=length)
    core = next(row for row in cut_report(harness).rows if row[2] == "W1:3")
    assert str(core[6]) == shown
    table = cells(draw(harness, connection_table=True), "Connections")
    assert next(row for row in table if "W1:3" in row)[-1] == shown
    segments = cells(draw(harness, view="topology"), "Segments")
    assert next(row for row in segments if row[0] == "S1")[3] == shown
    for look in (1, 2):
        texts = [
            shape.text
            for shape in draw(harness, look=look).shapes
            if isinstance(shape, Text) and shape.text.startswith("W1:3 ")
        ]
        assert texts == [f"W1:3 GN 0.5 mm² {shown} mm"]


def test_shield_has_a_word_instead_of_a_colour(shielded: Harness) -> None:
    rows = cells(draw(shielded, connection_table=True), "Connections")
    assert [row[3] for row in rows if "W1:shield" in row] == ["shield"]
