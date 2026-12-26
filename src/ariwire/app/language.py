"""Language and colour scheme of the user interface."""

from importlib.resources import files
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, Qt, QTranslator
from PySide6.QtGui import QGuiApplication

SCHEMES = {
    "system": Qt.ColorScheme.Unknown,
    "light": Qt.ColorScheme.Light,
    "dark": Qt.ColorScheme.Dark,
}
TRANSLATIONS = Path(str(files("ariwire.app") / "translations"))


def chosen_language(setting: str) -> str:
    """Resolve the language setting; "system" follows the language of Windows."""
    if setting != "system":
        return setting
    return "ru" if QLocale.system().language() == QLocale.Language.Russian else "en"


def install_language(application: QCoreApplication, setting: str) -> list[QTranslator]:
    """Install the translations of AriWire and Qt; English needs none."""
    language = chosen_language(setting)
    if language == "en":
        return []
    qt_folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    found = []
    for name, folder in ((f"qtbase_{language}", qt_folder), (f"ariwire_{language}", TRANSLATIONS)):
        translator = QTranslator(application)
        if translator.load(name, str(folder)):
            application.installTranslator(translator)
            found.append(translator)
    return found


def set_theme(name: str) -> None:
    """Set a light, dark or system colour scheme."""
    QGuiApplication.styleHints().setColorScheme(SCHEMES[name])
