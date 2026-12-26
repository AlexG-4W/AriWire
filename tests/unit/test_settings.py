"""Settings of the user."""

import json
from pathlib import Path

import pytest

from ariwire import services
from ariwire.core.base import DataError
from ariwire.core.model import DrawingOptions, ExtraPlace, Harness, Slack
from ariwire.core.validation import Issue
from ariwire.io.settings import FILE, UserSettings, load_settings, save_settings

FIXTURES = Path(__file__).parents[1] / "fixtures"


def test_missing_file_gives_the_defaults(tmp_path: Path) -> None:
    assert load_settings(tmp_path / "none") == UserSettings()


def test_settings_survive_a_round_trip(tmp_path: Path) -> None:
    settings = UserSettings(company="Тест", logo="C:/логотип.svg")
    save_settings(settings, tmp_path / "new/folder")
    assert load_settings(tmp_path / "new/folder") == settings


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{", "not valid JSON"),
        ("[]", "Input should be an object"),
        ("[" * 100_000, "not valid JSON"),
        ('{"company": ' + "9" * 5000 + "}", "not valid JSON"),
    ],
)
def test_wrong_settings_are_explained_and_do_not_stop_the_program(
    tmp_path: Path, text: str, message: str
) -> None:
    (tmp_path / FILE).write_text(text, encoding="utf-8")
    with pytest.raises(DataError, match=rf"settings\.json: .*{message}"):
        load_settings(tmp_path)
    workspace = services.open_workspace(tmp_path)
    assert workspace.company.name == ""
    assert len(workspace.problems) == 1


def test_impossible_path_of_the_logo_is_a_warning(tmp_path: Path) -> None:
    (tmp_path / FILE).write_text('{"company": "A", "logo": "a\\u0000.svg"}', encoding="utf-8")
    workspace = services.open_workspace(tmp_path)
    assert workspace.company.name == "A"
    assert any(problem.startswith("logo: ") for problem in workspace.problems)


def test_two_windows_keep_the_settings_of_each_other(home: Path) -> None:
    first, second = services.open_workspace(home), services.open_workspace(home)
    services.change_settings(second, home, {"company": "ACME", "author": "A. Writer"})
    first = services.remember_project(first, home, Path("a.ariwire"))
    assert (first.settings.company, first.settings.author) == ("ACME", "A. Writer")
    assert first.company.name == "ACME"
    services.remember_project(second, home, Path("b.ariwire"))
    names = [Path(name).name for name in load_settings(home).recent]
    assert names == ["b.ariwire", "a.ariwire"]


def test_settings_that_cannot_be_read_are_not_replaced(home: Path) -> None:
    file = home / "settings.json"
    file.write_text('{"company": "ACME",', encoding="utf-8")
    before = file.read_bytes()
    workspace = services.open_workspace(home)
    workspace = services.remember_project(workspace, home, Path("a.ariwire"))
    assert len(workspace.settings.recent) == 1, "it is known until the program ends"
    assert file.read_bytes() == before
    services.change_settings(workspace, home, {"author": "A. Writer"})
    assert load_settings(home).author == "A. Writer"
    assert (home / "settings.old.json").read_bytes() == before


FUTURE = """{
  "company": "ACME", "author": "A. Writer", "theme": "contrast", "sheet": "A5",
  "from_the_future": {"grid": [1, 2.5, null]}
}"""


def test_settings_of_a_newer_program_are_read_as_far_as_possible(home: Path) -> None:
    (home / FILE).write_text(FUTURE, encoding="utf-8")
    workspace = services.open_workspace(home)
    settings = workspace.settings
    assert (settings.company, settings.author) == ("ACME", "A. Writer")
    assert workspace.company.name == "ACME"
    assert (settings.theme, settings.sheet) == ("system", None)
    starts = (
        "theme: Input should be 'system'",
        "sheet: Input should be 'A4'",
        "from_the_future: Extra inputs are not permitted",
    )
    assert len(workspace.problems) == len(starts)
    for problem, start in zip(workspace.problems, starts, strict=True):
        assert problem.startswith(f"settings.json: {start}")


def test_settings_of_a_newer_program_are_kept(home: Path) -> None:
    file = home / FILE
    file.write_text(FUTURE, encoding="utf-8")
    old = json.loads(FUTURE)
    workspace = services.open_workspace(home)
    workspace = services.remember_project(workspace, home, Path("a.ariwire"))
    workspace = services.change_settings(workspace, home, {"author": "B. Writer"})
    now = json.loads(file.read_text(encoding="utf-8"))
    assert {name: now[name] for name in old} == {**old, "author": "B. Writer"}
    assert len(now["recent"]) == 1
    assert not (home / "settings.old.json").exists()

    # A value chosen here replaces the one that the other version has written.
    services.change_settings(workspace, home, {"theme": "dark"})
    now = json.loads(file.read_text(encoding="utf-8"))
    assert (now["theme"], now["sheet"]) == ("dark", "A5")
    assert load_settings(home).theme == "dark"


def test_what_the_program_remembers_does_not_replace_the_unknown(home: Path) -> None:
    """Values that the user has not changed must stay readable for a newer program."""
    old = {"recent": [{"path": "a.ariwire", "pinned": True}], "export_format": {"id": "pdf"}}
    (home / FILE).write_text(json.dumps(old), encoding="utf-8")
    workspace = services.open_workspace(home)
    workspace = services.remember_project(workspace, home, Path("b.ariwire"))
    assert len(workspace.settings.recent) == 1, "it is known until the program ends"
    values = {"export_format": "drawing/svg"}
    workspace = services.change_settings(workspace, home, values, by_user=False)
    assert workspace.settings.export_format == "drawing/svg"
    now = json.loads((home / FILE).read_text(encoding="utf-8"))
    assert {name: now[name] for name in old} == old


def test_misspelt_setting_is_told_and_does_not_hide_the_others(home: Path) -> None:
    (home / FILE).write_text('{"compani": "A", "author": "B"}', encoding="utf-8")
    workspace = services.open_workspace(home)
    assert workspace.settings.author == "B"
    assert workspace.problems == ("settings.json: compani: Extra inputs are not permitted",)


def test_wrong_logo_is_refused(home: Path, tmp_path: Path) -> None:
    workspace = services.open_workspace(home)
    broken = tmp_path / "broken.svg"
    broken.write_text("<svg", encoding="utf-8")
    for path in (broken, tmp_path / "missing.svg"):
        with pytest.raises(DataError, match="logo"):
            services.change_settings(workspace, home, {"logo": str(path)})
    assert not (home / "settings.json").exists()


def test_new_project_takes_what_the_user_has_chosen() -> None:
    settings = UserSettings(
        author="Test",
        sheet="A3",
        label_template="{wire}",
        drawing_language="ru",
        extra_place=ExtraPlace.SPLICE,
    )
    harness = services.new_project(settings, "New")
    assert (harness.author, harness.label_template) == ("Test", "{wire}")
    assert (harness.drawing.sheet, harness.drawing.language) == ("A3", "ru")
    assert harness.slack.extra_length_place is ExtraPlace.SPLICE
    assert services.new_project(UserSettings(), "New").slack == Slack()


class OwnLook:
    """An importer whose files contain drawing options."""

    id = "own-look"
    title = "Test"
    suffixes = (".own",)

    def load(self, path: Path) -> tuple[Harness, list[Issue]]:
        drawing = DrawingOptions(look=1, language="ru")
        return Harness(name=path.stem, drawing=drawing, slack=Slack(percent=5.0)), []


def test_imported_project_is_a_new_one_too(workspace: services.Workspace, home: Path) -> None:
    source = FIXTURES / "wireviz/two-connectors.yml"
    harness, _ = services.read_foreign(workspace, source)
    new = services.new_project(workspace.settings, "New")
    assert harness.drawing == new.drawing
    assert harness.drawing.look == 2
    values = {"sheet": "A3", "label_template": "{wire}", "extra_place": ExtraPlace.SPLICE}
    workspace = services.change_settings(workspace, home, values)
    harness, _ = services.read_foreign(workspace, source, "ru")
    assert (harness.drawing.sheet, harness.drawing.language) == ("A3", "ru")
    assert (harness.label_template, harness.slack.extra_length_place) == (
        "{wire}",
        ExtraPlace.SPLICE,
    )


def test_importer_may_know_better_how_to_draw(workspace: services.Workspace, home: Path) -> None:
    workspace.registry.add_importer(OwnLook())
    (home / "a.own").write_text("", encoding="utf-8")
    harness, _ = services.read_foreign(workspace, home / "a.own")
    assert (harness.drawing.look, harness.drawing.language) == (1, "ru")
    assert harness.slack.percent == 5
