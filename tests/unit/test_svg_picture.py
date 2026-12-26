"""SVG images become simple shapes in millimetres."""

import base64
import math
import time
from itertools import permutations
from pathlib import Path

import pytest
from tests.image_parts import with_chunk
from tools.make_test_stencil import JPEG, png

from ariwire.core import raster
from ariwire.core.base import DataError
from ariwire.core.picture import (
    Picture,
    PictureArc,
    PictureCircle,
    PictureImage,
    PictureLine,
    PictureText,
)
from ariwire.library.svg_picture import svg_to_picture

FIXTURES = Path(__file__).parents[1] / "fixtures"
HEAD = '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="50mm" viewBox="0 0 100 50">'
PEN = 'fill="none" stroke="black" stroke-width="1"'


def convert(body: str, head: str = HEAD) -> tuple[Picture, list[str]]:
    picture, issues = svg_to_picture(f"{head}{body}</svg>".encode(), "a.svg")
    return picture, [issue.message for issue in issues]


def fills(body: str) -> list[str | None]:
    picture, _ = convert(body)
    return [shape.fill for shape in picture.shapes if isinstance(shape, PictureLine)]


def one_line(body: str) -> tuple[tuple[float, float], ...]:
    picture, issues = convert(body)
    assert issues == []
    [shape] = picture.shapes
    assert isinstance(shape, PictureLine)
    return shape.points


def test_picture_of_the_test_connector() -> None:
    data = (FIXTURES / "libraries/pictured/images/round-4.svg").read_bytes()
    picture, issues = svg_to_picture(data, "round-4.svg")
    assert issues == []
    assert (picture.width, picture.height) == (24, 24)
    circles = [shape for shape in picture.shapes if isinstance(shape, PictureCircle)]
    assert [(circle.x, circle.y, circle.radius) for circle in circles[2:]] == [
        (8.5, 9, 1.2),
        (15.5, 9, 1.2),
        (15.5, 15.5, 1.2),
        (8.5, 15.5, 1.2),
    ]
    assert (circles[0].fill, circles[2].fill, circles[2].width) == ("#eceff1", "#fdd835", 0.2)
    texts = [shape for shape in picture.shapes if isinstance(shape, PictureText)]
    assert [text.text for text in texts] == ["1", "2", "3", "4"]
    assert texts[0].x < 8.5 < texts[0].x + texts[0].size, "the text stands in the middle"
    [arc] = [shape for shape in picture.shapes if isinstance(shape, PictureArc)]
    assert arc.radius == 11
    assert arc.end - arc.start < 180


@pytest.mark.parametrize(
    ("body", "points"),
    [
        (f'<line x1="1" y1="2" x2="3" y2="4" {PEN}/>', ((1, 2), (3, 4))),
        (f'<polyline points="1,2 3,4 5 6" {PEN}/>', ((1, 2), (3, 4), (5, 6))),
        (f'<polygon points="0,0 4,0 4,4" {PEN}/>', ((0, 0), (4, 0), (4, 4), (0, 0))),
        (
            f'<rect x="1" y="2" width="10" height="5" {PEN}/>',
            ((1, 2), (11, 2), (11, 7), (1, 7), (1, 2)),
        ),
        (f'<path d="M1 2h3v4H1z" {PEN}/>', ((1, 2), (4, 2), (4, 6), (1, 6), (1, 2))),
        (f'<path d="m1,2 3-1l.5.5L5e-1 2" {PEN}/>', ((1, 2), (4, 1), (4.5, 1.5), (0.5, 2))),
        (f'<g transform="translate(10 5)"><path d="M0 0L1 1" {PEN}/></g>', ((10, 5), (11, 6))),
        (f'<path transform="rotate(90)" d="M0 0L10 0" {PEN}/>', ((0, 0), (0, 10))),
        (f'<path transform="rotate(90 5 5)" d="M5 5L10 5" {PEN}/>', ((5, 5), (5, 10))),
        (f'<path transform="scale(2 3)" d="M1 1L2 2" {PEN}/>', ((2, 3), (4, 6))),
        (f'<path transform="matrix(1 0 0 -1 0 10)" d="M0 0L1 2" {PEN}/>', ((0, 10), (1, 8))),
        (f'<path transform="translate(5) scale(2)" d="M1 1L2 2" {PEN}/>', ((7, 2), (9, 4))),
    ],
)
def test_straight_shapes_and_transformations(
    body: str, points: tuple[tuple[float, float], ...]
) -> None:
    found = one_line(body)
    assert len(found) == len(points)
    for seen, expected in zip(found, points, strict=True):
        assert seen == pytest.approx(expected, abs=0.002)


def test_curves_are_close_to_the_real_ones() -> None:
    # A quarter of a circle: a cubic curve is within 0.03 % of the radius.
    k = 10 * 0.5522847
    points = one_line(f'<path d="M10 0C10 {k} {k} 10 0 10" {PEN}/>')
    assert len(points) > 10
    assert all(math.hypot(x, y) == pytest.approx(10, abs=0.03) for x, y in points)
    half = one_line(f'<path d="M0 10Q5 20 10 10T20 10" {PEN}/>')
    assert min(y for _, y in half) == pytest.approx(5, abs=0.03), "T mirrors the control point"
    smooth = one_line(f'<path d="M0 10C0 15 5 15 5 10S10 5 10 10" {PEN}/>')
    assert min(y for _, y in smooth) == pytest.approx(6.25, abs=0.03)


@pytest.mark.parametrize(
    ("flags", "middle"),
    [("0 1", (20, 20)), ("0 0", (20, 20)), ("1 1", (20, 20)), ("1 0", (20, 20))],
)
def test_arcs_lie_on_their_circle(flags: str, middle: tuple[float, float]) -> None:
    picture, _ = convert(f'<path d="M10 20A10 10 0 {flags} 30 20" {PEN}/>')
    [arc] = picture.shapes
    assert isinstance(arc, PictureArc)
    assert (arc.x, arc.y, arc.radius) == pytest.approx((*middle, 10), abs=0.01)
    assert arc.end - arc.start == pytest.approx(180)
    # Clockwise from the left end passes over the top, where y is negative.
    top = (arc.start + 90) % 360 == pytest.approx(270)
    assert top == flags.endswith("1")


def test_long_and_short_arcs_differ() -> None:
    sweeps = []
    for large in (0, 1):
        picture, _ = convert(f'<path d="M20 20A10 10 0 {large} 1 30 30" {PEN}/>')
        [arc] = picture.shapes
        assert isinstance(arc, PictureArc)
        sweeps.append(round(arc.end - arc.start))
    assert sweeps == [90, 270]


def test_ellipse_and_stretched_circle_become_lines() -> None:
    for body in (
        f'<ellipse cx="50" cy="25" rx="20" ry="10" {PEN}/>',
        f'<circle transform="scale(2 1)" cx="25" cy="25" r="10" {PEN}/>',
    ):
        points = one_line(body)
        assert all(
            ((x - 50) / 20) ** 2 + ((y - 25) / 10) ** 2 == pytest.approx(1, abs=0.01)
            for x, y in points
        )


def test_rounded_rectangle_stays_inside_its_corners() -> None:
    points = one_line(f'<rect width="20" height="10" rx="3" {PEN}/>')
    assert (0, 0) not in points
    assert min(x for x, _ in points) == 0
    assert max(x for x, _ in points) == 20


@pytest.mark.parametrize(
    ("head", "size"),
    [
        ('width="10mm" height="20mm"', (10, 20)),
        ('width="1in" height="2cm" viewBox="0 0 10 10"', (25.4, 20)),
        ('width="96" height="192px"', (25.4, 50.8)),
        ('viewBox="0 0 96 48"', (25.4, 12.7)),
        ('width="50mm" viewBox="0 0 100 40"', (50, 20)),
        ('height="20mm" viewBox="0 0 100 40"', (50, 20)),
        ('width="100%" height="100%" viewBox="0 0 96 48"', (25.4, 12.7)),
    ],
)
def test_size_in_different_units(head: str, size: tuple[float, float]) -> None:
    picture, _ = convert("", f'<svg xmlns="http://www.w3.org/2000/svg" {head}>')
    assert (picture.width, picture.height) == pytest.approx(size, abs=0.01)


def test_view_box_is_scaled_and_moved() -> None:
    head = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="20mm" height="20mm" viewBox="10 10 40 40">'
    )
    picture, _ = convert(f'<circle cx="30" cy="30" r="4" {PEN}/>', head)
    [circle] = picture.shapes
    assert isinstance(circle, PictureCircle)
    assert (circle.x, circle.y, circle.radius, circle.width) == (10, 10, 2, 0.5)


def test_styles_are_inherited_and_css_wins() -> None:
    picture, issues = convert(
        '<g transform="translate(5 5)"><g stroke="#f00" fill="none" stroke-width="2">'
        '<circle r="1"/><circle r="1" style="stroke: rgb(0,128,0); fill:#abc"/>'
        '<circle r="1" stroke="none"/><circle r="1" display="none"/></g><circle r="1"/></g>'
    )
    assert issues == []
    circles = [shape for shape in picture.shapes if isinstance(shape, PictureCircle)]
    assert [(circle.color, circle.fill, circle.width) for circle in circles] == [
        ("#ff0000", None, 2),
        ("#008000", "#aabbcc", 2),
        ("#000000", "#000000", 0),
    ]


def test_hole_in_a_filled_path_is_white() -> None:
    same = "M0 0H10V10H0z M3 3H6V6H3z M20 0H30V10z"
    against = "M0 0H10V10H0z M3 3V6H6V3z M20 0H30V10z"
    # Inner parts come last, so that the outer ones do not cover them.
    assert fills(f'<path fill-rule="evenodd" d="{same}"/>') == ["#000000", "#000000", "#ffffff"]
    assert fills(f'<path d="{against}"/>') == ["#000000", "#000000", "#ffffff"]
    assert fills(f'<path d="{same}"/>') == ["#000000"] * 3, "lines in one direction fill"


def test_hole_does_not_depend_on_the_order_and_an_island_is_filled() -> None:
    outer, hole, island = "M0 0H20V20H0z", "M3 3V15H15V3z", "M6 6H9V9H6z"
    for order in permutations((outer, hole, island)):
        found = convert(f'<path d="{" ".join(order)}"/>')[0].shapes
        lines = [shape for shape in found if isinstance(shape, PictureLine)]
        assert [(max(x for x, _ in line.points), line.fill) for line in lines] == [
            (20, "#000000"),
            (15, "#ffffff"),
            (9, "#000000"),
        ]


# --- texts ---------------------------------------------------------------------------------


def words(body: str) -> list[tuple[str, float, float]]:
    picture, issues = convert(body)
    assert issues == []
    return [
        (shape.text, shape.x, shape.y) for shape in picture.shapes if isinstance(shape, PictureText)
    ]


@pytest.mark.parametrize(
    "body",
    [
        '<text y="10"><tspan x="10">1</tspan><tspan x="30">2</tspan><tspan x="50">3</tspan></text>',
        '<text y="10" x="10 30 50">123</text>',
        '<text>\n <tspan x="10" y="10">1</tspan>\n <tspan x="30" y="10">2</tspan>\n'
        ' <tspan x="50" y="10">3</tspan>\n</text>',
    ],
)
def test_every_number_stands_at_its_own_contact(body: str) -> None:
    assert words(body) == [("1", 10, 10), ("2", 30, 10), ("3", 50, 10)]


def test_lines_of_a_text_stay_apart() -> None:
    assert words('<text x="5" y="20">GND<tspan x="5" dy="12">VCC</tspan></text>') == [
        ("GND", 5, 20),
        ("VCC", 5, 32),
    ]


def test_part_of_a_text_has_its_own_size_and_colour() -> None:
    picture, _ = convert(
        '<text x="5" y="20" font-size="4">A<tspan font-size="8" fill="red">B</tspan>C</text>'
    )
    texts = [shape for shape in picture.shapes if isinstance(shape, PictureText)]
    assert [(text.text, text.size, text.color) for text in texts] == [
        ("A", 4, "#000000"),
        ("B", 8, "#ff0000"),
        ("C", 4, "#000000"),
    ]
    assert texts[0].x < texts[1].x < texts[2].x


def test_text_is_set_to_its_middle_or_end() -> None:
    left, middle, right = (
        words(f'<text x="50" y="10" text-anchor="{anchor}">Name <tspan>of</tspan> it</text>')[0][1]
        for anchor in ("start", "middle", "end")
    )
    assert left == 50
    assert middle - right == pytest.approx(50 - middle, abs=0.01)


# --- edges, sizes, opacity -----------------------------------------------------------------


def test_shapes_are_cut_at_the_edge_of_the_image() -> None:
    picture, _ = convert(
        f'<rect x="-50" y="-50" width="500" height="500" fill="#eee"/>'
        f'<line x1="-50" y1="10" x2="500" y2="10" {PEN}/>'
        f'<line x1="-50" y1="-10" x2="500" y2="-10" {PEN}/>'
        f'<circle cx="0" cy="20" r="10" {PEN}/>'
        f'<circle cx="-90" cy="20" r="10" {PEN}/>'
    )
    assert all(isinstance(shape, PictureLine) for shape in picture.shapes)
    points = [
        point
        for shape in picture.shapes
        if isinstance(shape, PictureLine)
        for point in shape.points
    ]
    assert all(0 <= x <= picture.width and 0 <= y <= picture.height for x, y in points)
    corners = {(0, 0), (picture.width, picture.height)}
    assert corners <= set(points), "the background fills the field"
    assert len(picture.shapes) == 3, "what is outside is not kept"


def test_text_outside_the_image_is_reported() -> None:
    picture, issues = convert('<text x="900" y="10">1</text>')
    assert picture.shapes == ()
    assert issues == ["a.svg: text outside the image: not imported"]


def test_flags_of_an_arc_may_stand_together() -> None:
    apart = one_line(f'<path d="M10 20a5 3 0 0 1 10 0" {PEN}/>')
    assert one_line(f'<path d="M10 20a5 3 0 0110 0" {PEN}/>') == apart
    assert one_line(f'<path d="M10 20a5 3 0 01 10 0" {PEN}/>') == apart


def test_inner_image_has_its_own_field() -> None:
    place = 'x="10" y="20" width="20" height="20" viewBox="0 0 10 10"'
    assert one_line(f'<svg {place}><path d="M0 0L5 5" {PEN}/></svg>') == ((10, 20), (20, 30))


def test_opacity_is_mixed_with_the_paper() -> None:
    assert fills('<g opacity="0.5"><rect width="9" height="9" fill-opacity="50%"/></g>') == [
        "#bfbfbf"
    ]
    assert fills('<rect width="9" height="9" opacity="0"/>') == []
    assert fills('<g visibility="hidden"><rect width="9" height="9"/></g>') == []


def test_what_a_picture_cannot_show_is_listed() -> None:
    _, issues = convert(
        f'<g clip-path="url(#a)" mask="none"><path d="M0 0L5 5" stroke-dasharray="2 1" {PEN}/></g>'
        '<text x="5" y="20" rotate="10">A<textPath href="#p">B</textPath></text>'
    )
    assert issues == [
        "a.svg: clip-path: not imported",
        "a.svg: stroke-dasharray: not imported",
        "a.svg: turned letters: not imported",
        "a.svg: textPath: not imported",
    ]


def test_many_contours_do_not_stop_the_program() -> None:
    squares = "".join(f"M{number % 90} {number // 90}h.5v.5h-.5z" for number in range(6000))
    start = time.perf_counter()
    with pytest.raises(DataError, match="too complex"):
        convert(f'<path d="{squares}"/>')
    assert time.perf_counter() - start < 5
    picture, _ = convert(f'<path d="{squares[: squares.index("M0 9h")]}"/>')
    assert len(picture.shapes) == 810


def test_everything_else_is_listed_once() -> None:
    picture, issues = convert(
        "<title>T</title><metadata>x</metadata><style>.a{}</style>"
        '<image href="a.png"/><use href="#a"/><use href="#b"/>'
        '<rect width="1" height="1" fill="url(#g)"/>'
        '<text transform="scale(-1 1)" x="-1" y="1">T</text>'
        '<x:guide xmlns:x="http://example.org/x"/>'
    )
    assert issues == [
        "a.svg: style: not imported",
        "a.svg: image: not imported",
        "a.svg: use: not imported",
        "a.svg: colour url(#g): not imported",
        "a.svg: mirrored or slanted text: not imported",
    ]
    assert len(picture.shapes) == 1


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not xml", "not a readable SVG image"),
        ("<html/>", "not an SVG image"),
        (f"{HEAD}<path d='L1 1' {PEN}/></svg>", "a path starts without M"),
        (f"{HEAD}<path d='M1 1 L2' {PEN}/></svg>", "ends in the middle of a command"),
        (f"{HEAD}<path d='1 1' {PEN}/></svg>", "a number stands without a command"),
        (f"{HEAD}<g transform='rotate(1 2)'/></svg>", ""),
        (f"{HEAD}<g transform='turn(1)'/></svg>", "wrong transform turn"),
        (f"{HEAD}<line x2='1e999' {PEN}/></svg>", "too large or too small"),
        (f"{HEAD}<path d='M0 0A1e200 1 0 0 1 1e200 0' {PEN}/></svg>", "too large or too small"),
        (
            f"{HEAD}{'<g transform="scale(1e6)">' * 39}<line x2='1' {PEN}/>{'</g>' * 39}</svg>",
            "finite number",
        ),
        ("<svg viewBox='0 0 0 1'/>", "wrong viewBox"),
        ("<svg width='0'/>", "the image has no size"),
        (f"{HEAD}{'<g>' * 100}{'</g>' * 100}</svg>", "nested too deeply"),
        (f"{HEAD}<path d='M0 0{'L1 1' * 60_000}' {PEN}/></svg>", "too complex"),
        (f"{HEAD}{' ' * 600_000}</svg>", "the image is too large"),
        (
            '<!DOCTYPE svg [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><svg>&b;</svg>',
            "not a readable SVG image",
        ),
        (
            '<!DOCTYPE svg [<!ENTITY a SYSTEM "file:///c:/windows/win.ini">]><svg>&a;</svg>',
            "not a readable SVG image",
        ),
    ],
)
def test_wrong_image_gives_a_clear_error(text: str, message: str) -> None:
    if not message:
        svg_to_picture(text.encode(), "a.svg")
        return
    with pytest.raises(DataError, match=rf"^a\.svg: .*{message}"):
        svg_to_picture(text.encode(), "a.svg")


def test_doctype_of_old_programs_is_accepted() -> None:
    text = (
        '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
        '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'
    )
    assert svg_to_picture(f"{text}{HEAD}</svg>".encode(), "a.svg")[1] == []


def test_styles_inside_defs_are_reported() -> None:
    body = '<defs><style>.c{fill:none}</style></defs><rect class="c" width="5" height="5"/>'
    _, issues = convert(body)
    assert issues == ["a.svg: style: not imported"], "the shape is black instead of empty"


@pytest.mark.parametrize(
    ("transform", "x", "y", "angle"),
    [
        ("rotate(90 5 5)", 5, 5, 90),
        ("rotate(-90 5 5)", 5, 5, -90),
        ("translate(2 1) rotate(30)", 3.83, 7.83, 30),
        ("rotate(180 5 5)", 5, 5, 180),
        ("scale(0.5) rotate(-90 5 5)", 2.5, 2.5, -90),
    ],
)
def test_turned_text(transform: str, x: float, y: float, angle: float) -> None:
    picture, issues = convert(f'<text transform="{transform}" x="5" y="5" font-size="3">T</text>')
    assert issues == []
    [text] = picture.shapes
    assert isinstance(text, PictureText)
    assert (text.x, text.y, text.angle) == pytest.approx((x, y, angle), abs=0.01)


def test_turned_text_that_leaves_the_image_is_told() -> None:
    """The text starts inside, but extends beyond the upper edge."""
    picture, issues = convert(
        '<text transform="rotate(-90 5 5)" x="5" y="5" font-size="3">LONG TEXT</text>'
    )
    assert (picture.shapes, issues) == ((), ["a.svg: text outside the image: not imported"])


@pytest.mark.parametrize("transform", ["scale(-1 1)", "skewY(20)", "rotate(20) scale(1 2)"])
def test_mirrored_and_slanted_texts_are_told(transform: str) -> None:
    picture, issues = convert(f'<text transform="{transform}" x="5" y="5" font-size="3">T</text>')
    assert (picture.shapes, issues) == ((), ["a.svg: mirrored or slanted text: not imported"])


def test_tiny_arc_is_not_a_circle() -> None:
    picture, _ = convert(f'<path d="M30 20A10 10 0 0 1 30.00005 20" {PEN}/>')
    for shape in picture.shapes:
        assert isinstance(shape, PictureArc)
        assert shape.end - shape.start < 0.01


# --- photos ----------------------------------------------------------------------------------


def link(data: bytes, kind: str = "png") -> str:
    return f'href="data:image/{kind};base64,{base64.b64encode(data).decode()}"'


def photo(body: str, head: str = HEAD) -> PictureImage:
    picture, issues = convert(body, head)
    assert issues == []
    [shape] = picture.shapes
    assert isinstance(shape, PictureImage)
    return shape


def box(image: PictureImage) -> tuple[float, float, float, float]:
    return image.x, image.y, image.width, image.height


@pytest.mark.parametrize(
    ("data", "kind"), [(png(8, 4), "png"), (JPEG, "jpeg"), (JPEG, "jpg"), (JPEG, "PNG")]
)
def test_photo_inside_the_file(data: bytes, kind: str) -> None:
    image = photo(f'<image x="10" y="5" width="20" height="{160 / len(data)}" {link(data, kind)}/>')
    assert image.content() == data, "the file tells its kind better than the link"
    old = link(data, kind).replace("href", 'xmlns:q="http://www.w3.org/1999/xlink" q:href')
    lines = old.replace("base64,", "base64,\n ")
    assert photo(f'<image x="10" y="5" width="20" height="{160 / len(data)}" {lines}/>') == image


@pytest.mark.parametrize(
    ("attributes", "expected"),
    [
        ('width="20" height="10"', (0, 0, 20, 10)),
        ('width="20"', (0, 0, 20, 10)),
        ('height="10"', (0, 0, 20, 10)),
        ("", (0, 0, 8, 4)),
        ('width="50%" height="50%" x="10%" y="20%"', (10, 10, 50, 25)),
        ('width="20" height="20"', (0, 5, 20, 10)),
        ('width="40" height="10"', (10, 0, 20, 10)),
        ('width="20" height="20" preserveAspectRatio="xMinYMin meet"', (0, 0, 20, 10)),
        ('width="20" height="20" preserveAspectRatio="xMidYMax"', (0, 10, 20, 10)),
        ('width="20" height="20" preserveAspectRatio="none"', (0, 0, 20, 20)),
        ('width="1in" height="2in" preserveAspectRatio="none"', (0, 0, 96, 50)),
        ('width="20" height="10" transform="translate(5 6) scale(2)"', (5, 6, 40, 20)),
    ],
)
def test_place_of_a_photo(attributes: str, expected: tuple[float, ...]) -> None:
    image = photo(f"<image {attributes} {link(png(8, 4))}/>")
    assert box(image) == pytest.approx(expected)
    assert image.angle == 0


def test_photo_is_cut_where_its_box_and_the_picture_end() -> None:
    image = photo(f'<image width="10" height="10" preserveAspectRatio="xMinYMid slice" '
                  f'{link(png(8, 4))}/>')  # fmt: skip
    assert box(image) == (0, 0, 10, 10)
    assert raster.look(image.content()) == ("png", 4, 4), "the left half is seen"
    image = photo(f'<image x="80" y="-10" width="40" height="20" {link(png(8, 4))}/>')
    assert box(image) == (80, 0, 20, 10)
    assert raster.look(image.content()) == ("png", 4, 2)
    # The x axis is mirrored: the right side of the picture is the left side of the file.
    turned = (
        f'<g transform="translate(110 0) scale(-1 1)"><image width="20" {link(png(8, 4))}/></g>'
    )
    image = photo(turned)
    assert box(image) == (90, 0, 10, 10)


def test_turned_photo() -> None:
    image = photo(f'<image width="20" transform="translate(50 10) rotate(90)" {link(png(8, 4))}/>')
    assert (*box(image), image.angle) == pytest.approx((50, 10, 20, 10, 90))


BIG = png(raster.SIDE + 100, 2)


def test_photo_is_prepared_like_any_other() -> None:
    image = photo(f'<image width="20" height="10" preserveAspectRatio="none" {link(BIG)}/>')
    assert raster.look(image.content())[1] == raster.SIDE


@pytest.mark.parametrize(
    ("body", "issue"),
    [
        ('<image width="9" height="9" href="file:///c:/a.png"/>', "image"),
        ('<image width="9" height="9" href="https://example.org/a.png"/>', "image"),
        ('<image width="9" href="data:image/gif;base64,R0lGODlh"/>', "image"),
        (f'<image width="9" {link(png(8, 4)[:99])}/>', "the image is damaged"),
        ('<image width="9" href="data:image/png;base64,abc"/>', "the image is damaged"),
        (f'<image width="9" {link(b"GIF89a")}/>',
         "only PNG, JPEG and BMP images are taken over"),
        (f'<image width="9" transform="skewX(20)" {link(png(8, 4))}/>', "leaning image"),
        (f'<image width="9" x="200" {link(png(8, 4))}/>', "image outside the picture"),
        (f'<image width="9" transform="rotate(45)" {link(png(8, 4))}/>',
         "image outside the picture"),
        (f'<image width="9" transform="scale(0)" {link(png(8, 4))}/>', "the image has no size"),
        (f'<image width="0" height="9" {link(png(8, 4))}/>', "image outside the picture"),
    ],
)  # fmt: skip
def test_photo_that_is_not_taken_over(body: str, issue: str) -> None:
    picture, issues = convert(body + '<rect width="1" height="1"/>')
    assert issues == [f"a.svg: {issue}: not imported"]
    assert len(picture.shapes) == 1, "the rest of the picture is there"


def test_hidden_and_pale_photos() -> None:
    picture, issues = convert(
        f'<image width="9" visibility="hidden" {link(png(8, 4))}/>'
        f'<g opacity="0"><image width="9" {link(png(8, 4))}/></g>'
    )
    assert (picture.shapes, issues) == ((), [])
    picture, issues = convert(f'<image width="9" opacity="0.5" {link(png(8, 4))}/>')
    assert len(picture.shapes) == 1
    assert issues == ["a.svg: transparency of an image: not imported"]


def test_only_the_photos_may_make_a_file_large() -> None:
    noisy = png(raster.SIDE, 100)
    body = f'<image width="20" {link(noisy)}/>'
    assert len(body) > 500_000
    assert photo(body).content() == raster.prepared(noisy)
    with pytest.raises(DataError, match=r"^a\.svg: the image is too large$"):
        convert(f"<!--{'a' * 500_001}-->")


def test_photo_without_a_size_has_its_own() -> None:
    """The size follows the pixels of the file, not those of the smaller copy in the project."""
    head = HEAD.replace('"100mm"', '"1000mm"').replace("0 0 100 50", "0 0 4000 200")
    image = photo(f"<image {link(png(2000, 20))}/>", head)
    assert box(image) == pytest.approx((0, 0, 500, 5))
    assert raster.look(image.content()) == ("png", raster.SIDE, raster.SIDE // 100)


def test_part_of_a_large_photo_keeps_its_own_pixels() -> None:
    image = photo(
        f'<image x="50" width="100" height="10" preserveAspectRatio="none" {link(png(2000, 20))}/>'
    )
    assert box(image) == (50, 0, 50, 10)
    assert raster.look(image.content()) == ("png", 1000, 20)


@pytest.mark.parametrize(
    ("inner", "expected"),
    [
        ('x="10" y="5" width="20" height="10"', (10, 5, 20, 10)),
        ('x="10%" y="10%" width="20%" height="20%"', (10, 5, 20, 10)),
        ('x="80" y="45" width="20" height="10"', (80, 45, 20, 5)),
        ('x="10" y="5" width="20" height="10" overflow="visible"', (10, 5, 80, 40)),
        ('x="10" y="5" width="20" height="10" style="overflow: visible"', (10, 5, 80, 40)),
    ],
)
def test_inner_svg_shows_only_its_field(inner: str, expected: tuple[float, ...]) -> None:
    image = photo(f'<svg {inner}><image width="80" height="40" {link(png(8, 4))}/></svg>')
    assert box(image) == pytest.approx(expected)
    picture, _ = convert(
        f'<svg {inner}><rect width="80" height="40"/></svg><rect width="100" height="50"/>'
    )
    area, whole = picture.shapes
    assert isinstance(area, PictureLine)
    left, top, width, height = expected
    xs, ys = zip(*area.points, strict=True)
    assert (min(xs), min(ys)) == pytest.approx((left, top))
    assert (max(xs), max(ys)) == pytest.approx((left + width, top + height))
    assert isinstance(whole, PictureLine)
    assert max(x for x, _ in whole.points) == 100, "what follows is not cut"


def test_inner_svg_outside_the_picture_shows_nothing() -> None:
    body = '<svg x="200" width="20" height="10"><rect width="9" height="9"/></svg>'
    assert convert(body)[0].shapes == ()


@pytest.mark.parametrize(
    "body",
    [
        "<text>base64,{}</text>",
        '<text>href="data:image/png;base64,{}"</text>',
        '<path d="base64,{}"/>',
        '<rect width="1" height="1" href="data:image/png;base64,{}"/>',
        "<g>base64,{}<g/></g>",
    ],
)
def test_text_that_looks_like_a_photo_is_counted(body: str) -> None:
    start = time.perf_counter()
    with pytest.raises(DataError, match=r"^a\.svg: the image is too large$"):
        convert(body.format("A" * 500_100))
    assert time.perf_counter() - start < 1


def test_photos_of_a_file_have_a_limit_together(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(raster, "MOST_WORK_TOGETHER", 2 * 1300 * 10)
    one = f'<image width="20" height="5" preserveAspectRatio="none" {link(png(1300, 10))}/>'
    small = f'<image width="20" {link(png(8, 4))}/>'
    picture, issues = convert(one * 3 + small)
    assert issues == ["a.svg: the images in the file are too large: not imported"]
    assert len(picture.shapes) == 3, "one that needs no work is still there"


def test_damaged_notes_do_not_hide_the_rest() -> None:
    wrong = with_chunk(png(8, 4), b"eXIf", b"garbage")
    assert photo(f'<image width="20" {link(wrong)}/>').content() == png(8, 4)
