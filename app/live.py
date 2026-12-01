"""Live updates for the web app: open pages hear "something changed" and
fetch again (GET /api/events, server-sent events).

No hooks in the code that writes: one connection does every write, so its
total_changes counter moves whenever anything in the database changed. The
hub looks at it about once a second and wakes every open stream; a burst of
changes within that second is one event. Nothing is filtered per person: a
handful of people, and the page refetches only what it shows.
"""

import asyncio
import logging

from app.db import Store

log = logging.getLogger("reminders.live")

POLL_SECONDS = 1.0
# One person's open streams (tabs, devices); past this the oldest is closed.
MAX_STREAMS_PER_USER = 10


class Stream:
    """One open page: woken when there's news, or when it's to close."""

    def __init__(self, user_id: int):
        self.user_id = user_id
        self.wake = asyncio.Event()
        self.closed = False

    def close(self) -> None:
        self.closed = True
        self.wake.set()


class Hub:
    def __init__(self, store: Store):
        self.store = store
        self.seen = store.db.total_changes
        self.streams: list[Stream] = []

    def open(self, user_id: int) -> Stream:
        stream = Stream(user_id)
        self.streams.append(stream)
        mine = [s for s in self.streams if s.user_id == user_id]
        for old in mine[:-MAX_STREAMS_PER_USER]:
            self.drop(old)
        return stream

    def drop(self, stream: Stream) -> None:
        stream.close()
        if stream in self.streams:
            self.streams.remove(stream)

    def poll(self) -> bool:
        """One look at the database: True (and every stream woken) if it changed."""
        changes = self.store.db.total_changes
        if changes == self.seen:
            return False
        self.seen = changes
        for stream in self.streams:
            stream.wake.set()
        return True

    def close_all(self) -> None:
        for stream in list(self.streams):
            self.drop(stream)

    async def run(self) -> None:
        while True:
            await asyncio.sleep(POLL_SECONDS)
            try:
                self.poll()
            except Exception:
                log.exception("Live poll failed")
