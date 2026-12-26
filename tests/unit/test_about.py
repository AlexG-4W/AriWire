"""The version of the program and the licences of its components."""

import sys
from pathlib import Path

import pytest
from tools.check_dependencies import is_allowed

from ariwire import about

DEVELOPMENT = {"pytest", "mypy", "ruff", "hypothesis", "pyinstaller"}


def library(name: str) -> about.Library:
    return next(item for item in about.libraries() if item.name == name)


def test_every_library_has_a_version_a_licence_and_its_text() -> None:
    found = about.libraries()
    names = [item.name for item in found]
    assert {"Python", "pyside6-essentials", "numpy", "reportlab", "python-bidi"} <= set(names)
    assert not DEVELOPMENT & set(names), "they are not a part of the program"
    assert "ariwire" not in names
    for item in found:
        assert item.version, item.name
        assert is_allowed(item.licence), item.name
        assert len(item.text) > 500, item.name


def test_qt_is_used_under_lgpl() -> None:
    for name in ("pyside6-essentials", "shiboken6"):
        qt = library(name)
        assert qt.licence == "LGPL-3.0-only"
        assert "GNU LESSER GENERAL PUBLIC LICENSE" in qt.text
        assert "Version 3, 29 June 2007" in qt.text
        assert "0. Definitions." in qt.text, "LGPL refers to the text of GPL"
        assert "Commercial" not in qt.text.partition("GNU LESSER")[0]
        assert "https://download.qt.io/" in qt.text, "where the source code is"


def test_every_library_under_lgpl_tells_where_its_source_is() -> None:
    weak = [item for item in about.libraries() if about.is_lgpl(item.licence)]
    assert {item.name for item in weak} == {"pyside6-essentials", "shiboken6", "python-bidi"}
    for item in weak:
        note = item.text.partition("GNU LESSER")[0]
        assert "Source code: https://" in note, item.name
        assert "replace" in note, item.name


def test_the_built_program_also_names_the_tool_that_starts_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = {item.name for item in about.libraries()}
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    after = {item.name for item in about.libraries()}
    assert after - before == {"pyinstaller"}
    assert "exception" in library("pyinstaller").licence


def test_python_without_a_file_with_its_licence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path))
    assert "docs.python.org" in library("Python").text


def test_report_has_a_line_for_each_library() -> None:
    lines = about.report().splitlines()
    assert lines[0] == f"AriWire {about.version()}, MIT"
    assert len(lines) == 1 + len(about.libraries())
    assert "GNU LESSER GENERAL PUBLIC LICENSE" not in about.report()
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in about.report(texts=True)
