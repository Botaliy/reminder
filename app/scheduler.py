"""Sends reminders when they're due and keeps nagging until "done".

The first reminder comes at the time that was set, whatever the hour (or that
much earlier, when asked: "встреча в 15, напомни за час"). Repeats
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
from app.prefs import Prefs, prefs_of
from app.push import Push
from app.telegram import Telegram, TelegramError
from app.times import after_quiet_hours, at_hour, in_quiet_hours

log = logging.getLogger("reminders.scheduler")

TICK_SECONDS = 15
NAG_MINUTES = (30, 120, 240)  # after the 1st reminder, the 2nd, the 3rd and on
# After this many, once a day ("ещё актуально?"): every 4 hours forever gets a bot muted.
NAGS_BEFORE_DAILY = 6
RETRY_SECONDS = 600
# A task set for someone else, still open this long after its time: the asker hears.
ASKER_AFTER_SECONDS = 3 * 3600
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
        self.cleaned_on = ""

    def prefs(self, user_id: int) -> Prefs:
        return prefs_of(self.store, self.settings, user_id)

    def next_nag(self, sent_at: int, nags_before: int, prefs: Prefs | None = None) -> int:
        if nags_before + 1 >= NAGS_BEFORE_DAILY:
            minutes = 24 * 60
        else:
            minutes = NAG_MINUTES[min(nags_before, len(NAG_MINUTES) - 1)]
        quiet = (prefs.quiet_start, prefs.quiet_end) if prefs else (self.settings.quiet_start, self.settings.quiet_end)
        return after_quiet_hours(sent_at + minutes * 60, self.settings.tz, *quiet)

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
            await self.tell_askers(now)
        except Exception:
            log.exception("Digests failed")
        today = datetime.datetime.fromtimestamp(now, self.settings.tz).date().isoformat()
        if today != self.cleaned_on:
            self.cleaned_on = today
            self.store.cleanup(now, today)
        # For /health: the scheduler is alive.
        self.last_tick = now

    async def remind(self, task: Task, now: int) -> None:
        assert task.next_at is not None
        s = self.settings
        text, buttons = views.reminder(task, s.allowed, s.tz, now)
        prefs = self.prefs(task.assignee_id)
        pushed = 0
        if self.push and prefs.channel in ("both", "push"):
            pushed = await self.push.send(task.assignee_id, views.push_payload(task, s.allowed, s.tz, now))
        msg_id = None
        # "Only push" with no browser that took it: Telegram after all.
        if prefs.channel != "push" or not pushed:
            try:
                msg_id = await self.tg.send(task.assignee_id, text, buttons)
            except TelegramError as e:
                log.warning("Reminder %s not sent to Telegram: %s", task.id, e)
                if not pushed:
                    self.store.retry_later(task.id, task.next_at, now + RETRY_SECONDS)
                    return
        # "Напомни за час": this one is ahead of the time; the one at the time starts the nagging.
        early = task.due_at is not None and now < task.due_at
        next_at = task.due_at if early else self.next_nag(now, task.nags, prefs)
        assert next_at is not None
        if not self.store.sent(task.id, task.next_at, msg_id, next_at, count=not early):
            # Done or snoozed while it was being sent: the new message is stale.
            if msg_id:
                await self.tg.edit(task.assignee_id, msg_id, text)
            return
        if msg_id and task.msg_id:
            await self.tg.delete(task.assignee_id, task.msg_id)

    async def tell_askers(self, now: int) -> None:
        """"⏳ Лена ещё не отметила …": once per task, not at night."""
        s = self.settings
        hour = datetime.datetime.fromtimestamp(now, s.tz).hour
        for task in self.store.overdue_for_askers(now - ASKER_AFTER_SECONDS):
            p = self.prefs(task.owner_id)
            if in_quiet_hours(hour, p.quiet_start, p.quiet_end):
                continue
            self.store.mark_asker_told(task.id)
            if task.owner_id in s.allowed:
                text, buttons = views.still_open(task, s.allowed.get(task.assignee_id, "?"), s.tz, now)
                try:
                    await self.tg.send(task.owner_id, text, buttons)
                except TelegramError as e:
                    log.warning("Asker %s not told: %s", task.owner_id, e)

    async def review_invites(self, now: int) -> None:
        """Once a week: "разберём входящие?" to whoever has something to sort."""
        s = self.settings
        moment = datetime.datetime.fromtimestamp(now, s.tz)
        if moment.weekday() != s.review_weekday:
            return
        year, week, _ = moment.isocalendar()
        key = f"review-{year}-W{week:02d}"
        for user_id in s.allowed:
            hour = self.prefs(user_id).review_hour
            if hour < 0 or not hour <= moment.hour < hour + DIGEST_WINDOW_HOURS:
                continue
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
        moment = datetime.datetime.fromtimestamp(now, s.tz)
        day, day_end = moment.date().isoformat(), at_hour(now, s.tz, 0, days=1)
        for user_id in s.allowed:
            hour = self.prefs(user_id).digest_hour
            if hour < 0 or not hour <= moment.hour < hour + DIGEST_WINDOW_HOURS:
                continue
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
