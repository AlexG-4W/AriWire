"""Runs every check of the project: ``uv run python tools/check.py``.

All steps run even if one fails, so one run shows every problem. CI runs the same file.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON = sys.executable

# The core must be covered by its own tests: running all tests would hide a gap and take twice
# as long, because coverage also traces the libraries for DXF and PDF.
CORE_TESTS = (
    *("assemble", "bom", "bundles", "cells", "compare", "connections", "curves", "cutting"),
    *("diff", "edit"),
    *("electrical", "fixes", "library", "model", "nets", "picture", "pinout", "project_file"),
    *("raster", "safe_yaml", "schematic", "search", "tables", "topology", "units", "validation"),
)

STEPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("format", ("ruff", "format", "--check", ".")),
    ("lint", ("ruff", "check", ".")),
    ("types", ("mypy",)),
    ("layers", ("lint-imports",)),
    ("dependencies", (PYTHON, "tools/check_dependencies.py")),
    ("stencils", (PYTHON, "tools/check_stencils.py")),
    ("snapshots", (PYTHON, "tools/snapshots.py", "--check")),
    ("translations", (PYTHON, "tools/translations.py", "--check")),
    # Each process gets one test at a time, so that no test waits behind a long one.
    (
        "tests",
        (PYTHON, "-m", "pytest", "-q", "-n", "auto", "--maxprocesses=6", "--maxschedchunk=1"),
    ),
    (
        "coverage",
        (
            *(PYTHON, "-m", "pytest", "-q", "--cov=ariwire.core", "--cov-fail-under=90"),
            *(f"tests/unit/test_{name}.py" for name in CORE_TESTS),
        ),
    ),
)


def environment_of(step: str) -> dict[str, str]:
    """Return the environment variables for a step."""
    # Some tools print characters that Windows code pages lack, so they need UTF-8 mode.
    # The program runs without it, and in tests it would hide encoding errors.
    utf8_mode = "0" if step in {"tests", "coverage"} else "1"
    return os.environ | {"QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": utf8_mode}


def main() -> int:
    """Run the steps and print a summary; the exit code is 0 only if all of them passed."""
    search = os.pathsep.join([str(Path(PYTHON).parent), os.environ.get("PATH", "")])
    results = []
    for name, command in STEPS:
        print(f"\n=== {name}: {' '.join((Path(command[0]).stem, *command[1:]))}", flush=True)
        program = shutil.which(command[0], path=search)
        if program is None:
            print(f"{command[0]} is not installed; run: uv sync")
            results.append((name, False))
            continue
        environment = environment_of(name)
        done = subprocess.run((program, *command[1:]), cwd=ROOT, env=environment, check=False)
        results.append((name, done.returncode == 0))
    print(
        "\n" + "\n".join(f"{'ok    ' if passed else 'FAILED'} {name}" for name, passed in results)
    )
    return int(not all(passed for _, passed in results))


if __name__ == "__main__":
    sys.exit(main())
