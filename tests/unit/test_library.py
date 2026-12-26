"""Parts libraries: folders, ZIP files and hostile content."""

import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest
from tools.make_test_stencil import JPEG, png

from ariwire import services
from ariwire.core import archive, raster, safe_yaml
from ariwire.core.base import DataError
from ariwire.core.parts import ConnectorType, Pin
from ariwire.core.picture import PictureImage
from ariwire.core.raster import look
from ariwire.library.catalog import load_catalog
from ariwire.library.package import read_library
from ariwire.services import Workspace

FIXTURES = Path(__file__).parents[1] / "fixtures"
MANIFEST = 'id = "a"\nname = "A"\nversion = "1"\nformat_version = 1\nlicense = "MIT"\n'
RELAY = (
    'part_number: RELAY\npins:\n  - { number: "010", name: NO }\n  - { number: "2", name: ON }\n'
)

CABLE = (
    'part_number: CABLE\ncores:\n  - { id: "1", color: WH, area_mm2: 0.5 }\n'
    '  - { id: "1", color: BN, area_mm2: 0.5 }\n'
)


def write_folder(folder: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return folder


def write_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return path


def test_folder_and_zip_give_the_same_library(tmp_path: Path) -> None:
    files = {
        "library.toml": MANIFEST,
        "connectors/relay.yaml": RELAY + "image: images/relay.svg\n",
        "images/relay.svg": "<svg/>",
    }
    from_folder = read_library(write_folder(tmp_path / "a", files))
    assert from_folder == read_library(write_zip(tmp_path / "a.zip", files))
    assert from_folder.images == {"images/relay.svg": b"<svg/>"}


def test_zip_may_hold_one_top_folder(tmp_path: Path) -> None:
    # Windows Explorer packs a folder together with its name.
    image = {"images/relay.svg": "<svg/>"}
    part = {"connectors/relay.yaml": RELAY + "image: images/relay.svg\n"}
    files = {"library.toml": MANIFEST, **part, **image}
    packed = {f"Мои разъёмы/{name}": text for name, text in files.items()}
    library = read_library(write_zip(tmp_path / "a.zip", packed))
    assert library == read_library(write_zip(tmp_path / "b.zip", files))

    two_folders = {**packed, "other/readme.txt": ""}
    with pytest.raises(DataError, match=r"no library\.toml"):
        read_library(write_zip(tmp_path / "c.zip", two_folders))


def test_only_part_files_of_the_top_folders_are_read(tmp_path: Path) -> None:
    names = {
        "connectors/a.yaml": "A",
        "connectors/b.yml": "B",
        "Connectors2/x.yaml": "NO",
        "connectors/c.YAML": "C",
        "connectors/old/d.yaml": "NO",
        "backup/connectors/e.yaml": "NO",
        "connectors/readme.txt": "NO",
    }
    files = {name: RELAY.replace("RELAY", number) for name, number in names.items()}
    files["library.toml"] = MANIFEST
    for library in (
        read_library(write_folder(tmp_path / "a", files)),
        read_library(write_zip(tmp_path / "a.zip", files)),
    ):
        assert [part.part_number for part in library.connectors] == ["A", "B", "C"]


def test_folder_names_do_not_depend_on_case(tmp_path: Path) -> None:
    files = {"library.toml": MANIFEST, "Connectors/a.yaml": RELAY}
    assert len(read_library(write_folder(tmp_path / "a", files)).connectors) == 1


def test_byte_order_mark_is_ignored(tmp_path: Path) -> None:
    # Windows PowerShell 5.1 and some editors write it at the start of UTF-8 files.
    files = {"library.toml": "\ufeff" + MANIFEST, "connectors/relay.yaml": "\ufeff" + RELAY}
    library = read_library(write_folder(tmp_path / "a", files))
    assert library.manifest.id == "a"
    assert library.connectors[0].part_number == "RELAY"


def test_pin_names_no_and_on_stay_text(tmp_path: Path) -> None:
    files = {"library.toml": MANIFEST, "connectors/relay.yaml": RELAY}
    pins = read_library(write_folder(tmp_path / "a", files)).connectors[0].pins
    assert [(pin.number, pin.name) for pin in pins] == [("010", "NO"), ("2", "ON")]


def test_pin_number_without_quotes_is_reported() -> None:
    with pytest.raises(DataError, match=r"connectors/relay\.yaml: pins\.0\.number: .*quotes"):
        read_library(FIXTURES / "libraries/broken-unquoted-pin")


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({"readme.txt": ""}, "no library.toml"),
        ({"library.toml": "id ="}, r"library\.toml"),
        (
            {"library.toml": MANIFEST.replace("= 1", "= 2")},
            r"^a(\.zip)?: made for a newer AriWire \(library format 2, .* reads up to 1\)",
        ),
        (
            {"library.toml": MANIFEST.replace("= 1", "= 2") + 'homepage = "x"\n'},
            "made for a newer AriWire",
        ),
        (
            {"library.toml": MANIFEST.replace("= 1", "= 2") + "released = 2026-12-26\n"},
            "made for a newer AriWire",
        ),
        (
            {"library.toml": MANIFEST.replace("= 1", "= 0")},
            r"library\.toml: format_version: Input should be greater than or equal to 1",
        ),
        ({"library.toml": MANIFEST.replace("= 1", '= "1"')}, r"library\.toml: format_version: "),
        ({"library.toml": MANIFEST + 'homepage = "x"\n'}, r"library\.toml: homepage: Extra"),
        (
            {
                "library.toml": MANIFEST,
                "connectors/a.yaml": RELAY + "picture: { width: 1, height: 1, shapes: [] }\n",
            },
            r"connectors/a\.yaml: picture: Extra",
        ),
        ({"library.toml": 'id = "a"'}, r"name: Field required; .*format_version: Field required"),
        ({"library.toml": MANIFEST, "connectors/a.yaml": "pins: ["}, r"connectors/a\.yaml"),
        (
            {"library.toml": MANIFEST, "connectors/a.yaml": "a: &x [1]\nb: [*x, *x]\n"},
            "aliases",
        ),
        (
            {"library.toml": MANIFEST, "connectors/a.yaml": "!!python/object/apply:os.getcwd []"},
            r"connectors/a\.yaml",
        ),
        (
            {"library.toml": MANIFEST, "connectors/a.yaml": RELAY + "image: ../../secret.txt\n"},
            "is not in the library",
        ),
        (
            {"library.toml": MANIFEST, "connectors/a.yaml": RELAY.replace('"2"', '"010"')},
            r"connectors/a\.yaml: pin 010 is defined more than once",
        ),
        (
            {"library.toml": MANIFEST, "cables/a.yaml": CABLE},
            r"cables/a\.yaml: core 1 is defined more than once",
        ),
        ({"library.toml": "id = " + "[" * 100_000}, r"library\.toml: maximum recursion"),
        ({"library.toml": MANIFEST + "x = " + "1" * 5000}, r"library\.toml: .*5000 digits"),
        ({"library.toml": MANIFEST + "x = 0x" + "f" * 5000}, r"library\.toml: unsupported value"),
        (
            {"library.toml": MANIFEST, "connectors/a.yaml": "part_number: 2024-13-45"},
            r"connectors/a\.yaml: month must be",
        ),
    ],
)
def test_bad_library_gives_a_clear_error(
    tmp_path: Path, files: dict[str, str], message: str
) -> None:
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    with pytest.raises(DataError, match=message):
        read_library(write_folder(tmp_path / "libraries/a", files))
    with pytest.raises(DataError, match=message):
        read_library(write_zip(tmp_path / "a.zip", files))


def test_zip_cannot_write_outside_its_folder(tmp_path: Path) -> None:
    folder = tmp_path / "libraries"
    folder.mkdir()
    path = write_zip(folder / "a.zip", {"library.toml": MANIFEST, "../evil.txt": "evil"})
    read_library(path)
    assert not (tmp_path / "evil.txt").exists()


def test_damaged_zip(tmp_path: Path) -> None:
    path = tmp_path / "a.zip"
    path.write_bytes(b"not a zip")
    with pytest.raises(DataError, match="not a ZIP file"):
        read_library(path)


@pytest.mark.parametrize(
    ("offset", "value", "message"),
    [
        (6, 1, "a.zip: ZIP files with a password are not supported"),
        (8, 99, "a.zip/library.toml: cannot be unpacked: That compression method"),
        (8, zipfile.ZIP_DEFLATED, "a.zip/library.toml: cannot be unpacked"),
        (4, 199, "a.zip: not a ZIP file or a damaged one"),
    ],
    ids=["password", "unknown compression", "damaged data", "future version"],
)
def test_unreadable_zip_is_skipped(tmp_path: Path, offset: int, value: int, message: str) -> None:
    write_folder(tmp_path / "libraries/good", {"library.toml": MANIFEST})
    path = write_zip(tmp_path / "libraries/a.zip", {"library.toml": MANIFEST})
    data = bytearray(path.read_bytes())
    # The central directory has the same fields as the local header, shifted by two bytes.
    for header, shift in ((b"PK\x03\x04", 0), (b"PK\x01\x02", 2)):
        data[data.index(header) + offset + shift] = value
    path.write_bytes(data)
    catalog, problems = load_catalog([tmp_path / "libraries"])
    assert len(catalog.libraries) == 1
    assert len(problems) == 1
    assert problems[0].startswith(message)


def test_folder_that_cannot_be_read_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    write_folder(tmp_path / "libraries/good", {"library.toml": MANIFEST})
    write_folder(tmp_path / "libraries/locked", {"library.toml": MANIFEST})
    real = Path.read_bytes

    def read_bytes(path: Path) -> bytes:
        if path.parent.name == "locked":
            raise PermissionError(5, "Access is denied", str(path))
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    with caplog.at_level("DEBUG"):
        catalog, problems = load_catalog([tmp_path / "libraries"])
    assert len(catalog.libraries) == 1
    assert len(problems) == 1
    assert "Access is denied" in problems[0]
    assert "Traceback" in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="uses icacls, the rights of Windows")
@pytest.mark.parametrize("closed", [".", "connectors"])
def test_closed_folder_is_not_called_empty(tmp_path: Path, closed: str) -> None:
    files = {"library.toml": MANIFEST, "connectors/relay.yaml": RELAY}
    folder = write_folder(tmp_path / "libraries/a", files) / closed
    user = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    subprocess.run(
        ("icacls", str(folder), "/deny", f"{user}:(RD)"), check=True, capture_output=True
    )
    try:
        catalog, problems = load_catalog([tmp_path / "libraries"])
    finally:
        subprocess.run(("icacls", str(folder), "/remove:d", user), check=True, capture_output=True)
    assert catalog.libraries == ()
    assert len(problems) == 1
    assert "Access is denied" in problems[0]


def test_two_user_libraries_with_one_id_are_reported(tmp_path: Path) -> None:
    for name in ("backup/my", "my"):
        write_folder(tmp_path / "libraries" / name, {"library.toml": MANIFEST})
    catalog, problems = load_catalog([tmp_path / "libraries"])
    assert len(catalog.libraries) == 2
    assert problems == ["my: the library a is already loaded from backup, its parts come first"]


def test_folder_of_libraries_that_cannot_be_listed_is_a_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def iterdir(path: Path) -> None:
        raise PermissionError(5, "Access is denied", str(path))

    (tmp_path / "libraries").mkdir()
    monkeypatch.setattr(Path, "iterdir", iterdir)
    catalog, problems = load_catalog([tmp_path / "libraries"])
    assert catalog.libraries == ()
    assert len(problems) == 1


def test_folder_without_a_library_is_reported(tmp_path: Path) -> None:
    write_folder(tmp_path / "libraries/empty", {"readme.txt": ""})
    write_folder(tmp_path / "libraries/.git", {"config": ""})
    assert load_catalog([tmp_path / "libraries"])[1] == ["empty: no library.toml"]


def test_folder_unpacked_into_a_folder_is_read(tmp_path: Path) -> None:
    # "Extract all" in Windows Explorer creates such nested folders.
    write_folder(
        tmp_path / "libraries/a/a", {"library.toml": MANIFEST, "connectors/relay.yaml": RELAY}
    )
    catalog, problems = load_catalog([tmp_path / "libraries"])
    assert problems == []
    assert catalog.connector("RELAY") is not None


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: " + "[" * 100_000, "nested too deeply"),
        ("a: " + "{b: " * 100_000, "nested too deeply"),
        ("".join(" " * depth + "a:\n" for depth in range(200)), "nested too deeply"),
        ("a: " + "b " * safe_yaml.MAX_TEXT_BYTES, "the file is too large"),
        ("a: [" + "1," * 200_000 + "]", "the file has too many values"),
    ],
    ids=["brackets", "braces", "indents", "size", "values"],
)
def test_part_file_cannot_hang_the_program(tmp_path: Path, text: str, message: str) -> None:
    files = {"library.toml": MANIFEST, "connectors/a.yaml": text}
    start = time.perf_counter()
    with pytest.raises(DataError, match=rf"connectors/a\.yaml: {message}"):
        read_library(write_folder(tmp_path / "a", files))
    # Without the limits this takes minutes; a busy computer may need a few seconds.
    assert time.perf_counter() - start < 10


def test_large_connector_is_not_refused(tmp_path: Path) -> None:
    pin = '  - {{ number: "{0}", name: SIGNAL{0}, role: in, description: Test contact {0} }}\n'
    text = "part_number: BIG\npins:\n" + "".join(pin.format(number) for number in range(1000))
    files = {"library.toml": MANIFEST, "connectors/a.yaml": text}
    assert len(read_library(write_folder(tmp_path / "a", files)).connectors[0].pins) == 1000


def test_repeated_anchor_prints_nothing(tmp_path: Path, recwarn: pytest.WarningsRecorder) -> None:
    files = {"library.toml": MANIFEST, "connectors/a.yaml": "part_number: &a A\npins: &a []\n"}
    with pytest.raises(DataError, match="pins"):
        read_library(write_folder(tmp_path / "a", files))
    assert len(recwarn) == 0


def test_missing_zip_is_an_ordinary_file_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_library(tmp_path / "missing.zip")


def test_too_large_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive, "MAX_TOTAL_BYTES", 10)
    with pytest.raises(DataError, match="too large"):
        read_library(write_zip(tmp_path / "a.zip", {"library.toml": MANIFEST}))


def test_first_library_wins_and_broken_one_is_skipped(tmp_path: Path) -> None:
    mine = RELAY + "description: mine\n"
    for folder, relay in (("first", mine), ("second", RELAY)):
        files = {"library.toml": MANIFEST, "connectors/relay.yaml": relay}
        write_folder(tmp_path / folder / "lib", files)
    write_folder(tmp_path / "first/broken", {"library.toml": ""})
    catalog, problems = load_catalog([tmp_path / "first", tmp_path / "none", tmp_path / "second"])
    found = catalog.connector("RELAY")
    assert found is not None
    assert found.description == "mine"
    assert len(catalog.libraries) == 2
    assert len(problems) == 1
    assert problems[0].startswith("broken/library.toml")


def test_image_becomes_a_picture_inside_the_type() -> None:
    library = read_library(FIXTURES / "libraries/pictured")
    [connector] = library.connectors
    assert connector.picture is not None
    assert (connector.picture.width, len(connector.picture.shapes)) == (24, 12)
    assert library.warnings == ()


@pytest.mark.parametrize(
    ("name", "content", "warning"),
    [
        ("a.svg", "broken", "a/images/a.svg: not a readable SVG image"),
        ("a.svg", "<svg><image/></svg>", "a/images/a.svg: image: not imported"),
        ("a.png", "", "a/images/a.png: only PNG, JPEG and BMP images are taken over"),
        ("a.JPG", "text", "a/images/a.JPG: only PNG, JPEG and BMP images are taken over"),
        ("a.gif", "GIF89a", "a/images/a.gif: only SVG, PNG and JPEG images are drawn"),
    ],
)
def test_bad_image_does_not_hide_the_connector(
    tmp_path: Path, name: str, content: str, warning: str
) -> None:
    part = RELAY + f"image: images/{name}\n"
    files = {"library.toml": MANIFEST, "connectors/a.yaml": part, f"images/{name}": content}
    library = read_library(write_folder(tmp_path / "a", files))
    assert len(library.connectors) == 1
    assert len(library.warnings) == 1
    assert library.warnings[0].startswith(warning)


@pytest.mark.parametrize(("name", "data"), [("a.PNG", png(80, 40)), ("a.jpeg", JPEG)])
def test_photo_becomes_a_picture_inside_the_type(tmp_path: Path, name: str, data: bytes) -> None:
    part = RELAY + f"image: images/{name}\n"
    folder = write_folder(tmp_path / "a", {"library.toml": MANIFEST, "connectors/a.yaml": part})
    (folder / "images").mkdir()
    (folder / "images" / name).write_bytes(data)
    library = read_library(folder)
    assert library.warnings == ()
    picture = library.connectors[0].picture
    assert picture is not None
    [photo] = picture.shapes
    assert isinstance(photo, PictureImage)
    assert photo.content() == data
    # 96 pixels per inch, as in SVG and in browsers.
    _, width, _ = look(data)
    assert picture.width == photo.width == pytest.approx(width * 25.4 / 96, abs=0.001)


def test_photo_of_many_types_is_prepared_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All libraries are read at every start and after every saved type, so this must be fast."""
    files = {"library.toml": MANIFEST}
    for number in range(20):
        part = RELAY.replace("RELAY", f"R{number}")
        files[f"connectors/{number}.yaml"] = f"{part}image: images/a.png\n"
    folder = write_folder(tmp_path / "a", files)
    (folder / "images").mkdir()
    (folder / "images/a.png").write_bytes(png(1300, 11))
    calls = []
    real = raster.prepared

    def counted(data: bytes) -> bytes:
        calls.append(data)
        return real(data)

    monkeypatch.setattr(raster, "prepared", counted)
    library = read_library(folder)
    assert len({id(part.picture) for part in library.connectors}) == 1
    assert read_library(folder).connectors == library.connectors
    assert len(calls) == 1
    picture = library.connectors[0].picture
    assert picture is not None
    size = (1300 * 25.4 / 96, 11 * 25.4 / 96)
    assert (picture.width, picture.height) == pytest.approx(size, abs=0.001), "of the file"


def test_warning_about_an_image_of_many_types_is_given_once(tmp_path: Path) -> None:
    files = {"library.toml": MANIFEST, "images/a.png": "no image"}
    for number in range(3):
        part = RELAY.replace("RELAY", f"R{number}")
        files[f"connectors/{number}.yaml"] = f"{part}image: images/a.png\n"
    assert len(read_library(write_folder(tmp_path / "a", files)).warnings) == 1


@pytest.mark.parametrize("name", ["broken-cut-off.png", "broken-scans.jpg"])
def test_broken_photo_does_not_stop_the_program(home: Path, name: str) -> None:
    """The libraries are read before a window exists that could show an error."""
    folder = write_folder(
        home / "libraries/a",
        {"library.toml": MANIFEST, "connectors/a.yaml": f"{RELAY}image: images/{name}\n"},
    )
    (folder / "images").mkdir()
    shutil.copy(FIXTURES / "photos" / name, folder / "images")
    workspace = services.open_workspace(home)
    assert workspace.catalog.connector("RELAY") is not None
    [problem] = load_catalog([home / "libraries"])[0].libraries[0].warnings
    assert problem.startswith(f"a/images/{name}: the image is ")


def test_built_in_library(workspace: Workspace) -> None:
    assert workspace.problems == ()
    connector = workspace.catalog.connector("DSUB-9")
    cable = workspace.catalog.cable("CABLE-4X0.5-SHIELDED")
    assert connector is not None
    assert len(connector.pins) == 9
    assert cable is not None
    assert [core.color for core in cable.cores] == ["WH", "BN", "GN", "YE"]
    assert workspace.catalog.connector("NO-SUCH-PART") is None


def test_library_of_the_user_can_be_the_first(tmp_path: Path) -> None:
    for name in ("company", "my-parts"):
        folder = tmp_path / "libraries" / name
        (folder / "connectors").mkdir(parents=True)
        manifest = MANIFEST.replace('id = "a"', f'id = "{name}"')
        (folder / "library.toml").write_text(manifest, encoding="utf-8")
        text = f'part_number: ABC\ndescription: {name}\npins: [{{number: "1"}}]\n'
        (folder / "connectors/abc.yaml").write_text(text, encoding="utf-8")
    for first in ("company", "my-parts"):
        catalog, problems = load_catalog([tmp_path / "libraries"], first=first)
        assert problems == []
        found = catalog.connector("ABC")
        assert found is not None
        assert found.description == first


def test_type_goes_into_the_file_that_the_program_reads(home: Path) -> None:
    def part(*signals: str) -> ConnectorType:
        pins = (Pin(number=str(number), name=name) for number, name in enumerate(signals, 1))
        return ConnectorType(part_number="T-2", pins=tuple(pins))

    workspace, _ = services.save_part(services.open_workspace(home), home, part("GND", "+12V"))
    folder = home / "libraries/my-parts/connectors"
    # Windows Explorer names copies like this, and they sort before the original.
    shutil.copy(folder / "T-2.yaml", folder / "T-2 — копия.yaml")
    changed = part("+12V", "GND")
    workspace, saved = services.save_part(workspace, home, changed)
    assert saved == changed, "the project would get the old contacts"
    workspace = services.open_workspace(home)
    assert workspace.catalog.connector("T-2") == changed
    assert workspace.problems == ("my-parts: T-2 is in several files, only the first one is used",)
