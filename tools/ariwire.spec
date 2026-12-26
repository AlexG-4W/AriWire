# PyInstaller spec file, run by tools/build.py. The testable logic is in that module; this file
# only has the order of the steps.

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

sys.path.insert(0, str(Path(SPECPATH).parent))
from tools import build  # noqa: E402

libraries = sorted({name.partition(".")[0] for name in build.library_modules()})
analysis = Analysis(
    [str(script) for script in build.PROGRAMS.values()],
    datas=[
        *build.metadata_files(),
        *(file for name in ("ariwire", *libraries) for file in collect_data_files(name)),
    ],
    # Built-in plugins are loaded by name, and user plugins may import any of these modules, so
    # PyInstaller cannot find the imports itself.
    hiddenimports=[
        *collect_submodules("ariwire"),
        *build.standard_library(),
        *build.library_modules(),
    ],
    excludes=build.excluded_modules(),
)
for part in ("binaries", "datas"):
    setattr(analysis, part, [item for item in getattr(analysis, part) if build.is_wanted(item[0])])
if foreign := build.foreign([*analysis.pure, *analysis.binaries, *analysis.datas]):
    raise SystemExit("these files must not be in the program:\n" + "\n".join(foreign))

packed, loose = build.apart(analysis.pure)
analysis.datas += loose
archive = PYZ(packed)
scripts = {script.stem: name for name, script in build.PROGRAMS.items()}
programs = [
    EXE(
        archive,
        # Both programs share everything except their start script.
        [item for item in analysis.scripts if scripts.get(item[0], name) == name],
        exclude_binaries=True,
        name=name,
        console=name == "ariwire",
        icon=str(build.ICON),
        version=build.version_info(name, build.about.version()),
    )
    for name in build.PROGRAMS
]
COLLECT(*programs, analysis.binaries, analysis.datas, name=build.PROGRAM_FOLDER.name)
