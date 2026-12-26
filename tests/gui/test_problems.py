"""The list of problems follows every change and fixes the simple ones."""

from pathlib import Path

import pytest
from tests.gui.conftest import Answers

from ariwire.app.main_window import MainWindow
from ariwire.core import assemble
from ariwire.core.edit import add
from ariwire.core.model import Harness, Wire

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture
def broken(window: MainWindow) -> MainWindow:
    window.open_project(FIXTURES / "projects/branched.ariwire")

    def change(harness: Harness) -> Harness:
        for name in ("A", "B", "C"):
            harness = add(harness, Wire(id=name, color="RD"))
        return assemble.add_splice(harness)[0]

    window.do("Break", change)
    return window


def texts(window: MainWindow) -> list[str]:
    items = (window.problems.list.item(row) for row in range(window.problems.list.count()))
    return [item.text() for item in items if item is not None]


def test_list_follows_every_change(broken: MainWindow) -> None:
    assert len(texts(broken)) == 4
    broken.document.stack.undo()
    assert texts(broken) == ["No problems found"]
    assert broken.problems.fix_button.isHidden()


def test_one_problem_is_repaired(broken: MainWindow) -> None:
    row = next(row for row, text in enumerate(texts(broken)) if "wire B" in text)
    broken.problems.list.setCurrentRow(row)
    assert broken.problems.fix_button.text() == "Delete B"
    broken.problems.fix_button.click()
    assert [wire.id for wire in broken.document.harness.wires[-2:]] == ["A", "C"]
    assert broken.document.stack.undoText() == "Repair"
    assert broken.problems.list.currentRow() == row, "the next one can be repaired at once"


def test_all_problems_of_a_kind_are_one_step(broken: MainWindow) -> None:
    broken.problems.list.setCurrentRow(
        next(row for row, text in enumerate(texts(broken)) if "wire A" in text)
    )
    assert broken.problems.fix_all_button.text() == "The same for all 3"
    steps = broken.document.stack.count()
    broken.problems.fix_all_button.click()
    assert len(texts(broken)) == 1
    assert broken.document.stack.count() == steps + 1


def test_repair_asks_before_it_deletes_a_part(broken: MainWindow, answers: Answers) -> None:
    def add_part(harness: Harness) -> Harness:
        name = harness.splices[-1].id
        return assemble.add_accessory(harness, ("splices", name))[0]

    broken.do("Part", add_part)
    row = next(row for row, text in enumerate(texts(broken)) if "splice SP2" in text)
    broken.problems.list.setCurrentRow(row)
    broken.problems.fix_button.click()
    assert answers.asked[-1][:2] == ("confirm", "Delete the parts too?")
    assert "P1" in answers.asked[-1][2]
    assert len(broken.document.harness.accessories) == 1, "the answer was no"
    answers.confirm_answer = True
    broken.problems.list.setCurrentRow(row)
    broken.problems.fix_button.click()
    assert not broken.document.harness.accessories
    assert [item.id for item in broken.document.harness.splices] == ["SP1"]


def test_problem_for_a_person_has_no_button(window: MainWindow) -> None:
    window.open_project(FIXTURES / "projects/shielded.ariwire")
    assert "has no cross-section" in texts(window)[0]
    assert window.problems.fix_button.isHidden()
    assert window.problems.fix_all_button.isHidden()


def test_rule_is_turned_off_and_stays_visible(broken: MainWindow, answers: Answers) -> None:
    answers.text_answer = None
    broken.problems.list.setCurrentRow(0)
    code = "unused-splice"
    row = next(row for row, text in enumerate(texts(broken)) if "splice" in text)
    broken.problems.list.setCurrentRow(row)
    broken.problems.off_button.click()
    assert answers.asked[-1][:2] == ("text", f"Turn the rule {code} off")
    assert broken.document.harness.disabled_checks == (), "the user did not answer"
    answers.text_answer = " "
    broken.problems.off_button.click()
    assert "write why" in broken.statusBar().currentMessage()
    answers.text_answer = "it is for later"
    broken.problems.off_button.click()
    assert texts(broken)[-1] == f"○ The rule {code} is off: it is for later"
    assert "splice SP2 has no conductors" not in " ".join(texts(broken))
    broken.problems.list.setCurrentRow(len(texts(broken)) - 1)
    assert broken.problems.off_button.isHidden()
    broken.problems.on_button.click()
    assert broken.document.harness.disabled_checks == ()
    assert broken.problems.on_button.isHidden()


def test_error_cannot_be_turned_off(window: MainWindow) -> None:
    window.open_project(FIXTURES / "broken/invalid-unknown-pin.ariwire")
    assert window.problems.off_button.isHidden()
