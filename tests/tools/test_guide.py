"""The user guide names only what exists in the window."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from tools.translations import SOURCE

GUIDE = Path(__file__).parents[2] / "docs/user-guide.md"


def plain(text: str) -> str:
    return text.replace("&", "").rstrip("…")


def test_every_picture_is_there_and_every_one_is_shown() -> None:
    shown = {GUIDE.parent / name for name in re.findall(r"!\[[^]]+\]\(([^)]+)\)", guide())}
    assert shown == set((GUIDE.parent / "images/guide").glob("*.png"))


def test_names_of_buttons_and_menus_are_those_of_the_window() -> None:
    known = {
        plain(message.findtext("translation", "")).replace("{}", "мм")
        for message in ET.parse(SOURCE).getroot().iter("message")  # noqa: S314 (project file)
    }
    named = {
        plain(part)
        for name in re.findall(r"\*\*(.+?)\*\*", guide())
        for part in name.split(" → ")
        if name != "так"
    }
    assert len(named) > 20
    assert named - known == set()


def guide() -> str:
    return GUIDE.read_text(encoding="utf-8")
