# AriWire

[Русская версия](README.ru.md)

AriWire is a Windows 11 desktop program for cable and wire harness drawings. You place connectors and cables, describe the pinout, draw the wires and enter the segment lengths. AriWire makes the drawing sheet, the bill of materials, the cut list, the labels and the continuity test table from the same project file. Microsoft Visio is not needed.

![Main window: harness tree, schematic and the pinout of a connector](docs/images/readme/window-en.png)

The example in the pictures is included: [examples/servo-axis.ariwire](examples/servo-axis.ariwire).

## Features

- **Schematic**: connectors with pinouts and pictures, splices, cables, shields and loose wires. Blocks are placed automatically or moved with the mouse.
- **Topology**: nodes, branches and segment lengths. Wire lengths follow the route; bundle diameters are estimated.
- **Tables**: pinouts and connections are edited like a spreadsheet, including copy and paste from Excel.
- **Checks**: broken references, occupied contacts and cores, two outputs on one net, inputs without a source, power joined to ground, wires that do not fit a terminal.
- **Drawing sheet**: frame, title block, revision table and notes, sizes A4 to A0, drawing texts in English or Russian.
- **Export**: PDF, SVG and DXF for drawings; XLSX and CSV for the bill of materials, cut list, labels and continuity test.
- **Import**: WireViz YAML files, and Visio `.vssx` stencils, which the command `ariwire import-library` turns into connector libraries. Visio itself is not required.
- **Revisions**: `ariwire diff` and the window list what has changed between two project files.
- **Safety**: undo without a limit, a recovery copy every minute, one JSON project file that contains all part types it uses.
- **Extensions**: Python plugins for importers, exporters, checks and sheet styles.

| Topology, dark theme | Connections |
| --- | --- |
| ![Topology with segment lengths and bundle diameters](docs/images/readme/topology-en.png) | ![Table of connections](docs/images/readme/connections-en.png) |

The exported sheet:

![Drawing sheet with schematic, connection table and title block](docs/images/readme/sheet-en.png)

## Installation

Download the installer `AriWire-…-setup.exe` or the portable archive `AriWire-…-windows-x64.zip` from [Releases](../../releases). Python is not needed. The installer does not ask for administrator rights.

The files are not signed, so Windows may warn about an unknown publisher at the first start.

The window is in Russian on a Russian Windows and in English on any other; **File → Settings…** changes this. **Open the example** on the start page shows a small finished harness.

## Command line

The folder of the program also contains `ariwire.exe`, which checks, draws, exports, imports and compares projects without a window. Start it from that folder or add the folder to `PATH`:

```powershell
ariwire validate cable.ariwire
ariwire render cable.ariwire -o cable.pdf
ariwire render cable.ariwire --view topology -o topology.svg
ariwire export bom-excel cable.ariwire -o bom.xlsx
ariwire export cut-list-csv cable.ariwire -o cut-list.csv
ariwire import harness.yml -o harness.ariwire
ariwire import-library connectors.vssx
ariwire diff old.ariwire new.ariwire
```

`ariwire --help` lists all commands.

The commands print UTF-8. Windows PowerShell 5.1 garbles non-ASCII characters in a file written with `>`; run `[Console]::OutputEncoding = [Text.Encoding]::UTF8` first.

## Libraries and plugins

Your own data are in `%APPDATA%\AriWire\`, or in the folder that the variable `ARIWIRE_HOME` names:

- `libraries\` for connector and cable types, as folders or `.zip` files. New types can be created in the window; the files are plain YAML with pictures in SVG, PNG or JPEG.
- `plugins\` for Python plugins. A plugin has the same rights as the program itself, so install only what you trust.

## Limits

- Version 0.1: the project file format and the plugin API may still change. Later versions will convert older project files when they open them.
- Binary `.vss` stencils cannot be read; save them as `.vssx` in Visio once. EMF images in stencils are skipped, and the import report names them.
- DXF files cannot hold pictures of connectors that are photos; a crossed frame marks the place.
- PDF export uses the Arial font of Windows.

## Documentation

The documents are in Russian:

- [User guide](docs/user-guide.md), from an empty project to a PDF
- [File formats](docs/file-formats.md): project, library, settings
- [Plugin API](docs/plugin-api.md)
- [Architecture](docs/architecture.md) and [design decisions](docs/adr/)

## Running from source

[uv](https://docs.astral.sh/uv/) installs Python 3.12 and all dependencies:

```powershell
uv sync
uv run ariwire-gui examples/servo-axis.ariwire
uv run python tools/check.py     # formatting, types, layers, licences and all tests
uv run python tools/build.py     # portable archive in dist/
```

[CONTRIBUTING.md](CONTRIBUTING.md) describes the structure of the code and how to make the installer.

## License

[MIT](LICENSE). The libraries that the program contains have their own licences, among them LGPL 3 for Qt (PySide6) and python-bidi; **Help → About** and `ariwire about --texts` show them all.

Visio and Excel are trademarks of Microsoft. AriWire is not connected with Microsoft or with the WireViz project.
