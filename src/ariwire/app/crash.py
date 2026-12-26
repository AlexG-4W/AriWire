"""Handling of unexpected errors: logging, rescue of the project and a message to the user."""

import faulthandler
import logging
import sys
import threading
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType

from PySide6.QtCore import QObject, Signal

log = logging.getLogger("ariwire")

LARGEST_LOG = 1_000_000
Rescue = Callable[[str], None]


def start_log(home: Path) -> Path:
    """Log errors to a rotating file and return its path."""
    folder = home / "logs"
    path = folder / "ariwire.log"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            path, maxBytes=LARGEST_LOG, backupCount=1, encoding="utf-8", delay=True
        )
    except OSError:
        return path  # the program also works without a log
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    for old in log.handlers[:]:
        log.removeHandler(old)
        old.close()
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return path


def watch_hard_crashes(home: Path) -> None:
    """Dump the Python stack to a file on fatal errors such as a segmentation fault."""
    try:
        # faulthandler needs the file to stay open until the program exits.
        stream = (home / "logs" / "crash.log").open("a", encoding="utf-8")
    except OSError:
        return
    faulthandler.enable(stream)


class Watch(QObject):
    """Handles uncaught exceptions of all threads."""

    _found = Signal(str)  # queued connection to the GUI thread

    def __init__(self, rescue: Rescue) -> None:
        """``rescue`` saves the project and informs the user; it receives a short error text."""
        super().__init__()
        self._rescue = rescue
        self._is_busy = False
        self._found.connect(self._tell)

    def install(self) -> None:
        """Install the exception hooks; PySide6 also reports exceptions in slots through them."""
        sys.excepthook = self.caught
        threading.excepthook = lambda found: self.caught(
            found.exc_type, found.exc_value or found.exc_type(), found.exc_traceback
        )

    def caught(
        self,
        kind: type[BaseException],
        error: BaseException,
        traceback: TracebackType | None,
    ) -> None:
        """Log the error, then save the project and inform the user."""
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, error, traceback)
            return
        log.critical("unhandled error", exc_info=(kind, error, traceback))
        self._found.emit(f"{kind.__name__}: {error}")

    def _tell(self, text: str) -> None:
        if self._is_busy:  # an error inside the rescue itself
            return
        self._is_busy = True
        try:
            self._rescue(text)
        except Exception:
            log.exception("the project could not be rescued")
        finally:
            self._is_busy = False
