"""Periodic copy of the open project for recovery after a crash."""

import datetime
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QLockFile, QObject, QTimer, Signal

from ariwire import services
from ariwire.app.document import Document
from ariwire.core.base import DataError
from ariwire.core.model import Harness
from ariwire.io.files import replace_file

log = logging.getLogger(__name__)

PERIOD_MS = 60_000


@dataclass(frozen=True, slots=True)
class Copy:
    """A copy left behind by an instance that did not exit normally."""

    file: Path
    path: Path | None  # the project file, None if it was never saved
    name: str
    time: str
    stamp: tuple[int, int] | None = None  # stamp of the project file when it was read, see Document


class Autosave(QObject):
    """Writes the copy; a lock file marks it as belonging to a running instance."""

    failed = Signal()  # no copy could be written

    def __init__(self, document: Document, home: Path) -> None:
        super().__init__(document)
        self._document = document
        self._folder = home / "autosave"
        self._name = uuid4().hex[:12]
        self._lock: QLockFile | None = None
        self._saved: Harness | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(PERIOD_MS)
        self.timer.timeout.connect(self.save)
        self.timer.start()
        document.state_changed.connect(self._look)

    @property
    def file(self) -> Path:
        """Return the path of the copy of this instance."""
        return self._folder / f"{self._name}.ariwire"

    def save(self) -> bool:
        """Write a copy if there are unsaved changes; return False if writing failed."""
        document = self._document
        if not document.is_modified:
            return True
        if document.harness is self._saved:
            return True
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            if self._lock is None:
                self._lock = QLockFile(str(self.file.with_suffix(".lock")))
                self._lock.setStaleLockTime(0)
                self._lock.tryLock(0)
            services.save_project(document.harness, self.file)
            about = {
                "path": str(document.path) if document.path else None,
                "name": document.harness.name,
                "stamp": document.stamp,
                "time": datetime.datetime.now().astimezone().isoformat(timespec="minutes"),
            }
            text = json.dumps(about, ensure_ascii=False)
            replace_file(self.file.with_suffix(".json"), text.encode())
        except (OSError, DataError):
            log.exception("the copy of the project is not written")
            self.failed.emit()
            return False
        self._saved = document.harness
        return True

    def _look(self) -> None:
        if not self._document.is_modified:
            self.clear()

    def clear(self) -> None:
        """Remove the copy, because the project was saved or its changes were discarded."""
        self._saved = None
        self._remove(self.file)
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None

    def _remove(self, file: Path) -> None:
        for suffix in (".ariwire", ".json"):
            try:
                file.with_suffix(suffix).unlink(missing_ok=True)
            except OSError:
                log.warning("cannot remove %s", file.with_suffix(suffix))

    # --- copies left by other instances ------------------------------------------------

    def found(self) -> list[Copy]:
        """Return the copies whose instance is not running, the latest first."""
        copies = []
        for file in self._folder.glob("*.ariwire") if self._folder.is_dir() else ():
            if file == self.file or not self._is_left(file):
                continue
            try:
                about = json.loads(file.with_suffix(".json").read_text(encoding="utf-8"))
                path = Path(about["path"]) if about["path"] else None
                # Without a stamp a newer project file cannot be detected.
                stamp = about.get("stamp")
                stamp = (int(stamp[0]), int(stamp[1])) if stamp else None
                copies.append(Copy(file, path, str(about["name"]), str(about["time"]), stamp))
            except (OSError, ValueError, LookupError, TypeError, AttributeError):
                copies.append(Copy(file, None, file.stem, ""))
        return sorted(copies, key=lambda copy: copy.time, reverse=True)

    def _is_left(self, file: Path) -> bool:
        """Return True if the instance that wrote the copy is not running."""
        lock = QLockFile(str(file.with_suffix(".lock")))
        lock.setStaleLockTime(0)
        is_left = lock.tryLock(0)
        if is_left:
            lock.unlock()
        return is_left

    def forget(self, copy: Copy) -> None:
        """Remove a copy that the user has declined."""
        self._remove(copy.file)
