"""The error journal: every ERROR the app logs also lands in the database, so
the admin can see what broke (/errors) without the container's log, and the
scheduler can tell them once a day that something did."""

import contextlib
import logging
import time
import traceback
from collections.abc import Callable

from app.db import Store


class Journal(logging.Handler):
    """Writes ERROR and worse to the errors table. Never raises, never
    recurses: a write that fails is dropped (the record is in the log anyway)."""

    def __init__(self, store: Store, clock: Callable[[], float] = time.time):
        super().__init__(logging.ERROR)
        self.store = store
        self.clock = clock
        self.busy = False

    def emit(self, record: logging.LogRecord) -> None:
        if self.busy:
            return
        self.busy = True
        try:
            # The journal must never break what's being logged.
            with contextlib.suppress(Exception):
                self.store.add_error(int(self.clock()), record.name, *describe(record))
        finally:
            self.busy = False


def describe(record: logging.LogRecord) -> tuple[str, str]:
    """(summary, traceback): the message, and what was raised if anything."""
    summary, detail = record.getMessage(), ""
    if record.exc_info and record.exc_info[1] is not None:
        error = record.exc_info[1]
        summary += f" — {type(error).__name__}: {error}"
        detail = "".join(traceback.format_exception(error))
    return summary, detail


def install(store: Store, logger: str = "reminders") -> Journal:
    """On the app's loggers ("reminders.*" all go through this one)."""
    journal = Journal(store)
    logging.getLogger(logger).addHandler(journal)
    return journal
