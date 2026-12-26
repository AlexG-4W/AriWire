"""Loading of built-in and external plugins."""

import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from ariwire.core.base import DataError
from ariwire.core.model import Harness
from ariwire.plugins.api import Exporter, Registry
from ariwire.plugins.loader import check_api, load_plugins
from ariwire.plugins.registry import PluginError, PluginRegistry, for_suffix

BUILT_IN_STYLES = {"sheet"}
DOCS = Path(__file__).parents[2] / "docs/plugin-api.md"


@dataclass(frozen=True)
class CsvExporter:
    """A frozen dataclass must satisfy the protocol as well as a plain class."""

    id: str = "csv"
    title: str = "CSV"
    suffixes: tuple[str, ...] = (".csv",)

    def export(self, harness: Harness, path: Path) -> None:
        path.write_text(harness.name, encoding="utf-8")


def install(folder: Path, name: str, body: str) -> None:
    """Create the same files as ``pip install --target``."""
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.py").write_text(body, encoding="utf-8")
    info = folder / f"{name}-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n", encoding="utf-8"
    )
    (info / "entry_points.txt").write_text(
        f"[ariwire.plugins]\n{name} = {name}:plugin\n", encoding="utf-8"
    )


PLUGIN = """
class Style:
    id = "{id}"
    title = "Test style"
    def apply(self, drawing, harness, company):
        return drawing

class Plugin:
    name = "Test"
    requires_api = "{api}"
    def register(self, registry):
        registry.add_style(Style())
        {extra}

plugin = Plugin()
"""


@pytest.fixture
def folder(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(sys, "path", sys.path.copy())
    return home / "plugins"


def test_built_in_plugins_are_found_by_entry_points() -> None:
    registry, problems = load_plugins()
    assert problems == []
    assert set(registry.drawing_exporters) == {"dxf", "pdf", "svg"}
    assert set(registry.importers) == {"wireviz"}
    assert set(registry.styles) == BUILT_IN_STYLES


def test_external_plugin_from_the_user_folder(folder: Path) -> None:
    install(folder, "ariwire_good", PLUGIN.format(id="good", api=">=0.1,<0.2", extra="pass"))
    registry, problems = load_plugins(folder)
    assert problems == []
    assert "good" in registry.styles


def test_extension_knows_the_name_of_its_plugin(folder: Path) -> None:
    install(folder, "ariwire_named", PLUGIN.format(id="named", api=">=0.1", extra="pass"))
    registry, _ = load_plugins(folder)
    assert registry.plugin_of(registry.styles["named"]) == "Test"
    assert registry.plugin_of(CsvExporter()) == "CSV", "without a plugin the title is used"


def test_example_in_the_docs_works(folder: Path) -> None:
    text = DOCS.read_text(encoding="utf-8")
    code, settings = (
        re.findall(rf"```{language}\n(.*?)```", text, re.DOTALL)[0]
        for language in ("python", "toml")
    )
    project = tomllib.loads(settings)["project"]
    assert {"name", "version"} <= project.keys(), "pip refuses a package without them"
    (module,) = (
        value.removesuffix(":plugin")
        for value in project["entry-points"]["ariwire.plugins"].values()
    )
    install(folder, module, code)
    registry, problems = load_plugins(folder)
    assert problems == []
    assert "my-bom" in registry.exporters


@pytest.mark.parametrize(
    ("name", "api", "extra", "message"),
    [
        ("ariwire_old", ">=99", "pass", "needs plugin API >=99, this AriWire has 0.1"),
        ("ariwire_crash", ">=0.1", "raise RuntimeError('boom')", "boom"),
        ("ariwire_exit", ">=0.1", "raise SystemExit", "it tried to close the program"),
        ("ariwire_twice", ">=0.1", "registry.add_style(Style())", "already used"),
        ("ariwire_typo", "0.1?", "pass", "wrong requires_api"),
        ("ariwire_empty", ">=0.1", "assert False", "AssertionError"),
        ("ariwire_untitled", ">=0.1", "registry.add_style(object())", "has no id"),
        (
            "ariwire_suffix",
            ">=0.1",
            "registry.add_exporter(Style())",
            "id 'ariwire_suffix' has wrong suffixes",
        ),
    ],
)
def test_broken_plugin_is_skipped_completely(
    folder: Path, name: str, api: str, extra: str, message: str
) -> None:
    install(folder, name, PLUGIN.format(id=name, api=api, extra=extra))
    registry, problems = load_plugins(folder)
    assert len(problems) == 1
    assert message in problems[0]
    assert set(registry.styles) == BUILT_IN_STYLES, "a failed plugin must leave nothing behind"
    assert "svg" in registry.drawing_exporters, "other plugins must still work"


@pytest.mark.parametrize(
    ("line", "message"),
    [
        (
            "from ariwire.core.model import Gone",
            "it is for another version of AriWire: cannot import name 'Gone'",
        ),
        (
            "import ariwire.core.gone",
            "it is for another version of AriWire: No module named 'ariwire.core.gone'",
        ),
        ("import ariwire_gone", "is skipped: No module named 'ariwire_gone'"),
    ],
)
def test_plugin_that_misses_a_part_of_ariwire(folder: Path, line: str, message: str) -> None:
    """Such an import fails before ``requires_api`` can be read."""
    install(folder, "ariwire_a", f"{line}\n" + PLUGIN.format(id="a", api=">=0.1", extra="pass"))
    problems = load_plugins(folder)[1]
    assert len(problems) == 1
    assert message in problems[0]


@pytest.mark.parametrize(
    "content", [b"[ariwire.plugins]\nno equals sign\n", b"[ariwire.plugins]\n\xff = a:b\n"]
)
def test_broken_package_does_not_stop_the_others(folder: Path, content: bytes) -> None:
    install(folder, "ariwire_good", PLUGIN.format(id="good", api=">=0.1", extra="pass"))
    install(folder, "ariwire_bad", "")
    (folder / "ariwire_bad-1.0.dist-info/entry_points.txt").write_bytes(content)
    registry, problems = load_plugins(folder)
    assert "good" in registry.styles
    assert "svg" in registry.drawing_exporters
    assert len(problems) == 1
    assert "ariwire_bad" in problems[0]


def test_plugins_of_two_packages_may_have_the_same_name(folder: Path) -> None:
    for name in ("firm_a", "firm_b"):
        install(folder, name, PLUGIN.format(id=name, api=">=0.1", extra="pass"))
        points = folder / f"{name}-1.0.dist-info/entry_points.txt"
        points.write_text(f"[ariwire.plugins]\nplugin = {name}:plugin\n", encoding="utf-8")
    registry, problems = load_plugins(folder)
    assert problems == []
    assert set(registry.styles) - BUILT_IN_STYLES == {"firm_a", "firm_b"}


def test_first_copy_of_a_package_wins(folder: Path, tmp_path: Path) -> None:
    install(folder, "firm_c", PLUGIN.format(id="new", api=">=0.1", extra="pass"))
    old = tmp_path / "old"
    install(old, "firm_c", "")
    metadata = old / "firm_c-1.0.dist-info/METADATA"
    metadata.write_text("Metadata-Version: 2.1\nName: Firm.C\nVersion: 0.1\n", encoding="utf-8")
    (old / "firm_c-1.0.dist-info/entry_points.txt").write_text(
        "[ariwire.plugins]\nrenamed = firm_c:plugin\n", encoding="utf-8"
    )
    sys.path += [str(folder), str(old)]
    registry, problems = load_plugins(folder)
    assert problems == []
    assert set(registry.styles) - BUILT_IN_STYLES == {"new"}


@pytest.mark.parametrize("suffixes", [(".CSV",), ("csv",), ".csv", None])
def test_wrong_suffixes_are_refused_and_nothing_is_added(suffixes: Any) -> None:
    registry = PluginRegistry()
    with pytest.raises(PluginError, match="wrong suffixes"):
        registry.add_exporter(CsvExporter(suffixes=suffixes))
    assert registry.exporters == {}


@pytest.mark.parametrize("field", ["id", "title"])
def test_extension_needs_an_id_and_a_title(field: str) -> None:
    values: dict[str, Any] = {field: None}
    with pytest.raises(PluginError, match=f"has no {field}"):
        PluginRegistry().add_exporter(CsvExporter(**values))


def test_remains_of_pip_are_no_problem(folder: Path) -> None:
    (folder / "~umpy-1.0.dist-info").mkdir(parents=True)
    assert load_plugins(folder)[1] == []


def test_reason_of_a_broken_plugin_is_logged(
    folder: Path, caplog: pytest.LogCaptureFixture
) -> None:
    install(folder, "ariwire_log", "raise RuntimeError('boom')")
    with caplog.at_level("DEBUG"):
        load_plugins(folder)
    assert "Traceback" in caplog.text


@pytest.mark.long
def test_broken_plugin_is_one_line_for_the_user(folder: Path) -> None:
    extra = "raise RuntimeError('boom')"
    install(folder, "ariwire_crash", PLUGIN.format(id="crash", api=">=0.1", extra=extra))
    # A separate process, because pytest replaces the log handler that prints to the user.
    command = (sys.executable, "-m", "ariwire.cli", "plugins")
    done = subprocess.run(command, capture_output=True, encoding="utf-8", check=True)
    assert done.stderr == "warning: plugin ariwire_crash is skipped: boom\n"
    assert "drawing_exporters: svg" in done.stdout


def test_id_conflict_between_plugins() -> None:
    first, second = PluginRegistry(), PluginRegistry()
    first.add_exporter(CsvExporter())
    second.add_exporter(CsvExporter())
    with pytest.raises(PluginError, match="'csv' is already used"):
        first.merge(second)


def test_protocols_accept_frozen_dataclasses() -> None:
    exporter: Exporter = CsvExporter()
    registry: Registry = PluginRegistry()
    registry.add_exporter(exporter)


def test_current_api_is_accepted() -> None:
    check_api(">=0.1,<0.2")


def test_api_version_that_is_no_text() -> None:
    requires: Any = 0.1
    with pytest.raises(PluginError, match=r"wrong requires_api 0\.1"):
        check_api(requires)


def test_suffix_selects_the_plugin() -> None:
    assert for_suffix([CsvExporter()], Path("BOM.CSV"), "export").id == "csv"
    with pytest.raises(DataError, match=r"a\.pdf: no plugin to export .*available: \.csv"):
        for_suffix([CsvExporter()], Path("a.pdf"), "export")


def test_external_plugin_does_not_turn_off_a_built_in_one(folder: Path) -> None:
    extra = "registry.add_style(type('S', (), {'id': 'sheet', 'title': 'S'})())"
    install(folder, "a_first", PLUGIN.format(id="other", api=">=0.1", extra=extra))
    registry, problems = load_plugins(folder)
    assert problems == ["plugin a_first is skipped: id 'sheet' is already used by another plugin"]
    assert registry.plugin_of(registry.styles["sheet"]) != "Test"
    assert "bom-excel" in registry.exporters


def test_two_plugins_for_one_kind_of_files_are_told(folder: Path) -> None:
    extra = (
        "registry.add_importer(type('I', (), "
        "{'id': 'mine', 'title': 'M', 'suffixes': ('.yml', '.abc')})())"
    )
    install(folder, "a_second", PLUGIN.format(id="other", api=">=0.1", extra=extra))
    registry, problems = load_plugins(folder)
    assert problems == ["several plugins are for .yml files (wireviz, mine), wireviz is used"]
    assert for_suffix(registry.importers.values(), Path("a.yml"), "import").id == "wireviz"
    assert for_suffix(registry.importers.values(), Path("a.abc"), "import").id == "mine"


def test_large_libraries_wait_for_an_export() -> None:
    code = (
        "import sys, pathlib; from ariwire import services; "
        "services.open_workspace(pathlib.Path('nowhere')); "
        "large = {'numpy', 'openpyxl', 'ezdxf', 'reportlab'}; "
        "print(sorted(large & set(sys.modules)))"
    )
    done = subprocess.run((sys.executable, "-c", code), capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]", "each of them makes the start slower and takes memory"
