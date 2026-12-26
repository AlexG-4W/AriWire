"""Checks runtime dependencies: licences compatible with MIT, and an ADR for every direct one.

Development tools are not checked, because they are not distributed with the program.
"""

import re
import sys
from importlib.metadata import distribution
from pathlib import Path

from ariwire.about import PROJECT, licence_of, packages, requirements

ROOT = Path(__file__).resolve().parent.parent

ALLOWED = re.compile(r"\b(MIT|BSD|Apache|ISC|PSF|Python Software|MPL|Mozilla|LGPL|Lesser)", re.I)
FORBIDDEN = re.compile(r"\bA?GPL|AFFERO|\bGNU General Public", re.I)


def is_allowed(licence: str) -> bool:
    """Tell whether a licence is allowed; one allowed option of an SPDX ``A OR B`` is enough."""
    return any(
        ALLOWED.search(option) and not FORBIDDEN.search(option) for option in licence.split(" OR ")
    )


def main() -> int:
    """Print every problem."""
    adr_text = "\n".join(
        path.read_text(encoding="utf-8").lower() for path in (ROOT / "docs/adr").glob("*.md")
    )
    problems = [
        f"{name}: no ADR in docs/adr/ mentions `{name}`"
        for name in sorted(set(requirements(distribution(PROJECT))))
        if f"`{name}`" not in adr_text
    ]
    found = {name: package for name, package in packages().items() if name != PROJECT}
    for name, package in found.items():
        if package is None:
            problems.append(f"{name}: not installed; run: uv sync")
        elif not is_allowed(licence := licence_of(package)):
            problems.append(f"{name}: licence {licence or 'unknown'!r} does not fit an MIT program")
    print("\n".join(problems) or f"{len(found)} runtime packages are fine")
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
