"""The .ariwire format: round trip, schema, clear errors, migrations."""

import json
from pathlib import Path
from typing import cast

import jsonschema
import pytest

from ariwire.core.base import DataError
from ariwire.core.model import ExtraPlace, Harness
from ariwire.core.picture import PictureArc
from ariwire.core.validation import has_errors, validate
from ariwire.io import project_file
from ariwire.io.migrations import MIGRATIONS, Migration, RawProject, migrate

FIXTURES = Path(__file__).parents[1] / "fixtures"
SCHEMAS = Path(__file__).parents[2] / "schemas"
PROJECTS = [*sorted((FIXTURES / "projects").glob("*.ariwire")), FIXTURES / "photos/photo.ariwire"]


@pytest.mark.parametrize("path", PROJECTS, ids=lambda path: path.stem)
def test_project_survives_a_round_trip(path: Path) -> None:
    assert project_file.dumps(project_file.load(path)) == path.read_text(encoding="utf-8")


@pytest.mark.parametrize("path", PROJECTS, ids=lambda path: path.stem)
def test_project_matches_the_published_schema(path: Path) -> None:
    name = f"project.v{project_file.SCHEMA_VERSION}.schema.json"
    schema = json.loads((SCHEMAS / name).read_text(encoding="utf-8"))
    jsonschema.validate(json.loads(path.read_text(encoding="utf-8")), schema)


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("broken-json", "not valid JSON"),
        ("broken-newer-schema", "made by a newer AriWire"),
        ("broken-other-format", "not an AriWire project"),
        ("broken-extra-field", r"harness\.conectors"),
        ("broken-repeated-key", 'the key "name" is repeated'),
        ("broken-negative-length", r"harness\.segments\.0\.length_mm: .*greater than 0"),
    ],
)
def test_broken_file_gives_a_clear_error(name: str, message: str) -> None:
    with pytest.raises(DataError, match=rf"^{name}\.ariwire: .*{message}"):
        project_file.load(FIXTURES / f"broken/{name}.ariwire")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[" * 200_000, "nested too deeply"),
        ("[" * 20_000 + "]" * 20_000, "nested too deeply"),
        ('{"schema_version": ' + "1" * 5000 + "}", "a number is too long"),
    ],
    ids=["open brackets", "closed brackets", "long number"],
)
def test_extreme_file_gives_a_clear_error(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "a.ariwire"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(DataError, match=rf"^a\.ariwire: {message}"):
        project_file.load(path)


def test_every_broken_file_has_a_test() -> None:
    names = {path.stem for path in (FIXTURES / "broken").glob("broken-*")}
    assert len(names) == 6, "add the new file to test_broken_file_gives_a_clear_error"


def test_invalid_file_opens_but_does_not_validate() -> None:
    harness = project_file.load(FIXTURES / "broken/invalid-unknown-pin.ariwire")
    assert has_errors(validate(harness))


@pytest.mark.parametrize("version", ["1", 0, True, None, 1.0])
def test_wrong_schema_version(version: object) -> None:
    with pytest.raises(DataError, match="schema_version"):
        project_file.loads(json.dumps({"format": "ariwire", "schema_version": version}))


def test_file_in_another_encoding(tmp_path: Path) -> None:
    path = tmp_path / "a.ariwire"
    path.write_bytes("Жгут".encode("cp1251"))
    with pytest.raises(DataError, match="not UTF-8"):
        project_file.load(path)


def test_byte_order_mark_is_ignored(tmp_path: Path, minimal: Harness) -> None:
    path = tmp_path / "a.ariwire"
    path.write_text(project_file.dumps(minimal), encoding="utf-8-sig")
    assert project_file.load(path) == minimal


def test_save_replaces_the_file_and_leaves_no_trace(tmp_path: Path, minimal: Harness) -> None:
    path = tmp_path / "жгут.ariwire"
    path.write_text("old", encoding="utf-8")
    project_file.save(minimal, path)
    assert project_file.load(path) == minimal
    assert [item.name for item in tmp_path.iterdir() if item.is_file()] == [path.name]


def test_failed_save_leaves_no_trace(tmp_path: Path, minimal: Harness) -> None:
    # A folder cannot be replaced on any system, so it stands for a file that is busy on Windows.
    path = tmp_path / "busy.ariwire"
    path.mkdir()
    with pytest.raises((DataError, OSError), match="busy"):
        project_file.save(minimal, path)
    assert [item.name for item in tmp_path.iterdir() if item.is_file()] == []


def test_save_does_not_touch_a_file_with_a_similar_name(tmp_path: Path, minimal: Harness) -> None:
    other = tmp_path / "a.ariwire.tmp"
    other.write_text("mine", encoding="utf-8")
    project_file.save(minimal, tmp_path / "a.ariwire")
    assert other.read_text(encoding="utf-8") == "mine"


def test_every_old_schema_has_a_migration_and_a_sample() -> None:
    old = set(range(1, project_file.SCHEMA_VERSION))
    assert set(MIGRATIONS) == old
    samples = (FIXTURES / "projects-old").glob("v*.ariwire")
    assert {int(path.stem.removeprefix("v")) for path in samples} == old


@pytest.mark.parametrize(
    ("harness", "reason"),
    [
        ({}, "KeyError: 'harness'"),
        ({"harness": []}, "TypeError: "),
        ({"harness": {"segments": [{"id": "S1"}]}}, "KeyError: 'length'"),
        ({"harness": {"segments": [{"length": "long"}]}}, "ValueError: "),
        ({"harness": {"segments": None}}, "TypeError: "),
        ({"harness": {"segments": [{"length": 1e999}]}}, "OverflowError: "),
    ],
)
def test_damaged_old_file_gives_a_clear_error(
    monkeypatch: pytest.MonkeyPatch, harness: RawProject, reason: str
) -> None:
    """A migration step gets data before their validation, so it may fail in any way."""

    def step(data: RawProject) -> RawProject:
        old = data["harness"]
        segments = [{"length_mm": round(float(item["length"]))} for item in old["segments"]]
        return {**data, "harness": {**old, "segments": segments}}

    newest = project_file.SCHEMA_VERSION
    monkeypatch.setitem(cast(dict[int, Migration], MIGRATIONS), newest, step)
    monkeypatch.setattr(project_file, "SCHEMA_VERSION", newest + 1)
    text = json.dumps({"format": "ariwire", "schema_version": newest, **harness})
    message = rf"^a\.ariwire: cannot be converted from schema {newest}: {reason}"
    with pytest.raises(DataError, match=message):
        project_file.loads(text, "a.ariwire")


def test_forgotten_step_is_not_blamed_on_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    newest = project_file.SCHEMA_VERSION
    monkeypatch.setattr(project_file, "SCHEMA_VERSION", newest + 1)
    with pytest.raises(KeyError):
        project_file.loads(json.dumps({"format": "ariwire", "schema_version": newest}))


def test_sample_of_schema_1_keeps_everything() -> None:
    old = project_file.load(FIXTURES / "projects-old/v1.ariwire")
    assert old.slack.extra_length_place is ExtraPlace.SPLICE
    new = project_file.load(FIXTURES / "projects/test-bench.ariwire")
    place = {"extra_length_place": ExtraPlace.SPLICE}
    assert old == new.model_copy(update={"slack": new.slack.model_copy(update=place)})


@pytest.mark.parametrize(
    ("drawing", "look", "language"),
    [
        ({}, 1, "en"),
        ({"drawing": {"language": "ru"}}, 1, "ru"),
        ({"drawing": {"look": 1}}, 1, "en"),
        ({"drawing": {"look": 2, "language": "ru"}}, 2, "ru"),
    ],
)
def test_old_drawing_keeps_its_look(drawing: RawProject, look: int, language: str) -> None:
    harness = {"name": "A", **drawing}
    text = json.dumps({"format": "ariwire", "schema_version": 1, "harness": harness})
    options = project_file.loads(text).drawing
    assert (options.look, options.language) == (look, language)


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [(0, 90, 90), (10, 10, 10.001), (90, 0, 360), (0, 720, 360), (5, 365.001, 365), (0, -360, 360)],
)
def test_arcs_of_schema_1_are_repaired(start: float, end: float, expected: float) -> None:
    """Schema 1 allows an arc without a length; such a project must still open."""
    data = json.loads((FIXTURES / "projects-old/v1.ariwire").read_text(encoding="utf-8"))
    arc = {"kind": "arc", "x": 1, "y": 1, "radius": 60, "start": start, "end": end}
    text = {"kind": "text", "x": 1, "y": 1, "text": "X1"}
    picture = {"width": 5, "height": 5, "shapes": [text, arc]}
    data["harness"]["connector_types"][0]["picture"] = picture
    found = project_file.loads(json.dumps(data)).connector_types[0].picture
    assert found is not None
    assert isinstance(found.shapes[1], PictureArc)
    assert found.shapes[1].end == pytest.approx(expected)


def test_new_project_without_options_has_the_new_look() -> None:
    text = json.dumps({"format": "ariwire", "schema_version": 2, "harness": {"name": "A"}})
    assert project_file.loads(text).drawing.look == 2


@pytest.mark.parametrize(
    "change", [{"format": None}, {"schema_version": None}, {"schema_version": 99}]
)
def test_published_schema_refuses_what_the_program_refuses(change: RawProject) -> None:
    newest = project_file.SCHEMA_VERSION
    data = {"format": "ariwire", "schema_version": newest, "harness": {"name": "A"}}
    schema = json.loads((SCHEMAS / f"project.v{newest}.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(data, schema)
    wrong = {name: value for name, value in {**data, **change}.items() if value is not None}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(wrong, schema)
    with pytest.raises(DataError):
        project_file.loads(json.dumps(wrong))


def test_migrations_run_in_order() -> None:
    def first(data: RawProject) -> RawProject:
        return {**data, "steps": ["1 to 2"]}

    def second(data: RawProject) -> RawProject:
        return {**data, "steps": [*data["steps"], "2 to 3"]}

    result = migrate({"schema_version": 1}, 3, {1: first, 2: second})
    assert result == {"schema_version": 3, "steps": ["1 to 2", "2 to 3"]}
