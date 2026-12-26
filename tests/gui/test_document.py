"""The open project and its undo stack, without a window."""

from pathlib import Path

import pytest

from ariwire import services
from ariwire.app.document import Document
from ariwire.core.base import DataError
from ariwire.core.edit import add, change, change_harness, remove
from ariwire.core.model import Harness, Node


@pytest.fixture
def document(qapp: object, branched: Harness) -> Document:
    result = Document(branched)
    result.replace(branched, None)
    return result


def test_undo_to_the_beginning_returns_the_first_harness(
    document: Document, branched: Harness
) -> None:
    document.do("Name", lambda harness: change_harness(harness, name="A"))
    document.do("Node", lambda harness: add(harness, Node(id="N9")))
    document.do("Label", lambda harness: change(harness, "connectors", "X1", label="B"))
    document.do("Remove", lambda harness: remove(harness, "connectors", "X1"))
    last = document.harness
    texts = [document.stack.text(number) for number in range(document.stack.count())]
    assert texts == ["Name", "Node", "Label", "Remove"]
    while document.stack.canUndo():
        document.stack.undo()
    assert document.harness == branched
    assert not document.is_modified
    while document.stack.canRedo():
        document.stack.redo()
    assert document.harness == last


def test_change_without_an_effect_is_not_a_step(document: Document, branched: Harness) -> None:
    assert not document.do("Name", lambda harness: change_harness(harness, name=branched.name))
    assert document.stack.count() == 0


def test_refused_change_leaves_everything(document: Document, branched: Harness) -> None:
    with pytest.raises(DataError):
        document.do("Node", lambda harness: add(harness, Node(id="N1")))
    assert document.harness is branched
    assert document.stack.count() == 0


def test_saved_state_is_known_after_undo(document: Document, tmp_path: Path) -> None:
    path = tmp_path / "a.ariwire"
    document.do("Name", lambda harness: change_harness(harness, name="A"))
    document.save(path)
    assert not document.is_modified
    document.do("Name", lambda harness: change_harness(harness, name="B"))
    assert document.is_modified
    document.stack.undo()
    assert not document.is_modified
    document.stack.undo()
    assert document.is_modified, "the file has the later state"
    assert services.open_project(path).name == "A"


def test_deleted_file_makes_the_project_unsaved(document: Document, tmp_path: Path) -> None:
    path = tmp_path / "a.ariwire"
    document.save(path)
    path.unlink()
    assert document.is_changed_on_disk()
    document.keep_own()
    assert document.is_modified
    assert not document.is_news(), "the user knows it"
    assert document.is_changed_on_disk(), "so a new file there is not replaced silently"


def test_project_after_an_unsaved_one_is_clean(document: Document, tmp_path: Path) -> None:
    path = tmp_path / "a.ariwire"
    document.save(path)
    document.replace(document.harness, None, saved=False)  # as after an import
    assert document.is_modified
    document.replace(document.harness, path)
    assert not document.is_modified, "nobody has touched it"
