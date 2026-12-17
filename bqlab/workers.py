"""Background threads for BigQuery calls so the window stays responsive."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PyQt6.QtCore import QThread, pyqtSignal

from bqlab.bq import QueryCancelled

LOGGER = logging.getLogger("bqlab.workers")


class CallThread(QThread):
    """Run a callable and deliver the result, or the exception, to the UI thread."""

    succeeded = pyqtSignal(object)
    failed = pyqtSignal(object)

    def __init__(self, fn: Callable[[], object], parent: object | None = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            self.succeeded.emit(self._fn())
        except QueryCancelled as exc:
            self.failed.emit(exc)
        except Exception as exc:
            LOGGER.exception("Background task failed")
            self.failed.emit(exc)
