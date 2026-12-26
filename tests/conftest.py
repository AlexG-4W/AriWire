"""Shared fixtures."""

import os
from pathlib import Path

import pytest
from hypothesis import settings

from ariwire import services
from ariwire.core.model import Harness
from ariwire.io import project_file

# Must be set before Qt starts, so that tests never open real windows.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# The short profile is the default; tools/fuzz.py selects the long one.
settings.register_profile("short", max_examples=60, deadline=None, derandomize=True)
settings.register_profile("long", max_examples=3000, deadline=None)
settings.load_profile("short")

FIXTURES = Path(__file__).parent / "fixtures"
REAL_STENCILS = "ARIWIRE_REAL_STENCILS"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Run the long tests first; skip those on real stencils if no folder is given."""
    items.sort(key=lambda item: item.get_closest_marker("long") is None)
    if os.environ.get(REAL_STENCILS):
        return
    for item in items:
        if item.get_closest_marker("real_data"):
            item.add_marker(pytest.mark.skip(reason=f"{REAL_STENCILS} is not set"))


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty user folder, so that installed libraries and plugins do not affect the tests."""
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("ARIWIRE_HOME", str(folder))
    return folder


@pytest.fixture
def workspace(home: Path) -> services.Workspace:
    """Built-in plugins and libraries only."""
    return services.open_workspace(home)


@pytest.fixture
def minimal() -> Harness:
    """Two connectors and one cable."""
    return project_file.load(FIXTURES / "projects/minimal.ariwire")


@pytest.fixture
def shielded() -> Harness:
    """A shield, free ends and a core without a cross-section."""
    return project_file.load(FIXTURES / "projects/shielded.ariwire")


@pytest.fixture
def branched() -> Harness:
    """A branch, a splice, crossed wires and a loop on one connector."""
    return project_file.load(FIXTURES / "projects/branched.ariwire")
