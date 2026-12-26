"""The checking tools themselves: each must catch what it is made for."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

from tools import (
    check,
    check_dependencies,
    check_stencils,
    make_test_stencil,
    snapshots,
)

ROOT = Path(__file__).parents[2]


def test_tests_run_without_utf8_mode() -> None:
    names = [name for name, _ in check.STEPS]
    without = [name for name in names if check.environment_of(name)["PYTHONUTF8"] != "1"]
    assert without == ["tests", "coverage"]


@pytest.mark.parametrize(
    ("licence", "allowed"),
    [
        ("MIT", True),
        ("BSD-3-Clause", True),
        ("LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only", True),  # PySide6
        ("GNU Lesser General Public License v3 (LGPLv3)", True),
        ("GPLv3", False),  # WireViz
        ("GPL-3.0-or-later", False),  # libvisio-ng
        ("Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License", False),  # PyMuPDF
        ("GNU General Public License v3 (GPLv3)", False),
        ("", False),
    ],
)
def test_licences(licence: str, allowed: bool) -> None:
    assert check_dependencies.is_allowed(licence) is allowed


def test_only_synthetic_stencils_are_allowed() -> None:
    synthetic = "tests/fixtures/stencils/synthetic-2-shapes.vssx"
    real = ["Molex.VSSX", "tests/fixtures/stencils/molex.vss", "docs/synthetic-1.vsdx"]
    assert check_stencils.foreign([synthetic, "src/a.py", *real]) == real


def test_forced_stencil_is_found_in_git(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("*.vssx\n", encoding="utf-8")
    (tmp_path / "трафарет.vssx").write_text("", encoding="utf-8")
    assert check_stencils.foreign(check_stencils.repository_files(tmp_path)) == ["трафарет.vssx"]
    for command in (("init", "-q"), ("add", ".")):
        subprocess.run(("git", *command), cwd=tmp_path, check=True)
    assert check_stencils.foreign(check_stencils.repository_files(tmp_path)) == []
    subprocess.run(("git", "add", "-f", "трафарет.vssx"), cwd=tmp_path, check=True)
    assert check_stencils.foreign(check_stencils.repository_files(tmp_path)) == ["трафарет.vssx"]


def test_new_plugin_method_changes_the_contract() -> None:
    before = 'class A:\n    """Text."""\n    def b(self) -> None: ...\n'
    comment = before.replace("Text.", "Other text.") + "# comment\n"
    method = before + "    def c(self) -> None: ...\n"
    assert snapshots.api_outline(before) == snapshots.api_outline(comment)
    assert snapshots.api_outline(before) != snapshots.api_outline(method)


@pytest.mark.parametrize(
    ("old", "new", "is_seen"),
    [
        ("Shape = A | B", "Shape = A", True),
        ("def moved(x: int)", "def shifted(x: int)", True),
        ("def moved(x: int)", "def moved(x: int, y: int = 0)", True),
        ("RED = 1", "RED = 2", True),
        ("RED = 1", "PINK = 1", True),
        ("width: float = 1.0", "width: float = 2.0", True),
        ("return x", "return x + 0", False),
        ("return self", "return None", False),
        ("_secret = 1", "_hidden = 2", False),
        ("def _own(self)", "def _other(self)", False),
    ],
)
def test_outline_shows_what_a_plugin_can_see(old: str, new: str, is_seen: bool) -> None:
    source = """
Shape = A | B
_secret = 1
class Color(StrEnum):
    RED = 1
class Pen:
    width: float = 1.0
    def wide(self) -> Pen:
        return self
    def _own(self) -> None: ...
def moved(x: int) -> int:
    return x
"""
    assert source.count(old) == 1
    changed = source.replace(old, new)
    assert (snapshots.api_outline(source) != snapshots.api_outline(changed)) == is_seen


def test_name_that_the_api_promises_cannot_disappear() -> None:
    assert snapshots.api_outline("A = 1\nB = 2\n", ("B",)) == "B = 2\n"
    with pytest.raises(ValueError, match="the API has lost C"):
        snapshots.api_outline("A = 1\n", ("A", "C"))


def test_documents_list_the_same_api() -> None:
    text = (ROOT / "docs/plugin-api.md").read_text(encoding="utf-8")
    table = dict(re.findall(r"^\| `ariwire\.([\w.]+)` \| (.*) \|$", text, re.MULTILINE))
    listed = {module for module in snapshots.API if module != "plugins.loader"}
    assert table.keys() == listed
    for module in listed:
        names = set(re.findall(r"`(\w+)`", table[module]))
        assert names == set(snapshots.API[module]), module


def test_sample_of_a_style_needs_only_what_is_promised() -> None:
    source = (ROOT / "src/ariwire/builtin/sheet.py").read_text(encoding="utf-8")
    used = re.findall(r"^from ariwire\.([\w.]+) import (\([^)]*\)|.*)$", source, re.MULTILINE)
    assert len(used) > 4
    for module, names in used:
        promised = snapshots.API[module]
        assert not promised or set(re.findall(r"\w+", names)) <= set(promised), module


def test_changed_and_new_contracts_are_found(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("old", encoding="utf-8")
    (tmp_path / "b.txt").write_text("same", encoding="utf-8")
    current = {"a.txt": "new", "b.txt": "same", "c.txt": "added"}
    assert snapshots.changed(tmp_path, current) == ["a.txt", "c.txt"]


def test_stencil_script_tells_what_is_out_of_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "tests/fixtures/stencils"
    monkeypatch.setattr(make_test_stencil, "FOLDER", folder)
    monkeypatch.setattr("sys.argv", ["make_test_stencil.py"])
    assert make_test_stencil.main() == 0
    monkeypatch.setattr("sys.argv", ["make_test_stencil.py", "--check"])
    assert make_test_stencil.main() == 0
    (folder / "synthetic-2-shapes.vssx").write_bytes(b"")
    capsys.readouterr()
    assert make_test_stencil.main() == 1
    assert "synthetic-2-shapes.vssx: out of date" in capsys.readouterr().out


def test_benchmark_leaves_the_settings_of_the_user_alone(home: Path) -> None:
    code = "from tools import benchmark; benchmark.SIZES = (30,); benchmark.main()"
    before = sorted(home.rglob("*"))
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "| 30 |" in result.stdout
    assert sorted(home.rglob("*")) == before
