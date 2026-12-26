"""Fixed texts on the drawing in all drawing languages."""

from ariwire.core.fonts import fit
from ariwire.core.model import Harness
from ariwire.render import styles

TEXTS = {
    "en": {
        "free": "free",
        "revision": "rev. {}",
        "unused": "{} more pins are not used",
        "in": "in",
        "out": "out",
        "io": "in/out",
        "pwr": "pwr",
        "gnd": "gnd",
        "area": "{} mm²",
        "length": "{} mm",
        "shield": "shield",
        "pin": "Pin",
        "signal": "Signal",
        "role": "Role",
        "description": "Description",
        "joined": "Goes to",
        "connections": "Connections",
        "from": "From",
        "to": "To",
        "conductor": "Wire",
        "color": "Colour",
        "area_mm2": "mm²",
        "length_mm": "Length, mm",
        "topology": "Topology",
        "not_to_scale": "not to scale",
        "length_text": "{} mm",
        "bundle": "{} wires · D ≈ {} mm",
        "empty": "no wires",
        "segments": "Segments",
        "segment": "Segment",
        "wires": "Wires",
        "diameter": "D, mm",
        "content": "Content",
        "core": "Core",
        "estimate": "estimate:",
        "measured": "a given diameter d is used as it is",
    },
    "ru": {
        "free": "свободный",
        "revision": "ред. {}",
        "unused": "ещё контактов не используется: {}",
        "in": "вход",
        "out": "выход",
        "io": "вход/выход",
        "pwr": "питание",
        "gnd": "земля",
        "area": "{} мм²",
        "length": "{} мм",
        "shield": "экран",
        "pin": "Контакт",
        "signal": "Сигнал",
        "role": "Роль",
        "description": "Описание",
        "joined": "Куда идёт",
        "connections": "Соединения",
        "from": "Откуда",
        "to": "Куда",
        "conductor": "Провод",
        "color": "Цвет",
        "area_mm2": "мм²",
        "length_mm": "Длина, мм",
        "topology": "Топология",
        "not_to_scale": "не в масштабе",
        "length_text": "{} мм",
        "bundle": "проводов: {} · D ≈ {} мм",
        "empty": "без проводов",
        "segments": "Сегменты",
        "segment": "Сегмент",
        "wires": "Проводов",
        "diameter": "D, мм",
        "content": "Состав",
        "core": "Жила",
        "estimate": "оценка:",
        "measured": "заданный диаметр d берётся как есть",
    },
}
# Used instead of the text above if its first value is 1. The Russian texts need no such forms.
SINGULAR = {
    "en": {
        "unused": "{} more pin is not used",
        "bundle": "{} wire · D ≈ {} mm",
    },
    "ru": {},
}


class Words:
    """Texts of one language."""

    def __init__(self, language: str) -> None:
        self._texts = TEXTS[language]
        self._singular: dict[str, str] = SINGULAR[language]

    def __call__(self, name: str, *values: object) -> str:
        """Return a text with its placeholders filled in."""
        is_one = name in self._singular and values[0] == 1
        return (self._singular if is_one else self._texts)[name].format(*values)

    def heading(self, harness: Harness, limit: float) -> str:
        """Return number, name and revision, the heading of every view."""
        revision = self("revision", harness.revision) if harness.revision else ""
        parts = (harness.number, harness.name, revision)
        return " · ".join(fit(part, styles.TITLE_SIZE, limit) for part in parts if part)
