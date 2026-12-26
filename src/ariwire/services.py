"""High-level operations shared by the user interface and the command line.

``app`` and ``cli`` must not import each other, so their common operations are here: open, check,
draw, export, import.
"""

import logging
import os
import shutil
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory

from ariwire.core.archive import is_too_large
from ariwire.core.base import DataError
from ariwire.core.company import Company
from ariwire.core.compare import PartType
from ariwire.core.drawing import Drawing, Layer, Text
from ariwire.core.edit import change_harness
from ariwire.core.fonts import SMALLEST_TEXT
from ariwire.core.model import DrawingOptions, Harness, Slack
from ariwire.core.parts import CableType, ConnectorType, ForeignLibrary, LibraryManifest
from ariwire.core.picture import Picture
from ariwire.core.safe_yaml import decode_text, load_yaml
from ariwire.core.validation import Issue, Severity, has_errors, validate, wanted
from ariwire.io import project_file
from ariwire.io.files import replace_file
from ariwire.io.settings import FILE as SETTINGS
from ariwire.io.settings import (
    SettingsFile,
    UserSettings,
    load_settings,
    read_settings,
    save_settings,
)
from ariwire.library.catalog import PartsCatalog, load_catalog
from ariwire.library.package import FORMAT_VERSION, read_library, refuse_newer
from ariwire.library.package import MANIFEST as LIBRARY
from ariwire.library.pictures import read_picture
from ariwire.library.svg_picture import svg_to_picture
from ariwire.library.writer import (
    MANIFEST_TEXT,
    file_name,
    manifest_text,
    part_text,
    picture_svg,
)
from ariwire.plugins.api import Extension, Importer, Validator
from ariwire.plugins.loader import load_plugins
from ariwire.plugins.registry import PluginRegistry, for_suffix
from ariwire.render.build import build_drawing

log = logging.getLogger(__name__)

LONGEST_NAME = 100
OWN_LIBRARY = "my-parts"
PART_FOLDERS = ("connectors", "cables")
MOST_RECENT = 8  # projects in the menu
SMALL_TEXT = "small-text"
# Drawing options that look 1 ignores (docs/adr/0010-looks.md).
ONLY_LOOK_2 = ("hide_unused_pins", "pinout_table", "connection_table", "language", "view")


@dataclass(frozen=True, slots=True)
class Workspace:
    """Everything loaded at start. ``problems`` lists plugins and libraries that failed."""

    registry: PluginRegistry
    catalog: PartsCatalog
    problems: tuple[str, ...] = ()
    company: Company = field(default_factory=Company)
    settings: UserSettings = field(default_factory=UserSettings)


def user_folder() -> Path:
    """Return the folder for user settings, libraries and plugins."""
    if override := os.environ.get("ARIWIRE_HOME"):
        return Path(override)
    if appdata := os.environ.get("APPDATA"):
        return Path(appdata) / "AriWire"
    return Path.home() / ".config" / "AriWire"


def open_workspace(home: Path | None = None) -> Workspace:
    """Load plugins, parts libraries and settings; user libraries precede the built-in ones."""
    home = home or user_folder()
    registry, plugin_problems = load_plugins(home / "plugins")
    catalog, library_problems = load_catalog(_libraries(home), first=OWN_LIBRARY)
    try:
        file = read_settings(home)
    except (DataError, OSError) as exc:
        file = SettingsFile(problems=(str(exc),))
    settings, settings_problems = file.settings, file.problems
    company, logo_problems = _company(settings)
    problems = (*plugin_problems, *library_problems, *settings_problems, *logo_problems)
    return Workspace(registry, catalog, problems, company, settings)


def _libraries(home: Path) -> list[Path]:
    """Return the library folders in order of priority: user libraries, built-in ones."""
    return [home / "libraries", Path(str(files("ariwire") / "data" / "libraries"))]


def _company(settings: UserSettings) -> tuple[Company, list[str]]:
    """Return the company data; an unreadable logo is reported and omitted."""
    if not settings.logo:
        return Company(settings.company), []
    path = Path(settings.logo)
    try:
        picture, issues = svg_to_picture(path.read_bytes(), path.name)
    except (ValueError, OSError) as exc:  # ValueError: a path with a NUL character
        return Company(settings.company), [f"logo: {exc}"]
    return Company(settings.company, picture), [f"logo: {issue.message}" for issue in issues]


def change_settings(
    workspace: Workspace, home: Path, values: Mapping[str, object], *, by_user: bool = True
) -> Workspace:
    """Write changed settings and return the updated workspace.

    The file may have been changed by another instance or version, so only ``values`` are modified.
    An unreadable file is backed up and replaced if the user changed a setting, and left as it is if
    the program only stores its state.
    """
    is_readable, unknown = True, {}
    try:
        file = read_settings(home)
        present = file.settings
        # Only an explicit choice of the user replaces values of another version.
        chosen = values if by_user else {}
        unknown = {name: value for name, value in file.unknown.items() if name not in chosen}
    except DataError:
        present, is_readable = workspace.settings, False
    settings = UserSettings.from_plain({**present.model_dump(mode="json"), **values}, "settings")
    company, old = workspace.company, workspace.settings
    if (settings.company, settings.logo) != (old.company, old.logo):
        company, problems = _company(settings)
        if values.get("logo") and company.logo is None:
            raise DataError(problems[0])
    if not is_readable and by_user:
        replace_file(home / "settings.old.json", (home / SETTINGS).read_bytes())
    if is_readable or by_user:
        save_settings(settings, home, unknown)
    return replace(workspace, settings=settings, company=company)


def remember_project(workspace: Workspace, home: Path, path: Path) -> Workspace:
    """Move a project to the top of the recent files list."""
    name = str(path.resolve())
    try:
        recent = load_settings(home).recent
    except DataError:
        recent = workspace.settings.recent
    recent = (name, *(item for item in recent if item != name))[:MOST_RECENT]
    return change_settings(workspace, home, {"recent": recent}, by_user=False)


def find_part(workspace: Workspace, part: PartType) -> PartType | None:
    """Return the type with the same part number from the libraries."""
    if isinstance(part, ConnectorType):
        return workspace.catalog.connector(part.part_number)
    return workspace.catalog.cable(part.part_number)


def save_part(workspace: Workspace, home: Path, part: PartType) -> tuple[Workspace, PartType]:
    """Write a type to the user library; return the updated workspace and the stored type."""
    folder = home / "libraries" / OWN_LIBRARY
    refuse_newer(folder)
    kind = "connectors" if isinstance(part, ConnectorType) else "cables"
    for name in (kind, "images"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    if not (folder / "library.toml").exists():
        replace_file(folder / "library.toml", MANIFEST_TEXT.encode())
    path = _place_of(folder / kind, part.part_number)
    contents: dict[str, bytes] = {}
    unused = ""
    if isinstance(part, ConnectorType):
        image = f"images/{path.stem}.svg"
        if part.picture:
            contents[image] = picture_svg(part.picture).encode()
        elif _mentions(path, image):
            unused = image
        part = part.model_copy(update={"image": image if part.picture else None})
    contents[f"{kind}/{path.name}"] = part_text(part).encode()
    _check_room(folder, contents)
    for name, data in contents.items():  # the image first, a type must not miss it
        replace_file(folder / name, data)
    if unused and not any(_mentions(item, unused) for item in _part_files(folder / kind)):
        (folder / unused).unlink(missing_ok=True)  # the folder may be shared with others
    catalog, problems = load_catalog(_libraries(home), first=OWN_LIBRARY)
    workspace = replace(workspace, catalog=catalog)
    saved = find_part(workspace, part)
    if saved is None:
        reasons = "; ".join(problems) or "it is not in the library"
        raise DataError(f"{part.part_number} is saved, but cannot be read: {reasons}")
    return workspace, saved


def _mentions(path: Path, image: str) -> bool:
    """Return True if the file of a type refers to an image."""
    try:
        return image.encode() in path.read_bytes()
    except OSError:
        return False


def _check_room(folder: Path, contents: Mapping[str, bytes]) -> None:
    """Reject files that would make the library too large to be read again."""
    present = {
        path.relative_to(folder).as_posix(): path.stat().st_size
        for path in folder.rglob("*")
        if path.is_file()
    }
    wanted = present | {name: len(data) for name, data in contents.items()}
    if is_too_large(wanted.values()):
        raise DataError(f"{folder.name}: the library is too large")


def _place_of(folder: Path, number: str) -> Path:
    """Return the file of a type without touching other types with a similar file name."""
    for path in _part_files(folder):
        if _number_in(path) == number:
            return path  # the first file wins on reading, so this one must be updated
    name, copy = file_name(number), 1
    while True:
        path = folder / f"{name}{'' if copy == 1 else f'-{copy}'}.yaml"
        if not path.exists():
            return path
        copy += 1


def _part_files(folder: Path) -> list[Path]:
    """Return the files with types in the order in which a library is read."""
    return sorted(folder.glob("*.y*ml"), key=lambda path: path.name)


def _number_in(path: Path) -> str:
    """Return the part number in a file, or an empty string if it cannot be read."""
    try:
        data = load_yaml(decode_text(path.read_bytes(), path.name), path.name)
    except DataError:
        return ""
    return str(data.get("part_number") or "") if isinstance(data, dict) else ""


def load_picture(path: Path) -> tuple[Picture, list[str]]:
    """Read a connector picture; the texts describe what cannot be shown."""
    picture, issues = read_picture(path.read_bytes(), path.name)
    return picture, [issue.message for issue in issues]


def import_library(
    workspace: Workspace,
    home: Path,
    source: Path,
    target: Path | None = None,
    *,
    force: bool = False,
) -> tuple[Path, list[Issue]]:
    """Convert a foreign file, such as a stencil, to a library folder.

    Without a ``target`` it is created in the user libraries, where the program finds its types.
    Returns the folder and the issues. Nothing is written if the file or the result is invalid.
    """
    library, issues = read_foreign_library(workspace, source)
    libraries = home / "libraries"
    folder = target or libraries / file_name(source.stem)
    if target is not None and not folder.parent.is_dir():
        raise DataError(f"{folder.parent}: there is no such folder")
    if folder.resolve() in (Path.cwd(), *Path.cwd().parents):
        raise DataError(f"{folder}: the program works in this folder; choose another one")
    if folder.name.casefold() == OWN_LIBRARY and folder.parent.resolve() == libraries.resolve():
        raise DataError(f"{folder} is for your own types; choose another folder with -o")
    is_new = not folder.is_dir() or not any(folder.iterdir())
    if not is_new and not (folder / LIBRARY).is_file():
        raise DataError(f"{folder}: the folder has other files; choose another one")
    if not is_new and not force:
        raise DataError(f"{folder} already exists; add --force to replace it")
    refuse_newer(folder)
    contents = _library_files(library, _names_in(folder))
    contents[LIBRARY] = _manifest_of(library, source.name)
    _check_room(folder, contents)
    with TemporaryDirectory(prefix="ariwire-", ignore_cleanup_errors=True) as draft:
        _write_files(Path(draft), contents)
        written = read_library(Path(draft))
        warnings = [text.removeprefix(f"{Path(draft).name}/") for text in written.warnings]
    issues += [
        Issue(Severity.WARNING, "not-imported", source.name, f"{source.name}: {text}")
        for text in warnings
    ]
    left = [
        path.name
        for kind in PART_FOLDERS
        for path in sorted((folder / kind).glob("*.y*ml"))
        if f"{kind}/{path.name}" not in contents
    ]
    if left:
        message = f"{folder}: files of an earlier import are still there: {', '.join(left)}"
        issues.append(Issue(Severity.WARNING, "left-files", folder.name, message))
    _exchange(folder, contents)
    return folder, issues


def _names_in(folder: Path) -> dict[str, str]:
    """Return the files of a library's types and their part numbers, e.g. ``connectors/A-1``.

    A new version of a type is written to the same file; in another file the old one could win.
    """
    return {
        f"{kind}/{path.stem}": _number_in(path)
        for kind in PART_FOLDERS
        for path in _part_files(folder / kind)
    }


def _exchange(folder: Path, contents: Mapping[str, bytes]) -> None:
    """Write files to a folder atomically; its other files are kept."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    # The leading dot hides the draft from instances that load the libraries meanwhile.
    with TemporaryDirectory(
        prefix=".ariwire-", dir=folder.parent, ignore_cleanup_errors=True
    ) as name:
        draft = Path(name) / "new"
        # Next to the draft instead of inside it, so that the cleanup never deletes the old library.
        old = folder.with_name(f"{Path(name).name}-old")
        if folder.is_dir():
            shutil.copytree(folder, draft)
        _write_files(draft, contents)
        try:
            if folder.is_dir():
                folder.rename(old)
            draft.rename(folder)
        except BaseException:  # including KeyboardInterrupt
            if old.is_dir():
                old.rename(folder)
            raise
        shutil.rmtree(old, ignore_errors=True)


def read_foreign_library(workspace: Workspace, source: Path) -> tuple[ForeignLibrary, list[Issue]]:
    """Read types from a file of another program; the issues list what is missing."""
    reader = for_suffix(workspace.registry.library_sources.values(), source, "read types from")
    if not source.is_file():
        raise DataError(f"{source}: there is no such file")

    def read() -> tuple[ForeignLibrary, list[Issue]]:
        result: object = reader.read(source)
        match result:
            case (ForeignLibrary() as library, Iterable() as issues):
                _check_types(library)
                return library, _only_issues(reader, issues)
        raise TypeError(f"returned {type(result).__name__}, expected (ForeignLibrary, issues)")

    library, issues = _call(workspace, reader, tuple, read)
    return library, list(issues)


def _check_types(library: ForeignLibrary) -> None:
    """Check the result of a plugin before the types are written."""
    for name, kind in (("connectors", ConnectorType), ("cables", CableType)):
        for item in getattr(library, name):
            if not isinstance(item, kind):
                raise TypeError(f"{name}: {type(item).__name__} instead of {kind.__name__}")


def inspect_file(workspace: Workspace, source: Path, *, names: bool = False) -> list[str]:
    """Describe a foreign file without its content."""
    inspector = for_suffix(workspace.registry.inspectors.values(), source, "describe")
    if not source.is_file():
        raise DataError(f"{source}: there is no such file")
    action = partial(inspector.inspect, source, names=names)
    return _call(workspace, inspector, list, lambda: [str(line) for line in action()])


def _library_files(library: ForeignLibrary, present: Mapping[str, str]) -> dict[str, bytes]:
    """Return the type files of a library; pictures are converted to SVG images.

    ``present`` maps the existing files to their part numbers.
    """
    files: dict[str, bytes] = {}
    places: dict[tuple[str, str], str] = {}
    for name, number in present.items():
        if number:  # the first file with a part number wins
            places.setdefault((name.partition("/")[0], number), name)
    taken = {name.casefold() for name in present}  # file names are case-insensitive on Windows
    parts: list[PartType] = [*library.connectors, *library.cables]
    size = 0
    for part in parts:
        kind = "connectors" if isinstance(part, ConnectorType) else "cables"
        name = places.get((kind, part.part_number), "")
        plain, copy = f"{kind}/{file_name(part.part_number)}", 1
        while not name:
            free = plain if copy == 1 else f"{plain}-{copy}"
            name = "" if free.casefold() in taken else free
            copy += 1
        taken.add(name.casefold())
        if isinstance(part, ConnectorType):
            image = f"images/{name.partition('/')[2]}.svg" if part.picture else None
            if part.picture and image:
                files[image] = picture_svg(part.picture).encode()
                size += len(files[image])
                if is_too_large([size]):  # checked early to limit the memory usage
                    raise DataError(f"{library.source}: the library is too large")
            text = part_text(part.model_copy(update={"image": image}))
        else:
            text = part_text(part)
        files[f"{name}.yaml"] = text.encode()
    return files


def _manifest_of(library: ForeignLibrary, source: str) -> bytes:
    """Return ``library.toml`` in the current format version."""
    names = ("id", "name", "version", "source", "license")
    plain = {name: getattr(library, name) for name in names}
    plain["format_version"] = FORMAT_VERSION
    return manifest_text(LibraryManifest.from_plain(plain, source)).encode()


def _write_files(folder: Path, contents: Mapping[str, bytes]) -> None:
    for name, data in contents.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_file(path, data)


def new_project(settings: UserSettings, name: str, language: str = "en") -> Harness:
    """Return an empty harness with the options for new drawings.

    ``language`` is that of the user interface; the settings may specify another one for drawings.
    """
    return _as_new(Harness(name=name, author=settings.author), settings, language)


def _as_new(harness: Harness, settings: UserSettings, language: str) -> Harness:
    """Apply the options for new drawings where the harness has none of its own."""
    if settings.drawing_language != "window":
        language = settings.drawing_language
    plain = {"look": 2, "style": "sheet", "language": language, "sheet": settings.sheet}
    chosen = {
        "drawing": DrawingOptions.model_validate(plain),
        "label_template": settings.label_template,
        "slack": Slack(extra_length_place=settings.extra_place),
    }
    empty = Harness(name=harness.name)
    free = {
        name: value
        for name, value in chosen.items()
        if getattr(harness, name) == getattr(empty, name)
    }
    return harness.model_copy(update=free)


def open_project(path: Path) -> Harness:
    """Read a project file."""
    return project_file.load(path)


def save_project(harness: Harness, path: Path) -> None:
    """Write a project file; an existing file is kept on failure."""
    project_file.save(harness, path)


def check(workspace: Workspace, harness: Harness) -> list[Issue]:
    """Run the built-in rules, then those of the plugins if there are no errors."""
    issues = validate(harness)
    style = harness.drawing.style
    if style and style not in workspace.registry.styles:
        message = f"there is no drawing style {style}, the drawing has no frame"
        issues.append(Issue(Severity.WARNING, "unknown-style", style, message))
    issues += _idle_options(harness.drawing)
    if not has_errors(issues):
        for validator in workspace.registry.validators.values():
            issues += _call(workspace, validator, list, partial(_issues, validator, harness))
    return wanted(harness, issues)


def _idle_options(drawing: DrawingOptions) -> list[Issue]:
    """Warn about drawing options that have no effect."""
    plain = DrawingOptions()
    issues = []
    if drawing.look == 1:
        for name in ONLY_LOOK_2:
            if getattr(drawing, name) != getattr(plain, name):
                message = f"the drawing option {name} works only with look 2"
                issues.append(Issue(Severity.WARNING, "idle-option", name, message))
    if drawing.sheet and not drawing.style:
        message = "the drawing option sheet works only with a style"
        issues.append(Issue(Severity.WARNING, "idle-option", "sheet", message))
    return issues


def sheet_issues(harness: Harness, drawing: Drawing) -> list[Issue]:
    """Warn about texts that are too small to read on the selected sheet."""
    sizes = [
        shape.size
        for shape in drawing.shapes
        if isinstance(shape, Text) and shape.owner and shape.layer is not Layer.SYMBOL
    ]
    smallest = min(sizes, default=SMALLEST_TEXT)
    if not harness.drawing.sheet or smallest > SMALLEST_TEXT - 0.05:
        return []
    message = (
        f"on the sheet {harness.drawing.sheet} the letters are only {smallest:.1f} mm high, "
        "choose a larger one"
    )
    return wanted(harness, [Issue(Severity.WARNING, SMALL_TEXT, "sheet", message)])


def with_options(harness: Harness, **options: object) -> Harness:
    """Return the harness with other drawing options."""
    drawing = {name: value for name, value in options.items() if value is not None}
    return change_harness(harness, drawing=harness.drawing.model_copy(update=drawing))


def draw(
    workspace: Workspace, harness: Harness, style: str | None = None, *, checked: bool = False
) -> Drawing:
    """Build the drawing and apply a drawing style.

    ``checked`` skips the validation if ``check`` has just found no errors.
    """
    if not checked:
        _require_valid(workspace, harness)
    return _draw(workspace, harness, style)


def example_project() -> Harness:
    """Return the example harness."""
    return project_file.load(Path(str(files("ariwire") / "data" / "examples" / "example.ariwire")))


def _draw(workspace: Workspace, harness: Harness, style: str | None) -> Drawing:
    drawing = build_drawing(harness)
    if style is None:
        style = harness.drawing.style
        if style not in workspace.registry.styles:
            return drawing  # reported by check()
    if style not in workspace.registry.styles:
        known = ", ".join(sorted(workspace.registry.styles)) or "none"
        raise DataError(f"unknown style {style} (available: {known})")
    extension = workspace.registry.styles[style]
    apply = partial(extension.apply, drawing, harness, workspace.company)
    return _call(workspace, extension, Drawing, apply)


def render_to_file(
    workspace: Workspace,
    harness: Harness,
    path: Path,
    style: str | None = None,
    *,
    source: Path | None = None,
) -> list[Issue]:
    """Export a drawing and return the warnings; the suffix selects the format.

    ``source`` is the project file, which is never overwritten.
    """
    _keep_source(source, path)
    exporter = for_suffix(workspace.registry.drawing_exporters.values(), path, "draw")
    warnings = _require_valid(workspace, harness)
    drawing = _draw(workspace, harness, style)
    _write(workspace, exporter, path, partial(exporter.export, drawing))
    return warnings + sheet_issues(harness, drawing)


def export_to_file(
    workspace: Workspace,
    harness: Harness,
    exporter_id: str,
    path: Path,
    *,
    source: Path | None = None,
) -> list[Issue]:
    """Export harness data, such as a BOM, and return the warnings.

    ``source`` is the project file, which is never overwritten.
    """
    _keep_source(source, path)
    exporters = workspace.registry.exporters
    if exporter_id not in exporters:
        known = ", ".join(sorted(exporters)) or "none"
        raise DataError(f"unknown exporter {exporter_id} (available: {known})")
    exporter = exporters[exporter_id]
    if path.suffix.lower() not in exporter.suffixes:
        # Otherwise a table could overwrite a project, or a workbook could get the suffix .csv.
        known = ", ".join(exporter.suffixes)
        raise DataError(f"{path.name}: {exporter_id} writes only {known}")
    warnings = _require_valid(workspace, harness)
    _write(workspace, exporter, path, partial(exporter.export, harness))
    return warnings


def import_file(
    workspace: Workspace, source: Path, target: Path, *, force: bool = False
) -> list[Issue]:
    """Convert a foreign file to a project file; ``force`` allows overwriting.

    Returns the issues about content that could not be imported.
    """
    for_suffix(workspace.registry.importers.values(), source, "import")
    _keep_source(source, target)
    if target.exists() and not force:
        raise DataError(f"{target} already exists; add --force to replace it")
    harness, issues = read_foreign(workspace, source)
    project_file.save(harness, target)
    return issues


def read_foreign(
    workspace: Workspace, source: Path, language: str = "en"
) -> tuple[Harness, list[Issue]]:
    """Read a file of another program; the issues list what could not be imported.

    The result gets the same options as a new project, see ``new_project``.
    """
    importer = for_suffix(workspace.registry.importers.values(), source, "import")
    if not source.is_file():
        raise DataError(f"{source}: there is no such file")
    harness, issues = _call(workspace, importer, tuple, partial(_imported, importer, source))
    return _as_new(harness, workspace.settings, language), list(issues)


def _imported(importer: Importer, source: Path) -> tuple[Harness, list[Issue]]:
    result: object = importer.load(source)
    match result:
        case (Harness() as harness, Iterable() as issues):
            return harness, _only_issues(importer, issues)
    raise TypeError(f"returned {type(result).__name__}, expected (Harness, issues)")


def _call[T](
    workspace: Workspace, extension: Extension, expected: type[T], action: Callable[[], object]
) -> T:
    """Run plugin code; any failure becomes a DataError that names the plugin."""
    try:
        result = action()
        if not isinstance(result, expected):
            raise TypeError(f"returned {type(result).__name__}, expected {expected.__name__}")
        return result
    except (Exception, SystemExit) as exc:
        plugin = workspace.registry.plugin_of(extension)
        log.debug("plugin %s failed", plugin, exc_info=True)
        _release(exc)
        if isinstance(exc, DataError):  # raised by the plugin with a message for the user
            raise
        reason = f"{type(exc).__name__}: {exc}"
        raise DataError(f"plugin {plugin} failed in {extension.id}: {reason}") from exc


def _release(error: BaseException) -> None:
    """Drop the tracebacks of an exception chain.

    Their frames keep files of the plugin open, and Windows cannot delete open files.
    """
    chain: BaseException | None = error
    while chain is not None:
        chain.__traceback__ = None
        chain = chain.__cause__ or chain.__context__


def _issues(validator: Validator, harness: Harness) -> list[Issue]:
    return _only_issues(validator, validator.validate(harness))


def _only_issues(extension: Extension, items: Iterable[object]) -> list[Issue]:
    """Check the issues returned by a plugin.

    Issue codes must start with the id of the extension. A built-in code would trigger a built-in
    fix, which may delete objects, and projects disable rules by code.
    """
    issues = []
    prefix = f"{extension.id}."
    for item in items:  # a generator runs only here
        if not isinstance(item, Issue):
            raise TypeError(f"returned {type(item).__name__}, expected Issue")
        if not item.code.startswith(prefix) or item.code == prefix:
            raise ValueError(f"the code {item.code!r} must begin with {prefix!r}")
        issues.append(item)
    return issues


def _write(
    workspace: Workspace, exporter: Extension, path: Path, export: Callable[[Path], None]
) -> None:
    """Let a plugin write a file; on failure an existing file is kept and none is added."""
    if not path.parent.is_dir():
        raise DataError(f"{path.parent}: there is no such folder")
    # The plugin writes to a temporary folder. It gets the final file name, unless the name is too
    # long for the path of that folder.
    name = path.name if len(path.name) <= LONGEST_NAME else f"result{path.suffix}"
    with TemporaryDirectory(prefix="ariwire-", ignore_cleanup_errors=True) as folder:
        draft = Path(folder) / name

        def written() -> bytes:
            export(draft)
            try:
                finished = draft.replace(draft.with_name("~"))
            except PermissionError:  # Windows cannot rename an open file
                raise ValueError("it has not closed the file, a part of it may be lost") from None
            return finished.read_bytes()

        replace_file(path, _call(workspace, exporter, bytes, written))


def _keep_source(source: Path | None, target: Path) -> None:
    if source and source.exists() and target.exists() and target.samefile(source):
        raise DataError(f"{target} is the source file; choose another name for the result")


def _require_valid(workspace: Workspace, harness: Harness) -> list[Issue]:
    """Return the warnings; raises DataError if the harness has errors."""
    issues = check(workspace, harness)
    errors = [issue for issue in issues if issue.severity is Severity.ERROR]
    if errors:
        raise DataError("; ".join(issue.message for issue in errors))
    return issues
