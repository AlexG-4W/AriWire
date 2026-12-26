"""Tables for export: rows with typed cells and headings in two languages."""

from collections.abc import Callable
from dataclasses import dataclass

from ariwire.core.bom import bom_rows
from ariwire.core.cutting import cut_rows, labels
from ariwire.core.index import HarnessIndex
from ariwire.core.model import Harness, PinRef
from ariwire.core.nets import loose_shields, nets
from ariwire.core.tables import end_name

Cell = str | int | float | None

HEADINGS = {
    "en": {
        "bom": "BOM", "position": "No.", "kind": "Kind", "part_number": "Part number",
        "manufacturer": "Manufacturer", "description": "Description", "quantity": "Quantity",
        "unit": "Unit", "names": "Where used", "note": "Note",
        "connector": "Connector", "cable": "Cable", "wire": "Wire", "part": "Part",
        "pcs": "pcs", "mm": "mm", "unknown": "without a length: {}",
        "cut": "Cut list", "piece": "Piece", "color": "Colour", "area": "mm²",
        "length": "Cut length, mm", "from": "From", "from_signal": "From: signal",
        "from_terminal": "From: terminal", "to": "To", "to_signal": "To: signal",
        "to_terminal": "To: terminal", "core": "Core", "shield": "Shield", "free": "free",
        "labels": "Labels", "place": "At", "text": "Text",
        "continuity": "Continuity test", "check": "Check", "net": "Net", "signals": "Signals",
        "probe_1": "Probe 1", "probe_2": "Probe 2", "way": "Way", "result": "Result",
        "signature": "Signature", "connected": "connected", "isolated": "isolated",
        "others": "all other nets", "loose_shield": "{}: shield",
    },
    "ru": {
        "bom": "Спецификация", "position": "№", "kind": "Вид", "part_number": "Артикул",
        "manufacturer": "Изготовитель", "description": "Описание", "quantity": "Количество",
        "unit": "Единица", "names": "Где стоит", "note": "Примечание",
        "connector": "Разъём", "cable": "Кабель", "wire": "Провод", "part": "Деталь",
        "pcs": "шт.", "mm": "мм", "unknown": "без длины: {}",
        "cut": "Список резки", "piece": "Отрезок", "color": "Цвет", "area": "мм²",
        "length": "Длина реза, мм", "from": "Откуда", "from_signal": "Откуда: сигнал",
        "from_terminal": "Откуда: терминал", "to": "Куда", "to_signal": "Куда: сигнал",
        "to_terminal": "Куда: терминал", "core": "Жила", "shield": "Экран", "free": "свободный",
        "labels": "Бирки", "place": "Где", "text": "Текст",
        "continuity": "Прозвонка", "check": "Проверка", "net": "Цепь", "signals": "Сигналы",
        "probe_1": "Щуп 1", "probe_2": "Щуп 2", "way": "Путь", "result": "Результат",
        "signature": "Подпись", "connected": "есть связь", "isolated": "изоляция",
        "others": "все остальные цепи", "loose_shield": "{}: экран",
    },
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Report:
    """One table: a sheet of a workbook or a CSV file."""

    title: str
    header: tuple[str, ...]
    rows: tuple[tuple[Cell, ...], ...]


Maker = Callable[[Harness], Report]


def bom_report(harness: Harness) -> Report:
    """Return the bill of materials."""
    words = HEADINGS[harness.drawing.language]
    rows = []
    for number, row in enumerate(bom_rows(harness), 1):
        note = words["unknown"].format(row.unknown) if row.unknown else ""
        # Without any known length the cell stays empty instead of showing 0.
        is_known = row.quantity > 0 or not row.unknown
        rows.append(
            (
                number,
                words[row.kind],
                row.part_number,
                row.manufacturer,
                row.description,
                _number(row.quantity) if is_known else None,
                words[str(row.unit)],
                ", ".join(row.names),
                note,
            )
        )
    names = (
        *("position", "kind", "part_number", "manufacturer", "description"),
        *("quantity", "unit", "names", "note"),
    )
    return Report(words["bom"], tuple(words[name] for name in names), tuple(rows))


def cut_report(harness: Harness) -> Report:
    """Return the cut list."""
    words = HEADINGS[harness.drawing.language]
    rows: list[tuple[Cell, ...]] = []
    for number, row in enumerate(cut_rows(harness, words["free"]), 1):
        ends = (
            cell
            for end in (row.start, row.end)
            for cell in (end.place, end.signal, ", ".join(end.terminals))
        )
        length = "?" if row.length_mm is None else _number(row.length_mm)
        area = None if row.area_mm2 is None else _number(row.area_mm2)
        kind = words[row.kind]
        rows.append((number, kind, row.name, row.part_number, row.color, area, length, *ends))
    names = (
        *("position", "kind", "piece", "part_number", "color", "area", "length"),
        *("from", "from_signal", "from_terminal", "to", "to_signal", "to_terminal"),
    )
    return Report(words["cut"], tuple(words[name] for name in names), tuple(rows))


def label_report(harness: Harness) -> Report:
    """Return the label texts, one row for each end."""
    words = HEADINGS[harness.drawing.language]
    rows = tuple(
        (number, label.piece, label.place, label.text)
        for number, label in enumerate(labels(harness, words["free"]), 1)
    )
    names = ("position", "piece", "place", "text")
    return Report(words["labels"], tuple(words[name] for name in names), rows)


def continuity_report(harness: Harness) -> Report:
    """Return the continuity test: pairs that must be connected and nets that must not be."""
    words = HEADINGS[harness.drawing.language]
    index = HarnessIndex(harness)
    names = {
        PinRef(connector=connector.id, pin=signal.pin): signal.name
        for connector in harness.connectors
        for signal in index.pinout(connector)
    }
    connected: list[tuple[Cell, ...]] = []
    isolated: list[tuple[Cell, ...]] = []
    number = 0
    for net in nets(harness):
        if not net.pins:
            continue  # no pin to measure at
        number += 1
        signals = " / ".join(dict.fromkeys(names[pin] for pin in net.pins if names[pin]))
        first, *others = net.pins
        for pin in others:
            way = " – ".join(net.way(first, pin))
            row = (words["connected"], number, signals, end_name(first), end_name(pin), way)
            connected.append(row)
        rest = ", ".join(map(end_name, others))
        isolated.append(
            (words["isolated"], number, signals, end_name(first), words["others"], rest)
        )
    for cables in loose_shields(harness):
        number += 1
        shield = words["loose_shield"].format(", ".join(cables))
        isolated.append((words["isolated"], number, "", shield, words["others"], ""))
    rows = tuple((place, *row, None, None) for place, row in enumerate((*connected, *isolated), 1))
    header = (
        *("position", "check", "net", "signals", "probe_1", "probe_2", "way"),
        *("result", "signature"),
    )
    return Report(words["continuity"], tuple(words[name] for name in header), rows)


def _number(value: float) -> int | float:
    return int(value) if value == int(value) else value
