"""One invented harness in every output: the same lengths, quantities and nets everywhere.

The expected numbers are calculated by hand from the segments, not taken from the program:

    X1 --S1 800-- N2 --S2 450-- X2        cut length = route + extra, then + 3 % + 20 mm
                  N2 --S3 650-- N6 --S4 300-- X3
                                N6 --S5 1200-- X4
"""

import csv
import math
import re
from pathlib import Path

import ezdxf
import pytest
from defusedxml import ElementTree
from openpyxl import load_workbook
from pypdf import PdfReader

from ariwire import cli

PROJECT = Path(__file__).parents[1] / "fixtures/projects/test-bench.ariwire"

# Name on the drawing, both ends, route with the extra length, length to cut.
WIRES = (
    ("W1:1", "X1.1", "X2.3", 1280, 1338.4),
    ("W1:2", "X1.2", "X2.4", 1280, 1338.4),
    ("W1:3", "X1.3", "X2.5", 1280, 1338.4),
    ("W1:4", "X1.4", "X2.6", 1280, 1338.4),
    ("W1:shield", "X1.9", "свободный (N3)", 1250, 1307.5),
    ("W2:1", "X1.5", "X3.3", 1750, 1822.5),
    ("W2:2", "X1.6", "X3.4", 1750, 1822.5),
    ("W2:3", "X1.10", "X3.5", 1750, 1822.5),
    ("W2:4", "X1.11", "X3.6", 1750, 1822.5),
    ("W2:shield", "SP1", "свободный (N4)", 950, 998.5),
    ("L1", "X4.1", "SP2", 1200, 1256),
    ("L2", "SP2", "X2.1", 1100, 1153),
    ("L3", "SP2", "X3.1", 300, 329),
    ("L4", "X4.2", "SP1", 1850, 1925.5),
    ("L5", "SP1", "X1.8", 800, 844),
    ("L6", "SP1", "X2.2", 450, 483.5),
    ("L7", "SP1", "X3.2", 950, 998.5),
    ("L8", "X3.7", "X3.8", 60, 81.8),
    ("L9", "X4.3", "X1.7", 2650, 2749.5),
)
CABLES = {"W1": 1338.4, "W2": 1822.5}
SEGMENTS = {  # length, number of conductors, names of the cables and wires
    "S1": (800, 11, "W1, W2, L5, L9"),
    "S2": (450, 7, "W1, L2, L6"),
    "S3": (650, 9, "W2, L2, L4, L7, L9"),
    "S4": (300, 7, "W2, L3, L7"),
    "S5": (1200, 3, "L1, L4, L9"),
}
QUANTITIES = {
    "TEST-15": 1,
    "TEST-8": 2,
    "TEST-PWR-4": 1,
    "TEST-CABLE-4X0.25": 1338.4 + 1822.5,
    "TEST-WIRE-1-RD": 1256 + 1153 + 329,
    "TEST-WIRE-1-BK": 1925.5 + 844 + 483.5 + 998.5,
    "TEST-WIRE-0.5-GY": 81.8,
    "TEST-WIRE-0.5-OG": 2749.5,
    "TEST-TERM-1.0": 3,
    "TEST-SHELL-15": 1,
    "TEST-CONDUIT-12": 800 + 650,
    "TEST-TIE": 6,
}
NETS = [
    *({"X1.1", "X2.3"}, {"X1.2", "X2.4"}, {"X1.3", "X2.5"}, {"X1.4", "X2.6"}),
    *({"X1.5", "X3.3"}, {"X1.6", "X3.4"}, {"X1.10", "X3.5"}, {"X1.11", "X3.6"}),
    *({"X1.7", "X4.3"}, {"X3.7", "X3.8"}),
    *({"X1.8", "X2.2", "X3.2", "X4.2"}, {"X2.1", "X3.1", "X4.1"}),
    *({"X1.9"}, {"X1.12"}, {"X1.13"}, {"X1.14"}, {"X1.15"}, {"X2.7"}, {"X2.8"}, {"X4.4"}),
]


def run(*arguments: str | Path) -> None:
    assert cli.main([str(argument) for argument in arguments]) == 0


def table(name: str, folder: Path) -> list[dict[str, str]]:
    """Export a table as CSV and as a workbook, compare both and return the rows."""
    run("export", f"{name}-csv", PROJECT, "-o", folder / f"{name}.csv")
    run("export", f"{name}-excel", PROJECT, "-o", folder / f"{name}.xlsx")
    with (folder / f"{name}.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    book = load_workbook(folder / f"{name}.xlsx")
    values = book[book.sheetnames[0]].values
    sheet = [["" if cell is None else str(cell) for cell in row] for row in values]
    assert sheet == rows
    return [dict(zip(rows[0], row, strict=True)) for row in rows[1:]]


def texts_of(path: Path) -> list[str]:
    """Return every text of a drawing in drawing order."""
    match path.suffix:
        case ".svg":
            root = ElementTree.fromstring(path.read_bytes())
            return [item.text or "" for item in root.iter("{http://www.w3.org/2000/svg}text")]
        case ".dxf":
            return [item.dxf.text for item in ezdxf.readfile(path).modelspace().query("TEXT")]
    return PdfReader(path).pages[0].extract_text().splitlines()


def test_project_has_no_warnings(capsys: pytest.CaptureFixture[str]) -> None:
    run("validate", PROJECT)
    assert capsys.readouterr().out == "test-bench.ariwire: 0 issue(s)\n"


def test_cut_list(tmp_path: Path) -> None:
    rows = table("cut-list", tmp_path)
    found = {row["Отрезок"]: float(row["Длина реза, мм"]) for row in rows}
    assert found == pytest.approx(CABLES | {name: cut for name, _, _, _, cut in WIRES})
    ends = {row["Отрезок"]: (row["Откуда"], row["Куда"]) for row in rows}
    assert {name: ends[name] for name, *_ in WIRES} == {
        name: (start, end) for name, start, end, _, _ in WIRES
    }


def test_bill_of_materials_is_the_sum_of_the_cut_list(tmp_path: Path) -> None:
    found = {row["Артикул"]: float(row["Количество"]) for row in table("bom", tmp_path)}
    assert found == pytest.approx(QUANTITIES)
    bought = math.fsum(value for name, value in found.items() if "WIRE" in name or "CABLE" in name)
    loose = {name: cut for name, _, _, _, cut in WIRES if name.startswith("L")}
    assert bought == pytest.approx(math.fsum((*loose.values(), *CABLES.values())))


def test_labels(tmp_path: Path) -> None:
    found = {(row["Где"], row["Текст"]) for row in table("labels", tmp_path)}
    for name, start, end, _, _ in WIRES:
        assert {(start, f"{name} {start}/{end}"), (end, f"{name} {end}/{start}")} <= found
    assert len(found) == 2 * (len(WIRES) + len(CABLES))


def test_continuity(tmp_path: Path) -> None:
    joined: dict[str, set[str]] = {}
    isolated: dict[str, set[str]] = {}
    for row in table("continuity", tmp_path):
        if row["Проверка"] == "есть связь":
            joined.setdefault(row["Цепь"], set()).update((row["Щуп 1"], row["Щуп 2"]))
        else:
            others = filter(None, row["Путь"].split(", "))
            isolated[row["Цепь"]] = {row["Щуп 1"], *others}
    assert set(map(frozenset, isolated.values())) == set(map(frozenset, NETS))
    assert joined == {net: pins for net, pins in isolated.items() if len(pins) > 1}


@pytest.mark.parametrize("suffix", [".svg", ".dxf", ".pdf"])
def test_schematic_and_its_table(tmp_path: Path, suffix: str) -> None:
    drawing = tmp_path / f"a{suffix}"
    run("render", PROJECT, "-o", drawing)
    texts = texts_of(drawing)
    everything = " ".join(texts)
    for name, start, end, length, _ in WIRES:
        labels = [text for text in texts if text.startswith(f"{name} ")]
        assert len(labels) == 1, name
        assert labels[0].endswith(f" {length} мм")
        ends = f"{re.escape(start)} {re.escape(end)}"
        assert len(re.findall(rf"{ends} {name} (?:\S+ ){{1,2}}{length}\b", everything)) == 1, name


@pytest.mark.parametrize("suffix", [".svg", ".dxf", ".pdf"])
def test_topology(tmp_path: Path, suffix: str) -> None:
    drawing = tmp_path / f"a{suffix}"
    run("render", PROJECT, "--view", "topology", "-o", drawing)
    texts = texts_of(drawing)
    everything = " ".join(texts)
    for name, (length, count, content) in SEGMENTS.items():
        assert f"{name} · {length} мм" in texts
        assert re.search(rf"{name} N\d N\d {length} {count} [\d.]+ {content}\b", everything), name
        assert re.search(rf"{name} · {length} мм проводов: {count} ", everything), name
