"""The standalone program: what goes into it, and which mistakes its check must find."""

import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path, PurePath

import pytest
from PIL import Image
from tools.check_build import Program

from ariwire import about, services
from ariwire.app import icons
from tools import build, check_build

ROOT = Path(__file__).parents[2]
SITE = Path(sys.prefix) / "Lib/site-packages"
SOURCE = Program((sys.executable, "-m", "ariwire.cli"))
SHORT = (("plugins",), ("render", "branched.ariwire", "-o", "branched.svg"))


# --- what goes into the program --------------------------------------------------------------


def test_tools_of_the_developer_stay_out() -> None:
    excluded = set(build.excluded_modules())
    assert {"mypy", "hypothesis", "pytest", "setuptools", "tkinter"} <= excluded
    assert not {"ariwire", "numpy", "PySide6", "ruamel", "typing_extensions"} & excluded


def test_plugins_may_use_the_whole_standard_library() -> None:
    names = set(build.standard_library())
    assert {"sqlite3", "statistics", "xml.etree.ElementTree", "concurrent.futures"} <= names
    tops = {name.partition(".")[0] for name in names}
    assert not {"test", "tkinter", "idlelib", "site-packages"} & tops


def test_plugins_may_use_the_whole_libraries_of_the_program() -> None:
    names = set(build.library_modules())
    # AriWire itself needs none of these, but a plugin cannot bring its own copy: the one in the
    # program is found first.
    assert {"PIL.ImageDraw", "openpyxl.utils.dataframe", "ezdxf.recover"} <= names
    assert {"reportlab.graphics.barcode", "ruamel.yaml", "fontTools.subset"} <= names
    tops = {name.partition(".")[0] for name in names}
    assert not {"PySide6", "shiboken6", "ariwire", "mypy"} & tops
    assert not [name for name in names if "tests" in name.split(".")]


def test_libraries_under_lgpl_can_be_replaced() -> None:
    entries = [
        ("bidi", str(SITE / "bidi/__init__.py"), "PYMODULE"),
        ("bidi.algorithm", str(SITE / "bidi/algorithm.py"), "PYMODULE"),
        ("PySide6", str(SITE / "PySide6/__init__.py"), "PYMODULE"),
        ("numpy", str(SITE / "numpy/__init__.py"), "PYMODULE"),
    ]
    packed, files = build.apart(entries)
    assert [name for name, _, _ in packed] == ["numpy"]
    assert [(PurePath(name).as_posix(), kind) for name, _, kind in files] == [
        ("bidi/__init__.py", "DATA"),
        ("bidi/algorithm.py", "DATA"),
        ("PySide6/__init__.py", "DATA"),
    ]


def test_files_from_other_programs_are_refused(tmp_path: Path) -> None:
    good = [
        ("numpy", str(SITE / "numpy/__init__.py"), "PYMODULE"),
        ("python312.dll", str(Path(sys.base_prefix) / "python312.dll"), "BINARY"),
        ("ariwire.cli", str(ROOT / "src/ariwire/cli.py"), "PYMODULE"),
        ("ruamel", "-", "PYMODULE"),  # a namespace package has no file
    ]
    bad = [
        ("ucrtbase.dll", str(tmp_path / "ucrtbase.dll"), "BINARY"),
        ("mypy", str(SITE / "mypy/__init__.py"), "PYMODULE"),
    ]
    assert build.foreign([*good, *bad]) == [source for _, source, _ in bad]


def test_metadata_does_not_tell_where_the_program_was_built() -> None:
    files = build.metadata_files()
    names = {Path(source).name for source, _ in files}
    assert {"METADATA", "entry_points.txt", "COPYING.LESSER"} <= names
    assert not {"direct_url.json", "RECORD", "uv_cache.json"} & names
    folders = {Path(folder).parts[:1] for _, folder in files} - {()}
    for name in (*about.packages(), "pyinstaller"):
        start = name.replace("-", "_")
        assert any(folder.lower().startswith(f"{start}-") for (folder,) in folders), name


@pytest.mark.parametrize(
    ("name", "wanted"),
    [
        ("PySide6\\translations\\qtbase_ru.qm", True),
        ("PySide6\\translations\\qtbase_de.qm", False),
        ("PySide6\\translations\\assistant_ru.qm", False),
        ("PySide6\\opengl32sw.dll", False),
        ("PySide6\\Qt6Core.dll", True),
        ("ariwire\\app\\translations\\ariwire_ru.qm", True),
    ],
)
def test_unused_parts_of_qt_are_left_out(name: str, wanted: bool) -> None:
    assert build.is_wanted(name) is wanted


def test_icon_file_has_every_size(tmp_path: Path) -> None:
    path = tmp_path / "ariwire.ico"
    build.write_icon(path)
    with Image.open(path) as icon:
        assert icon.format == "ICO"
        assert icon.info["sizes"] == {(size, size) for size in icons.PROGRAM_SIZES}


def test_properties_of_the_file_name_the_version() -> None:
    text = str(build.version_info("ariwire-gui", "0.12.3"))
    assert "filevers=(0, 12, 3, 0)" in text
    for part in ("AriWire", "ariwire-gui.exe", "0.12.3", "Copyright (c) 2026 Alex Glasov"):
        assert part in text


def test_archive_has_one_folder(tmp_path: Path) -> None:
    folder = tmp_path / "AriWire"
    (folder / "_internal").mkdir(parents=True)
    (folder / "ariwire.exe").write_bytes(b"program")
    (folder / "_internal/data").write_bytes(b"data")
    archive = tmp_path / "a.zip"
    build.make_zip(folder, archive)
    with zipfile.ZipFile(archive) as opened:
        assert sorted(opened.namelist()) == ["AriWire/_internal/data", "AriWire/ariwire.exe"]


@pytest.fixture
def steps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The build with fast replacements for its steps; return the folder for the results."""

    def make() -> None:
        build.PROGRAM_FOLDER.mkdir()
        (build.PROGRAM_FOLDER / "ariwire.exe").write_bytes(b"program")

    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "DIST", tmp_path / "dist")
    monkeypatch.setattr(build, "WORK", tmp_path / "work")
    monkeypatch.setattr(build, "PROGRAM_FOLDER", tmp_path / "dist/AriWire")
    monkeypatch.setattr(build, "run_pyinstaller", make)
    monkeypatch.setattr(build, "add_texts", lambda: None)
    monkeypatch.setattr("sys.argv", ["build.py"])
    build.DIST.mkdir()
    return build.DIST


def test_only_a_checked_archive_is_left(steps: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    name = f"AriWire-{about.version()}-windows-x64.zip"
    monkeypatch.setattr(check_build, "check", lambda _: [])
    assert build.main() == 0
    assert [path.name for path in steps.glob("*.*")] == [name]
    monkeypatch.setattr(check_build, "check", lambda _: ["it is broken → away"])
    assert build.main() == 1
    assert list(steps.glob("*.*")) == []


@pytest.mark.parametrize("error", [TimeoutError, KeyboardInterrupt])
def test_archive_goes_away_if_the_check_itself_fails(
    steps: Path, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    def fail(_: Path) -> list[str]:
        raise error

    monkeypatch.setattr(check_build, "check", fail)
    with pytest.raises(error):
        build.main()
    assert list(steps.glob("*.*")) == []


def test_running_program_is_not_damaged(steps: Path) -> None:
    program = build.PROGRAM_FOLDER
    program.mkdir()
    (program / "a.txt").write_text("a", encoding="utf-8")
    with (program / "z.exe").open("wb"), pytest.raises(SystemExit, match="close AriWire"):
        build.main()
    assert sorted(path.name for path in program.iterdir()) == ["a.txt", "z.exe"]


def test_script_of_the_installer_fits_the_program() -> None:
    text = (ROOT / "tools/installer.iss").read_text(encoding="utf-8")
    (window,) = (name for name in build.PROGRAMS if name.endswith("-gui"))
    assert f'"""{{app}}\\{window}.exe"" ""%1"""' in text, "a double click opens the project"
    assert r"Software\Classes\.ariwire\OpenWithProgids" in text
    assert "PrivilegesRequired=lowest" in text
    assert about.version() not in text, "the version comes from the command line"
    assert build.PROGRAM_FOLDER.relative_to(ROOT).as_posix() in text.replace("\\", "/")


# --- what the check of the built program must find -------------------------------------------


def test_good_program_has_no_problems(tmp_path: Path) -> None:
    assert check_build.compare(SOURCE, SOURCE, tmp_path, SHORT) == []


@pytest.mark.parametrize(
    ("patch", "found"),
    [
        ("loader.ENTRY_POINT_GROUP = 'nothing'", "plugins"),
        ("styles.ROW = 7.0", "branched.svg differs from the golden drawing"),
    ],
)
def test_broken_program_is_noticed(tmp_path: Path, patch: str, found: str) -> None:
    code = (
        "import sys; from ariwire import cli; from ariwire.plugins import loader; "
        f"from ariwire.render import styles; {patch}; sys.exit(cli.main())"
    )
    broken = Program((sys.executable, "-c", code))
    problems = check_build.compare(broken, SOURCE, tmp_path, SHORT)
    assert any(found in problem for problem in problems), problems


def test_missing_library_of_windows_is_noticed(tmp_path: Path) -> None:
    dlls = Path(sys.base_prefix) / "DLLs"
    shutil.copy(dlls / "_ctypes.pyd", tmp_path)
    problems = "\n".join(check_build.missing_libraries(tmp_path))
    for name in ("python312.dll", "libffi-8.dll", "vcruntime140.dll"):
        assert f"_ctypes.pyd needs {name}" in problems, "Windows itself does not have it"
    assert "kernel32" not in problems
    for file in ("python312.dll", "vcruntime140.dll", "DLLs/libffi-8.dll"):
        shutil.copy(Path(sys.base_prefix) / file, tmp_path)
    assert check_build.missing_libraries(tmp_path) == []


def test_library_in_the_folder_of_another_package_does_not_help(tmp_path: Path) -> None:
    base = Path(sys.base_prefix)
    root, other, own = (tmp_path / "_internal" / name for name in ("", "other", "mine.libs"))
    for folder in (root / "mine", other, own):
        folder.mkdir(parents=True)
    shutil.copy(base / "DLLs/_ctypes.pyd", root / "mine")
    for file in ("python312.dll", "vcruntime140.dll"):
        shutil.copy(base / file, root)
    shutil.copy(base / "DLLs/libffi-8.dll", other)
    (problem,) = check_build.missing_libraries(tmp_path)
    assert problem.endswith("_ctypes.pyd needs libffi-8.dll")
    shutil.move(other / "libffi-8.dll", own)
    assert check_build.missing_libraries(tmp_path) == []


@pytest.fixture
def files(tmp_path: Path) -> Path:
    """The files beside the code of a program, all correct."""
    inside = tmp_path / "_internal"
    ignore = shutil.ignore_patterns("*.py", "__pycache__")
    shutil.copytree(ROOT / "src/ariwire", inside / "ariwire", ignore=ignore)
    for name in check_build.PARTS:
        (inside / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(SITE / name, inside / name)
    shutil.copy(ROOT / "LICENSE", tmp_path / "LICENSE.txt")
    (tmp_path / "LICENSES-OF-LIBRARIES.txt").write_text(about.report(texts=True), encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    "name",
    [
        "LICENSE.txt",
        "LICENSES-OF-LIBRARIES.txt",
        "_internal/ariwire/app/translations/ariwire_ru.qm",
        "_internal/PySide6/translations/qtbase_ru.qm",
        "_internal/PySide6/plugins/styles/qmodernwindowsstyle.dll",
        "_internal/bidi/algorithm.py",
    ],
)
def test_missing_or_empty_file_is_noticed(files: Path, name: str) -> None:
    assert check_build.missing_data(files) == []
    path = files / name
    path.write_bytes(b"")
    (problem,) = check_build.missing_data(files)
    assert path.name in problem
    path.unlink()
    (problem,) = check_build.missing_data(files)
    assert path.name in problem


def test_every_way_out_of_the_program_is_tried(workspace: services.Workspace) -> None:
    words = {word for command in check_build.COMMANDS for word in command}
    registry = workspace.registry
    assert set(registry.exporters) <= words
    suffixes = {Path(word).suffix for word in words}
    for kind in (registry.drawing_exporters, registry.importers, registry.library_sources):
        for item in kind.values():
            assert suffixes & set(item.suffixes), item.id


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le"])
@pytest.mark.parametrize("home", ["C:\\Users\\Test User", "C:\\Users\\Алексей", "C:\\Users\\Admin"])
def test_folder_of_the_developer_is_noticed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, home: str, encoding: str
) -> None:
    monkeypatch.setattr(Path, "home", lambda: Path(home))
    (tmp_path / "good.txt").write_text("C:\\Users\\Administrator\\a", encoding="utf-8")
    assert check_build.private_paths(tmp_path) == []
    for number, text in enumerate((str(ROOT), f"{home}\\a", home.replace("\\", "/"))):
        name = f"bad{number}.bin"
        (tmp_path / name).write_bytes(b"\0" + text.encode(encoding) + b"\0")
        assert check_build.private_paths(tmp_path) == [f"{name} has the path of this computer"]
        (tmp_path / name).unlink()


def test_programs_have_the_right_kind_of_window(tmp_path: Path) -> None:
    # python.exe is a console program and pythonw.exe is not; both lack the version of AriWire.
    base = Path(sys.base_prefix)
    shutil.copy(base / "python.exe", tmp_path / "ariwire.exe")
    shutil.copy(base / "pythonw.exe", tmp_path / "ariwire-gui.exe")
    assert "console" not in "\n".join(check_build.wrong_properties(tmp_path))
    shutil.copy(base / "python.exe", tmp_path / "ariwire-gui.exe")
    assert "ariwire-gui.exe opens a console" in check_build.wrong_properties(tmp_path)


def test_problems_are_told_in_any_code_page() -> None:
    code = "from tools import check_build; check_build.tell(['12 → 13', 'Алексей'])"
    environment = os.environ | {"PYTHONIOENCODING": "cp1252"}
    done = subprocess.run((sys.executable, "-c", code), cwd=ROOT, env=environment, check=False)
    assert done.returncode == 0


def test_window_that_does_not_open_is_noticed(tmp_path: Path) -> None:
    broken = Program((sys.executable, "-c", "raise SystemExit(3)"))
    (problem,) = check_build.open_window(broken, tmp_path, tmp_path / "home")
    assert re.search("closed at once.*3", problem)
