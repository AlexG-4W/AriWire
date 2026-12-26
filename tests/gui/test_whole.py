"""The window as a whole: a harness from start to export, random actions, memory."""

import gc
import os
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfReader
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QGraphicsScene
from pytestqt.qtbot import QtBot
from tests.gui.conftest import Answers
from tests.gui.test_wiring import drag, pin

from ariwire import services
from ariwire.app.fields import TextEditor
from ariwire.app.grid import Grid
from ariwire.app.main_window import MainWindow
from ariwire.app.questions import Answer
from ariwire.core import assemble, edit
from ariwire.core.compare import PartType
from ariwire.core.drawing import Owner
from ariwire.core.edit import KINDS, id_of, items
from ariwire.core.model import PinRef, Position
from ariwire.core.validation import validate
from ariwire.io import project_file

# 2000 steps in total, split into seeds so that several processes can share them.
STEPS = int(os.environ.get("ARIWIRE_STEPS", "500"))
SEEDS = (20261225, 1, 2, 3)


def library_part(window: MainWindow, text: str) -> PartType:
    window.library.search.setText(text)
    part = window.library.part()
    assert part is not None
    return part


def paste(grid: Grid, row: int, column: int, text: str) -> None:
    QGuiApplication.clipboard().setText(text)
    grid.view.setCurrentIndex(grid.model.index(row, column))
    grid.paste()
    assert grid.message.isHidden(), grid.message.text()


@pytest.mark.long
def test_harness_from_nothing_to_paper(
    window: MainWindow, answers: Answers, qtbot: QtBot, tmp_path: Path
) -> None:
    window.resize(1400, 900)
    window.show()
    window.welcome_buttons["new"].click()

    # Two connectors from the library.
    for _ in range(2):
        window.actions_["connector"].trigger()
        window.library.search.setText("dsub")
        QTest.keyClick(window.library.search, Qt.Key.Key_Return)
    assert [item.id for item in window.document.harness.connectors] == ["X1", "X2"]

    # The pinout, pasted from Excel.
    window.selection.set(("connectors", "X1"))
    paste(window.properties.pinout.grid, 0, 0, "1\tRXD\tin\n2\tTXD\tout\n3\tGND\tgnd")

    # Three connections: with the mouse, in the table and as a range of contacts.
    drag(window, pin(window, "X1", "1"), pin(window, "X2", "2"))
    window.tabs.setCurrentWidget(window.connections)
    paste(window.connections.grid, 1, 1, "X1.2\tX2.1\t\tRD\t0.5")
    dialog = window.editing.join_range()
    dialog.pins[0].setCurrentText("3")
    dialog.pins[1].setCurrentText("3")
    dialog.count.setValue(1)
    dialog.accept()
    harness = window.document.harness
    assert [(item.start, item.end) for item in harness.connections] == [
        (PinRef(connector="X1", pin=first), PinRef(connector="X2", pin=second))
        for first, second in (("1", "2"), ("2", "1"), ("3", "3"))
    ]

    # The length of the segment gives the lengths of the wires.
    window.selection.set(("segments", "S1"))
    window.open_object(("segments", "S1"))
    row = next(row for row in window.properties.sections[0].rows if row.name == "length_mm")
    assert isinstance(row.editor, TextEditor)
    row.editor.line.setText("1.2 m")
    QTest.keyClick(row.editor.line, Qt.Key.Key_Return)
    window.connections.refresh()
    assert {line[7] for line in window.connections.grid.model.rows[:-1]} == {"1200"}

    # Save, close and open again.
    answers.file = tmp_path / "жгут.ariwire"
    window.actions_["save"].trigger()
    saved = window.document.harness
    assert not window.document.is_modified
    window.new_project()
    assert window.open_project(tmp_path / "жгут.ariwire")
    assert window.document.harness == saved

    # Export.
    for kind in ("svg", "pdf"):
        export = window.output.export()
        export.format.put(f"drawing/{kind}")
        export.folder.setText(str(tmp_path))
        export.accept()
        qtbot.waitUntil(lambda: not window.exports.is_working, timeout=30_000)
    assert "RXD" in (tmp_path / "жгут.svg").read_text(encoding="utf-8")
    assert "RXD" in PdfReader(tmp_path / "жгут.pdf").pages[0].extract_text()


# --- random actions ------------------------------------------------------------------------


class Monkey:
    """Performs random actions of a user without looking at the result."""

    WORDS = ("", "A", "X1", " ", "12,5", "0", "30 cm", "AWG 20", "Дверь", "-1", "x" * 80, "S1.2")

    def __init__(self, window: MainWindow, seed: int) -> None:
        self.window = window
        self.random = random.Random(seed)  # noqa: S311 (reproducible steps)
        catalog = window.workspace.catalog
        self.parts = [part for part, _ in catalog.find()]
        self.actions: list[tuple[int, Callable[[], object]]] = [
            (3, self.add_part),
            (2, self.trigger),
            (6, self.join),
            (4, self.type_text),
            (3, self.delete),
            (2, self.rename),
            (2, self.table),
            (2, self.move),
            (1, self.topology),
            (4, self.undo),
            (2, self.redo),
            (1, self.fix),
            (2, self.tab),
            (4, self.type_and_go_on),
        ]

    def step(self) -> str:
        weights = [weight for weight, _ in self.actions]
        [(_, action)] = self.random.choices(self.actions, weights)
        self.window.selection.set(self.owner())
        action()
        return action.__name__

    def owner(self) -> Owner:
        harness = self.window.document.harness
        found: list[Owner] = [
            (kind, id_of(kind, item))
            for kind in KINDS
            for item in items(harness, kind)
            if not kind.endswith("_types")
        ]
        return self.random.choice([*found, ()])

    def add_part(self) -> None:
        if len(self.window.document.harness.connectors) < 7:
            self.window.parts.add_part(self.random.choice(self.parts))

    def trigger(self) -> None:
        names = ("splice", "node", "part", "duplicate", "split", "arrange", "wire")
        self.window.actions_[self.random.choice(names)].trigger()

    def end(self) -> Owner:
        ends = list(assemble.all_ends(self.window.document.harness).values())
        if not ends:
            return ()
        end = self.random.choice(ends)
        if isinstance(end, PinRef):
            return ("connectors", end.connector, end.pin)
        return ("splices", end.splice) if hasattr(end, "splice") else ("nodes", end.node)

    def join(self) -> None:
        place = self.random.choice(("", "", "free", "splice"))
        box = self.window.conductor.box
        box.setCurrentIndex(self.random.randrange(box.count()))
        self.window.editing.join(self.end(), self.end(), place)

    def type_text(self) -> None:
        rows = [row for section in self.window.properties.sections for row in section.rows]
        row = self.random.choice(rows)
        if isinstance(row.editor, TextEditor):
            row.editor.line.setText(self.random.choice(self.WORDS))
        else:
            box = row.editor.findChild(QComboBox)
            if isinstance(box, QComboBox):
                box.setCurrentIndex(self.random.randrange(box.count()))
        row.editor.edited.emit()

    def type_and_go_on(self) -> None:
        """Leave an unconfirmed text in a field or a cell and use a command."""
        rows = [row for section in self.window.properties.sections for row in section.rows]
        editor = self.random.choice(rows).editor
        if isinstance(editor, TextEditor):
            editor.line.setFocus()
            editor.line.setText(self.random.choice(self.WORDS))
        self.random.choice((self.trigger, self.undo, self.redo, self.delete))()

    def delete(self) -> None:
        self.window.actions_["delete"].trigger()

    def rename(self) -> None:
        editor = self.window.properties.sections[0].rows[0].editor
        if isinstance(editor, TextEditor):
            editor.line.setText(self.random.choice((*self.WORDS, "N1", "W1", "L1")))
            editor.edited.emit()

    def table(self) -> None:
        self.window.connections.refresh()
        grid = self.window.connections.grid
        row = self.random.randrange(len(grid.model.rows))
        names = [*assemble.all_ends(self.window.document.harness), *self.WORDS]
        texts = [self.random.choice(names) for _ in range(self.random.randint(1, 5))]
        QGuiApplication.clipboard().setText("\t".join(texts))
        grid.view.setCurrentIndex(grid.model.index(row, 1))
        grid.paste()

    def move(self) -> None:
        harness = self.window.document.harness
        places = {
            name: Position(column=self.random.randint(0, 3), y=float(self.random.randint(0, 200)))
            for kind in assemble.PLACED
            for name in (id_of(kind, item) for item in items(harness, kind))
            if self.random.random() < 0.7
        }
        self.window.do("Move", lambda harness: assemble.set_positions(harness, places))

    def topology(self) -> None:
        nodes = [item.id for item in self.window.document.harness.nodes]
        if nodes:
            first, second = self.random.choice(nodes), self.random.choice(nodes)
            self.window.editing.build(
                "Join", lambda harness: assemble.join_nodes(harness, first, second), "segments"
            )

    def undo(self) -> None:
        for _ in range(self.random.randint(1, 4)):
            self.window.actions_["undo"].trigger()

    def redo(self) -> None:
        for _ in range(self.random.randint(1, 4)):
            self.window.actions_["redo"].trigger()

    def fix(self) -> None:
        self.window.problems.list.setCurrentRow(0)
        self.window.problems.fix_button.click()

    def tab(self) -> None:
        self.window.tabs.setCurrentIndex(self.random.randrange(self.window.tabs.count()))


@pytest.mark.long
@pytest.mark.parametrize("seed", SEEDS)
def test_random_actions_break_nothing(
    window: MainWindow, answers: Answers, tmp_path: Path, seed: int
) -> None:
    answers.confirm_answer = True
    window.open_example()
    window.resize(1100, 700)
    window.show()
    first = window.document.harness
    monkey = Monkey(window, seed)
    path = tmp_path / "step.ariwire"
    done: list[str] = []
    seen = first
    for number in range(STEPS):
        done.append(monkey.step())
        harness = window.document.harness
        if harness is not seen:
            seen = harness
            project_file.save(harness, path)
            assert project_file.load(path) == harness, (number, done[-3:])
            lost = [item for item in validate(harness) if item.code == "unknown-reference"]
            # Only connections and accessories may lose a contact, when a connector changes type.
            wires = {item.id for item in harness.connections}
            wires |= {item.id for item in harness.accessories}
            assert {item.where for item in lost} <= wires, (number, done[-3:], lost)
    assert window.document.stack.count() > 20
    assert len(set(done)) == len(monkey.actions)
    while window.document.stack.canUndo():
        window.document.stack.undo()
    assert window.document.harness == first
    assert not window.document.is_modified
    answers.unsaved_answer = Answer.DISCARD


# --- memory --------------------------------------------------------------------------------


@pytest.mark.long
def test_memory_does_not_grow(window: MainWindow, qtlog: Any, tmp_path: Path) -> None:
    paths = []
    for number in range(2):
        path = tmp_path / f"{number}.ariwire"
        harness = edit.change_harness(services.example_project(), name=f"H{number}")
        services.save_project(harness, path)
        paths.append(path)

    def children() -> tuple[int, int]:
        return len(window.findChildren(QGraphicsScene)), len(window.findChildren(QObject))

    def python() -> int:
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        gc.collect()
        return len(gc.get_objects())

    def open_all(times: int) -> None:
        for number in range(times):
            assert window.open_project(paths[number % 2])
            window.selection.set(("connectors", "X1"))

    with qtlog.disabled():  # it keeps every message of Qt, which would look like a leak
        open_all(10)
        python()
        first = children()
        open_all(50)
        # children() creates Python wrappers, so it is not called between the measurements.
        before = python()
        open_all(50)
        after = python()
        assert children() == first
    # One object left after every opening would be a leak.
    assert after - before < 50
