"""Simple problems are fixed without further questions."""

import pytest
from hypothesis import given
from tests.strategies import harnesses

from ariwire.core import assemble, edit
from ariwire.core.fixes import Fix, apply_all, apply_fix, fix_for
from ariwire.core.model import Harness, Node, PinRef, PinSignal
from ariwire.core.validation import Issue, Severity, validate


def issue(code: str, where: str) -> Issue:
    return Issue(Severity.WARNING, code, where, "")


def codes(harness: Harness) -> set[str]:
    return {item.code for item in validate(harness)}


def test_unused_objects_are_deleted(branched: Harness) -> None:
    harness, wire = assemble.add_wire(branched)
    harness, _ = assemble.add_splice(harness)
    harness = edit.add(harness, Node(id="N9"))
    found = [item for item in validate(harness) if item.code.startswith("unused-")]
    assert {item.code for item in found} == {"unused-wire", "unused-splice", "unused-node"}
    assert all(fix_for(harness, item) is Fix.DELETE for item in found)
    one = apply_fix(harness, next(item for item in found if item.where == wire))
    assert "unused-wire" not in codes(one)
    assert apply_all(harness, found) == branched


def test_wire_to_itself_is_deleted(branched: Harness) -> None:
    pin = PinRef(connector="X1", pin="2")
    broken = edit.change(branched, "connections", "C1", start=pin, end=pin)
    [found] = [item for item in validate(broken) if item.code == "self-connection"]
    assert "self-connection" not in codes(apply_fix(broken, found))


def test_spaces_around_a_name_are_removed(branched: Harness) -> None:
    padded = edit.rename(branched, "connectors", "X1", " X1 ")
    [found] = [item for item in validate(padded) if item.code == "padded-id"]
    assert fix_for(padded, found) is Fix.TRIM
    assert apply_fix(padded, found) == branched
    assert fix_for(branched, issue("padded-id", " 7 ")) is None, "a contact of a type"


def test_options_without_an_effect(branched: Harness) -> None:
    look = issue("idle-option", "view")
    assert fix_for(branched, look) is Fix.NEW_LOOK
    assert apply_fix(branched, look).drawing.look == 2
    sheet = edit.change_drawing(branched, sheet="A3")
    assert apply_fix(sheet, issue("idle-option", "sheet")).drawing.sheet is None
    style = edit.change_drawing(branched, style="gost", sheet="A3")
    assert apply_fix(style, issue("unknown-style", "gost")) == branched


@pytest.mark.parametrize("code", ["no-color", "no-route", "pin-shared", "of a plugin"])
def test_other_problems_need_a_person(branched: Harness, code: str) -> None:
    assert fix_for(branched, issue(code, "L1")) is None
    assert apply_fix(branched, issue(code, "L1")) is branched


@given(harnesses())
def test_repairs_leave_nothing_to_repair_and_break_nothing(harness: Harness) -> None:
    for _ in range(20):  # deleting an object may leave another one unused
        found = [item for item in validate(harness) if fix_for(harness, item) is Fix.DELETE]
        if not found:
            break
        harness = apply_all(harness, found)
    assert not [item for item in validate(harness) if fix_for(harness, item) is Fix.DELETE]
    assert not [item for item in validate(harness) if item.severity is Severity.ERROR]


def test_signals_of_unknown_contacts_are_removed(branched: Harness) -> None:
    signals = (PinSignal(pin="2", name="TX"), PinSignal(pin="77", name="RTS"))
    broken = edit.change(branched, "connectors", "X1", signals=signals)
    [found] = [item for item in validate(broken) if item.code == "unknown-reference"]
    assert fix_for(broken, found) is Fix.NO_SIGNALS
    fixed = apply_fix(broken, found)
    assert edit.get(fixed, "connectors", "X1").signals == signals[:1]
    other = edit.change(branched, "connectors", "X1", node="N77")
    [found] = [item for item in validate(other) if item.code == "unknown-reference"]
    assert fix_for(other, found) is None, "nobody knows the right node"
