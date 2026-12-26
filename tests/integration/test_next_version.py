"""Simulates the next version of the public contracts.

A copy of the program gets a new schema, a new library format and a new plugin API by the steps
in docs/file-formats.md. The copy must read the current files, and the current program must
refuse the files of the copy with a clear message.
"""

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from ariwire import services
from ariwire.core.base import DataError
from ariwire.core.parts import ConnectorType, Pin
from ariwire.io.project_file import SCHEMA_VERSION
from ariwire.library.package import FORMAT_VERSION
from ariwire.plugins.api import PLUGIN_API_VERSION

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests/fixtures"
OLD_PROJECTS = [
    *sorted((FIXTURES / "compat").glob("*.ariwire")),
    *sorted((FIXTURES / "projects").glob("*.ariwire")),
]
TODAY = ".".join(map(str, PLUGIN_API_VERSION))
TOMORROW = f"{PLUGIN_API_VERSION[0] + 1}.0"

# The new field is required, so an old file opens only if the migration has run.
STEP = '''"""A node gets a kind."""


def upgrade(data):
    harness = data["harness"]
    nodes = [{**node, "kind": "from an old file"} for node in harness.get("nodes", [])]
    return {**data, "harness": {**harness, "nodes": nodes}}
'''

SAVE_AND_DRAW = """
import sys
from pathlib import Path
from ariwire import services

target = Path(sys.argv[1])
workspace = services.open_workspace()
for name in sys.argv[2:]:
    path = Path(name)
    harness = services.open_project(path)
    new = target / path.parent.name / path.name
    new.parent.mkdir(parents=True, exist_ok=True)
    services.save_project(harness, new)
    assert services.open_project(new) == harness
    services.render_to_file(workspace, harness, new.with_suffix(".svg"))
"""

PLUGIN = """
class Plugin:
    name = "Old"
    requires_api = ">={api},<{next}"

    def register(self, registry):
        raise AssertionError("a plugin for another API must not be called")


plugin = Plugin()
"""


@dataclass(frozen=True)
class NextProgram:
    """The changed copy of the program, run in a separate process."""

    folder: Path
    home: Path

    def run(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        paths = {"PYTHONPATH": str(self.folder), "ARIWIRE_HOME": str(self.home)}
        return subprocess.run(
            (sys.executable, *arguments),
            capture_output=True,
            encoding="utf-8",
            env={**os.environ, **paths, "PYTHONIOENCODING": "utf-8"},
            check=False,
        )


def change(path: Path, old: str, new: str) -> None:
    """Replace a text that must occur exactly once, so that no change is skipped silently."""
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{path.name} has no single {old!r}"
    path.write_text(text.replace(old, new), encoding="utf-8")


@pytest.fixture
def next_program(tmp_path: Path, home: Path) -> NextProgram:
    folder = tmp_path / "next"
    package = folder / "ariwire"
    shutil.copytree(ROOT / "src/ariwire", package, ignore=shutil.ignore_patterns("__pycache__"))
    change(
        package / "io/project_file.py",
        f"SCHEMA_VERSION = {SCHEMA_VERSION}\n",
        f"SCHEMA_VERSION = {SCHEMA_VERSION + 1}\n",
    )
    (package / "io/migrations/next_step.py").write_text(STEP, encoding="utf-8")
    table = "MIGRATIONS: Mapping[int, Migration] = {"
    change(
        package / "io/migrations/__init__.py",
        table,
        "from ariwire.io.migrations.next_step import upgrade\n\n"
        f"{table}{SCHEMA_VERSION}: upgrade, ",
    )
    node = '"""A point of the harness: a connector position or a branch."""\n\n    id: Identifier\n'
    change(package / "core/model.py", node, f"{node}    kind: Identifier\n")
    change(
        package / "library/package.py",
        f"FORMAT_VERSION = {FORMAT_VERSION}\n",
        f"FORMAT_VERSION = {FORMAT_VERSION + 1}\n",
    )
    change(
        package / "plugins/api.py",
        f"PLUGIN_API_VERSION = {PLUGIN_API_VERSION}\n",
        f"PLUGIN_API_VERSION = {(PLUGIN_API_VERSION[0] + 1, 0)}\n",
    )
    for path in (package / "builtin").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        text = re.sub(r'requires_api = ".*"', f'requires_api = ">={TOMORROW}"', text)
        path.write_text(text, encoding="utf-8")
    return NextProgram(folder, home)


@pytest.mark.long
def test_projects_of_today_open_and_projects_of_tomorrow_are_refused(
    next_program: NextProgram, tmp_path: Path, workspace: services.Workspace
) -> None:
    result = tmp_path / "result"
    done = next_program.run("-c", SAVE_AND_DRAW, str(result), *map(str, OLD_PROJECTS))
    assert (done.returncode, done.stderr) == (0, "")
    for old in OLD_PROJECTS:
        new = result / old.parent.name / old.name
        assert '"kind": "from an old file"' in new.read_text(encoding="utf-8")

        today = tmp_path / "today.svg"
        services.render_to_file(workspace, services.open_project(old), today)
        assert new.with_suffix(".svg").read_bytes() == today.read_bytes(), "the drawing is another"

        with pytest.raises(DataError) as error:
            services.open_project(new)
        assert str(error.value) == (
            f"{new.name}: made by a newer AriWire (schema {SCHEMA_VERSION + 1}, "
            f"this version reads up to {SCHEMA_VERSION})"
        )


NEWER = f"library format {FORMAT_VERSION + 1}, this version reads up to {FORMAT_VERSION}"


def make_newer(folder: Path) -> dict[Path, bytes]:
    """Convert a library to the next format version; return the content of its files."""
    old, new = (f"format_version = {FORMAT_VERSION + step}\n" for step in (0, 1))
    change(folder / "library.toml", old, new)
    [part] = (folder / "connectors").iterdir()
    part.write_text(part.read_text(encoding="utf-8") + 'mating: "TEST-MATE"\n', encoding="utf-8")
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_own_types_of_tomorrow_are_not_spoiled(home: Path, workspace: services.Workspace) -> None:
    """Both versions share the user folder, and the older one would drop the new fields."""
    part = ConnectorType(part_number="TEST-OWN", pins=(Pin(number="1"),))
    workspace, _ = services.save_part(workspace, home, part)
    folder = home / "libraries/my-parts"
    before = make_newer(folder)
    for number in ("TEST-OWN", "TEST-ANOTHER"):
        with pytest.raises(DataError, match=NEWER):
            services.save_part(workspace, home, part.model_copy(update={"part_number": number}))
    assert {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()} == before


def test_library_of_tomorrow_is_not_replaced_by_an_import(
    home: Path, workspace: services.Workspace
) -> None:
    source = FIXTURES / "stencils/synthetic-2-shapes.vssx"
    folder = home / "libraries/other"
    part = ConnectorType(part_number="TEST-OWN", pins=(Pin(number="1"),))
    services.save_part(workspace, home, part)
    (home / "libraries/my-parts").rename(folder)
    before = make_newer(folder)
    with pytest.raises(DataError, match=NEWER):
        services.import_library(workspace, home, source, folder, force=True)
    assert {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()} == before


def test_damaged_manifest_can_still_be_replaced(home: Path, workspace: services.Workspace) -> None:
    source = FIXTURES / "stencils/synthetic-2-shapes.vssx"
    folder, _ = services.import_library(workspace, home, source)
    (folder / "library.toml").write_text("id =", encoding="utf-8")
    services.import_library(workspace, home, source, force=True)
    assert services.open_workspace(home).problems == ()


@pytest.mark.long
def test_libraries_and_plugins_of_today(
    next_program: NextProgram, home: Path, workspace: services.Workspace
) -> None:
    part = ConnectorType(part_number="TEST-OWN", pins=(Pin(number="1"),))
    services.save_part(workspace, home, part)
    plugins = home / "plugins"
    info = plugins / "ariwire_old-1.0.dist-info"
    info.mkdir(parents=True)
    text = PLUGIN.format(api=TODAY, next=TOMORROW)
    (plugins / "ariwire_old.py").write_text(text, encoding="utf-8")
    text = "Metadata-Version: 2.1\nName: ariwire_old\nVersion: 1.0\n"
    (info / "METADATA").write_text(text, encoding="utf-8")
    text = "[ariwire.plugins]\nold = ariwire_old:plugin\n"
    (info / "entry_points.txt").write_text(text, encoding="utf-8")

    done = next_program.run("-m", "ariwire.cli", "parts")
    assert done.returncode == 0
    # One line about the plugin, nothing about the libraries.
    assert done.stderr == (
        f"warning: plugin old is skipped: needs plugin API >={TODAY},<{TOMORROW}, "
        f"this AriWire has {TOMORROW}\n"
    )
    assert "TEST-OWN" in done.stdout, "a type that the user made in the window"
    assert len(done.stdout.splitlines()) > 1, "the types of the built-in library"
