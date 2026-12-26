"""Builds the standalone program, which needs no Python: ``uv run python tools/build.py``.

The result is ``dist/AriWire-<version>-windows-x64.zip``. It is unpacked into another folder and
checked there by ``tools/check_build.py``, which shows the window of the program for a moment.
An archive that fails the check is deleted.
The build takes several minutes, so it is not a part of ``tools/check.py``.
"""

import argparse
import os
import pkgutil
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Iterable, Iterator
from importlib.metadata import distribution, packages_distributions
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path, PurePath, PureWindowsPath
from typing import TYPE_CHECKING

from packaging.utils import canonicalize_name
from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImageWriter

from ariwire import about
from ariwire.app import icons

if TYPE_CHECKING:
    from PyInstaller.utils.win32.versioninfo import VSVersionInfo

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "src/ariwire"
WORK = ROOT / "build/pyinstaller"
ICON = WORK / "ariwire.ico"
DIST = ROOT / "dist"
PROGRAM_FOLDER = DIST / "AriWire"
# Program names and their start scripts.
PROGRAMS = {"ariwire": SOURCE / "cli.py", "ariwire-gui": SOURCE / "app/main.py"}
SITE = Path(str(distribution("pyinstaller").locate_file("")))
STANDARD = Path(os.__file__).parent

# Modules of Python that no plugin needs: tests, the other window toolkit, tools.
UNWANTED = {
    *("antigravity", "ensurepip", "idlelib", "lib2to3", "pydoc_data", "test", "this"),
    *("_tkinter", "tkinter", "turtle", "turtledemo", "venv"),
}
# These files tell where and how the packages were installed on the build computer.
LOCAL_METADATA = {
    *("INSTALLER", "RECORD", "REQUESTED", "direct_url.json", "uv_build.json", "uv_cache.json"),
}
QT = ("pyside6-essentials", "shiboken6")
FOR_COMPILERS = {".a", ".c", ".h", ".lib", ".pxd", ".pxi", ".pyi", ".pyx"}
Entry = tuple[str, str, str]  # name in the program, source file, type code of PyInstaller
BUILDERS = (about.BUILDER, "pyinstaller-hooks-contrib")  # they add small files of their own


# --- what goes into the program --------------------------------------------------------------


def excluded_modules() -> list[str]:
    """Return the modules that must stay out even if a library tries to import them.

    PyInstaller sees everything that is installed here, including the development tools.
    """
    needed = set(about.packages())
    found = {
        module
        for module, names in packages_distributions().items()
        if not needed & {canonicalize_name(name) for name in names}
    }
    return sorted(found | UNWANTED)


def standard_library() -> list[str]:
    """Return all modules of the standard library that a user plugin may import."""
    # sys.stdlib_module_names also covers modules that are built in or outside of ``Lib``.
    names = {name for name in sys.stdlib_module_names if name not in UNWANTED and find_spec(name)}
    names |= set(_modules(STANDARD))
    return sorted(name for name in names if not name.startswith(("_test", "_xx", "xx")))


def library_modules() -> list[str]:
    """Return all modules of the libraries, including those that AriWire does not need.

    A plugin may use them. It cannot bring its own copy, because the one in the program is found
    first, so an incomplete library would be worse than none. Qt is for the window only.
    """
    found: set[str] = set()
    for name in about.packages():
        if name in {about.PROJECT, *QT}:
            continue
        for top in {file.parts[0] for file in distribution(name).files or []}:
            path = SITE / top
            if path.suffix in {".py", ".pyd"}:
                found.add(top.partition(".")[0])
            elif path.is_dir() and top.isidentifier() and top != "__pycache__":
                found |= {top, *_modules(path, f"{top}.")}
    return sorted(found)


def _modules(folder: Path, prefix: str = "") -> Iterator[str]:
    for module in pkgutil.iter_modules([str(folder)], prefix):
        name = module.name.removeprefix(prefix)
        if name in UNWANTED or name in {"__main__", "conftest", "tests"}:
            continue
        yield module.name
        if module.ispkg:
            yield from _modules(folder / name, f"{module.name}.")


def metadata_files() -> list[tuple[str, str]]:
    """Return the metadata files of all packages and their target folders."""
    found = [(str(Path(sys.base_prefix) / "LICENSE.txt"), ".")]
    for name in (*about.packages(), about.BUILDER):
        package = distribution(name)
        for file in package.files or []:
            if file.parts[0].endswith(".dist-info") and file.name not in LOCAL_METADATA:
                found.append((str(package.locate_file(file)), str(PurePath(file).parent)))
    return found


def apart(entries: Iterable[Entry]) -> tuple[list[Entry], list[Entry]]:
    """Separate the modules of LGPL libraries from those that go into the ``.exe``.

    They stay separate files, so that a user can replace them.
    """
    loose = {
        file.parts[0]
        for library in about.libraries()
        if about.is_lgpl(library.licence)
        for file in distribution(library.name).files or []
    }
    packed, files = [], []
    for name, source, kind in entries:
        if name.partition(".")[0] in loose and Path(source).is_relative_to(SITE):
            files.append((str(Path(source).relative_to(SITE)), source, "DATA"))
        else:
            packed.append((name, source, kind))
    return packed, files


def is_wanted(name: str) -> bool:
    """Tell whether a collected file is needed; ``name`` is its path in the program."""
    path = PureWindowsPath(name)
    if path.name == "opengl32sw.dll":  # software renderer for 3D, 20 MB
        return False
    if path.parts[:2] == ("PySide6", "translations"):
        return path.name == "qtbase_ru.qm"
    return path.suffix not in FOR_COMPILERS


def foreign(entries: Iterable[Entry]) -> list[str]:
    """Return collected files that belong neither to Python nor to a package of the program.

    Such a file has no known licence. It depends on what else is installed on the build computer,
    so the next build could be different.
    """
    allowed: set[str] = set()
    for name in (*about.packages(), *BUILDERS):
        allowed |= {file.parts[0] for file in distribution(name).files or []}
    # Paths are not resolved, because Windows then returns the same folder in several forms.
    own = (SOURCE, WORK, Path(sys.base_prefix), Path(os.path.realpath(sys.base_prefix)))
    found = []
    for _, source, _ in entries:
        if source in {"", "-"}:  # a namespace package has no file
            continue
        path = Path(source)
        if path.is_relative_to(SITE):
            is_known = path.relative_to(SITE).parts[0] in allowed
        else:
            is_known = any(path.is_relative_to(folder) for folder in own)
        if not is_known:
            found.append(source)
    return found


def write_icon(path: Path) -> None:
    """Write the program icon as an ``.ico`` file."""
    pictures = []
    for size in icons.PROGRAM_SIZES:
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        QImageWriter(buffer, b"PNG").write(icons.program_image(size))
        pictures.append(Image.open(BytesIO(buffer.data().data())))
    sizes = [picture.size for picture in pictures]
    pictures[-1].save(path, sizes=sizes, append_images=pictures[:-1])


def version_info(program: str, version: str) -> "VSVersionInfo":
    """Return the version resource, which Windows shows in the file properties."""
    from PyInstaller.utils.win32 import versioninfo  # noqa: PLC0415 (only for a build)

    numbers = (*map(int, version.split(".")[:3]), 0)
    right = next(
        line
        for line in (ROOT / "LICENSE").read_text(encoding="utf-8").splitlines()
        if line.startswith("Copyright")
    )
    texts = {
        "ProductName": "AriWire",
        "FileDescription": "AriWire" if program == "ariwire-gui" else "AriWire, command line",
        "OriginalFilename": f"{program}.exe",
        "ProductVersion": version,
        "FileVersion": version,
        "LegalCopyright": right,
    }
    english = 0x0409
    unicode = 1200
    table = versioninfo.StringTable(
        f"{english:04X}{unicode:04X}",
        [versioninfo.StringStruct(name, text) for name, text in texts.items()],
    )
    language = versioninfo.VarStruct("Translation", [english, unicode])
    return versioninfo.VSVersionInfo(
        ffi=versioninfo.FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[versioninfo.StringFileInfo([table]), versioninfo.VarFileInfo([language])],
    )


# --- the steps ---------------------------------------------------------------------------------


def run_pyinstaller() -> None:
    """Build the folder with the programs."""
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    write_icon(ICON)
    windows = Path(os.environ["SYSTEMROOT"])
    # With the usual PATH, PyInstaller collects system libraries from any program on it.
    environment = os.environ | {"PATH": f"{windows / 'System32'};{windows}"}
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN"]
    command += ["--distpath", str(DIST), "--workpath", str(WORK), str(ROOT / "tools/ariwire.spec")]
    subprocess.run(command, check=True, cwd=ROOT, env=environment)


def remove_old() -> None:
    """Remove the previous build; a running program is left untouched."""
    if not PROGRAM_FOLDER.exists():
        return
    old = PROGRAM_FOLDER.with_name(f"{PROGRAM_FOLDER.name}-old")
    shutil.rmtree(old, ignore_errors=True)
    try:
        PROGRAM_FOLDER.rename(old)  # fails as a whole if one file is in use
    except OSError as exc:
        raise SystemExit(f"close AriWire that runs from {PROGRAM_FOLDER}: {exc}") from exc
    shutil.rmtree(old)


def add_texts() -> None:
    """Write the licences beside the program, so that they can be read without starting it."""
    shutil.copy(ROOT / "LICENSE", PROGRAM_FOLDER / "LICENSE.txt")
    program = PROGRAM_FOLDER / "ariwire.exe"
    done = subprocess.run([program, "about", "--texts"], check=True, capture_output=True)
    (PROGRAM_FOLDER / "LICENSES-OF-LIBRARIES.txt").write_bytes(done.stdout)


def make_zip(folder: Path, archive: Path) -> None:
    """Pack a folder, which becomes the only top-level entry of the archive."""
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as packed:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                packed.write(path, path.relative_to(folder.parent).as_posix())


def main() -> int:
    """Build, pack, unpack into another folder and check."""
    from tools import check_build  # noqa: PLC0415 (also a separate program)

    argparse.ArgumentParser(description=__doc__).parse_args()
    archive = DIST / f"AriWire-{about.version()}-windows-x64.zip"
    draft = archive.with_suffix(".unchecked")
    archive.unlink(missing_ok=True)
    remove_old()
    run_pyinstaller()
    add_texts()
    try:
        make_zip(PROGRAM_FOLDER, draft)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
            # The path has Cyrillic letters, spaces and brackets, as a folder of a user may have.
            folder = Path(name) / "Мои программы (проба)"
            with zipfile.ZipFile(draft) as packed:
                packed.extractall(folder)
            problems = check_build.check(folder / PROGRAM_FOLDER.name)
        if problems:
            check_build.tell(problems)
            return 1
        draft.replace(archive)
    finally:  # also after a failed or interrupted check
        draft.unlink(missing_ok=True)
    print(f"{archive.relative_to(ROOT).as_posix()}: {archive.stat().st_size / 1e6:.0f} MB, checked")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.exit(main())
