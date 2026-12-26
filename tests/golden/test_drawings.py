"""The drawing of every fixture project must match its approved SVG file.

After an intended change: ``uv run python tools/update_golden.py``.
"""

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from ariwire import services

TESTS = Path(__file__).parents[1]
EXPECTED = TESTS / "golden/expected"
PROJECTS = sorted((TESTS / "fixtures/projects").glob("*.ariwire"))


def shapes(path: Path) -> list[tuple[str, dict[str, str], str]]:
    """Return the elements of an SVG file regardless of attribute order and whitespace."""
    root = ET.parse(path).getroot()  # noqa: S314 (project files)
    return [
        (item.tag, dict(sorted(item.attrib.items())), (item.text or "").strip())
        for item in root.iter()
    ]


@pytest.mark.parametrize("project", PROJECTS, ids=lambda path: path.stem)
def test_svg(project: Path, tmp_path: Path, workspace: services.Workspace) -> None:
    result = tmp_path / f"{project.stem}.svg"
    services.render_to_file(workspace, services.open_project(project), result)
    assert shapes(result) == shapes(EXPECTED / result.name)


def test_no_extra_golden_files() -> None:
    assert {path.stem for path in EXPECTED.iterdir()} == {path.stem for path in PROJECTS}
