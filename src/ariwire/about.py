"""Version of the program and the licences of the libraries it contains.

The data is read from the metadata of the installed packages, so it always matches the environment.
The frozen build carries the same metadata.
"""

import platform
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from importlib.metadata import Distribution, PackageNotFoundError, distribution
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

PROJECT = "ariwire"
BUILDER = "pyinstaller"  # its bootloader starts the frozen program
# The package metadata omits the bootloader exception, without which the licence reads as plain GPL.
BUILDER_LICENCE = "GPL-2.0-or-later, with an exception that allows any program around it"
# The Qt packages ship only the text of the commercial licence, which AriWire does not use. The LGPL
# 3 texts (LGPL and GPL) are therefore taken from python-bidi.
COMMERCIAL = "LicenseRef-Qt-Commercial.txt"
LGPL = "LGPL-3.0-only"
LGPL_TEXTS = ("python-bidi", ("COPYING.LESSER", "COPYING"))

QT_NOTE = """\
Qt for Python and Qt are used under LGPL 3. Their files lie apart from the program, in the
folders PySide6 and shiboken6, and you may replace them with your own build of this version.
Source code: https://download.qt.io/official_releases/QtForPython/pyside6/
             https://download.qt.io/official_releases/qt/
Qt contains other open code: https://doc.qt.io/qt-6/licenses-used-in-qt.html
"""
NOTES = {
    "Python": """\
Python contains other open code, among it OpenSSL, libffi, Expat and zlib.
Its licences: https://docs.python.org/3.12/license.html
""",
    "pyside6-essentials": QT_NOTE,
    "shiboken6": QT_NOTE,
    "python-bidi": """\
python-bidi is used under LGPL 3. Its files lie apart from the program, in the folder bidi,
and you may replace them with your own build of this version.
Source code: https://github.com/MeirKriheli/python-bidi
""",
}


@dataclass(frozen=True, slots=True)
class Library:
    """A third-party component of the program."""

    name: str
    version: str
    licence: str
    text: str


def version() -> str:
    """Return the version of AriWire."""
    return distribution(PROJECT).version


def licence_of(package: Distribution) -> str:
    """Return the licence from the package metadata."""
    metadata = package.metadata
    classifiers = [
        item.rsplit(" :: ", 1)[-1]
        for item in metadata.get_all("Classifier") or []
        if item.startswith("License ::")
    ]
    # The free-text field may contain a complete licence, so only its first line is used.
    text = (metadata.get("License") or "").strip().splitlines()[:1]
    expression = metadata.get("License-Expression")
    return expression or "; ".join(classifiers) or "".join(text)


def is_lgpl(licence: str) -> bool:
    """Return True if the licence is LGPL, i.e. users must be able to replace the library."""
    return "LGPL" in licence


def requirements(package: Distribution) -> Iterator[str]:
    """Yield the names of direct dependencies for this platform, without extras."""
    for line in package.requires or []:
        requirement = Requirement(line)
        if requirement.marker is None or requirement.marker.evaluate({"extra": ""}):
            yield canonicalize_name(requirement.name)


def packages() -> dict[str, Distribution | None]:
    """Return AriWire and its runtime dependencies; None marks a package that is missing."""
    found: dict[str, Distribution | None] = {}
    queue = [PROJECT]
    while queue:
        name = queue.pop()
        if name in found:
            continue
        try:
            package = distribution(name)
        except PackageNotFoundError:
            found[name] = None
            continue
        found[name] = package
        queue += requirements(package)
    return dict(sorted(found.items()))


def libraries() -> list[Library]:
    """Return all libraries in the program, Python itself first."""
    python = Library("Python", platform.python_version(), "PSF-2.0", _python_text())
    parts = {name: package for name, package in packages().items() if name != PROJECT}
    # With several alternatives the first one is used; all packages here list the preferred one
    # first.
    found = [
        Library(name, package.version, licence_of(package).split(" OR ")[0], _text(package))
        for name, package in parts.items()
        if package is not None
    ]
    if getattr(sys, "frozen", False):
        builder = distribution(BUILDER)
        found.append(Library(BUILDER, builder.version, BUILDER_LICENCE, _text(builder)))
    return [python, *found]


def report(*, texts: bool = False) -> str:
    """Return the version and one line per library; ``texts`` appends the full licence texts."""
    found = libraries()
    lines = [f"AriWire {version()}, {licence_of(distribution(PROJECT))}"]
    lines += [f"{item.name} {item.version}: {item.licence}" for item in found]
    if texts:
        for item in found:
            title = f"{item.name} {item.version}"
            lines += ["", "", title, "=" * len(title), "", item.text]
    return "\n".join(lines)


def _python_text() -> str:
    # The frozen build places this file at the same path.
    path = Path(sys.base_prefix) / "LICENSE.txt"
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    return f"{NOTES['Python']}\n{text}"


def _text(package: Distribution) -> str:
    names = package.metadata.get_all("License-File") or ["LICENSE"]
    texts = [_read(package, name) for name in names if name != COMMERCIAL]
    if licence_of(package).startswith(LGPL):
        source, files = LGPL_TEXTS
        texts += [_read(distribution(source), name) for name in files]
    note = NOTES.get(canonicalize_name(package.name), "")
    return "\n\n".join(text for text in (note, *texts) if text)


def _read(package: Distribution, name: str) -> str:
    # Metadata version 2.4 and later store licence files in a "licenses" folder.
    return package.read_text(f"licenses/{name}") or package.read_text(name) or ""
