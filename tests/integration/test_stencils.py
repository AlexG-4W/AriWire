"""From a Visio stencil to a library that the program loads."""

import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from tools.make_test_stencil import Master, Shape, box, data, place, stencil

from ariwire import cli, services
from ariwire.core.base import DataError
from ariwire.core.parts import CableType, ConnectorType, Core, ForeignLibrary, Pin
from ariwire.core.validation import Issue, Severity
from ariwire.library import svg_picture
from ariwire.library.package import FORMAT_VERSION, read_library

STENCILS = Path(__file__).parents[1] / "fixtures/stencils"
TWO = str(STENCILS / "synthetic-2-shapes.vssx")


def test_stencil_becomes_a_library_of_the_user(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["import-library", TWO]) == 0
    printed = capsys.readouterr()
    folder = home / "libraries/synthetic-2-shapes"
    assert printed.out.strip() == str(folder)
    assert "not imported, field Price" in printed.err
    assert {path.relative_to(folder).as_posix() for path in folder.rglob("*.*")} == {
        "library.toml",
        "connectors/TEST-PLUG-3.yaml",
        "connectors/Test socket.yaml",
        "images/TEST-PLUG-3.svg",
        "images/Test socket.svg",
    }
    found = services.open_workspace(home).catalog.connector("TEST-PLUG-3")
    [source] = services.open_workspace(home).registry.library_sources.values()
    original = source.read(Path(TWO))[0].connectors[0]
    assert found is not None
    assert found.model_copy(update={"image": None}) == original, "nothing is lost on the way"
    assert cli.main(["parts"]) == 0
    assert "TEST-PLUG-3  Made up for tests" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["geometry", "photos"])
def test_every_picture_survives_the_way_through_the_library(
    tmp_path: Path, home: Path, name: str
) -> None:
    workspace = services.open_workspace(home)
    source = STENCILS / f"synthetic-{name}.vssx"
    library, _ = services.read_foreign_library(workspace, source)
    folder, _ = services.import_library(workspace, home, source, tmp_path / "out")
    back = {part.part_number: part.picture for part in read_library(folder).connectors}
    assert back == {part.part_number: part.picture for part in library.connectors}


def test_existing_folder_is_safe(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "letter.txt").write_text("mine", encoding="utf-8")
    command = ["import-library", TWO, "-o", str(folder)]
    for more in ([], ["--force"]):
        assert cli.main([*command, *more]) == 1
        assert "the folder has other files" in capsys.readouterr().err
    assert [path.name for path in folder.iterdir()] == ["letter.txt"]

    (folder / "letter.txt").unlink()
    assert cli.main(command) == 0
    assert cli.main(command) == 1
    assert "already exists; add --force" in capsys.readouterr().err
    own = folder / "connectors/OWN.yaml"
    shutil.copy(folder / "connectors/Test socket.yaml", own)
    assert cli.main([*command, "--force"]) == 0
    # OWN.yaml sorts first, so it is the file in use and the new type is written there.
    assert "files of an earlier import are still there: Test socket.yaml" in capsys.readouterr().err
    assert own.exists(), "nothing is deleted"


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["import-library", "{none}.vssx"], "there is no such file"),
        (["import-library", "{none}.txt"], "no plugin to read types from this file"),
        (["import-library", TWO, "-o", "{none}/deep"], "there is no such folder"),
        (["import-library", str(STENCILS / "synthetic-old-format.vss")], "save it as .vssx"),
        (["inspect-stencil", "{none}.vssx"], "there is no such file"),
        (["inspect-stencil", "{none}.txt"], "no plugin to describe this file"),
    ],
)
def test_mistakes_are_explained(
    tmp_path: Path,
    home: Path,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    message: str,
) -> None:
    none = str(tmp_path / "none")
    assert cli.main([argument.replace("{none}", none) for argument in arguments]) == 1
    assert message in capsys.readouterr().err
    assert not (home / "libraries").exists()


def test_description_can_be_sent_to_others(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["inspect-stencil", TWO]) == 0
    printed = capsys.readouterr().out
    assert "master 1\n" in printed
    assert "Test plug" not in printed
    assert cli.main(["inspect-stencil", TWO, "--names"]) == 0
    assert "master 1 Test plug" in capsys.readouterr().out


def test_similar_part_numbers_get_files_of_their_own(tmp_path: Path, home: Path) -> None:
    shapes = [
        Shape(place(5, 5, 10, 10), [({}, box(10, 10))], data=[data("PN", number)])
        for number in ("A/1", "A:1", "a_1", "CON")
    ]
    source = tmp_path / "s.vssx"
    source.write_bytes(stencil([Master(f"M{at}", [shape]) for at, shape in enumerate(shapes)]))
    folder, _ = services.import_library(services.open_workspace(home), home, source)
    parts = {part.part_number: part.image for part in read_library(folder).connectors}
    assert parts == {
        "A/1": "images/A_1.svg",
        "A:1": "images/A_1-2.svg",
        "a_1": "images/a_1-3.svg",
        "CON": "images/_CON.svg",
    }


def test_too_large_picture_is_left_out_with_a_warning(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(svg_picture, "MAX_BYTES", 400)
    folder, issues = services.import_library(services.open_workspace(home), home, Path(TWO))
    pictures = [part.picture is not None for part in read_library(folder).connectors]
    assert pictures == [False, True], "the picture of the plug has more shapes"
    assert [issue.message for issue in issues if "too large" in issue.message] == [
        "synthetic-2-shapes.vssx: images/TEST-PLUG-3.svg: the image is too large"
    ]


def plug(number: str, contacts: int) -> Master:
    fields = [data("PN", number), data("Pins", contacts)]
    return Master(number, [Shape(place(5, 5, 10, 10), [({}, box(10, 10))], data=fields)])


def test_own_types_are_never_replaced(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = services.open_workspace(home)
    own = ConnectorType(part_number="A-1", description="made by hand", pins=(Pin(number="1"),))
    services.save_part(workspace, home, own)
    source = tmp_path / "my-parts.vssx"
    source.write_bytes(stencil([plug("A-1", 3)]))
    folder = str(home / "libraries/My-Parts")
    for more in ([], ["--force"], ["--force", "-o", folder]):
        assert cli.main(["import-library", str(source), *more]) == 1
        printed = capsys.readouterr().err
        assert "is for your own types; choose another folder with -o" in printed
        assert "--force" not in printed
    found = services.open_workspace(home).catalog.connector("A-1")
    assert found is not None
    assert found.description == "made by hand"


def test_new_version_of_a_stencil_wins_over_the_old_one(tmp_path: Path, home: Path) -> None:
    source = tmp_path / "s.vssx"
    source.write_bytes(stencil([plug("A:1", 2), plug("A/1", 2)]))
    services.import_library(services.open_workspace(home), home, source)
    source.write_bytes(stencil([plug("A/1", 5)]))
    workspace = services.open_workspace(home)
    folder, issues = services.import_library(workspace, home, source, force=True)
    found = services.open_workspace(home).catalog.connector("A/1")
    assert found is not None
    assert len(found.pins) == 5
    assert any("still there: A_1.yaml" in issue.message for issue in issues), "the type A:1"
    parts = [part.part_number for part in read_library(folder).connectors]
    assert sorted(parts) == ["A/1", "A:1"]


@pytest.mark.parametrize("force", [False, True])
def test_failed_import_changes_nothing(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch, force: bool
) -> None:
    source = tmp_path / "s.vssx"
    folder = home / "libraries/s"
    workspace = services.open_workspace(home)
    if force:
        source.write_bytes(stencil([plug("A", 2), plug("B", 2)]))
        services.import_library(workspace, home, source)
        (folder / "notes.txt").write_text("mine", encoding="utf-8")
    before = {path: path.read_bytes() for path in folder.rglob("*.*")}
    source.write_bytes(stencil([plug("A", 7), plug("B", 7)]))

    written: list[Path] = []

    def full(path: Path, content: bytes) -> None:
        written.append(path)
        if len(written) == 8:
            raise OSError(28, "No space left on device")
        path.write_bytes(content)

    with monkeypatch.context() as patch:
        patch.setattr(services, "replace_file", full)
        with pytest.raises(OSError, match="No space"):
            services.import_library(workspace, home, source, force=force)
    assert {path: path.read_bytes() for path in folder.rglob("*.*")} == before
    assert not list((home / "libraries").glob(".*")), "no draft is left"

    # The next import works as usual, and other files stay.
    services.import_library(workspace, home, source, force=force)
    found = {part.part_number: len(part.pins) for part in read_library(folder).connectors}
    assert found == {"A": 7, "B": 7}
    assert (folder / "notes.txt").exists() == force


def test_folder_that_cannot_be_exchanged_stays(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "s.vssx"
    source.write_bytes(stencil([plug("A", 2)]))
    workspace = services.open_workspace(home)
    folder, _ = services.import_library(workspace, home, source)
    source.write_bytes(stencil([plug("A", 7)]))
    rename = Path.rename

    def busy(self: Path, target: Path) -> Path:
        if target == folder and self.name == "new":
            raise PermissionError(13, "Permission denied")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", busy)
    with pytest.raises(PermissionError):
        services.import_library(workspace, home, source, force=True)
    [part] = read_library(folder).connectors
    assert len(part.pins) == 2, "the old library is back"


def test_cables_of_a_foreign_library_are_written_too(tmp_path: Path, home: Path) -> None:
    cable = CableType(part_number="K", cores=(Core(id="1", color="RD"),))
    workspace = services.open_workspace(home)
    workspace.registry.add_library_source(OddSource((ForeignLibrary("a", "A", (), (cable,)), [])))
    source = tmp_path / "a.odd"
    source.write_text("", encoding="utf-8")
    folder, _ = services.import_library(workspace, home, source)
    library = read_library(folder)
    assert library.cables == (cable,)
    assert library.manifest.model_dump() == {
        **{"id": "a", "name": "A", "version": "1", "source": "", "license": "not specified"},
        "format_version": FORMAT_VERSION,
    }


def test_description_says_nothing_about_other_libraries(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / "libraries/secret").mkdir(parents=True)
    assert cli.main(["inspect-stencil", TWO]) == 0
    printed = capsys.readouterr()
    assert "secret" not in printed.out + printed.err


class OddSource:
    """A plugin that returns the given result, whatever its type."""

    id = "odd"
    title = "Odd"
    suffixes = (".odd",)

    def __init__(self, result: Any) -> None:
        self.result = result

    def read(self, path: Path) -> tuple[ForeignLibrary, list[Issue]]:
        found: tuple[ForeignLibrary, list[Issue]] = self.result
        return found


def test_library_of_a_plugin_is_checked_before_it_is_written(tmp_path: Path, home: Path) -> None:
    source = tmp_path / "a.odd"
    source.write_text("", encoding="utf-8")
    foreign = "not-imported"
    wrong: Any = ConnectorType(part_number="A", pins=(Pin(number="1"),))
    twice = ConnectorType(part_number="A", pins=(Pin(number="1"), Pin(number="1")))
    for result, message in (
        (None, "returned NoneType"),
        ((ForeignLibrary("a", "A", (twice,)), []), "pin 1 is defined more than once"),
        (
            (ForeignLibrary("a", "A", cables=(wrong,)), []),
            "cables: ConnectorType instead",
        ),
        ((ForeignLibrary("a", "A", wrong), []), "plugin Odd failed in odd: TypeError"),
        ((ForeignLibrary("", "A"), []), r"a\.odd: id: String should have at least 1 character"),
        (
            (ForeignLibrary("a", "A"), [Issue(Severity.WARNING, foreign, "", "")]),
            "plugin Odd failed in odd: ValueError: the code 'not-imported' must begin with 'odd.'",
        ),
    ):
        workspace = services.open_workspace(home)
        workspace.registry.add_library_source(OddSource(result))
        with pytest.raises(DataError, match=message):
            services.import_library(workspace, home, source)
    assert not (home / "libraries").exists()


@pytest.mark.real_data
def test_real_stencils_are_read(tmp_path: Path, home: Path) -> None:
    folder = Path(os.environ["ARIWIRE_REAL_STENCILS"])
    files = [
        path for path in sorted(folder.rglob("*")) if path.suffix.lower() in {".vssx", ".vssm"}
    ]
    assert files, "the folder has no stencils"
    workspace = services.open_workspace(home)
    for number, path in enumerate(files):
        target, issues = services.import_library(workspace, home, path, tmp_path / str(number))
        parts = read_library(target).connectors
        assert parts
        # Messages give only the number of the file, because names may be confidential.
        # Stencils with photos may have no lines to import.
        has_images = any("not imported, image" in issue.message for issue in issues)
        is_drawn = any(part.picture for part in parts)
        assert is_drawn or has_images, f"file {number}: there is no picture and no reason for it"


def test_library_is_not_made_in_the_present_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = str(STENCILS / "synthetic-2-shapes.vssx")
    monkeypatch.chdir(tmp_path)
    assert cli.main(["import-library", source, "-o", "."]) == 1
    assert "the program works in this folder; choose another one" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == [tmp_path / "home"]


@pytest.mark.parametrize("failure", [KeyboardInterrupt, PermissionError])
def test_old_library_survives_any_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: type[BaseException]
) -> None:
    folder = tmp_path / "plugs"
    (folder / "connectors").mkdir(parents=True)
    mine = folder / "connectors/mine.yaml"
    mine.write_text("part_number: MINE", encoding="utf-8")
    rename = Path.rename

    def fail_twice(path: Path, target: Path) -> Path:
        if path.name == "new" or path.name.endswith("-old"):
            raise failure  # neither the new folder can be moved in nor the old one back
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_twice)
    with pytest.raises(failure):
        services._exchange(folder, {"library.toml": b"new"})
    [left] = tmp_path.rglob("mine.yaml")
    assert left.read_text(encoding="utf-8") == "part_number: MINE", "nothing has cleaned it up"


def test_library_that_could_not_be_read_again_is_not_written(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = home / "libraries/synthetic-photos"
    source = STENCILS / "synthetic-photos.vssx"
    services.import_library(services.open_workspace(home), home, source)
    before = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
    monkeypatch.setattr(services, "is_too_large", lambda sizes: sum(sizes) > 1000)
    message = r"synthetic-photos(\.vssx)?: the library is too large"
    with pytest.raises(DataError, match=message):
        services.import_library(services.open_workspace(home), home, source, force=True)
    assert {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()} == before


def test_files_of_the_user_count_as_well(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = home / "libraries/synthetic-photos"
    source = STENCILS / "synthetic-photos.vssx"
    services.import_library(services.open_workspace(home), home, source)
    size = sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
    monkeypatch.setattr(services, "is_too_large", lambda sizes: sum(sizes) > size + 100)
    services.import_library(services.open_workspace(home), home, source, force=True)
    (folder / "images/own.svg").write_bytes(bytes(200))
    with pytest.raises(DataError, match=r"^synthetic-photos: the library is too large$"):
        services.import_library(services.open_workspace(home), home, source, force=True)
