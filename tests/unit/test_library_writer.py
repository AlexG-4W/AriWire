"""A type written to a library is read back unchanged."""

import tomllib
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tests.strategies import areas, odd_text, roles
from tools.make_test_stencil import JPEG, png

from ariwire.core.parts import CableType, ConnectorType, Core, LibraryManifest, Pin
from ariwire.core.picture import (
    Picture,
    PictureArc,
    PictureCircle,
    PictureImage,
    PicturePoint,
    PictureText,
)
from ariwire.core.safe_yaml import load_yaml
from ariwire.library.package import read_library
from ariwire.library.svg_picture import svg_to_picture
from ariwire.library.writer import (
    MANIFEST_TEXT,
    file_name,
    manifest_text,
    part_text,
    picture_svg,
)

FIXTURES = Path(__file__).parents[1] / "fixtures"

names = st.text("aNO01 Ж😀\"'\\#:-{}\u0085\u2028\t\n\x7f", min_size=1, max_size=6)


@given(
    st.lists(names, min_size=1, max_size=5, unique=True).flatmap(
        lambda numbers: st.builds(
            ConnectorType,
            part_number=names,
            manufacturer=odd_text,
            description=odd_text,
            pins=st.tuples(
                *(
                    st.builds(
                        Pin, number=st.just(number), name=odd_text, role=roles, description=odd_text
                    )
                    for number in numbers
                )
            ),
        )
    )
)
def test_any_connector_is_read_back(part: ConnectorType) -> None:
    assert ConnectorType.from_plain(load_yaml(part_text(part), "a.yaml"), "a.yaml") == part


@given(
    names,
    st.booleans(),
    st.sampled_from((None, 0.9, 7.25)),
    st.lists(st.tuples(odd_text, areas), min_size=1, max_size=4),
)
def test_any_cable_is_read_back(
    number: str, shielded: bool, outer: float | None, cores: list[tuple[str, float | None]]
) -> None:
    part = CableType(
        part_number=number,
        shielded=shielded,
        outer_diameter_mm=outer,
        cores=tuple(
            Core(id=str(place), color=color, area_mm2=area)
            for place, (color, area) in enumerate(cores)
        ),
    )
    assert CableType.from_plain(load_yaml(part_text(part), "a.yaml"), "a.yaml") == part


def test_file_is_easy_to_read() -> None:
    part = ConnectorType(
        part_number="TEST-2", description="Test", pins=(Pin(number="1", name="NO"), Pin(number="2"))
    )
    assert part_text(part) == (
        'part_number: "TEST-2"\ndescription: "Test"\npins:\n'
        '  - { number: "1", name: "NO" }\n  - { number: "2" }\n'
    )


@pytest.mark.parametrize(
    ("number", "name"),
    [
        ("DSUB-9", "DSUB-9"),
        ("1-480698-0/A", "1-480698-0_A"),
        ('a<>:"\\|?*b', "a________b"),
        ("CON", "_CON"),
        ("com1.x", "_com1.x"),
        ("...", "part"),
        ("x" * 300, "x" * 80),
        ("Разъём 2", "Разъём 2"),
    ],
)
def test_file_name_is_allowed_by_windows(tmp_path: Path, number: str, name: str) -> None:
    assert file_name(number) == name
    folder = tmp_path / "library"
    folder.mkdir()
    (folder / f"{name}.yaml").write_text("", encoding="utf-8")
    assert [path.name for path in folder.iterdir()] == [f"{name}.yaml"]


def test_new_library_can_be_read(tmp_path: Path) -> None:
    (tmp_path / "library.toml").write_text(MANIFEST_TEXT, encoding="utf-8")
    assert read_library(tmp_path).manifest.id == "my-parts"


def test_picture_is_read_back(tmp_path: Path) -> None:
    data = (FIXTURES / "libraries/pictured/images/round-4.svg").read_bytes()
    picture, _ = svg_to_picture(data, "a.svg")
    again, issues = svg_to_picture(picture_svg(picture).encode(), "b.svg")
    assert issues == []
    assert (again.width, again.height) == (picture.width, picture.height)
    assert len(again.shapes) == len(picture.shapes)
    for old, new in zip(picture.shapes, again.shapes, strict=True):
        for name, value in old:
            found = getattr(new, name)
            assert found == (pytest.approx(value, abs=0.01) if isinstance(value, float) else value)
    # Values are rounded only once, so a saved type stays equal to itself.
    third, _ = svg_to_picture(picture_svg(again).encode(), "c.svg")
    assert third == again


def test_circle_that_was_drawn_as_an_arc_is_not_lost() -> None:
    head = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="50mm" viewBox="0 0 100 50">'
    )
    path = '<path d="M30 20A10 10 0 1 1 30 19.9999" fill="none" stroke="#000"/></svg>'
    picture, _ = svg_to_picture(f"{head}{path}".encode(), "a.svg")
    [arc] = picture.shapes
    assert isinstance(arc, PictureArc)
    assert arc.end - arc.start == pytest.approx(360, abs=0.01)
    again, issues = svg_to_picture(picture_svg(picture).encode(), "b.svg")
    assert issues == []
    [shape] = again.shapes
    assert isinstance(shape, PictureCircle | PictureArc)
    assert (shape.x, shape.y, shape.radius) == pytest.approx((20, 20, 10), abs=0.01)
    whole = Picture(width=9, height=9, shapes=(PictureArc(x=4, y=4, radius=3, start=7, end=367),))
    [circle] = svg_to_picture(picture_svg(whole).encode(), "c.svg")[0].shapes
    assert isinstance(circle, PictureCircle)
    assert (circle.x, circle.y, circle.radius, circle.fill) == (4, 4, 3, None)


@pytest.mark.parametrize("angle", [0, 30, 90, -90, 180, 12.345, 270])
def test_turned_text_is_read_back(angle: float) -> None:
    text = PictureText(x=10.123, y=20.4, text="X1", angle=angle, size=3)
    picture = Picture(width=40, height=40, shapes=(text,))
    again, issues = svg_to_picture(picture_svg(picture).encode(), "a.svg")
    assert issues == []
    [found] = again.shapes
    assert isinstance(found, PictureText)
    assert (found.x, found.y, found.size) == (10.123, 20.4, 3)
    assert found.angle % 360 == pytest.approx(angle % 360)
    assert svg_to_picture(picture_svg(again).encode(), "b.svg")[0] == again


@pytest.mark.parametrize("angle", [0, 30, 90, 12.345, 359.999])
@pytest.mark.parametrize("data", [png(8, 4), JPEG])
def test_image_is_read_back(angle: float, data: bytes) -> None:
    image = PictureImage.of(data, 14.123, 15.4, 7.777, 3.21).model_copy(update={"angle": angle})
    picture = Picture(width=40, height=40, shapes=(image,))
    again, issues = svg_to_picture(picture_svg(picture).encode(), "a.svg")
    assert issues == []
    [found] = again.shapes
    assert isinstance(found, PictureImage)
    assert found.content() == data
    places = [(item.x, item.y, item.width, item.height, item.angle) for item in (found, image)]
    assert places[0] == pytest.approx(places[1], abs=0.002)
    assert svg_to_picture(picture_svg(again).encode(), "b.svg")[0] == again


def test_points_of_a_picture_are_read_back() -> None:
    points = (PicturePoint(name="A\n1", x=0.1, y=-2.0), PicturePoint(x=3.0, y=4.5))
    part = ConnectorType(part_number="P", pins=(Pin(number="1"),), points=points)
    assert ConnectorType.from_plain(load_yaml(part_text(part), "a.yaml"), "a.yaml") == part


def test_manifest_is_read_back() -> None:
    manifest = LibraryManifest(
        id="трафарет", name='a "b" \\', version="1", format_version=1, source="", license="MIT"
    )
    assert LibraryManifest.from_plain(tomllib.loads(manifest_text(manifest)), "a.toml") == manifest
