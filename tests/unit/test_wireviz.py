"""Import of WireViz files. All examples are written for AriWire."""

import time
from pathlib import Path

import pytest

from ariwire.builtin.wireviz import WireVizImporter
from ariwire.core.base import DataError, StrictModel
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness
from ariwire.core.topology import connection_length_mm
from ariwire.core.validation import has_errors, validate

EXAMPLES = Path(__file__).parents[1] / "fixtures/wireviz"
TWO = """
connectors:
  A: {pinlabels: [X, Y, Y]}
  B: {pincount: 3}
cables:
  W: {wirecount: 3, colors: [RD, BK, RD], CABLE}
connections:
  - [A: PINS, W: WIRES, B: [1]]
"""


def convert(text: str, folder: Path) -> tuple[Harness, list[str]]:
    path = folder / "test.yml"
    path.write_text(text, encoding="utf-8")
    harness, issues = WireVizImporter().load(path)
    assert not has_errors(validate(harness))
    return harness, [issue.message for issue in issues]


def table(harness: Harness) -> list[tuple[str, str, str, float | None]]:
    """Return start, conductor, end and length of every connection."""
    index = HarnessIndex(harness)

    def name(end: StrictModel) -> str:
        return ".".join(str(value) for _, value in end)

    return [
        (
            name(item.start),
            index.conductor(item.conductor).label,
            name(item.end),
            connection_length_mm(index, item),
        )
        for item in harness.connections
    ]


def test_two_connectors() -> None:
    harness, issues = WireVizImporter().load(EXAMPLES / "two-connectors.yml")
    assert issues == []
    assert validate(harness) == []
    assert harness.name == "Two connectors"
    assert table(harness) == [
        ("J1.1", "K1:1", "J2.3", 1500),
        ("J1.2", "K1:2", "J2.2", 1500),
        ("J1.3", "K1:3", "J2.1", 1500),
    ]
    plug = harness.connector_types[0]
    assert (plug.part_number, plug.description) == ("Test plug, male, 3 pins", "Test plug, male")
    assert [pin.name for pin in plug.pins] == ["PWR", "SIG", "GND"]
    assert [(core.color, core.area_mm2) for core in harness.cable_types[0].cores] == [
        ("RD", 0.25),
        ("YE", 0.25),
        ("BK", 0.25),
    ]
    assert [segment.id for segment in harness.segments] == ["K1"]


def test_three_connectors_shield_and_bundle() -> None:
    harness, issues = WireVizImporter().load(EXAMPLES / "three-connectors.yml")
    assert [issue.message for issue in issues] == [
        "file: additional_bom_items: not imported",
        "RIGHT: image: not imported",
    ]
    assert table(harness) == [
        ("BOX.1", "K1:1", "LEFT.1", 800),
        ("BOX.2", "K1:2", "LEFT.2", 800),
        ("BOX.5", "K1:shield", "LEFT.2", 800),
        ("BOX.3", "K1:3", "RIGHT.1", 800),
        ("BOX.4", "K1:4", "RIGHT.2", 800),
        ("LEFT.1", "B1-1", "RIGHT.1", 508),
        ("LEFT.2", "B1-2", "RIGHT.2", 508),
    ]
    assert [(wire.part_number, wire.color) for wire in harness.wires] == [
        ("TEST-RED", "RD"),
        ("TEST-BLACK", "BK"),
    ]
    cable = harness.cable_types[0]
    assert (cable.part_number, cable.shielded) == ("TEST-CABLE-4", True)
    assert [core.color for core in cable.cores] == ["WH", "BN", "GN", "YE"]
    assert cable.cores[0].area_mm2 == 0.205
    assert harness.notes == ("BOX: Tighten by hand",)
    assert len(harness.connector_types) == 2, "LEFT and RIGHT have the same type"


def test_templates_loops_and_free_ends() -> None:
    harness, _ = WireVizImporter().load(EXAMPLES / "templates.yml")
    assert table(harness) == [
        ("DB.3", "DB-loop1", "DB.4", 0),
        ("DB.1", "W1:1", "P1.1", 304.8),
        ("DB.2", "W1:2", "P1.2", 304.8),
        ("DB.1", "WIRE1:1", "LUG1.1", 304.8),
        ("DB.2", "WIRE1:2", "LUG2.1", 304.8),
        ("P1.1", "W3:2", "W3-end", 304.8),
    ]
    assert not has_errors(validate(harness))


@pytest.mark.parametrize(
    ("pins", "wires", "expected"),
    [
        ("[X]", "[BK]", "A.1 W:2"),
        ("X", "2", "A.1 W:2"),
        ("3", "3", "A.3 W:3"),
    ],
)
def test_pins_and_wires_by_number_label_and_color(
    tmp_path: Path, pins: str, wires: str, expected: str
) -> None:
    text = TWO.replace("PINS", pins).replace("WIRES", wires).replace(", CABLE", "")
    [(start, wire, _, _)] = table(convert(text, tmp_path)[0])
    assert f"{start} {wire}" == expected


@pytest.mark.parametrize(
    ("pins", "wires", "message"),
    [
        ("Y", "1", "A: pin Y is not unique"),
        ("Z", "1", "A: pin Z is not known"),
        ("1", "RD", "W: wire RD is not unique"),
        ("1", "9", "W: wire 9 is not known"),
        ("1", "s", "W has no shield"),
        ("[1-3]", "[1-2]", "connection set 1: an element has 2 entries, another 3"),
        ("1-99999999999", "1", "the range is too long"),
        ("{a: 1}", "1", "a plain value is expected"),
    ],
)
def test_mistake_in_a_connection_names_the_element(
    tmp_path: Path, pins: str, wires: str, message: str
) -> None:
    text = TWO.replace("PINS", pins).replace("WIRES", wires).replace(", CABLE", "")
    with pytest.raises(DataError, match=rf"^test\.yml: .*{message}"):
        convert(text, tmp_path)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("connectors: [", r"(?s)test\.yml: .*line 1"),
        ("- 1", "the file: names with values are expected"),
        ("connections:\n  - [Q: 1]", "Q is not defined"),
        ("connectors: {A: {pincount: 2, pinlabels: [X, Y, Z]}}", "do not agree"),
        ("connectors: {A: {pincount: 3, pins: [1, 2], pinlabels: [X, Y, Z]}}", "do not agree"),
        ("connectors: {A: {pins: [1, 1]}}", "a pin is repeated"),
        ("connectors: {A: {pins: [1, ~]}}", "a pin is repeated or has no number"),
        ("connectors: {~: {pincount: 1}}", "a name is empty"),
        ("cables: {W: {category: bundle, colors: [RD, BK], pn: [A, B, C]}}", "one part number"),
        ("connectors: {A: {pincount: -1}}", "a whole number up to"),
        ("connectors: {A: {pincount: 99999999}}", "a whole number up to"),
        ("connectors: {A: {pincount: 3, loops: [[1, 2, 3]]}}", "a loop joins two pins"),
        ("cables: {W: {}}", "neither wirecount nor colors"),
        ("cables: {W: {color_code: DIN}}", "color_code needs wirecount"),
        ("connectors: {A: }\ncables: {A: {wirecount: 1}}", "A is both a connector and a cable"),
        (
            "connectors: {A: {pincount: 2}}\ncables: {W: {wirecount: 1}}\nconnections: [[A, W: 1]]",
            "A has 2 pins, tell which one is used",
        ),
        (
            "cables: {W: {wirecount: 1}, V: {wirecount: 1}}\nconnections:\n  - [W: 1, V: 1]",
            "two cables follow each other",
        ),
    ],
)
def test_mistake_in_the_file_is_explained(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(DataError, match=message):
        convert(text, tmp_path)


@pytest.mark.parametrize(
    ("cable", "area", "length", "issues"),
    [
        ("gauge: 22 AWG, length: 2 m", 0.326, 2000, []),
        ("gauge: AWG 22, length: 25 cm", 0.326, 250, []),
        ("gauge: 0.75 mm², length: 10 ft", 0.75, 3048, []),
        ("gauge: 1, length: 0", 1.0, None, []),
        ('gauge: "0,5 mm2", length: 3 in', 0.5, 76.2, []),
        ("gauge: 20, gauge_unit: AWG, length: 500, length_unit: mm", 0.518, 500, []),
        ("gauge: 0.5 mm2, gauge_unit: AWG, length: 2 m, length_unit: mm", 0.5, 2000, []),
        ("gauge: 3, gauge_unit: cubits", None, None, ["W: gauge 3 cubits is not understood"]),
        ("gauge: 3 cubits", None, None, ["W: gauge 3 cubits is not understood"]),
        ("gauge: 50 AWG", 0.000493, None, []),
        ("gauge: 99 AWG", None, None, ["W: gauge 99 AWG is not understood"]),
        ("length: 3 parsecs", None, None, ["W: length 3 parsecs is not understood"]),
        ("length: long", None, None, ["W: length long is not understood"]),
    ],
)
def test_units(
    tmp_path: Path, *, cable: str, area: float | None, length: float | None, issues: list[str]
) -> None:
    text = TWO.replace("PINS", "1").replace("WIRES", "1").replace("CABLE", cable)
    harness, found = convert(text, tmp_path)
    assert harness.cable_types[0].cores[0].area_mm2 == area
    assert harness.segments[0].length_mm == length
    assert found == issues


@pytest.mark.parametrize(
    ("colors", "expected", "issues"),
    [
        ("[gnye, SL]", ["GNYE", "GY", "GNYE"], []),
        ("[RD, TEAL]", ["RD", "", "RD"], ["W: colour TEAL has no IEC 60757 code"]),
        ("[OL]", ["", "", ""], ["W: colour OL has no IEC 60757 code"]),
    ],
)
def test_colors(tmp_path: Path, colors: str, expected: list[str], issues: list[str]) -> None:
    text = TWO.replace("PINS", "1").replace("WIRES", "1").replace(", CABLE", "")
    harness, found = convert(text.replace("[RD, BK, RD]", colors), tmp_path)
    assert [core.color for core in harness.cable_types[0].cores] == expected
    assert found == issues


def test_color_codes(tmp_path: Path) -> None:
    text = "cables: {W: {wirecount: 3, color_code: IEC}, V: {wirecount: 1, color_code: TEL}}"
    harness, issues = convert(text, tmp_path)
    assert [core.color for core in harness.cable_types[0].cores] == ["BN", "RD", "OG"]
    assert issues == ["V: color_code TEL is not supported"]


def test_label_that_looks_like_a_number_is_a_label(tmp_path: Path) -> None:
    text = """
connectors: {X1: {pinlabels: [GND, +5, +12, SIG, 010]}, X2: {pincount: 1}}
cables: {W: {wirecount: 2}}
connections: [[X1: [+5, 010], W: [1, 2], X2: 1]]
"""
    harness, _ = convert(text, tmp_path)
    assert [row[0] for row in table(harness)] == ["X1.2", "X1.5"]
    assert [pin.name for pin in harness.connector_types[0].pins][1] == "+5"


def test_text_that_means_two_pins_is_a_mistake(tmp_path: Path) -> None:
    text = """
connectors: {A: {pins: [1, 2, 3], pinlabels: [3, 2, 1]}, B: {}}
cables: {W: {wirecount: 1}}
connections: [[A: PIN, W: 1, B: 1]]
"""
    with pytest.raises(DataError, match="A: pin 1 is not unique"):
        convert(text.replace("PIN", "1"), tmp_path)
    harness, _ = convert(text.replace("PIN", "2"), tmp_path)
    assert table(harness)[0][0] == "A.2", "both mean the same pin"


def test_label_like_a_range_is_a_label(tmp_path: Path) -> None:
    text = """
connectors: {A: {pinlabels: [X, 1-2]}, B: {}}
cables: {W: {wirecount: 1}}
connections: [[A: 1-2, W: 1, B: 1]]
"""
    assert table(convert(text, tmp_path)[0])[0][0] == "A.2"


def test_one_part_with_different_labels_stays_one_part(tmp_path: Path) -> None:
    text = """
connectors:
  X1: {pn: TEST-02, pinlabels: [A, B]}
  X2: {pn: TEST-02, pinlabels: [A, C]}
cables: {W: {wirecount: 1}}
connections: [[X1: B, W: 1, X2: C]]
"""
    harness, issues = convert(text, tmp_path)
    assert issues == []
    assert [part.part_number for part in harness.connector_types] == ["TEST-02"]
    assert harness.connectors[0].signals == ()
    [signal] = harness.connectors[1].signals
    assert (signal.pin, signal.name) == ("2", "C")
    assert table(harness)[0][::2] == ("X1.2", "X2.2")


def test_two_parts_with_one_number_are_reported(tmp_path: Path) -> None:
    text = "cables: {W1: {type: T, wirecount: 1}, W2: {type: T, wirecount: 2}}"
    harness, issues = convert(text, tmp_path)
    assert issues == ["W2: T is described in two ways, here it is T (W2)"]
    assert [part.part_number for part in harness.cable_types] == ["T", "T (W2)"]


@pytest.mark.parametrize(
    ("connections", "message"),
    [
        ("[X.A1: 1, W: 1], [W: 1, Y.A1: 1]", "A1 is made both from X and Y"),
        ("[X.Y: 1, W: 1]", "X.Y: Y is already an element itself"),
        ("[X.1: 1, V.1: 1]", "1 is made both from X and V"),
    ],
)
def test_one_name_for_two_elements_is_a_mistake(
    tmp_path: Path, connections: str, message: str
) -> None:
    text = "connectors: {X: {}, Y: {pincount: 2}}\ncables: {W: {wirecount: 1}, V: {wirecount: 1}}\n"
    with pytest.raises(DataError, match=message):
        convert(f"{text}connections: [{connections}]", tmp_path)


def test_new_names_avoid_names_that_come_later(tmp_path: Path) -> None:
    text = """
connectors: {LUG: {}, B: {pincount: 2}}
cables: {W: {wirecount: 2}}
connections:
  - [LUG., W: 1, B: 1]
  - [LUG.LUG1, W: 2, B: 2]
"""
    harness, _ = convert(text, tmp_path)
    assert [row[0] for row in table(harness)] == ["LUG2.1", "LUG1.1"]


def test_free_end_is_at_the_other_end_of_the_cable(tmp_path: Path) -> None:
    text = """
connectors: {A: {}, B: {pincount: 2}}
cables: {W: {wirecount: 2, length: 1}}
connections: [[A: 1, W: 1, B: 1], [B: 2, W: 2]]
"""
    harness, issues = convert(text, tmp_path)
    assert table(harness) == [("A.1", "W:1", "B.1", 1000), ("B.2", "W:2", "A", 1000)]
    assert issues == []


@pytest.mark.parametrize(
    ("sets", "end"),
    [
        ("[[A: 1, W: 1], [B: 1, W: 2, C: 1]]", "C"),
        ("[[B: 1, W: 2, C: 1], [A: 1, W: 1]]", "C"),
        ("[[A: 1, W: 1], [C: 1, W: 2, A: 2]]", "C"),
        ("[[A: 1, W: 1], [B: 1, W: 2]]", "W-end"),
    ],
)
def test_free_end_is_never_on_the_side_where_the_wires_begin(
    tmp_path: Path, sets: str, end: str
) -> None:
    text = f"""
connectors: {{A: {{pincount: 2}}, B: {{}}, C: {{}}}}
cables: {{W: {{wirecount: 2, length: 1}}}}
connections: {sets}
"""
    harness, _ = convert(text, tmp_path)
    [free] = [row for row in table(harness) if row[1] == "W:1"]
    assert free == ("A.1", "W:1", end, 1000)


def test_one_number_of_two_makers_gives_two_types(tmp_path: Path) -> None:
    text = """
connectors:
  A: {pn: P-1, manufacturer: FirmA, type: Plug, pinlabels: [X]}
  B: {pn: P-1, manufacturer: FirmB, type: Socket, pinlabels: [X]}
  C: {pn: P-1, manufacturer: FirmA, type: Plug, pinlabels: [Y]}
"""
    harness, issues = convert(text, tmp_path)
    assert [(item.part_number, item.manufacturer) for item in harness.connector_types] == [
        ("P-1", "FirmA"),
        ("P-1 (B)", "FirmB"),
    ]
    assert [item.type for item in harness.connectors] == ["P-1", "P-1 (B)", "P-1"]
    assert any("P-1 is described in two ways" in issue for issue in issues)


def test_cable_back_to_the_same_connector_without_a_length_is_reported(tmp_path: Path) -> None:
    text = """
connectors: {A: {pincount: 2}}
cables: {W: {wirecount: 1, LENGTH}}
connections: [[A: 1, W: 1, A: 2]]
"""
    harness, issues = convert(text.replace("LENGTH", "length: 2"), tmp_path)
    assert table(harness)[0][3] == 2000
    assert issues == []
    _, issues = convert(text.replace(", LENGTH", ""), tmp_path)
    assert issues == ["W: no length is given, 0 mm is used"]


def test_fields_without_a_place_are_listed(tmp_path: Path) -> None:
    text = """
connectors: {A: {mpn: MAKER-1, pn: OWN-1}}
cables:
  B: {category: bundle, colors: [RD], mpn: M, pn: P, manufacturer: [Test], shield: true}
  C: {wirecount: 1, shield: BK, wirelabels: [TX]}
"""
    harness, issues = convert(text, tmp_path)
    assert harness.connector_types[0].part_number == "MAKER-1"
    assert issues == [
        "A: pn OWN-1: not imported",
        "B: pn, manufacturer: not imported",
        "B: the shield of a bundle: not imported",
        "C: the colour of the shield: not imported",
        "C: wirelabels: not imported",
    ]


def test_names_that_clash_are_made_unique(tmp_path: Path) -> None:
    text = """
connectors: {A: {}, B: {}, C: {}}
cables:
  W1: {category: bundle, colors: [RD]}
  W1-1: {wirecount: 1}
  W: {wirecount: 2}
  W-2: {wirecount: 1}
connections:
  - [A: 1, W1: 1, B: 1]
  - [A: 1, W1-1: 1, B: 1]
  - [A: 1, W: [1, 2], [B, C]]
  - [B: 1, W-2: 1, C: 1]
"""
    harness, _ = convert(text, tmp_path)  # convert() also checks that validate() finds no errors
    assert [wire.id for wire in harness.wires] == ["W1-1'"]


def test_arrow_between_large_connectors_is_only_a_warning(tmp_path: Path) -> None:
    text = """
connectors: {B: {pincount: 3}, C: {pincount: 3}, F: {}}
connections: [[B, ==>, C], [F., -->, C: [1-3]]]
"""
    _, issues = convert(text, tmp_path)
    assert issues == [
        "connection set 1: B ==> C: joined without a cable, not imported",
        "connection set 2: F1, F2, F3 --> C: joined without a cable, not imported",
    ]


@pytest.mark.parametrize("wires", ["[LB, RD]", "[SL, GY]", "[RDBKWH, YE]"])
def test_wires_are_found_by_the_colour_as_it_is_written(tmp_path: Path, wires: str) -> None:
    text = f"""
connectors: {{A: {{pincount: 2}}, B: {{pincount: 2}}}}
cables: {{W: {{wirecount: 2, colors: {wires}}}}}
connections: [[A: [1, 2], W: {wires}, B: [1, 2]]]
"""
    assert [row[1] for row in table(convert(text, tmp_path)[0])] == ["W:1", "W:2"]


def test_wire_labels_and_missing_pin_labels(tmp_path: Path) -> None:
    text = """
connectors: {A: {pincount: 4, pinlabels: [X, Y]}, B: {pincolors: [RD, BK, WH]}}
cables: {W: {wirecount: 2, wirelabels: [TX, RX]}}
connections: [[A: Y, W: RX, B: 3]]
"""
    harness, _ = convert(text, tmp_path)
    assert table(harness)[0][:3] == ("A.2", "W:2", "B.3")


def test_long_cable_first_keeps_both_lengths(tmp_path: Path) -> None:
    text = PARALLEL.replace("length: 1}", "length: 5}").replace("FIELDS", "length: 3")
    harness, _ = convert(text, tmp_path)
    assert harness.segments[0].length_mm == 3000
    assert [row[3] for row in table(harness)] == [5000, 3000]


@pytest.mark.long
def test_large_connector_is_quick(tmp_path: Path) -> None:
    text = """
connectors: {A: {pincount: 2000}, B: {pincount: 2000}, F: {}}
cables: {W: {wirecount: 2000}, V: {wirecount: 1500}}
connections: [[A: 1-2000, W: 1-2000, B: 2000-1], [F., V: 1-1500]]
"""
    start = time.perf_counter()
    harness, _ = convert(text, tmp_path)
    assert len(harness.connections) == 3500
    assert time.perf_counter() - start < 10


PARALLEL = """
connectors: {A: {pincount: 2}, B: {pincount: 2}}
cables:
  SHORT: {wirecount: 1, length: 1}
  LONG: {wirecount: 1, FIELDS}
connections:
  - [A: 1, SHORT: 1, B: 1]
  - [A: 2, LONG: 1, B: 2]
"""


def test_two_cables_between_the_same_connectors_keep_their_lengths(tmp_path: Path) -> None:
    harness, issues = convert(PARALLEL.replace("FIELDS", "length: 3"), tmp_path)
    assert [row[3] for row in table(harness)] == [1000, 3000]
    assert issues == []


def test_missing_length_is_not_taken_from_another_cable_silently(tmp_path: Path) -> None:
    _, issues = convert(PARALLEL.replace("FIELDS", "type: T"), tmp_path)
    assert issues == ["LONG: no length is given, the length of another way is used"]


def test_ends_of_a_wire_may_stand_in_different_sets(tmp_path: Path) -> None:
    text = """
connectors: {A: {}, B: {}, C: {}}
cables: {W: {wirecount: 1}}
connections:
  - [A: 1, W: 1]
  - [W: 1, B: 1]
  - [W: 1, C: 1]
"""
    harness, issues = convert(text, tmp_path)
    assert [row[:3] for row in table(harness)] == [("A.1", "W:1", "B.1")]
    assert issues == ["connection set 3: W:1 already has an end on this side, C.1: not imported"]


def test_arrows_and_direct_joints_are_reported(tmp_path: Path) -> None:
    text = """
connectors: {A: {}, B: {}, C: {}}
connections:
  - [A, -->, B]
  - [B, C]
"""
    _, issues = convert(text, tmp_path)
    assert issues == [
        "connection set 1: A --> B: joined without a cable, not imported",
        "connection set 2: B C: joined without a cable, not imported",
    ]


def test_wire_from_a_pin_to_itself_is_reported(tmp_path: Path) -> None:
    text = """
connectors: {A: {pincount: 2, loops: [[2, 2]]}}
cables: {W: {wirecount: 1}}
connections: [[A: 1, W: 1, A: 1]]
"""
    harness, issues = convert(text, tmp_path)
    assert harness.connections == ()
    assert issues == [
        "A: a wire starts and ends at A.2: not imported",
        "W: a wire starts and ends at A.1: not imported",
    ]


def test_everything_without_a_place_is_listed(tmp_path: Path) -> None:
    text = """
metadata: {title: T, company: Test}
options: {fontname: arial}
tweak: {}
connectors: {A: {additional_components: [], color: BK, show_name: false}}
"""
    harness, issues = convert(text, tmp_path)
    assert harness.name == "T"
    assert issues == [
        "file: tweak: not imported",
        "options: fontname: not imported",
        "metadata: company: not imported",
        "A: additional_components, color, show_name: not imported",
    ]


def test_nested_aliases_do_not_hang(tmp_path: Path) -> None:
    lines = ["a0: &a0 [1, 1, 1, 1, 1, 1, 1, 1, 1]"]
    lines += [f"a{n}: &a{n} [{', '.join([f'*a{n - 1}'] * 9)}]" for n in range(1, 15)]
    lines.append("connectors: {A: {pins: *a14}}")
    with pytest.raises(DataError, match="a plain value is expected"):
        convert("\n".join(lines), tmp_path)


def test_empty_file_gives_an_empty_harness(tmp_path: Path) -> None:
    harness, issues = convert("", tmp_path)
    assert (harness.name, harness.connectors, issues) == ("test", (), [])


def test_name_of_a_described_connector_is_not_given_to_another_one(tmp_path: Path) -> None:
    text = """
connectors:
  F: {pincount: 1, type: Ferrule}
  F1: {type: Spare, pincount: 2}
  X1: {pincount: 2}
cables:
  W1: {wirecount: 2, colors: [RD, BK], length: 1}
connections:
  - [X1: [1,2], W1: [1,2], F.]
"""
    harness, _ = convert(text, tmp_path)
    assert [item[2] for item in table(harness)] == ["F2.1", "F3.1"]


def test_only_some_pins_of_a_connector_are_described(tmp_path: Path) -> None:
    text = """
connectors:
  A: {type: Test, pincount: 15, pins: [1, 9, 15], pinlabels: [P, N, G]}
  B: {pincount: 2, pins: [1, 2, 3]}
cables: {W: {wirecount: 2, length: 1}}
connections: [[A: [9, G], W: [1, 2], B: [1, 3]]]
"""
    harness, issues = convert(text, tmp_path)
    assert table(harness) == [("A.9", "W:1", "B.1", 1000), ("A.15", "W:2", "B.3", 1000)]
    part = harness.connector_types[0]
    assert part.part_number == "Test, 15 pins", "the name of the part says what it really has"
    assert [pin.number for pin in part.pins] == ["1", "9", "15"]
    assert issues == [
        "A: pincount is 15, but 3 pins are described: only these are imported",
        "B: pincount is 2, but 3 pins are described: only these are imported",
    ]
