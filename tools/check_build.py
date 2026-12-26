"""Checks the program built by ``tools/build.py``: ``uv run python tools/check_build.py``.

The built program must give the same results as the source code, also on a computer that has
neither Python nor the libraries of Visual C++. The window is opened for a moment.
"""

import argparse
import ctypes
import io
import marshal
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import defaultdict
from collections.abc import Iterator, Sequence
from ctypes import wintypes
from dataclasses import dataclass
from importlib.metadata import distribution
from pathlib import Path

import pefile
from PyInstaller.archive.readers import ArchiveReadError, CArchiveReader

from ariwire import about

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests/fixtures"
GOLDEN = ROOT / "tests/golden/expected"
LICENCES = "LICENSES-OF-LIBRARIES.txt"  # beside the program
INPUTS = ("projects", "photos", "wireviz", "stencils")
SYSTEM = Path(os.environ.get("SYSTEMROOT", "C:/Windows")) / "System32"
# Not a part of Windows 11, although other programs have installed them on most computers.
VISUAL_C = re.compile(r"(msvcp|vcruntime|vcomp|vccorlib|vcamp|concrt|mfc)\d")
PARTNERS = {"PySide6": "shiboken6"}  # packages that load libraries from another package
# Files of the packages that must be present although nothing fails without them: window style,
# image formats, texts of the Qt buttons, and libraries that a user may replace.
PARTS = (
    "PySide6/plugins/platforms/qwindows.dll",
    "PySide6/plugins/styles/qmodernwindowsstyle.dll",
    "PySide6/plugins/iconengines/qsvgicon.dll",
    "PySide6/plugins/imageformats/qico.dll",
    "PySide6/plugins/imageformats/qjpeg.dll",
    "PySide6/plugins/imageformats/qsvg.dll",
    "PySide6/translations/qtbase_ru.qm",
    "PySide6/__init__.py",
    "shiboken6/__init__.py",
    "bidi/__init__.py",
    "bidi/algorithm.py",
)
WINDOW, CONSOLE = 2, 3  # Subsystem in the PE header
API_SETS = ("api-ms-win-", "ext-ms-")  # virtual libraries of Windows without files
LONGEST_START = 60  # seconds; the first start is slow because of the virus scan
LONGEST_COMMAND = 120
CLOSE = 0x0010  # WM_CLOSE, as sent by the close button

COMMANDS: tuple[tuple[str, ...], ...] = (
    ("plugins",),
    ("parts",),
    ("validate", "branched.ariwire"),
    ("render", "branched.ariwire", "-o", "branched.svg"),
    ("render", "minimal.ariwire", "-o", "minimal.svg"),
    ("render", "shielded.ariwire", "--view", "topology", "-o", "topology.svg"),
    ("render", "pictured.ariwire", "--style", "sheet", "--look", "2", "-o", "sheet.pdf"),
    ("render", "photo.ariwire", "-o", "photo.svg"),
    ("render", "photo.ariwire", "-o", "photo.pdf"),
    ("render", "branched.ariwire", "--language", "ru", "--pinout-table", "-o", "tables.dxf"),
    ("export", "bom-excel", "branched.ariwire", "-o", "bom.xlsx"),
    ("export", "bom-csv", "branched.ariwire", "-o", "bom.csv"),
    ("export", "cut-list-excel", "branched.ariwire", "-o", "cut.xlsx"),
    ("export", "cut-list-csv", "branched.ariwire", "-o", "cut.csv"),
    ("export", "labels-excel", "branched.ariwire", "-o", "labels.xlsx"),
    ("export", "labels-csv", "branched.ariwire", "-o", "labels.csv"),
    ("export", "continuity-excel", "branched.ariwire", "-o", "continuity.xlsx"),
    ("export", "continuity-csv", "branched.ariwire", "-o", "continuity.csv"),
    ("export", "probe", "branched.ariwire", "-o", "probe.txt"),
    ("import", "two-connectors.yml", "-o", "two.ariwire"),
    ("import-library", "synthetic-geometry.vssx", "-o", "plugs"),
    ("import-library", "synthetic-photos.vssx", "-o", "photos"),
    ("inspect-stencil", "synthetic-geometry.vssx"),
    ("diff", "minimal.ariwire", "branched.ariwire"),
)

# A user plugin. AriWire itself needs neither sqlite3 nor statistics, only a part of Pillow
# and no second process.
PLUGIN = """\
import math
import sqlite3
import statistics
from concurrent.futures import ProcessPoolExecutor

from PIL import Image, ImageDraw

from ariwire.core import nets


class Probe:
    id = "probe"
    title = "Probe"
    suffixes = (".txt",)

    def export(self, harness, path):
        with sqlite3.connect(":memory:") as base:
            (one,) = base.execute("select 1").fetchone()
        mean = statistics.mean([one, len(harness.connections)])
        with ProcessPoolExecutor(1) as pool:
            root = pool.submit(math.sqrt, 16).result(60)
        picture = Image.new("1", (4, 4))
        ImageDraw.Draw(picture).line((0, 0, 3, 3), fill=1)
        points = picture.tobytes().hex()
        text = f"{harness.name}: {mean} {root} {points} {nets.__name__}"
        path.write_text(text, encoding="utf-8")


class Plugin:
    name = "Probe"
    requires_api = ">=0.1,<0.2"

    def register(self, registry):
        registry.add_exporter(Probe())


plugin = Plugin()
"""


@dataclass(frozen=True, slots=True)
class Program:
    """A way to start AriWire, built or from the source code."""

    command: tuple[str, ...]

    def run(self, arguments: Sequence[str], folder: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            (*self.command, *arguments),
            cwd=folder,
            env=environment(folder / "home"),
            capture_output=True,
            encoding="utf-8",
            timeout=LONGEST_COMMAND,
            check=False,
        )


FROM_SOURCE = Program((sys.executable, "-m", "ariwire.cli"))


def environment(home: Path) -> dict[str, str]:
    """Return environment variables with only Windows and an empty user profile."""
    user = home.parent / "user"
    user.mkdir(exist_ok=True)
    names = ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP")
    present = {name: os.environ[name] for name in names if name in os.environ}
    folders = dict.fromkeys(("USERPROFILE", "APPDATA", "LOCALAPPDATA"), str(user))
    return present | folders | {"PATH": str(SYSTEM), "ARIWIRE_HOME": str(home)}


def check(folder: Path) -> list[str]:
    """Return everything that is wrong with the program in ``folder``."""
    program = Program((str(folder / "ariwire.exe"),))
    window = Program((str(folder / "ariwire-gui.exe"),))
    problems = [
        *missing_libraries(folder),
        *missing_data(folder),
        *private_paths(folder),
        *wrong_properties(folder),
    ]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        work = Path(name)
        problems += wrong_licences(program, work)
        problems += compare(program, FROM_SOURCE, work, COMMANDS)
        problems += open_window(window, FIXTURES / "projects", work / "home")
    return problems


# --- the command line ----------------------------------------------------------------------


def prepare(folder: Path) -> None:
    """Put the test projects into a folder, and a plugin and a library into its ``home``."""
    folder.mkdir()
    for name in INPUTS:
        shutil.copytree(FIXTURES / name, folder, dirs_exist_ok=True)
    shutil.copytree(FIXTURES / "libraries/pictured", folder / "home/libraries/pictured")
    plugins = folder / "home/plugins"
    info = plugins / "ariwire_probe-1.0.dist-info"
    info.mkdir(parents=True)
    (plugins / "ariwire_probe.py").write_text(PLUGIN, encoding="utf-8")
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: ariwire-probe\nVersion: 1.0\n", encoding="utf-8"
    )
    (info / "entry_points.txt").write_text(
        "[ariwire.plugins]\nprobe = ariwire_probe:plugin\n", encoding="utf-8"
    )


def compare(
    program: Program, reference: Program, folder: Path, commands: Sequence[tuple[str, ...]]
) -> list[str]:
    """Run commands with two programs; their output and files must be the same."""
    built, source = folder / "built", folder / "source"
    problems = []
    printed: dict[Path, list[str]] = {}
    for work, runner in ((built, program), (source, reference)):
        prepare(work)
        printed[work] = []
        for command in commands:
            done = runner.run(command, work)
            printed[work].append((done.stdout + done.stderr).replace(str(work), "."))
            if done.returncode:
                line = " ".join(command)
                problems.append(f"{work.name}: {line} fails: {done.stderr or done.stdout}")
    for command, one, other in zip(commands, printed[built], printed[source], strict=True):
        if one != other:
            problems.append(f"{' '.join(command)} prints something else: {one}")
    files = [_contents(built), _contents(source)]
    problems += [
        f"{name} differs from the one that the source code writes"
        for name in sorted(files[0].keys() | files[1].keys())
        if files[0].get(name) != files[1].get(name)
    ]
    for drawing in sorted(GOLDEN.glob("*.svg")):
        found = built / drawing.name
        golden = drawing.read_text(encoding="utf-8")
        if found.is_file() and found.read_text(encoding="utf-8") != golden:
            problems.append(f"{drawing.name} differs from the golden drawing")
    return problems


def _contents(folder: Path) -> dict[str, object]:
    """Return all files by name, without those that Python or Windows creates."""
    found: dict[str, object] = {}
    for path in folder.rglob("*"):
        name = path.relative_to(folder)
        if not path.is_file() or name.parts[0] == "user" or "__pycache__" in name.parts:
            continue
        found[name.as_posix()] = _comparable(path)
    return found


def _comparable(path: Path) -> object:
    """Return the content of a file without the parts that differ in every run."""
    if path.suffix == ".xlsx":
        return _parts(path)
    if path.suffix == ".dxf":  # ezdxf writes its class list in random order
        return sorted(path.read_bytes().splitlines())
    return path.read_bytes()


def _parts(path: Path) -> dict[str, bytes]:
    """Return the parts of an Excel file without ``core.xml``, which has the time of writing."""
    with zipfile.ZipFile(path) as opened:
        return {name: opened.read(name) for name in opened.namelist() if "core.xml" not in name}


def wrong_licences(program: Program, folder: Path) -> list[str]:
    """Return the libraries whose licence the program does not show."""
    return _without_licence(program.run(("about", "--texts"), folder).stdout)


def _without_licence(shown: str) -> list[str]:
    lines = "\n".join(shown.splitlines())
    return [
        f"the licence of {library.name} is not in the program"
        for library in about.libraries()
        if f"{library.name} {library.version}: {library.licence}\n" not in lines
        or "\n".join(library.text.splitlines()) not in lines
    ]


# --- the window ----------------------------------------------------------------------------


def open_window(program: Program, folder: Path, home: Path) -> list[str]:
    """Open a project in a real window, close it and return the problems."""
    home.mkdir(exist_ok=True)
    command = (*program.command, "branched.ariwire")
    process = subprocess.Popen(command, cwd=folder, env=environment(home))
    title = "branched.ariwire — AriWire"
    end = time.monotonic() + LONGEST_START
    seen: dict[str, int] = {}
    try:
        while title not in seen:
            if process.poll() is not None:
                return [f"the window has closed at once, exit code {process.returncode}"]
            if time.monotonic() > end:
                return [f"the window has not opened the project; there is only {sorted(seen)}"]
            time.sleep(0.2)
            seen = dict(windows_of(process.pid))
        ctypes.WinDLL("user32").PostMessageW(wintypes.HWND(seen[title]), CLOSE, 0, 0)
        code = process.wait(LONGEST_START)
    except subprocess.TimeoutExpired:
        return ["the window does not close"]
    finally:
        process.kill()
    problems = [f"the window has closed with the exit code {code}"] if code else []
    for log in sorted((home / "logs").glob("*.log")):
        if text := log.read_text(encoding="utf-8").strip():
            problems.append(f"{log.name}: {text}")
    return problems


def windows_of(process: int) -> Iterator[tuple[str, int]]:
    """Yield the titles and handles of the visible windows of a process."""
    user = ctypes.WinDLL("user32")
    found: list[int] = []

    def add(window: int, _: int) -> bool:
        found.append(window)
        return True

    kind = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows(kind(add), 0)
    for window in found:
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(owner))
        if owner.value == process and user.IsWindowVisible(wintypes.HWND(window)):
            text = ctypes.create_unicode_buffer(300)
            user.GetWindowTextW(wintypes.HWND(window), text, len(text))
            yield text.value, window


# --- the files -----------------------------------------------------------------------------


def missing_libraries(folder: Path) -> list[str]:
    """Return the libraries that the program needs and a new computer lacks.

    Windows searches beside the file, in ``_internal`` and in the folders of the same package.
    A copy in the folder of another package is not found.
    """
    files = [path for path in folder.rglob("*") if path.suffix.lower() in {".dll", ".pyd", ".exe"}]
    present: dict[str, set[str]] = defaultdict(set)
    for path in files:
        present[_package(path.relative_to(folder))].add(path.name.lower())
    windows = {path.name.lower() for path in SYSTEM.glob("*.dll")}
    windows |= {path.name.lower() for path in SYSTEM.glob("*.drv")}
    problems = []
    for path in sorted(files):
        with pefile.PE(path, fast_load=True) as image:
            image.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
            needed = [item.dll.decode().lower() for item in _imports(image)]
        package = _package(path.relative_to(folder))
        near = present[""] | present[package] | present[PARTNERS.get(package, "")]
        problems += [
            f"{path.relative_to(folder)} needs {name}"
            for name in needed
            if name not in near
            and not name.startswith(API_SETS)
            and (name not in windows or VISUAL_C.match(name))
        ]
    return problems


def _package(path: Path) -> str:
    """Return the package of a file: ``numpy`` for ``_internal/numpy.libs/a.dll``."""
    parts = path.parts[path.parts[0] == "_internal" :]
    return parts[0].partition(".")[0] if len(parts) > 1 else ""


def missing_data(folder: Path) -> list[str]:
    """Return the files beside the code, such as translations, that are missing or different."""
    source = ROOT / "src/ariwire"
    wanted = {
        folder / "_internal/ariwire" / path.relative_to(source): path.read_bytes()
        for path in sorted(source.rglob("*"))
        if path.is_file() and path.suffix != ".py" and "__pycache__" not in path.parts
    }
    site = Path(str(distribution("pyside6-essentials").locate_file("")))
    wanted |= {folder / "_internal" / name: (site / name).read_bytes() for name in PARTS}
    wanted[folder / "LICENSE.txt"] = (ROOT / "LICENSE").read_bytes()
    problems = [
        f"{path.relative_to(folder).as_posix()} is missing or different"
        for path, content in wanted.items()
        if not path.is_file() or path.read_bytes() != content
    ]
    texts = folder / LICENCES
    shown = texts.read_text(encoding="utf-8") if texts.is_file() else ""
    return problems + [f"{LICENCES}: {text}" for text in _without_licence(shown)[:1]]


def _imports(image: pefile.PE) -> list[pefile.ImportDescData]:
    return getattr(image, "DIRECTORY_ENTRY_IMPORT", [])


def private_paths(folder: Path) -> list[str]:
    """Return the files that reveal where or by whom they were built.

    DLL and PYD files are not searched: they come unchanged from the packages, and those of
    Python contain the paths of the computer where Python itself was built.
    """
    signs = set()
    for path in (ROOT, Path.home(), Path(sys.base_prefix)):
        text = str(path)
        for form in (text, text.replace("\\", "/"), text.replace("\\", "\\\\")):
            # bytes.lower() changes only ASCII letters, here and in the searched files.
            signs |= {re.escape(form.encode(code).lower()) for code in ("utf-8", "utf-16-le")}
    # The folder of a user "Admin" must not match that of "Administrator".
    pattern = re.compile(rb"(?:" + rb"|".join(sorted(signs)) + rb")(?![a-z0-9_-])")
    problems = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix.lower() in {".dll", ".pyd"}:
            continue
        if any(pattern.search(piece.lower()) for piece in (path.read_bytes(), *_modules(path))):
            problems.append(f"{path.relative_to(folder)} has the path of this computer")
    return problems


def _modules(path: Path) -> Iterator[bytes]:
    """Yield the Python modules that are packed into a program."""
    if path.suffix != ".exe":
        return
    try:
        opened = CArchiveReader(str(path))
    except ArchiveReadError:
        return
    for name in opened.toc:
        if name.endswith(".pyz"):
            packed = opened.open_embedded_archive(name)
            for module in packed.toc:
                yield marshal.dumps(packed.extract(module))
        else:
            yield opened.extract(name)


def wrong_properties(folder: Path) -> list[str]:
    """Return the programs without an icon or with a wrong version."""
    problems = []
    for path in sorted(folder.glob("*.exe")):
        with pefile.PE(path) as image:
            texts = {
                key.decode(): value.decode()
                for info in getattr(image, "FileInfo", [])
                for part in info
                for table in getattr(part, "StringTable", [])
                for key, value in table.entries.items()
            }
            kinds = {item.id for item in image.DIRECTORY_ENTRY_RESOURCE.entries}
            subsystem = image.OPTIONAL_HEADER.Subsystem
        if texts.get("ProductVersion") != about.version():
            problems.append(f"{path.name} has the version {texts.get('ProductVersion')}")
        if pefile.RESOURCE_TYPE["RT_GROUP_ICON"] not in kinds:
            problems.append(f"{path.name} has no icon")
        wanted = WINDOW if path.stem.endswith("-gui") else CONSOLE
        if subsystem != wanted:
            verb = "opens a" if wanted == WINDOW else "has no"
            problems.append(f"{path.name} {verb} console")
    return problems


def main() -> int:
    """Check the given folder, by default the last build."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=ROOT / "dist/AriWire")
    problems = check(parser.parse_args().folder.resolve())
    tell(problems or ["the program is fine"])
    return int(bool(problems))


def tell(lines: Sequence[str]) -> None:
    """Print lines, also where the code page lacks some of their characters."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
