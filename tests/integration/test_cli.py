"""The command line from input file to result."""

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import ClassVar, TextIO

import pytest

from ariwire import cli, services
from ariwire.core.base import DataError
from ariwire.core.company import Company
from ariwire.core.drawing import Drawing, Text
from ariwire.core.edit import change, disable_check
from ariwire.core.model import Harness
from ariwire.core.validation import Issue, Severity
from ariwire.io import project_file
from ariwire.io.settings import UserSettings, save_settings
from ariwire.plugins.registry import PluginRegistry

FIXTURES = Path(__file__).parents[1] / "fixtures"
BRANCHED = str(FIXTURES / "projects/branched.ariwire")
INVALID = str(FIXTURES / "broken/invalid-unknown-pin.ariwire")


class Everything:
    """One object that implements every kind of extension."""

    id = "test"
    title = "Test"
    suffixes = (".txt", ".csv", ".svg")

    def load(self, path: Path) -> tuple[Harness, list[Issue]]:
        lost = Issue(Severity.WARNING, "test.not-imported", "", "the picture is not imported")
        return Harness(name=path.read_text(encoding="utf-8")), [lost]

    def export(self, harness: Harness, path: Path) -> None:
        path.write_text(harness.name, encoding="utf-8")

    def validate(self, harness: Harness) -> Iterable[Issue]:
        yield Issue(Severity.WARNING, "test.rule", "", f"checked {harness.name}")

    def apply(self, drawing: Drawing, harness: Harness, company: Company) -> Drawing:
        return replace(drawing, shapes=(*drawing.shapes, Text(0, 5, f"Frame {harness.name}")))


class Broken:
    """Fails in every method."""

    id = "broken"
    title = "Broken"
    suffixes = (".bad", ".csv")

    def load(self, path: Path) -> tuple[Harness, list[Issue]]:
        raise KeyError(path.name)

    def export(self, data: object, path: Path) -> None:
        # Left open on purpose: Windows cannot delete an open file.
        stream = path.open("w", encoding="utf-8")
        stream.write("half")
        stream.flush()
        raise KeyError(path.name)

    def validate(self, harness: Harness) -> Iterable[Issue]:
        yield Issue(Severity.WARNING, "broken.rule", "", "first")
        raise SystemExit(harness.name)

    def apply(self, drawing: Drawing, harness: Harness, company: Company) -> Drawing:
        raise KeyError(harness.name)


@pytest.fixture
def with_plugin(monkeypatch: pytest.MonkeyPatch, workspace: services.Workspace) -> None:
    """Add test extensions to the built-in ones."""
    everything = Everything()
    workspace.registry.add_importer(everything)
    workspace.registry.add_exporter(everything)
    workspace.registry.add_validator(everything)
    workspace.registry.add_style(everything)
    monkeypatch.setattr(services, "open_workspace", lambda: workspace)


def test_validate(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["validate", BRANCHED]) == 0
    assert capsys.readouterr().out == "branched.ariwire: 0 issue(s)\n"


def test_validate_reports_errors(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["validate", INVALID]) == 1
    assert "error: [unknown-reference] C1 refers to unknown pin X1.9" in capsys.readouterr().out


@pytest.mark.long
def test_redirected_output_is_utf8(tmp_path: Path) -> None:
    project, output = tmp_path / "жгут.ariwire", tmp_path / "result.txt"
    shutil.copy(BRANCHED, project)
    # Windows uses a code page for a redirected stream. UTF-8 mode, set by tools/check.py, hides it.
    environment = os.environ | {"PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"}
    command = (sys.executable, "-m", "ariwire.cli", "validate", str(project))
    with output.open("wb") as stream:
        subprocess.run(command, stdout=stream, env=environment, check=True)
    assert output.read_text(encoding="utf-8") == "жгут.ariwire: 0 issue(s)\n"


def test_render(tmp_path: Path) -> None:
    output = tmp_path / "чертёж.svg"
    assert cli.main(["render", BRANCHED, "-o", str(output)]) == 0
    assert output.read_text(encoding="utf-8").startswith("<svg")


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["render", INVALID, "-o", "{out}.svg"], "unknown pin X1.9"),
        (
            ["render", BRANCHED, "-o", "{out}.xyz"],
            "no plugin to draw this file (available: .dxf, .pdf, .svg)",
        ),
        (["render", BRANCHED, "-o", "{out}.svg", "--style", "no"], "unknown style no"),
        (["render", "missing.ariwire", "-o", "{out}.svg"], "missing.ariwire"),
        (["export", "no", BRANCHED, "-o", "{out}.csv"], "unknown exporter no"),
        (["import", "{out}.abc"], "no plugin to import this file (available: .yaml, .yml)"),
        (["import", "{out}.yml"], "result.yml: there is no such file"),
        (["validate", "жгут\udc00.ariwire"], "\\udc00.ariwire"),
        (["render", BRANCHED, "-o", "{out}/a.svg"], "result: there is no such folder"),
    ],
)
def test_failure_is_explained_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str], message: str
) -> None:
    out = str(tmp_path / "result")
    assert cli.main([argument.replace("{out}", out) for argument in arguments]) == 1
    assert message in capsys.readouterr().err
    assert not [path for path in tmp_path.iterdir() if path.is_file()]


@pytest.mark.usefixtures("with_plugin")
def test_plugins_are_available_in_every_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source, project = tmp_path / "a.txt", tmp_path / "a.ariwire"
    source.write_text("Imported", encoding="utf-8")
    assert cli.main(["import", str(source)]) == 0
    assert project_file.load(project).name == "Imported"
    captured = capsys.readouterr()
    assert captured.out == f"{project}\n"
    assert captured.err == "warning: [test.not-imported] the picture is not imported\n"

    assert cli.main(["validate", str(project)]) == 0
    assert "warning: [test.rule] checked Imported" in capsys.readouterr().out

    exported = tmp_path / "b.txt"
    assert cli.main(["export", "test", str(project), "-o", str(exported)]) == 0
    assert exported.read_text(encoding="utf-8") == "Imported"

    assert cli.main(["render", str(project), "--style", "test"]) == 0
    assert "Frame Imported" in (tmp_path / "a.svg").read_text(encoding="utf-8")


def test_wireviz_file_becomes_a_drawing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "жгут.yml"
    shutil.copy(FIXTURES / "wireviz/three-connectors.yml", source)
    assert cli.main(["import", str(source)]) == 0
    captured = capsys.readouterr()
    assert captured.out == f"{source.with_suffix('.ariwire')}\n"
    assert "warning: [wireviz.not-imported] RIGHT: image: not imported" in captured.err
    assert cli.main(["render", str(source.with_suffix(".ariwire"))]) == 0
    assert "K1:shield" in source.with_suffix(".svg").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("options", "expected", "missing"),
    [
        ([], ["RTS", "rev. A"], ["W1 · CABLE"]),
        (["--look", "2"], ["RTS", "W1 · CABLE"], ["not used"]),
        (["--hide-unused-pins"], ["4 more pins are not used", "W1 · CABLE"], []),
        (["--language", "ru"], ["ред. A", "550 мм"], ["rev. A"]),
        (["--view", "topology"], ["not to scale", "S1 · 300 mm"], ["W1:1"]),
        (["--pinout-table"], ["Goes to"], ["Connections"]),
        (["--connection-table", "--language", "ru"], ["Соединения"], ["Куда идёт"]),
        (["--style", "sheet"], ["Drawn by", "not to scale", 'width="297mm"'], []),
        (["--sheet", "A2", "--language", "ru"], ["Разработал", "A2", 'width="594mm"'], ["Drawn"]),
        (["--look", "1", "--hide-unused-pins"], ["rev. A"], ["W1 · CABLE", "not used"]),
    ],
)
def test_options_of_the_drawing(
    tmp_path: Path, options: list[str], expected: list[str], missing: list[str]
) -> None:
    output = tmp_path / "a.svg"
    assert cli.main(["render", BRANCHED, "-o", str(output), *options]) == 0
    text = output.read_text(encoding="utf-8")
    assert all(part in text for part in expected)
    assert not any(part in text for part in missing)


@pytest.mark.usefixtures("with_plugin")
def test_render_and_export_print_warnings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shielded = str(FIXTURES / "projects/shielded.ariwire")
    for arguments in (["render", shielded], ["export", "test", shielded]):
        output = str(tmp_path / f"{arguments[0]}.svg")
        assert cli.main([*arguments, "-o", output]) == 0
        captured = capsys.readouterr()
        assert captured.out == f"{output}\n"
        assert captured.err == (
            "warning: [no-area] W1:1 has no cross-section\n"
            "warning: [signal-names] one net has different signals: X1.1 SIG+, X2.1 IN+\n"
            "warning: [signal-names] one net has different signals: X1.2 SIG-, X2.2 IN-\n"
            "warning: [test.rule] checked Test shielded harness\n"
        )


@pytest.mark.parametrize("code", ["unused-wire", "rule", "test", "test.", "other.rule", ""])
def test_code_of_a_plugin_begins_with_its_id(
    workspace: services.Workspace, branched: Harness, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    """An issue with a code of the program itself would get its fix, which deletes the wire."""

    def validate(harness: Harness) -> list[Issue]:
        return [Issue(Severity.WARNING, code, "L1", "")]

    everything = Everything()
    monkeypatch.setattr(everything, "validate", validate)
    workspace.registry.add_validator(everything)
    message = rf"plugin Test failed in test: ValueError: the code '{code}' must begin with 'test\.'"
    with pytest.raises(DataError, match=message):
        services.check(workspace, branched)


@pytest.mark.usefixtures("with_plugin")
def test_import_replaces_a_project_only_with_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source, project = tmp_path / "a.txt", tmp_path / "a.ariwire"
    source.write_text("Imported", encoding="utf-8")
    project.write_text("my work", encoding="utf-8")
    assert cli.main(["import", str(source)]) == 1
    assert "a.ariwire already exists; add --force to replace it" in capsys.readouterr().err
    assert project.read_text(encoding="utf-8") == "my work"

    assert cli.main(["import", str(source), "--force"]) == 0
    assert project_file.load(project).name == "Imported"


@pytest.mark.usefixtures("with_plugin")
@pytest.mark.parametrize(
    "arguments",
    [
        ["export", "test", "{file}", "-o", "{same}"],
        ["render", "{file}", "-o", "{same}"],
        ["import", "{file}", "-o", "{same}", "--force"],
    ],
)
def test_result_never_replaces_its_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    # The suffix suits every command, so only the comparison of the paths can refuse it.
    suffix = ".svg" if arguments[0] == "render" else ".txt"
    (tmp_path / "folder").mkdir()
    file, same = tmp_path / f"a{suffix}", tmp_path / "folder/.." / f"a{suffix}"
    shutil.copy(BRANCHED, file)
    before = file.read_bytes()
    names = {"{file}": str(file), "{same}": str(same)}
    assert cli.main([names.get(argument, argument) for argument in arguments]) == 1
    assert "is the source file" in capsys.readouterr().err
    assert file.read_bytes() == before


@pytest.mark.parametrize(
    ("kind", "arguments", "reason"),
    [
        ("importer", ["import", "{out}.bad"], "KeyError: 'result.bad'"),
        ("exporter", ["export", "broken", BRANCHED, "-o", "{out}.csv"], "KeyError: 'result.csv'"),
        ("drawing_exporter", ["render", BRANCHED, "-o", "{out}.bad"], "KeyError: 'result.bad'"),
        ("style", ["render", BRANCHED, "-o", "{out}.svg", "--style", "broken"], "KeyError: "),
        ("validator", ["validate", BRANCHED], "SystemExit: Тестовый жгут RS-232"),
    ],
)
def test_failure_inside_a_plugin_is_explained(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    workspace: services.Workspace,
    *,
    kind: str,
    arguments: list[str],
    reason: str,
) -> None:
    plugin = PluginRegistry("Test plugin")
    getattr(plugin, f"add_{kind}")(Broken())
    workspace.registry.merge(plugin)
    monkeypatch.setattr(services, "open_workspace", lambda: workspace)
    files = {tmp_path / f"result.{suffix}" for suffix in ("bad", "csv", "svg")}
    for file in files:
        file.write_text("old", encoding="utf-8")
    out = str(tmp_path / "result")
    assert cli.main([argument.replace("{out}", out) for argument in arguments]) == 1
    assert f"error: plugin Test plugin failed in broken: {reason}" in capsys.readouterr().err
    assert {path for path in tmp_path.iterdir() if path.name != "home"} == files
    assert {file.read_text(encoding="utf-8") for file in files} == {"old"}


class Deep(Everything):
    """Records the path that the exporter gets."""

    seen: ClassVar[list[Path]] = []

    def export(self, harness: Harness, path: Path) -> None:
        self.seen.append(path)
        super().export(harness, path)


def test_exporter_does_not_need_a_longer_path_or_a_new_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workspace: services.Workspace
) -> None:
    # Windows without long paths allows 259 characters, and some folders refuse subfolders.
    workspace.registry.add_exporter(Deep())
    folder = tmp_path / "result"
    folder.mkdir()
    made = []
    monkeypatch.setattr(Path, "mkdir", lambda path, *_, **__: made.append(path))
    services.export_to_file(workspace, Harness(name="A"), "test", folder / "bom.csv")
    assert made == []
    assert (folder / "bom.csv").read_text(encoding="utf-8") == "A"
    assert Deep.seen[-1].name == "bom.csv", "the plugin must see the real name"
    assert folder not in Deep.seen[-1].parents


class Unfinished(Everything):
    """Succeeds without closing its file, so a part of the text is not on the disk yet."""

    streams: ClassVar[list[TextIO]] = []

    def export(self, harness: Harness, path: Path) -> None:
        stream = path.open("w", encoding="utf-8")
        stream.write(harness.name)
        self.streams.append(stream)


@pytest.mark.skipif(sys.platform != "win32", reason="other systems do not tell about open files")
def test_file_that_a_plugin_has_not_closed_is_not_taken(
    tmp_path: Path, workspace: services.Workspace
) -> None:
    workspace.registry.add_exporter(Unfinished())
    target = tmp_path / "bom.csv"
    target.write_text("old", encoding="utf-8")
    with pytest.raises(DataError, match="has not closed the file"):
        services.export_to_file(workspace, Harness(name="A"), "test", target)
    assert target.read_text(encoding="utf-8") == "old"
    Unfinished.streams.pop().close()


def test_very_long_name_does_not_fail_in_the_temporary_folder(
    tmp_path: Path, workspace: services.Workspace
) -> None:
    exporter = Deep()
    workspace.registry.add_exporter(exporter)
    name = "b" * 120 + ".csv"
    services.export_to_file(workspace, Harness(name="A"), "test", tmp_path / name)
    assert (tmp_path / name).is_file()
    assert Deep.seen[-1].name == "result.csv"


class Sloppy(Broken):
    """Leaves a file open behind a chained exception."""

    def export(self, data: object, path: Path) -> None:
        stream = path.open("w", encoding="utf-8")
        try:
            stream.write(str(1 / 0))
        except ZeroDivisionError as exc:
            raise DataError("the plugin explains it") from exc


def test_open_file_of_a_failed_plugin_leaves_nothing(
    tmp_path: Path, workspace: services.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, temporary = tmp_path / "result", tmp_path / "temporary"
    folder.mkdir()
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    for exporter in (Sloppy(), Broken()):
        monkeypatch.setitem(workspace.registry.exporters, "broken", exporter)
        with pytest.raises(DataError) as caught:
            services.export_to_file(workspace, Harness(name="A"), "broken", folder / "bom.csv")
        if isinstance(exporter, Sloppy):
            assert str(caught.value) == "the plugin explains it", "its text stays as it is"
        assert list(folder.iterdir()) == []
        assert list(temporary.iterdir()) == []


class Wrong:
    """Returns something that violates the contract."""

    id = "wrong"
    title = "Wrong"
    suffixes = (".wrong",)

    def load(self, path: Path) -> None: ...
    def validate(self, harness: Harness) -> list[str]:
        return ["text"]

    def apply(self, drawing: Drawing, harness: Harness, company: Company) -> None: ...


@pytest.mark.parametrize(
    ("kind", "arguments", "reason"),
    [
        ("importer", ["import", "{out}.wrong"], "returned NoneType, expected (Harness, issues)"),
        ("style", ["render", BRANCHED, "-o", "{out}.svg", "--style", "wrong"], "expected Drawing"),
        ("validator", ["validate", BRANCHED], "returned str, expected Issue"),
    ],
)
def test_wrong_result_of_a_plugin_is_explained(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    workspace: services.Workspace,
    *,
    kind: str,
    arguments: list[str],
    reason: str,
) -> None:
    plugin = PluginRegistry("Test plugin")
    getattr(plugin, f"add_{kind}")(Wrong())
    workspace.registry.merge(plugin)
    monkeypatch.setattr(services, "open_workspace", lambda: workspace)
    (tmp_path / "result.wrong").write_text("", encoding="utf-8")
    out = str(tmp_path / "result")
    assert cli.main([argument.replace("{out}", out) for argument in arguments]) == 1
    error = capsys.readouterr().err
    assert "error: plugin Test plugin failed in wrong: TypeError: " in error
    assert reason in error


def test_exporter_that_writes_nothing_is_explained(
    tmp_path: Path, workspace: services.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    exporter = Everything()
    monkeypatch.setattr(exporter, "export", lambda *_: None)
    workspace.registry.add_exporter(exporter)
    with pytest.raises(DataError, match="plugin Test failed in test: FileNotFoundError"):
        services.export_to_file(workspace, Harness(name="A"), "test", tmp_path / "a.csv")


def test_failure_of_a_plugin_is_logged(
    caplog: pytest.LogCaptureFixture, workspace: services.Workspace, tmp_path: Path
) -> None:
    workspace.registry.add_exporter(Broken())
    with caplog.at_level("DEBUG"), pytest.raises(DataError):
        services.export_to_file(workspace, Harness(name="A"), "broken", tmp_path / "a.csv")
    assert "Traceback" in caplog.text


def test_lists(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["parts"]) == 0
    assert cli.main(["plugins"]) == 0
    output = capsys.readouterr().out
    assert "generic: DSUB-9" in output
    assert "drawing_exporters: svg" in output


def test_parts_tell_what_images_have_lost(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    library = home / "libraries/pictured"
    shutil.copytree(FIXTURES / "libraries/pictured", library)
    assert cli.main(["parts"]) == 0
    captured = capsys.readouterr()
    assert "TEST-ROUND-4" in captured.out
    assert captured.err == ""
    image = library / "images/round-4.svg"
    text = image.read_text(encoding="utf-8").replace("</svg>", '<image href="a.png"/></svg>')
    image.write_text(text, encoding="utf-8")
    assert cli.main(["parts"]) == 0
    message = "warning: pictured/images/round-4.svg: image: not imported\n"
    assert capsys.readouterr().err == message


def test_company_comes_from_the_settings(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logo = tmp_path / "логотип.svg"
    shutil.copy(FIXTURES / "libraries/pictured/images/round-4.svg", logo)
    settings = UserSettings(company="Test company", logo=str(logo))
    save_settings(settings, home)
    output = tmp_path / "a.svg"
    command = ["render", BRANCHED, "-o", str(output), "--style", "sheet"]
    assert cli.main(command) == 0
    text = output.read_text(encoding="utf-8")
    assert "Test company" in text
    assert text.count("<circle") == 6, "the logo is drawn"
    assert capsys.readouterr().err == ""

    logo.unlink()
    assert cli.main(command) == 0, "a drawing does not wait for a logo"
    assert "warning: logo: " in capsys.readouterr().err
    assert "Test company" in output.read_text(encoding="utf-8")


def test_project_with_an_unknown_style_is_drawn_without_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], branched: Harness
) -> None:
    options = branched.drawing.model_copy(update={"style": "gost"})
    path = tmp_path / "a.ariwire"
    project_file.save(branched.model_copy(update={"drawing": options}), path)
    assert cli.main(["render", str(path)]) == 0
    assert "warning: [unknown-style] there is no drawing style gost" in capsys.readouterr().err


def project_with(harness: Harness, path: Path, **options: object) -> str:
    drawing = harness.drawing.model_copy(update=options)
    project_file.save(harness.model_copy(update={"drawing": drawing}), path)
    return str(path)


def test_size_of_the_sheet_keeps_the_style_of_the_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], branched: Harness
) -> None:
    path = project_with(branched, tmp_path / "a.ariwire", style="gost")
    assert cli.main(["render", path, "--sheet", "A3"]) == 0
    assert "there is no drawing style gost" in capsys.readouterr().err
    framed = project_with(branched, tmp_path / "b.ariwire", style="sheet", look=2)
    output = tmp_path / "b.svg"
    assert cli.main(["render", framed, "-o", str(output), "--style", "none"]) == 0
    assert "not to scale" not in output.read_text(encoding="utf-8")


def test_option_without_an_effect_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], branched: Harness
) -> None:
    path = project_with(branched, tmp_path / "a.ariwire", view="topology", sheet="A3")
    assert cli.main(["validate", path]) == 0
    text = "".join(capsys.readouterr())
    assert "[idle-option] the drawing option view works only with look 2" in text
    assert "[idle-option] the drawing option sheet works only with a style" in text


@pytest.mark.parametrize("option", [["--view", "schematic"], ["--language", "en"]])
def test_option_that_changes_nothing_keeps_the_old_look(tmp_path: Path, option: list[str]) -> None:
    old, same = tmp_path / "old.svg", tmp_path / "same.svg"
    assert cli.main(["render", BRANCHED, "-o", str(old)]) == 0
    assert cli.main(["render", BRANCHED, "-o", str(same), *option]) == 0
    assert old.read_bytes() == same.read_bytes()


def test_broken_user_library_is_a_warning(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    broken = home / "libraries/broken"
    broken.mkdir(parents=True)
    (broken / "library.toml").write_text("", encoding="utf-8")
    assert cli.main(["parts"]) == 0
    captured = capsys.readouterr()
    assert "warning: broken/library.toml" in captured.err
    assert "DSUB-9" in captured.out


def test_rules_that_are_off_are_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], shielded: Harness
) -> None:
    path = tmp_path / "a.ariwire"
    project_file.save(disable_check(shielded, "signal-names", "the names are of two makers"), path)
    assert cli.main(["validate", str(path)]) == 0
    text = capsys.readouterr().out
    assert "one net has different signals" not in text
    assert "off: [signal-names] the names are of two makers" in text


def test_diff_of_two_projects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], branched: Harness
) -> None:
    path = tmp_path / "b.ariwire"
    project_file.save(change(branched, "segments", "S3", length_mm=200.0), path)
    assert cli.main(["diff", BRANCHED, str(path)]) == 0
    assert "changed segment S3: length, mm: 120 → 200" in capsys.readouterr().out
    assert cli.main(["diff", BRANCHED, BRANCHED]) == 0
    assert capsys.readouterr().out == "no differences\n"
    assert cli.main(["diff", BRANCHED, "missing.ariwire"]) == 1


@pytest.mark.usefixtures("with_plugin")
def test_rule_of_a_plugin_can_be_turned_off(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], branched: Harness
) -> None:
    assert cli.main(["validate", BRANCHED]) == 0
    assert "[test.rule] checked" in capsys.readouterr().out
    path = tmp_path / "a.ariwire"
    project_file.save(disable_check(branched, "test.rule", "it is only a test"), path)
    assert cli.main(["validate", str(path)]) == 0
    assert "[test.rule] checked" not in capsys.readouterr().out


def test_about_lists_the_libraries(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["about"]) == 0
    short = capsys.readouterr().out
    assert short.startswith("AriWire ")
    assert "reportlab" in short
    assert cli.main(["about", "--texts"]) == 0
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in capsys.readouterr().out


# --- targets and options -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exporter", "name"), [("bom-csv", "b.ariwire"), ("bom-excel", "b.csv"), ("bom-csv", "b.xlsx")]
)
def test_table_is_not_written_into_a_file_of_another_kind(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], exporter: str, name: str
) -> None:
    other = tmp_path / name
    other.write_text("another project", encoding="utf-8")
    assert cli.main(["export", exporter, BRANCHED, "-o", str(other)]) == 1
    assert f"error: {name}: {exporter} writes only ." in capsys.readouterr().err
    assert other.read_text(encoding="utf-8") == "another project"


@pytest.mark.parametrize("command", ["render", "import"])
def test_folder_instead_of_a_file_is_explained(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([command, "."]) == 1
    assert ".: there is no such file" in capsys.readouterr().err


def test_option_works_although_the_project_has_it_idle(tmp_path: Path, branched: Harness) -> None:
    path = project_with(branched, tmp_path / "a.ariwire", hide_unused_pins=True)
    drawing = tmp_path / "a.svg"
    assert cli.main(["render", path, "--hide-unused-pins"]) == 0
    assert "pins are not used" in drawing.read_text(encoding="utf-8")
