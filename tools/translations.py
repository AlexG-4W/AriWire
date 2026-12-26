"""Updates the translation of the window: ``uv run python tools/translations.py [--check]``.

Without options it copies new texts from the code into the ``.ts`` file and compiles the ``.qm``
file from it. Translate the texts in the ``.ts`` file with any editor or ``pyside6-linguist``.
``--check`` changes nothing and fails if a file is out of date or a text has no translation.
"""

import argparse
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "src/ariwire/app"
SOURCE = APP / "translations/ariwire_ru.ts"
BUILT = SOURCE.with_suffix(".qm")
SCRIPTS = Path(sys.executable).parent


def run(name: str, *arguments: str) -> None:
    """Run a Qt tool."""
    subprocess.run((str(SCRIPTS / name), *arguments), check=True, capture_output=True, cwd=ROOT)


def update(path: Path) -> None:
    """Copy the texts of the window from the code into the ``.ts`` file."""
    names = [str(item.relative_to(ROOT)) for item in sorted(APP.glob("*.py"))]
    run("pyside6-lupdate", *names, "-ts", str(path), "-no-obsolete", "-locations", "none")
    # lupdate writes CRLF on Windows, but the files in the repository have LF.
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))


def build(source: Path, target: Path) -> None:
    """Compile the translation into the file that the program loads."""
    run("pyside6-lrelease", str(source), "-qm", str(target))


def untranslated(path: Path) -> list[str]:
    """Return the texts without a translation, with their context."""
    found = []
    for context in ET.parse(path).getroot().iter("context"):  # noqa: S314 (project file)
        for message in context.iter("message"):
            translation = message.find("translation")
            is_done = translation is not None and translation.get("type") is None
            if not is_done or not (translation is not None and translation.text):
                found.append(f"{context.findtext('name')}: {message.findtext('source')}")
    return found


def main() -> int:
    """Update or check the files."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="change nothing, only compare")
    arguments = parser.parse_args()
    if not arguments.check:
        SOURCE.parent.mkdir(exist_ok=True)
        update(SOURCE)
        build(SOURCE, BUILT)
        missing = untranslated(SOURCE)
        print("\n".join(missing) or "everything is translated")
        return 0
    problems = [f"no translation: {text}" for text in untranslated(SOURCE)]
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / SOURCE.name
        shutil.copy(SOURCE, copy)
        update(copy)
        if copy.read_bytes() != SOURCE.read_bytes():
            problems.append(f"{SOURCE.name} is older than the code")
        built = Path(folder) / BUILT.name
        build(SOURCE, built)
        if not BUILT.is_file() or built.read_bytes() != BUILT.read_bytes():
            problems.append(f"{BUILT.name} is older than {SOURCE.name}")
    if problems:
        print("\n".join(problems))
        print("run: uv run python tools/translations.py")
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
