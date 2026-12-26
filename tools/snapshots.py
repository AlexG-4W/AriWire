"""Keeps the public contracts in ``schemas/``: JSON Schemas and the plugin API.

File names contain the version, so a contract cannot change unnoticed:

* if the version was raised, the script adds a new file;
* if the version is the same, the script refuses, because files or plugins would break.
  Before the version is released, ``--unreleased`` allows the change.
"""

import argparse
import ast
import json
import sys
from pathlib import Path

from ariwire.core.base import StrictModel
from ariwire.core.parts import CableType, LibraryConnector, LibraryManifest
from ariwire.io.project_file import SCHEMA_VERSION, ProjectFile
from ariwire.library.package import FORMAT_VERSION
from ariwire.plugins.api import PLUGIN_API_VERSION

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "schemas"
SOURCE = ROOT / "src/ariwire"
# The plugin API: the protocols and what plugins receive, return and need for them. An empty
# tuple means the whole module. Plugins may use the rest of ``ariwire.core`` as well, but it may
# change without notice. docs/plugin-api.md has the same list.
API: dict[str, tuple[str, ...]] = {
    "plugins.api": (),
    "plugins.loader": ("ENTRY_POINT_GROUP",),
    "core.base": ("Identifier", "DataError", "StrictModel"),
    "core.company": (),
    "core.drawing": (),
    "core.fonts": ("SMALLEST_TEXT", "one_line", "text_width", "fit", "wrap"),
    "core.model": (),
    "core.parts": (
        *("PositiveNumber", "NotNegativeNumber", "PinRole", "Pin", "LibraryConnector"),
        *("ConnectorType", "Core", "CableType", "AccessoryKind", "Unit", "ForeignLibrary"),
    ),
    "core.picture": (
        *("Positive", "NotNegative", "Color", "PictureLine", "PictureCircle", "PictureArc"),
        *("PictureText", "PictureImage", "PicturePoint", "PictureShape", "Picture"),
        *("arc_angles", "drawn"),
    ),
    "core.validation": ("Severity", "Issue"),
}


def snapshots() -> dict[str, str]:
    """Return the current contracts by file name."""
    api_version = ".".join(str(part) for part in PLUGIN_API_VERSION)
    return {
        f"project.v{SCHEMA_VERSION}.schema.json": _schema(ProjectFile),
        f"library-manifest.v{FORMAT_VERSION}.schema.json": _schema(LibraryManifest),
        f"library-connector.v{FORMAT_VERSION}.schema.json": _schema(LibraryConnector),
        f"library-cable.v{FORMAT_VERSION}.schema.json": _schema(CableType),
        f"plugin-api.v{api_version}.txt": "\n\n".join(
            f"# ariwire.{module}\n\n{api_outline(_source(module), names)}"
            for module, names in API.items()
        ),
    }


def _schema(model: type[StrictModel]) -> str:
    return json.dumps(model.model_json_schema(), ensure_ascii=False, indent=2) + "\n"


def _source(module: str) -> str:
    path = SOURCE.joinpath(*module.split(".")).with_suffix(".py")
    return path.read_text(encoding="utf-8")


def api_outline(source: str, names: tuple[str, ...] = ()) -> str:
    """Return the public definitions of a module, or only the given ones.

    Docstrings, comments and function bodies are left out: they are not a part of the contract.
    """
    found = {}
    for node in ast.parse(source).body:
        name = _name_of(node)
        if name and not name.startswith("_") and (not names or name in names):
            found[name] = ast.unparse(_outside(node))
    if missing := set(names) - found.keys():
        raise ValueError(f"the API has lost {', '.join(sorted(missing))}")
    return "\n\n".join(found.values()) + "\n"


def _name_of(node: ast.stmt) -> str:
    match node:
        case ast.ClassDef(name=name) | ast.FunctionDef(name=name):
            return name
        case ast.Assign(targets=[ast.Name(id=name)]) | ast.AnnAssign(target=ast.Name(id=name)):
            return name
    return ""


def _outside(node: ast.stmt) -> ast.stmt:
    """Remove what is not visible from outside."""
    nothing: list[ast.stmt] = [ast.Expr(ast.Constant(...))]
    if isinstance(node, ast.FunctionDef):
        node.body = nothing
    elif isinstance(node, ast.ClassDef):
        body = node.body[1:] if ast.get_docstring(node) else node.body
        seen = [item for item in body if not _name_of(item).startswith("_")]
        node.body = [_outside(item) for item in seen] or nothing
    return node


def changed(folder: Path, current: dict[str, str]) -> list[str]:
    """Return names of contracts that differ from the saved ones or are not saved."""
    saved = {path.name: path.read_text(encoding="utf-8") for path in folder.glob("*.*")}
    return [name for name, text in current.items() if saved.get(name) != text]


def main() -> int:
    """Check or update the saved contracts."""
    parser = argparse.ArgumentParser(description="Contracts in schemas/")
    parser.add_argument("--check", action="store_true", help="change nothing")
    parser.add_argument("--unreleased", action="store_true", help="replace an existing version")
    arguments = parser.parse_args()
    current = snapshots()
    names = changed(FOLDER, current)
    if arguments.check:
        for name in names:
            print(f"schemas/{name} is out of date; see the top of tools/snapshots.py")
        if not names:
            print("contracts are unchanged")
        return int(bool(names))
    refused = [name for name in names if (FOLDER / name).exists() and not arguments.unreleased]
    for name in refused:
        print(f"schemas/{name}: the contract changed, but its version did not")
    if refused:
        print("Raise the version (and add a migration for the project file).")
        return 1
    for name in names:
        (FOLDER / name).write_text(current[name], encoding="utf-8", newline="\n")
        print(f"written schemas/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
