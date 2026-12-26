"""Names, permissions and locks of files as they occur on Windows."""

import os
import stat
import sys
from pathlib import Path

import pytest

from ariwire import cli
from ariwire.core.model import Harness
from ariwire.io import project_file

NAMES = ("with spaces", "Жгут № 1", "רתמה 12", "a%41 & (b) 'c'", "x.y")


@pytest.mark.parametrize("name", NAMES)
def test_any_name_works_everywhere(tmp_path: Path, minimal: Harness, name: str) -> None:
    folder = tmp_path / name
    folder.mkdir()
    project = folder / f"{name}.ariwire"
    project_file.save(minimal, project)
    assert cli.main(["validate", str(project)]) == 0
    assert cli.main(["render", str(project)]) == 0
    assert sorted(path.name for path in folder.iterdir()) == [f"{name}.ariwire", f"{name}.svg"]


def test_long_path(tmp_path: Path, minimal: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / ("a" * 100) / ("b" * 100)
    try:
        folder.mkdir(parents=True)
        project = folder / ("c" * 60 + ".ariwire")
        project_file.save(minimal, project)
    except OSError:
        pytest.skip("long paths are turned off in this Windows")
    assert len(str(project)) > 260
    assert cli.main(["render", str(project)]) == 0
    assert project.with_suffix(".svg").is_file()
    assert capsys.readouterr().err == ""


@pytest.fixture
def results(tmp_path: Path, minimal: Harness) -> list[Path]:
    """A project and its drawing; neither may change."""
    project = tmp_path / "a.ariwire"
    project_file.save(minimal, project)
    drawing = tmp_path / "a.svg"
    drawing.write_text("old", encoding="utf-8")
    return [project, drawing]


def files(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir() if path.is_file())


@pytest.mark.skipif(sys.platform != "win32", reason="other systems replace read-only files")
def test_read_only_result_is_not_replaced(
    results: list[Path], capsys: pytest.CaptureFixture[str]
) -> None:
    project, drawing = results
    for path in results:
        path.chmod(stat.S_IREAD)
    assert cli.main(["validate", str(project)]) == 0
    assert cli.main(["render", str(project)]) == 1
    assert "error: " in capsys.readouterr().err
    assert drawing.read_text(encoding="utf-8") == "old"
    assert files(drawing.parent) == ["a.ariwire", "a.svg"]


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows locks open files")
def test_busy_result_is_not_replaced(
    results: list[Path], capsys: pytest.CaptureFixture[str]
) -> None:
    project, drawing = results
    with drawing.open(encoding="utf-8"):
        assert cli.main(["render", str(project)]) == 1
    assert "error: " in capsys.readouterr().err
    assert drawing.read_text(encoding="utf-8") == "old"
    assert files(drawing.parent) == ["a.ariwire", "a.svg"]


def test_relative_paths(
    results: list[Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(results[0].parent)
    assert cli.main(["render", "a.ariwire", "-o", "b.svg"]) == 0
    assert capsys.readouterr().out == "b.svg" + os.linesep.replace("\r\n", "\n")
    assert Path("b.svg").is_file()
