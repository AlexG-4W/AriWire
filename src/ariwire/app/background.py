"""Runs long operations in a worker thread to keep the window responsive."""

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QObject,
    QRunnable,
    QThreadPool,
    QTimer,
    Signal,
)

log = logging.getLogger(__name__)

PATIENCE_MS = 200  # ``busy`` is signalled only for work that takes longer than this


class _Signals(QObject):
    done = Signal(int, object)
    failed = Signal(int, object)


class _Task(QRunnable):
    def __init__(self, number: int, work: Callable[[], object], signals: _Signals) -> None:
        super().__init__()
        self._number, self._work, self._signals = number, work, signals

    def run(self) -> None:
        try:
            result = self._work()
        except Exception as exc:
            self._signals.failed.emit(self._number, exc)
        else:
            self._signals.done.emit(self._number, result)


class Background(QObject):
    """Runs one task at a time.

    By default a new task discards the pending ones and their results. With ``drops_old=False``
    every task runs, in order, and every result is delivered.
    """

    busy = Signal(bool)  # True when work exceeds PATIENCE_MS, False when it is finished

    def __init__(self, parent: QObject, *, drops_old: bool = True) -> None:
        super().__init__(parent)
        self._signals = _Signals(self)
        self._signals.done.connect(self._finish)
        self._signals.failed.connect(self._fail)
        self._drops_old = drops_old
        self._number = 0
        self._awaited: dict[int, tuple[Callable[[Any], None], Callable[[Exception], None]]] = {}
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._patience = QTimer(self)
        self._patience.setSingleShot(True)
        self._patience.setInterval(PATIENCE_MS)
        self._patience.timeout.connect(self._tell)

    @property
    def is_working(self) -> bool:
        """Return True if a result is still pending."""
        return bool(self._awaited)

    def run[T](
        self,
        work: Callable[[], T],
        then: Callable[[T], None],
        otherwise: Callable[[Exception], None],
    ) -> None:
        """Run ``work`` in the worker thread, then call ``then`` or ``otherwise`` in this thread."""
        if self._drops_old:
            self._forget()
        self._number += 1
        self._awaited[self._number] = (then, otherwise)
        self._pool.start(_Task(self._number, work, self._signals))
        if not self._patience.isActive():
            self._patience.start()

    def cancel(self) -> None:
        """Discard the result of the current work without waiting for it."""
        self._forget()
        self._over()

    def wait(self) -> None:
        """Block until all work is done and deliver the results; needed before the program exits."""
        self._pool.waitForDone()
        QCoreApplication.sendPostedEvents(self, QEvent.Type.MetaCall.value)

    def _forget(self) -> None:
        self._awaited.clear()
        self._pool.clear()  # drops tasks that have not started

    def _tell(self) -> None:
        if self.is_working:
            self.busy.emit(True)

    def _over(self) -> None:
        if not self.is_working:
            self._patience.stop()
            self.busy.emit(False)

    def _finish(self, number: int, result: object) -> None:
        if (awaited := self._awaited.pop(number, None)) is not None:
            self._over()
            awaited[0](result)

    def _fail(self, number: int, error: Exception) -> None:
        if (awaited := self._awaited.pop(number, None)) is not None:
            self._over()
            awaited[1](error)
