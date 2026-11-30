"""Sends reminders when they're due and keeps nagging until "done".

The first reminder comes at the time that was set, whatever the hour. Repeats
come 30 minutes later, then 2 hours, then every 4 hours, but not in the quiet
hours: one that falls there waits for the morning. The previous reminder
message is deleted, so the chat holds one live reminder per task.

A reminder goes to Telegram and, when the person turned it on in the web
app, as a push notification to their browsers. Either is enough: if Telegram
is down but a push went through, it counts as sent.

Every morning (DIGEST_HOUR) each person gets the day's list in Telegram.

Everything is in the database, so a restart loses nothing: whatever came due
while the bot was down goes out on the first tick.
"""

import asyncio
import datetime
import logging
import time
from collections.abc import Callable

from app import views
from app.config import Settings
from app.db import OPEN, Store, Task
from app.push import Push
from app.telegram import Telegram, TelegramError
from app.times import after_quiet_hours, at_hour

log = logging.getLogger("reminders.scheduler")

TICK_SECONDS = 15
NAG_MINUTES = (30, 120, 240)  # after the 1st reminder, the 2nd, the 3rd and on
# After this many, once a day ("ещё актуально?"): every 4 hours forever gets a bot muted.
NAGS_BEFORE_DAILY = 6
RETRY_SECONDS = 600
# Started late (a restart at noon): the digest still goes out within these hours.
DIGEST_WINDOW_HOURS = 3


class Scheduler:
    def __init__(
        self, store: Store, tg: Telegram, settings: Settings, push: Push | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.store = store
        self.tg = tg
        self.settings = settings
        self.push = push
        self.clock = clock
        self.last_tick = int(clock())

    def next_nag(self, sent_at: int, nags_before: int) -> int:
        if nags_before + 1 >= NAGS_BEFORE_DAILY:
            minutes = 24 * 60
        else:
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
            # One broken task must not hold up everyone else's reminders.
            try:
                # Sending the ones before took time: this one may be done by now.
                fresh = self.store.get(task.id)
                if fresh and fresh.status == OPEN and fresh.next_at is not None and fresh.next_at <= now:
                    await self.remind(fresh, now)
            except Exception:
                log.exception("Reminder %s failed", task.id)
        try:
            await self.digests(now)
            await self.review_invites(now)
        except Exception:
            log.exception("Digests failed")
        # For /health: the scheduler is alive.
        self.last_tick = now

    async def remind(self, task: Task, now: int) -> None:
        assert task.next_at is not None
        text, buttons = views.reminder(task, self.settings.allowed)
        pushed = 0
        if self.push:
            pushed = await self.push.send(task.assignee_id, views.push_payload(task, self.settings.allowed))
        msg_id = None
        try:
            msg_id = await self.tg.send(task.assignee_id, text, buttons)
        except TelegramError as e:
            log.warning("Reminder %s not sent to Telegram: %s", task.id, e)
            if not pushed:
                self.store.retry_later(task.id, task.next_at, now + RETRY_SECONDS)
                return
        if not self.store.sent(task.id, task.next_at, msg_id, self.next_nag(now, task.nags)):
            # Done or snoozed while it was being sent: the new message is stale.
            if msg_id:
                await self.tg.edit(task.assignee_id, msg_id, text)
            return
        if msg_id and task.msg_id:
            await self.tg.delete(task.assignee_id, task.msg_id)

    async def review_invites(self, now: int) -> None:
        """Once a week: "разберём входящие?" to whoever has something to sort."""
        s = self.settings
        if s.review_hour < 0:
            return
        moment = datetime.datetime.fromtimestamp(now, s.tz)
        if moment.weekday() != s.review_weekday or not s.review_hour <= moment.hour < s.review_hour + DIGEST_WINDOW_HOURS:
            return
        year, week, _ = moment.isocalendar()
        key = f"review-{year}-W{week:02d}"
        for user_id in s.allowed:
            if self.store.digest_sent(user_id, key):
                continue
            tasks = self.store.to_review(user_id, now)
            if tasks:
                inbox = sum(1 for t in tasks if t.due_at is None and not t.someday)
                someday = sum(1 for t in tasks if t.due_at is None and t.someday)
                text, buttons = views.review_invite(inbox, someday, len(tasks) - inbox - someday)
                try:
                    await self.tg.send(user_id, text, buttons)
                except TelegramError as e:
                    log.warning("Review invite for %s not sent: %s", user_id, e)
                    continue
            self.store.mark_digest(user_id, key)

    async def digests(self, now: int) -> None:
        s = self.settings
        if s.digest_hour < 0:
            return
        moment = datetime.datetime.fromtimestamp(now, s.tz)
        if not s.digest_hour <= moment.hour < s.digest_hour + DIGEST_WINDOW_HOURS:
            return
        day, day_end = moment.date().isoformat(), at_hour(now, s.tz, 0, days=1)
        for user_id in s.allowed:
            if self.store.digest_sent(user_id, day):
                continue
            found = views.digest(self.store.open_for(user_id), s.tz, now, day_end, day, s.web_url)
            if found:
                text, buttons = found
                try:
                    await self.tg.send(user_id, text, buttons)
                except TelegramError as e:
                    # Not marked: the next tick tries again (within the window).
                    log.warning("Digest for %s not sent: %s", user_id, e)
                    continue
            self.store.mark_digest(user_id, day)
