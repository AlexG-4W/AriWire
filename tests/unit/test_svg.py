"""The SVG text itself: it must be valid whatever names a project contains."""

from xml.etree import ElementTree as ET

import pytest
from tools.make_test_stencil import JPEG, png

from ariwire.builtin.svg import to_svg
from ariwire.core.drawing import Arc, Circle, Drawing, Image, Polyline, Text
from ariwire.core.picture import PictureImage
from ariwire.library.svg_picture import svg_to_picture


@pytest.mark.parametrize("bad", ["\x01", "\x0b", "\x1f", "\ud800", "\ufffe", "\uffff"])
def test_character_that_xml_forbids_is_replaced(bad: str) -> None:
    name = f"a{bad}b"
    root = ET.fromstring(to_svg(Drawing(name, 10, 10, (Text(1, 1, name),))))  # noqa: S314
    texts = [item.text for item in root.iter() if item.text and item.text.strip()]
    assert texts == ["a\ufffdb", "a\ufffdb"]


def test_other_characters_stay() -> None:
    name = "Жгут <№ 1> & \t 𝛀 \ue000"
    root = ET.fromstring(to_svg(Drawing(name, 10, 10, ())))  # noqa: S314
    assert root[0].text == name


def test_circle_arc_and_filled_area() -> None:
    drawing = Drawing(
        "T",
        100,
        100,
        (
            Circle(50, 40, 10, fill="#ff0000"),
            Arc(50, 40, 10, 0, 90),
            Polyline(((0, 0), (10, 0), (10, 10)), fill="#00ff00"),
        ),
    )
    _, _, circle, arc, area = ET.fromstring(to_svg(drawing))  # noqa: S314 (XML written by this test)
    assert (circle.get("cx"), circle.get("cy"), circle.get("r")) == ("50", "40", "10")
    assert circle.get("fill") == "#ff0000"
    assert arc.get("d") == "M60,40A10,10 0 0 1 57.07,47.07A10,10 0 0 1 50,50"
    assert area.tag.endswith("polygon")
    assert area.get("fill") == "#00ff00"


def test_line_in_hebrew_is_read_from_the_right() -> None:
    texts = (Text(5, 10, "אספקה 24V"), Text(5, 20, "X1 אספקה"), Text(5, 30, "24V"))
    found = ET.fromstring(to_svg(Drawing("T", 50, 50, texts)))  # noqa: S314 (XML written by this test)
    kinds = [item.get("unicode-bidi") for item in found.iter() if item.tag.endswith("text")]
    assert kinds == ["plaintext", None, None], "a browser tears 24V without it"


def test_turned_text() -> None:
    texts = (Text(5, 10, "A", angle=90), Text(5, 20, "B", angle=-22.5), Text(5, 30, "C"))
    root = ET.fromstring(to_svg(Drawing("T", 100, 50, texts)))  # noqa: S314 (XML written by this test)
    turns = [element.get("transform") for element in root.iter() if element.tag.endswith("text")]
    assert turns == ["rotate(90 5 10)", "rotate(-22.5 5 20)", None]


def test_photo() -> None:
    """Reading the SVG back with the importer shows that position and rotation are kept."""
    images = (Image(10, 20, 8, 4.5, png(8, 4)), Image(50, 20, 8, 4, JPEG, angle=30))
    text = to_svg(Drawing("T", 100, 50, images))
    root = ET.fromstring(text)  # noqa: S314 (XML written by this test)
    [upright, turned] = [element for element in root.iter() if element.tag.endswith("image")]
    assert upright.get("preserveAspectRatio") == "none"
    assert upright.get("transform") is None
    assert turned.get("transform") == "rotate(30 50 20)"
    picture, issues = svg_to_picture(text.encode(), "a.svg")
    assert not [issue for issue in issues if "image" in issue.message]
    found = [shape for shape in picture.shapes if isinstance(shape, PictureImage)]
    assert [shape.content() for shape in found] == [png(8, 4), JPEG]
    for shape, image in zip(found, images, strict=True):
        place = (shape.x, shape.y, shape.width, shape.height, shape.angle)
        assert place == pytest.approx((image.x, image.y, image.width, image.height, image.angle))


def test_photo_of_many_connectors_is_written_once() -> None:
    places = ((10, 20, 8, 4, 0), (50, 20, 16, 8, 30), (70, 5, 8, 4, 0))
    images = [Image(*place[:4], JPEG, angle=place[4]) for place in places]
    text = to_svg(Drawing("T", 100, 50, (*images, Image(1, 1, 8, 4, png(8, 4)))))
    assert text.count("data:image/jpeg") == 1
    root = ET.fromstring(text)  # noqa: S314 (XML written by this test)
    uses = [element for element in root.iter() if element.tag.endswith("use")]
    assert [element.get("transform") for element in uses] == [
        "translate(10 20) scale(8 4)",
        "translate(50 20) rotate(30) scale(16 8)",
        "translate(70 5) scale(8 4)",
    ]
    [defs] = [element for element in root if element.tag.endswith("defs")]
    link = "{http://www.w3.org/1999/xlink}href"
    assert {element.get(link) for element in uses} == {f"#{defs[0].get('id')}"}
    assert [element.tag.rpartition("}")[2] for element in root][-1] == "image"


def test_link_to_a_photo_has_its_older_name() -> None:
    """Inkscape before 1.0, LibreOffice and Qt do not know the newer ``href``."""
    text = to_svg(Drawing("T", 100, 50, (Image(10, 20, 8, 4, JPEG),)))
    assert 'xlink:href="data:image/jpeg;base64,' in text
