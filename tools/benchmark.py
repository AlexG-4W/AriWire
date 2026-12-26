"""Measures how long AriWire works on harnesses of 30, 300 and 1500 wires.

``uv run python tools/benchmark.py`` prints a table. On a processor with fast and slow cores
the times double on a slow core, so bind the run to fast ones:
``cmd /c start /b /wait /high /affinity FF uv run python tools/benchmark.py``.
"""

import os
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path

from ariwire import services
from ariwire.core.model import (
    Connection,
    Connector,
    Harness,
    Node,
    PinRef,
    Segment,
    Wire,
    WireRef,
)
from ariwire.core.parts import ConnectorType, Pin
from ariwire.core.validation import validate
from ariwire.io import project_file

SIZES = (30, 300, 1500)
REPEATS = 3
PINS = 50
COLORS = ("RD", "BK", "BU", "GN", "WH", "BN", "GNYE")


def big_harness(wires: int) -> Harness:
    """Return a harness with one trunk, a branch for every connector and ``wires`` wires."""
    connectors = max(2, 2 * -(-wires // PINS))
    pins = tuple(Pin(number=str(number), name=f"S{number}") for number in range(1, PINS + 1))
    half = connectors // 2
    trunk = [f"T{number}" for number in range(half)]
    segments = [
        Segment(id=f"ST{number}", start=trunk[number], end=trunk[number + 1], length_mm=100.0)
        for number in range(half - 1)
    ]
    segments += [
        Segment(id=f"SX{number}", start=trunk[number % half], end=f"N{number}", length_mm=50.0)
        for number in range(connectors)
    ]
    return Harness(
        name=f"Test {wires}",
        connector_types=(ConnectorType(part_number="TEST-50", pins=pins),),
        nodes=tuple(Node(id=name) for name in (*trunk, *(f"N{i}" for i in range(connectors)))),
        segments=tuple(segments),
        connectors=tuple(
            Connector(id=f"X{number}", type="TEST-50", node=f"N{number}")
            for number in range(connectors)
        ),
        wires=tuple(
            Wire(id=f"L{number}", color=COLORS[number % len(COLORS)], area_mm2=0.5)
            for number in range(wires)
        ),
        connections=tuple(
            Connection(
                id=f"C{number}",
                conductor=WireRef(wire=f"L{number}"),
                start=PinRef(connector=f"X{number // PINS}", pin=str(number % PINS + 1)),
                # The other half of the connectors, in a different order, so that wires cross.
                end=PinRef(
                    connector=f"X{half + (number // PINS + number) % half}",
                    pin=str((number * 7) % PINS + 1),
                ),
            )
            for number in range(wires)
        ),
    )


def median_ms(action: Callable[[], object]) -> float:
    """Return the median time of several runs in milliseconds."""
    times = []
    for _ in range(REPEATS):
        start = time.perf_counter()
        action()
        times.append((time.perf_counter() - start) * 1000)
    return statistics.median(times)


def main() -> int:
    """Print one row for every size."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415 (after the platform is set)

    from ariwire.app.main_window import MainWindow  # noqa: PLC0415 (after the platform is set)

    application = QApplication([])

    def open_window(path: Path) -> None:
        window = MainWindow(workspace, home)  # does not use the settings of the user
        window.show()
        window.open_project(path)
        application.processEvents()
        window.close()
        window.deleteLater()

    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        home = folder / "empty"
        workspace = services.open_workspace(home)
        print("| wires | validate, ms | draw look 1, ms | svg, ms | window, ms | draw look 2, ms |")
        print("| --- | --- | --- | --- | --- | --- |")
        for size in SIZES:
            harness = big_harness(size)
            path = folder / f"{size}.ariwire"
            project_file.save(harness, path)
            times = (
                median_ms(partial(validate, harness)),
                median_ms(
                    partial(services.draw, workspace, services.with_options(harness, look=1))
                ),
                median_ms(partial(services.render_to_file, workspace, harness, folder / "a.svg")),
                median_ms(partial(open_window, path)),
                median_ms(
                    partial(services.draw, workspace, services.with_options(harness, look=2))
                ),
            )
            print(f"| {size} | " + " | ".join(f"{value:.0f}" for value in times) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
