"""Checks that the repository contains no real Visio file.

``.gitignore`` alone is not enough, because ``git add -f`` bypasses it. Only the synthetic
stencils of ``tools/make_test_stencil.py`` are allowed. Tests can read real ones from the
folder that the variable ``ARIWIRE_REAL_STENCILS`` names.
"""

import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
VISIO = {".vss", ".vssm", ".vssx", ".vst", ".vstm", ".vstx", ".vsd", ".vsdm", ".vsdx"}
ALLOWED_FOLDER = PurePosixPath("tests/fixtures/stencils")
ALLOWED_PREFIX = "synthetic-"


def foreign(names: list[str]) -> list[str]:
    """Return Visio files that must not be in the repository."""
    visio = [path for path in map(PurePosixPath, names) if path.suffix.lower() in VISIO]
    return [str(path) for path in visio if not _is_synthetic(path)]


def _is_synthetic(path: PurePosixPath) -> bool:
    return path.parent == ALLOWED_FOLDER and path.name.startswith(ALLOWED_PREFIX)


def repository_files(root: Path) -> list[str]:
    """List the files tracked by git, or all files if this is not a git repository."""
    command = ("git", "-c", "core.quotepath=off", "ls-files", "-z")
    try:
        done = subprocess.run(command, cwd=root, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        skipped = {".venv", ".git"}
        found = (path.relative_to(root) for path in root.rglob("*") if path.is_file())
        return [path.as_posix() for path in found if not skipped & set(path.parts)]
    return [name for name in done.stdout.decode("utf-8").split("\0") if name]


def main() -> int:
    """Print every foreign Visio file."""
    found = foreign(repository_files(ROOT))
    for name in found:
        print(f"{name}: real Visio files must stay outside the repository")
    if not found:
        print("no real Visio files")
    return int(bool(found))


if __name__ == "__main__":
    sys.exit(main())
