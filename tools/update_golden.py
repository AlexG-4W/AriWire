"""Redraws the golden drawings. Run it only after an intended change of the look of drawings.

Previous versions go to ``build/golden-before/`` for comparison.
"""

import sys
from pathlib import Path

from ariwire import services

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = ROOT / "tests/fixtures/projects"
EXPECTED = ROOT / "tests/golden/expected"
BEFORE = ROOT / "build/golden-before"
# DXF needs no golden files: tests/unit/test_dxf.py compares every shape with the Drawing.
SUFFIXES = (".svg",)


def main() -> int:
    """Write every golden drawing that has changed."""
    # This folder does not exist: golden drawings must not depend on user plugins.
    workspace = services.open_workspace(ROOT / "build/no-user-folder")
    EXPECTED.mkdir(parents=True, exist_ok=True)
    BEFORE.mkdir(parents=True, exist_ok=True)
    for project in sorted(PROJECTS.glob("*.ariwire")):
        for suffix in SUFFIXES:
            target = EXPECTED / f"{project.stem}{suffix}"
            before = target.read_bytes() if target.exists() else b""
            services.render_to_file(workspace, services.open_project(project), target)
            if target.read_bytes() != before:
                (BEFORE / target.name).write_bytes(before)
                print(f"changed: {target.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
