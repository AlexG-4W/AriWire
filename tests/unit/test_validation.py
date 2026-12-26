"""Every rule: one change to a valid harness gives exactly the expected issue."""

from typing import Any

import pytest

from ariwire.core.base import StrictModel
from ariwire.core.model import (
    Accessory,
    Cable,
    CableRef,
    Connection,
    Connector,
    ConnectorRef,
    CoreRef,
    DisabledCheck,
    FreeEnd,
    Harness,
    Node,
    PartPlace,
    PinRef,
    PinSignal,
    Segment,
    SegmentRef,
    ShieldRef,
    Splice,
    SpliceRef,
    Wire,
    WireRef,
)
from ariwire.core.parts import AccessoryKind, ConnectorType, Pin
from ariwire.core.validation import has_errors, validate


def codes(harness: Harness) -> list[str]:
    return [issue.code for issue in validate(harness)]


def change(harness: Harness, field: str, number: int, **values: Any) -> Harness:
    """Replace some values of one object in a harness."""
    items: list[StrictModel] = list(getattr(harness, field))
    items[number] = items[number].model_copy(update=values)
    return harness.model_copy(update={field: tuple(items)})


def add(harness: Harness, field: str, item: StrictModel) -> Harness:
    return harness.model_copy(update={field: (*getattr(harness, field), item)})


def test_good_harnesses(minimal: Harness, branched: Harness) -> None:
    assert codes(minimal) == []
    assert codes(branched) == []


@pytest.mark.parametrize(
    ("field", "number", "values", "message"),
    [
        ("segments", 0, {"start": "?"}, "S1 refers to unknown node ?"),
        ("connectors", 0, {"node": "?"}, "X1 refers to unknown node ?"),
        ("connectors", 0, {"type": "?"}, "X1 refers to unknown connector type ?"),
        (
            "connectors",
            0,
            {"signals": (PinSignal(pin="9", name="A"),)},
            "X1 refers to unknown pin 9",
        ),
        ("cables", 0, {"type": "?"}, "W1 refers to unknown cable type ?"),
        (
            "connections",
            0,
            {"start": PinRef(connector="?", pin="1")},
            "C1 refers to unknown connector ?",
        ),
        (
            "connections",
            0,
            {"start": PinRef(connector="X1", pin="9")},
            "C1 refers to unknown pin X1.9",
        ),
        ("connections", 0, {"end": SpliceRef(splice="?")}, "C1 refers to unknown splice ?"),
        (
            "connections",
            0,
            {"conductor": CoreRef(cable="?", core="1")},
            "C1 refers to unknown cable ?",
        ),
        (
            "connections",
            0,
            {"conductor": CoreRef(cable="W1", core="9")},
            "C1 refers to unknown core W1:9",
        ),
        ("connections", 0, {"conductor": WireRef(wire="?")}, "C1 refers to unknown wire ?"),
        ("connections", 0, {"conductor": ShieldRef(shield="?")}, "C1 refers to unknown cable ?"),
        ("connections", 0, {"end": FreeEnd(node="?")}, "C1 refers to unknown node ?"),
    ],
)
def test_unknown_reference(
    minimal: Harness, field: str, number: int, values: dict[str, Any], message: str
) -> None:
    issues = validate(change(minimal, field, number, **values))
    assert [(issue.code, issue.message) for issue in issues] == [("unknown-reference", message)]
    assert has_errors(issues)


@pytest.mark.parametrize(
    ("field", "item"),
    [
        ("nodes", Node(id="N1")),
        ("segments", Segment(id="S1", start="N1", end="N2")),
        ("connectors", Connector(id="X1", type="TWO-PIN", node="N1")),
        ("splices", Splice(id="X1", node="N1")),
        ("wires", Wire(id="W1", area_mm2=1.0)),
    ],
)
def test_duplicate_id(minimal: Harness, field: str, item: StrictModel) -> None:
    assert codes(add(minimal, field, item)) == ["duplicate-id"]


def test_duplicate_part_is_an_error(minimal: Harness) -> None:
    harness = add(add(minimal, "accessories", terminal()), "accessories", terminal())
    assert codes(harness) == ["duplicate-id"]


def test_conductor_used_twice_is_an_error(minimal: Harness) -> None:
    issues = validate(change(minimal, "connections", 1, conductor=CoreRef(cable="W1", core="1")))
    assert [issue.code for issue in issues] == ["conductor-reused"]
    assert has_errors(issues)


def test_similar_names_of_different_objects_are_not_mixed_up(minimal: Harness) -> None:
    # "W1:1" is a wire here and also core 1 of the cable W1.
    harness = add(minimal, "wires", Wire(id="W1:1", color="RD", area_mm2=0.5))
    harness = change(harness, "connections", 1, conductor=WireRef(wire="W1:1"))
    assert codes(harness) == []


def test_node_with_only_a_splice_is_used(minimal: Harness) -> None:
    harness = add(minimal, "nodes", Node(id="N3"))
    assert codes(add(harness, "splices", Splice(id="SP1", node="N3"))) == ["unused-splice"]


def test_other_rules_run_with_a_blank_name(branched: Harness) -> None:
    harness = change(branched, "wires", 0, color="").model_copy(update={"name": " "})
    assert codes(harness) == ["blank-name", "no-color"]


def test_shared_pin_is_a_warning(minimal: Harness) -> None:
    issues = validate(change(minimal, "connections", 1, end=PinRef(connector="X2", pin="1")))
    # The wire moved to X2.1 joins the power and the ground of the other connector.
    assert [(issue.code, issue.where) for issue in issues] == [
        ("pin-shared", "X2.1"),
        ("power-to-ground", "X1.1"),
    ]
    assert not has_errors(issues)


@pytest.mark.parametrize(
    ("field", "item", "issue"),
    [
        ("splices", Splice(id="SP9", node="N2"), ("unused-splice", "splice SP9 has no conductors")),
        ("nodes", Node(id="N9"), ("unused-node", "node N9 is not used")),
        ("wires", Wire(id="L9", color="RD", area_mm2=1.0), ("unused-wire", "wire L9 is not used")),
        ("cables", Cable(id="W9", type="TWO-CORE"), ("unused-cable", "cable W9 is not used")),
    ],
)
def test_unused_object_is_a_warning(
    minimal: Harness, field: str, item: StrictModel, issue: tuple[str, str]
) -> None:
    issues = validate(add(minimal, field, item))
    assert [(found.code, found.message) for found in issues] == [issue]
    assert not has_errors(issues)


def test_node_with_a_connector_or_a_segment_is_used(minimal: Harness) -> None:
    harness = add(minimal, "nodes", Node(id="N3"))
    segment = add(harness, "segments", Segment(id="S2", start="N2", end="N3", length_mm=1.0))
    connector = add(harness, "connectors", Connector(id="X3", type="TWO-PIN", node="N3"))
    assert codes(segment) == codes(connector) == []


def test_wire_from_a_pin_to_the_same_pin_is_an_error(minimal: Harness) -> None:
    pin = PinRef(connector="X1", pin="1")
    issues = validate(change(minimal, "connections", 0, start=pin, end=pin))
    assert [(issue.code, issue.message) for issue in issues] == [
        ("self-connection", "C1 starts and ends at X1.1")
    ]
    assert has_errors(issues)


def test_wire_from_a_splice_to_the_same_splice_is_an_error(minimal: Harness) -> None:
    splice = SpliceRef(splice="SP1")
    harness = add(minimal, "splices", Splice(id="SP1", node="N2"))
    harness = change(harness, "connections", 0, start=splice, end=splice)
    assert codes(harness) == ["self-connection"]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"name": "  "}, "the harness has a blank name"),
        ({"nodes": (Node(id="N1"), Node(id="N2"), Node(id="\u00a0"))}, "a node has a blank name"),
    ],
)
def test_blank_name_is_an_error(minimal: Harness, changes: dict[str, Any], message: str) -> None:
    issues = [
        issue
        for issue in validate(minimal.model_copy(update=changes))
        if issue.code != "unused-node"
    ]
    assert [(issue.code, issue.message) for issue in issues] == [("blank-name", message)]
    assert has_errors(issues)


def test_spaces_around_an_id_are_a_warning(minimal: Harness) -> None:
    harness = add(minimal, "nodes", Node(id="N1 "))
    harness = add(harness, "segments", Segment(id="S2", start="N1 ", end="N2", length_mm=1.0))
    issues = validate(harness)
    assert [(issue.code, issue.message) for issue in issues] == [
        ("padded-id", 'node "N1 " has spaces at the beginning or at the end')
    ]
    assert not has_errors(issues)


def test_spaces_explain_an_unknown_reference(minimal: Harness) -> None:
    harness = change(minimal, "nodes", 0, id="N1 ")
    assert set(codes(harness)) == {"unknown-reference", "padded-id"}


def test_wire_without_color_is_a_warning(branched: Harness) -> None:
    assert codes(change(branched, "wires", 0, color="")) == ["no-color"]


@pytest.mark.parametrize("color", ["RED", "XX", "GN/YE", "BNX", "GNYEBU", "G"])
def test_unknown_color_is_a_warning(branched: Harness, color: str) -> None:
    issues = validate(change(branched, "wires", 0, color=color))
    message = f"L1 has the unknown colour code {color}"
    assert [(issue.code, issue.message) for issue in issues] == [("unknown-color", message)]
    assert not has_errors(issues)


@pytest.mark.parametrize("color", ["BU", "GNYE", "gnye", "GD", "SRBK"])
def test_known_color_gives_no_warning(branched: Harness, color: str) -> None:
    assert codes(change(branched, "wires", 0, color=color)) == []


def test_shielded_harness_has_only_the_expected_warnings(shielded: Harness) -> None:
    # A shield needs neither a colour nor a cross-section.
    issues = validate(shielded)
    assert [(issue.code, issue.message) for issue in issues] == [
        ("no-area", "W1:1 has no cross-section"),
        ("signal-names", "one net has different signals: X1.1 SIG+, X2.1 IN+"),
        ("signal-names", "one net has different signals: X1.2 SIG-, X2.2 IN-"),
    ]
    assert not has_errors(issues)


def test_shield_of_a_cable_without_one_is_an_error(minimal: Harness) -> None:
    issues = validate(change(minimal, "connections", 0, conductor=ShieldRef(shield="W1")))
    message = "C1 uses the shield of W1, but the cable type TWO-CORE has none"
    assert [(issue.code, issue.message) for issue in issues] == [("no-shield", message)]
    assert has_errors(issues)


def test_shield_used_twice_is_an_error(shielded: Harness) -> None:
    issues = validate(change(shielded, "connections", 0, conductor=ShieldRef(shield="W1")))
    assert [issue.code for issue in issues] == ["conductor-reused"]


def test_two_free_ends_in_one_node_are_not_a_self_connection(shielded: Harness) -> None:
    free = FreeEnd(node="N2")
    assert "self-connection" not in codes(change(shielded, "connections", 3, start=free, end=free))


def test_node_with_only_a_free_end_is_used(minimal: Harness) -> None:
    harness = minimal.model_copy(update={"connections": minimal.connections[:1]})
    harness = add(harness, "nodes", Node(id="N3"))
    free = FreeEnd(node="N3")
    assert "unused-node" not in codes(change(harness, "connections", 0, start=free, end=free))


def terminal(
    target: PartPlace | None = None,
    least: float | None = None,
    most: float | None = None,
) -> Accessory:
    return Accessory(
        id="P1",
        kind=AccessoryKind.TERMINAL,
        part_number="TEST-TERMINAL",
        target=target,
        area_min_mm2=least,
        area_max_mm2=most,
    )


@pytest.mark.parametrize(
    ("target", "message"),
    [
        (PinRef(connector="?", pin="1"), "P1 refers to unknown connector ?"),
        (PinRef(connector="X1", pin="9"), "P1 refers to unknown pin X1.9"),
        (ConnectorRef(connector="?"), "P1 refers to unknown connector ?"),
        (SegmentRef(segment="?"), "P1 refers to unknown segment ?"),
        (SpliceRef(splice="X1"), "P1 refers to unknown splice X1"),
        (CableRef(cable="?"), "P1 refers to unknown cable ?"),
    ],
)
def test_part_must_belong_to_something_known(
    minimal: Harness, target: PartPlace, message: str
) -> None:
    issues = validate(add(minimal, "accessories", terminal(target)))
    assert [(issue.code, issue.message) for issue in issues] == [("unknown-reference", message)]


@pytest.mark.parametrize(
    ("least", "most", "expected"),
    [
        (None, None, []),
        (0.5, 0.5, []),
        (0.75, None, ["from 0.75 mm²"]),
        (None, 0.35, ["up to 0.35 mm²"]),
        (0.05, 0.22, ["from 0.05 up to 0.22 mm²"]),
    ],
)
def test_terminal_must_fit_the_wire(
    minimal: Harness, least: float | None, most: float | None, expected: list[str]
) -> None:
    part = terminal(PinRef(connector="X1", pin="1"), least, most)
    issues = validate(add(minimal, "accessories", part))
    assert [issue.message for issue in issues] == [
        f"W1:1 with 0.5 mm² does not fit TEST-TERMINAL in X1.1 ({text})" for text in expected
    ]
    assert not has_errors(issues)


def test_wrong_range_of_a_terminal_is_an_error(minimal: Harness) -> None:
    assert codes(add(minimal, "accessories", terminal(None, 2.0, 1.0))) == ["area-range"]


def test_unknown_length_is_a_warning(branched: Harness) -> None:
    issues = validate(change(branched, "segments", 2, length_mm=None))
    assert {(issue.code, issue.where) for issue in issues} == {
        ("no-length", "C5"),
        ("no-length", "C6"),
    }


def test_missing_route_is_an_error(minimal: Harness) -> None:
    issues = validate(minimal.model_copy(update={"segments": ()}))
    assert [issue.code for issue in issues] == ["no-route", "no-route"]
    assert has_errors(issues)


def test_loop_is_a_warning(minimal: Harness) -> None:
    longer = Segment(id="S2", start="N1", end="N2", length_mm=5000.0)
    assert codes(add(minimal, "segments", longer)) == ["route-loop"]
    unknown = longer.model_copy(update={"length_mm": None})
    found = codes(add(minimal, "segments", unknown))
    assert set(found) == {"route-loop", "no-length"}, "the other way may be the shorter one"


def test_two_connections_may_meet_in_a_splice(minimal: Harness) -> None:
    harness = add(minimal, "splices", Splice(id="SP1", node="N2"))
    harness = change(harness, "connections", 0, end=SpliceRef(splice="SP1"))
    harness = add(harness, "wires", Wire(id="L1", color="RD", area_mm2=0.5))
    to_pin = Connection(
        id="C3",
        conductor=WireRef(wire="L1"),
        start=SpliceRef(splice="SP1"),
        end=PinRef(connector="X2", pin="1"),
    )
    # The splice is at the node of the connector, so the short wire needs an extra length.
    assert codes(add(harness, "connections", to_pin)) == ["zero-length"]
    longer = to_pin.model_copy(update={"extra_length_mm": 30.0})
    assert codes(add(harness, "connections", longer)) == []


def test_terminal_of_a_whole_connector_is_checked_on_its_contacts(branched: Harness) -> None:
    whole = terminal(ConnectorRef(connector="X3"), 0.2, 1.0)
    harness = change(add(branched, "accessories", whole), "wires", 2, area_mm2=2.5)
    assert [issue.message for issue in validate(harness)] == [
        "P1: 2 contacts of X3 need TEST-TERMINAL, but the quantity is 1",
        "L3 with 2.5 mm² does not fit TEST-TERMINAL in X3.1 (from 0.2 up to 1 mm²)",
    ]
    enough = change(harness, "accessories", 0, quantity=2.0, area_max_mm2=2.5)
    assert codes(enough) == []
    own = terminal(PinRef(connector="X3", pin="1")).model_copy(update={"id": "P2"})
    single = add(change(harness, "accessories", 0, area_max_mm2=None), "accessories", own)
    assert codes(single) == [], "the contact with its own terminal needs no other one"
    tube = change(harness, "accessories", 0, kind=AccessoryKind.CONDUIT)
    assert codes(tube) == [], "a tube is not crimped"


def test_reason_of_a_disabled_rule_is_enough(branched: Harness) -> None:
    off = DisabledCheck(code="pin-shared", reason="known")
    assert codes(branched.model_copy(update={"disabled_checks": (off,)})) == []


def test_contacts_with_the_same_name_on_paper_are_a_warning(branched: Harness) -> None:
    pins = tuple(Pin(number=number) for number in ("1", "1.1"))
    harness = add(branched, "connector_types", ConnectorType(part_number="T", pins=pins))
    node = branched.nodes[0].id
    for name in ("A", "A.1"):
        harness = add(harness, "connectors", Connector(id=name, type="T", node=node))
    [issue] = [item for item in validate(harness) if item.code == "same-name"]
    assert "several contacts are called A.1.1" in issue.message
