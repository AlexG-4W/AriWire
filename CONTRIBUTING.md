# Contributing

## Setup

You need Windows 11, [Git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/). In PowerShell:

```powershell
uv sync                          # Python 3.12 and the dependencies
uv run python tools/check.py     # every check; CI runs the same file
```

| Task | Command |
| --- | --- |
| Tests only | `uv run pytest -q` |
| Format the code | `uv run ruff format .` |
| Start the window | `uv run ariwire-gui` |
| New JSON Schemas and API outline | `uv run python tools/snapshots.py` |
| Take new texts into the translation | `uv run python tools/translations.py` |
| Golden drawings, after an intended change of the look | `uv run python tools/update_golden.py` |
| Pictures of the user guide and of the README | `uv run python tools/guide_pictures.py`, `uv run python tools/readme_pictures.py` |
| Random damaged input, takes several minutes | `uv run python tools/fuzz.py` |

## Layers

A layer imports only what is below it, and nothing beside it. `lint-imports` checks this.

```text
app | cli | builtin
services | about
render
library | io
plugins
core
```

- `app` shows data and runs commands. It is the only layer with PySide6, and every change of a project is a `QUndoCommand`.
- `builtin` contains the built-in plugins. They see only `ariwire.plugins.api` and `ariwire.core`, like any external plugin.
- `render` turns the model into a `Drawing`; file formats are plugins.
- `library` and `io` read files. Data from outside are limited in size, archives are never unpacked to the disk, XML and YAML go through the safe readers.
- `core` holds the model and its rules. The model is immutable and strictly typed.

[docs/architecture.md](docs/architecture.md) (Russian) has the details.

## Rules

- Code and comments are in English, texts of the window go through `self.tr()` and are translated in `src/ariwire/app/translations/`.
- New code comes with tests. Golden files in `tests/golden/expected/` are only written by the tool.
- A change of the project file raises `SCHEMA_VERSION` and adds a migration. A change of `plugins/api.py` or of what plugins may rely on raises `PLUGIN_API_VERSION`; see [docs/plugin-api.md](docs/plugin-api.md).
- A new dependency needs a licence that is compatible with MIT and a record in `docs/adr/`. Code under GPL or AGPL cannot be used or copied.
- Do not add real Visio stencils: they belong to their authors. Test stencils are made by `tools/make_test_stencil.py`.

## Release build

```powershell
uv run python tools/build.py
```

This makes `dist/AriWire-<version>-windows-x64.zip` and checks it: the archive is unpacked into another folder, its output is compared with the source version and the window is opened for a moment. It takes about three minutes.

[Inno Setup 7](https://jrsoftware.org/isinfo.php) makes the installer from the same build:

```powershell
& "C:\Program Files\Inno Setup 7\ISCC.exe" "-dAppVersion=0.1.0" tools\installer.iss
```
