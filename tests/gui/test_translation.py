"""The window is completely translated into Russian, including the messages of the core."""

import ast
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QTabWidget,
    QWidget,
)
from tests.gui.conftest import Answers
from tools.translations import SOURCE, untranslated

from ariwire import services
from ariwire.app.language import chosen_language, install_language
from ariwire.app.main_window import MainWindow
from ariwire.app.messages import MESSAGES, WORDS, say
from ariwire.app.questions import Answer
from ariwire.core.edit import change_drawing
from ariwire.core.model import Harness
from ariwire.core.validation import validate

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests/fixtures"
RUSSIAN = re.compile("[А-Яа-яЁё]")


@pytest.fixture
def russian(qapp: QApplication) -> Iterator[None]:
    translators = install_language(qapp, "ru")
    assert len(translators) == 2, "the texts of Qt and of the window"
    yield
    for translator in translators:
        qapp.removeTranslator(translator)


def test_nothing_is_left_without_a_translation() -> None:
    assert untranslated(SOURCE) == []


def test_translation_has_the_same_places_for_values() -> None:
    for message in ET.parse(SOURCE).getroot().iter("message"):  # noqa: S314 (project file)
        source, target = message.findtext("source", ""), message.findtext("translation", "")
        places = [re.findall(r"\{[^}]*\}", text) for text in (source, target)]
        numbered = [part for part in places[1] if re.fullmatch(r"\{\d\}", part)]
        assert len(places[0]) == len(places[1]) or source in MESSAGES, source
        assert not numbered or len(numbered) == len(places[1]), source
        shortcut = "&" in source.replace("&&", "")
        assert shortcut == ("&" in target.replace("&&", "")), source


# --- messages of the core ------------------------------------------------------------------

SPOKEN = {
    *("DataError", "PluginError", "ImageError", "NoRouteError", "_FormatError"),
    *("_error", "_warning", "warn"),
}


def literal(node: ast.expr) -> str:
    """Return the text of a string expression with {} in place of its values."""
    match node:
        case ast.Constant(value=str(text)):
            return text
        case ast.JoinedStr(values=values):
            return "".join(literal(value) for value in values)
        case ast.FormattedValue():
            return "{}"
        case ast.BinOp(left=left, right=right):
            return literal(left) + literal(right)
    return ""


def spoken_messages() -> Iterator[tuple[str, str]]:
    """Yield every message in the code of the layers below the window."""
    for path in sorted((ROOT / "src/ariwire").rglob("*.py")):
        if "app" in path.parts or path.name == "cli.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            texts: list[str] = []
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if name in SPOKEN:
                    texts = [literal(argument) for argument in node.args]
            elif isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "message":
                texts = [literal(node.value)]
            for text in texts:
                if " " in text and re.search(r"[a-z]{2}", text.replace("{}", "")):
                    yield path.name, text


def test_every_message_of_the_core_has_a_pattern() -> None:
    found = set(spoken_messages())
    assert len(found) > 100
    missing = sorted(
        (file, text) for file, text in found if text not in MESSAGES and text not in WORDS
    )
    assert missing == []


@pytest.mark.usefixtures("russian")
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("wire L3 is not used", "не используется: провод L3"),
        ("X1.2 cannot be joined to itself", "X1.2 нельзя соединить с самим собой"),
        ("C1 refers to unknown pin X1.9", "C1 ссылается на то, чего нет: контакт X1.9"),
        (
            "жгут.ariwire: not valid JSON: Expecting value",
            "жгут.ariwire: неверный JSON: Expecting value",
        ),
        ("a.zip/library.toml: name: Field required", "a.zip/library.toml: name: обязательное поле"),
        ("X3 has only 2 contacts from 1 on", "у X3 начиная с 1 контактов только 2"),
        (
            "plugin bom is skipped: needs plugin API >=0.1,<0.2, this AriWire has 1.0",
            "плагин bom пропущен: нужен API плагинов >=0.1,<0.2, а у этой AriWire — 1.0",
        ),
        (
            "plugin bom is skipped: it is for another version of AriWire: No module named 'a'",
            "плагин bom пропущен: он сделан для другой версии AriWire: No module named 'a'",
        ),
        (
            "a: made for a newer AriWire (library format 2, this version reads up to 1)",
            "a: для более новой AriWire (формат библиотеки 2, эта версия читает до 1)",
        ),
        (
            "a.ariwire: cannot be converted from schema 1: KeyError: 'harness'",
            "a.ariwire: не удалось перевести со схемы 1: KeyError: 'harness'",
        ),
        (
            "settings.json: theme: Input should be 'system', 'light' or 'dark'",
            "settings.json: theme: ожидается 'system', 'light' or 'dark'",
        ),
        ("a: b: Input should be greater than 0", "a: b: должно быть больше 0"),
        ("a text of a plugin", "a text of a plugin"),
        ("", ""),
    ],
)
def test_message_is_said_in_russian(text: str, expected: str) -> None:
    assert say(text) == expected


def test_english_window_says_the_same_as_the_core(branched: Harness) -> None:
    broken = branched.model_copy(update={"cables": (), "segments": ()})
    for issue in validate(broken):
        assert say(issue.message) == issue.message


# --- the window ----------------------------------------------------------------------------

# Names, units and signs that are the same in both languages.
SAME = re.compile(
    r"AriWire|English|Русский|(?:[\W\d_]+|[A-Z]+\d*(?:[.:-]\w+)*)*|.*branched\.\w+( — AriWire)?"
)


def texts_of(widget: QWidget) -> Iterator[str]:
    for child in [widget, *widget.findChildren(QWidget)]:
        yield child.toolTip()
        yield child.windowTitle()
        match child:
            case QAbstractButton() | QLabel():
                yield child.text()
            case QGroupBox():
                yield child.title()
            case QLineEdit():
                yield child.placeholderText()
            case QComboBox():
                yield from (child.itemText(number) for number in range(child.count()))
            case QTabWidget():
                yield from (child.tabText(number) for number in range(child.count()))


def english(texts: Iterator[str]) -> list[str]:
    """Return the texts that have no Russian letter and are not names."""
    # Template fields such as {wire} count as names.
    plain = {text for text in texts if not SAME.fullmatch(re.sub(r"\{\w+\}", "", text))}
    return sorted(text for text in plain if text and not RUSSIAN.search(text))


@pytest.mark.usefixtures("russian")
def test_russian_window_has_no_english_words(
    workspace: services.Workspace, home: Path, qapp: QApplication
) -> None:
    window = MainWindow(workspace, home)
    window.questions = answers = Answers(window)
    window.show()
    assert english(texts_of(window)) == []
    window.open_project(FIXTURES / "projects/branched.ariwire")
    window.do("Look", lambda harness: change_drawing(harness, look=2))
    harness_texts = {"D-Sub, 9 contacts · контактов: 9", "N2 branch"}
    for owner in (
        (),
        ("connectors", "X1"),
        ("splices", "SP1"),
        ("cables", "W1"),
        ("wires", "L1"),
        ("nodes", "N1"),
        ("segments", "S1"),
        ("connections", "C6"),
    ):
        window.selection.set(owner)
        assert set(english(texts_of(window))) <= harness_texts, owner
    for action in window.actions_.values():
        assert RUSSIAN.search(action.text()), action.text()
        assert RUSSIAN.search(action.toolTip()), action.toolTip()
    for menu in window.menus.values():
        assert RUSSIAN.search(menu.title())
    for dialog in (
        window.editing.join_range(),
        window.parts.new_part("connector"),
        window.parts.new_part("cable"),
        window.open_settings(),
        window.output.export(),
    ):
        assert english(texts_of(dialog)) == []
        dialog.close()
    for grid in (window.connections.grid,):
        titles = [column.title for column in grid.model.columns]
        assert english(iter(titles)) == []
    answers.unsaved_answer = Answer.DISCARD
    window.close()
    window.deleteLater()


def test_language_of_the_system_is_only_a_default() -> None:
    assert chosen_language("ru") == "ru"
    assert chosen_language("en") == "en"
    assert chosen_language("system") in {"ru", "en"}
    application = QCoreApplication.instance()
    assert application is None or install_language(application, "en") == []
