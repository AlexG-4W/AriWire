"""Projects in older schema versions must keep opening. These files never change."""

from pathlib import Path

import pytest

from ariwire import services

FOLDER = Path(__file__).parents[1] / "fixtures/compat"


@pytest.mark.parametrize("name", ["minimal", "branched"])
def test_old_project_opens_and_is_drawn(name: str, workspace: services.Workspace) -> None:
    harness = services.open_project(FOLDER / f"{name}.ariwire")
    assert services.check(workspace, harness) == []
    drawing = services.draw(workspace, harness)
    assert len(drawing.shapes) > 10
