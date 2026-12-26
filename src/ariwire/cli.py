"""The ``ariwire`` command: all operations of the program without the user interface.

Exit codes: 0 success, 1 invalid data, 2 invalid command line.
"""

import argparse
import io
import multiprocessing
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TextIO

from ariwire import about, services
from ariwire.core.base import DataError
from ariwire.core.diff import diff
from ariwire.core.model import DrawingOptions, Harness
from ariwire.core.validation import Issue, has_errors


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command and return the exit code."""
    for stream in (sys.stdout, sys.stderr):
        # On Windows redirected output uses a legacy code page, often without Cyrillic.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    arguments = _parser().parse_args(argv)
    workspace = services.open_workspace()
    # The output of inspect-stencil is meant to be shared, so it must not contain local details.
    if arguments.command != "inspect-stencil":
        for problem in workspace.problems:
            print(f"warning: {problem}", file=sys.stderr)
    try:
        return _run(workspace, arguments)
    except (DataError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ariwire", description="Cable and harness drawings")
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="check a project")
    validate.add_argument("project", type=Path)

    render = commands.add_parser("render", help="draw a project; the suffix selects the format")
    render.add_argument("project", type=Path)
    render.add_argument("-o", "--output", type=Path, help="default: the project name with .svg")
    render.add_argument("--style", help="drawing style, for example sheet, or none")
    render.add_argument("--sheet", choices=("A4", "A3", "A2", "A1", "A0"), help="size of the sheet")
    render.add_argument("--view", choices=("schematic", "topology"), help="what to draw")
    render.add_argument(
        "--look",
        type=int,
        choices=(1, 2),
        help="2 is the current look, 1 that of older project files",
    )
    render.add_argument(
        "--hide-unused-pins", action="store_true", help="only pins with wires; needs look 2"
    )
    render.add_argument("--pinout-table", action="store_true", help="add tables of all pins")
    render.add_argument("--connection-table", action="store_true", help="add the list of wires")
    render.add_argument("--language", choices=("en", "ru"), help="language of the drawing")

    export = commands.add_parser("export", help="write project data, for example a BOM")
    export.add_argument("exporter", help="exporter id, see: ariwire plugins")
    export.add_argument("project", type=Path)
    export.add_argument("-o", "--output", type=Path, required=True)

    import_ = commands.add_parser("import", help="convert a foreign file into a project")
    import_.add_argument("source", type=Path)
    import_.add_argument("-o", "--output", type=Path, help="default: the same name with .ariwire")
    import_.add_argument("--force", action="store_true", help="replace an existing project")

    library = commands.add_parser(
        "import-library", help="turn a foreign file, for example a Visio stencil, into a library"
    )
    library.add_argument("source", type=Path)
    library.add_argument(
        "-o", "--output", type=Path, help="folder; default: your libraries, found by the program"
    )
    library.add_argument("--force", action="store_true", help="write into an existing library")

    inspect = commands.add_parser(
        "inspect-stencil", help="describe a Visio stencil without its content"
    )
    inspect.add_argument("source", type=Path)
    inspect.add_argument("--names", action="store_true", help="also print the names of masters")

    compare = commands.add_parser("diff", help="tell what is different between two projects")
    compare.add_argument("old", type=Path)
    compare.add_argument("new", type=Path)

    commands.add_parser("parts", help="list parts from all libraries")
    commands.add_parser("plugins", help="list what plugins provide")
    libraries = commands.add_parser(
        "about", help="tell the version and the libraries with licences"
    )
    libraries.add_argument("--texts", action="store_true", help="also print the licences")
    return parser


def _run(workspace: services.Workspace, arguments: argparse.Namespace) -> int:
    match arguments.command:
        case "validate":
            return _validate(workspace, arguments.project)
        case "render":
            project = arguments.project
            output = arguments.output or _beside(project, ".svg")
            harness = _with_options(services.open_project(project), arguments)
            style = None if arguments.style == "none" else arguments.style
            issues = services.render_to_file(workspace, harness, output, style, source=project)
            _print_issues(issues, sys.stderr)
            print(output)
        case "export":
            project, output = arguments.project, arguments.output
            harness = services.open_project(project)
            issues = services.export_to_file(
                workspace, harness, arguments.exporter, output, source=project
            )
            _print_issues(issues, sys.stderr)
            print(output)
        case "import":
            output = arguments.output or _beside(arguments.source, ".ariwire")
            issues = services.import_file(
                workspace, arguments.source, output, force=arguments.force
            )
            _print_issues(issues, sys.stderr)
            print(output)
        case "import-library":
            folder, issues = services.import_library(
                workspace,
                services.user_folder(),
                arguments.source,
                arguments.output,
                force=arguments.force,
            )
            _print_issues(issues, sys.stderr)
            print(folder)
        case "inspect-stencil":
            lines = services.inspect_file(workspace, arguments.source, names=arguments.names)
            print("\n".join(lines))
        case "diff":
            old, new = map(services.open_project, (arguments.old, arguments.new))
            changes = diff(old, new)
            print("\n".join(map(str, changes)) or "no differences")
        case "about":
            print(about.report(texts=arguments.texts))
        case "parts":
            _print_parts(workspace)
        case "plugins":
            for kind, items in workspace.registry.kinds().items():
                for item in items.values():
                    print(f"{kind}: {item.id}  {item.title}")
    return 0


def _beside(source: Path, suffix: str) -> Path:
    """Return the default path of an output file next to its source."""
    if not source.name:  # "." or a drive
        raise DataError(f"{source}: there is no such file")
    return source.with_suffix(suffix)


def _validate(workspace: services.Workspace, project: Path) -> int:
    harness = services.open_project(project)
    issues = services.check(workspace, harness)
    _print_issues(issues, sys.stdout)
    for item in harness.disabled_checks:
        print(f"off: [{item.code}] {item.reason}")
    print(f"{project.name}: {len(issues)} issue(s)")
    return int(has_errors(issues))


def _print_parts(workspace: services.Workspace) -> None:
    for library in workspace.catalog.libraries:
        for warning in library.warnings:
            print(f"warning: {warning}", file=sys.stderr)
        parts = [(item.part_number, item.description) for item in library.connectors]
        parts += [(item.part_number, item.description) for item in library.cables]
        for part_number, description in parts:
            print(f"{library.manifest.id}: {part_number}  {description}")


def _with_options(harness: Harness, arguments: argparse.Namespace) -> Harness:
    """Apply the command line options; options that need look 2 select it."""
    values = {
        "hide_unused_pins": arguments.hide_unused_pins or None,
        "pinout_table": arguments.pinout_table or None,
        "connection_table": arguments.connection_table or None,
        "language": arguments.language,
        "view": arguments.view,
        "sheet": arguments.sheet,
        "style": arguments.style,
    }
    if arguments.style == "none":
        values["style"] = ""
    elif arguments.sheet and not harness.drawing.style:
        values["style"] = values["style"] or "sheet"
    # Default values do not count: look 1 ignores these options.
    plain = DrawingOptions().model_dump()
    new = any(values[name] not in (None, plain[name]) for name in services.ONLY_LOOK_2)
    look = 2 if arguments.look is None and new else arguments.look
    return services.with_options(harness, look=look, **values)


def _print_issues(issues: Iterable[Issue], stream: TextIO) -> None:
    for issue in issues:
        print(f"{issue.severity}: [{issue.code}] {issue.message}", file=stream)


if __name__ == "__main__":
    # Child processes started by plugins also enter here in the frozen build.
    multiprocessing.freeze_support()
    sys.exit(main())
