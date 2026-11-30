"""Sends reminders when they're due and keeps nagging until "done".

The first reminder comes at the time that was set, whatever the hour. Repeats
come 30 minutes later, then 2 hours, then every 4 hours, but not in the quiet
hours: one that falls there waits for the morning. The previous reminder
message is deleted, so the chat holds one live reminder per task.

Everything is in the database, so a restart loses nothing: whatever came due
while the bot was down goes out on the first tick.
"""

import asyncio
import logging
import time
from collections.abc import Callable

from app import views
from app.config import Settings
from app.db import OPEN, Store, Task
from app.telegram import Telegram, TelegramError
from app.times import after_quiet_hours

log = logging.getLogger("reminders.scheduler")

TICK_SECONDS = 15
NAG_MINUTES = (30, 120, 240)  # after the 1st reminder, the 2nd, the 3rd and on
RETRY_SECONDS = 600


class Scheduler:
    def __init__(self, store: Store, tg: Telegram, settings: Settings, clock: Callable[[], float] = time.time):
        self.store = store
        self.tg = tg
        self.settings = settings
        self.clock = clock

    def next_nag(self, sent_at: int, nags_before: int) -> int:
        minutes = NAG_MINUTES[min(nags_before, len(NAG_MINUTES) - 1)]
        s = self.settings
        return after_quiet_hours(sent_at + minutes * 60, s.tz, s.quiet_start, s.quiet_end)

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("Tick failed")
            await asyncio.sleep(TICK_SECONDS)

    async def tick(self) -> None:
        now = int(self.clock())
        for task in self.store.due(now):
            # Sending the ones before took time: this one may be done by now.
            fresh = self.store.get(task.id)
            if fresh and fresh.status == OPEN and fresh.next_at is not None and fresh.next_at <= now:
                await self.remind(fresh, now)

    async def remind(self, task: Task, now: int) -> None:
        assert task.next_at is not None
        text, buttons = views.reminder(task)
        try:
            msg_id = await self.tg.send(task.assignee_id, text, buttons)
        except TelegramError as e:
            log.warning("Reminder %s not sent: %s", task.id, e)
            self.store.retry_later(task.id, task.next_at, now + RETRY_SECONDS)
            return
        if not self.store.sent(task.id, task.next_at, msg_id, self.next_nag(now, task.nags)):
            # Done or snoozed while it was being sent: the new message is stale.
            await self.tg.edit(task.assignee_id, msg_id, text)
            return
        if task.msg_id:
            await self.tg.delete(task.assignee_id, task.msg_id)
