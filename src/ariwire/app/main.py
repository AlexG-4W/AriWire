"""Entry point of the GUI: ``ariwire-gui [Qt options] [project.ariwire]``."""

import multiprocessing
import sys
from pathlib import Path
from string import punctuation
from urllib.parse import quote, unquote

from PySide6.QtWidgets import QApplication

from ariwire import services
from ariwire.app import crash
from ariwire.app.language import install_language
from ariwire.app.main_window import MainWindow

# ASCII characters stay unquoted, except the escape character itself.
UNQUOTED = " " + punctuation.replace("%", "")
# Windows allows file names that are not valid UTF-16.
ANY_NAME = "surrogatepass"


def _quoted(argument: str) -> str:
    return quote(argument, safe=UNQUOTED, errors=ANY_NAME)


def _unquoted(argument: str) -> str:
    return unquote(argument, errors=ANY_NAME)


def main() -> int:
    """Run the program and return its exit code."""
    # QApplication removes its own options, such as -platform, but on Windows it also replaces
    # Cyrillic letters by "?". The arguments are therefore passed quoted and unquoted below.
    application = QApplication([_quoted(argument) for argument in sys.argv])
    application.setApplicationName("AriWire")
    home = services.user_folder()
    crash.start_log(home)
    crash.watch_hard_crashes(home)
    workspace = services.open_workspace(home)
    install_language(application, workspace.settings.language)
    window = MainWindow(workspace, home)
    crash.Watch(window.rescue).install()
    window.show()
    is_restored = window.offer_recovery()
    if arguments := application.arguments()[1:]:
        path = Path(_unquoted(arguments[0]))
        if is_restored:
            window.tell_not_opened(path)
        else:
            window.open_any(path)
    return application.exec()


if __name__ == "__main__":
    # Child processes started by plugins also enter here in the frozen build.
    multiprocessing.freeze_support()
    sys.exit(main())
