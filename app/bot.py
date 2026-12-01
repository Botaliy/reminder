"""The Telegram side: people write tasks, press buttons, ask for /list.

Only the people in USERS get answers; anyone else is ignored without a word
(their id goes to the log, to add them if they're meant to be there). Every
button checks that the task belongs to whoever pressed it.

Each person's updates are handled one at a time, in order (the "when?" state
below relies on that), and different people's at the same time: one person's
slow AI request doesn't hold up someone else's button.

A task is never lost to the AI: when it's down or today's budget is spent,
the text is saved as it is and the bot asks "when?" with buttons.

A new time for a task comes three ways: a reply to the bot's message about
it, a quick-pick button, or the next message after "when?" — but only if
that message is just a time; "завтра в 10 позвонить в банк" right after
"купить фильтр" is a new task, not the filter's time. A reply without a time
is a command about that one task ("переименуй в …").
"""

import asyncio
import datetime
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from app import views
from app.actions import (
    LimitReached,
    PendingPlans,
    apply_steps,
    assignee_id,
    close_task,
    created_all,
    list_id,
    move_left_to_tomorrow,
    plan_for,
    postpone_tomorrow,
    read_message,
    retimed,
    snooze_task,
    tell,
)
from app.config import Settings
from app.db import CANCELLED, DONE, OPEN, Store, Task
from app.parse import MAX_TEXT_CHARS, ParseError, Parser
from app.prefs import (
    CHANNELS,
    DIGEST_CHOICES,
    EVENING_CHOICES,
    QUIET_CHOICES,
    REVIEW_CHOICES,
    next_choice,
    prefs_of,
    tz_of,
    zone_name,
)
from app.telegram import Telegram, TelegramError
from app.times import MORNING_HOUR, after_quiet_hours, at_hour, next_weekday_at
from app.voice import Transcriber, VoiceError

log = logging.getLogger("reminders.bot")

# The bot asked "when?" and waits this long for a typed answer.
WHEN_WAIT_SECONDS = 600
MAX_SNOOZE_MINUTES = 24 * 60
# The bot's own messages about tasks, for replies to them: the last this many.
REMEMBERED_MESSAGES = 1000
# /errors shows the latest this many.
ERRORS_SHOWN = 5


def sender(update: dict) -> int | None:
    """Who an update is from, if anyone."""
    body = update.get("message") or update.get("callback_query") or {}
    user_id = (body.get("from") or {}).get("id")
    return user_id if isinstance(user_id, int) and not isinstance(user_id, bool) else None


def same_task(a: str, b: str) -> bool:
    """Whether the AI kept the task's text: if not, the message had a new task in it."""
    def norm(text: str) -> str:
        return re.sub(r"[^\w]+", " ", text.casefold()).strip()
    return norm(a) == norm(b)


@dataclass
class Waiting:
    task_id: int
    until: int


class Bot:
    def __init__(
        self, tg: Telegram, store: Store, parser: Parser, settings: Settings,
        clock: Callable[[], float] = time.time, voice: Transcriber | None = None,
    ):
        self.tg = tg
        self.store = store
        self.parser = parser
        self.settings = settings
        self.clock = clock
        self.voice = voice
        # Who was asked "when?" about which task: their next message may be the answer.
        self.waiting: dict[int, Waiting] = {}
        # For /health: when getUpdates last worked.
        self.last_ok = int(clock())
        # Commands waiting for "✅ Сделать".
        self.plans = PendingPlans()
        # The weekly review in progress: person -> task ids still to show.
        self.reviews: dict[int, list[int]] = {}
        # (chat, message id) of the bot's messages about a task -> its id.
        self.messages: OrderedDict[tuple[int, int], int] = OrderedDict()
        # Each person's updates waiting their turn, and the worker going through them.
        self.queues: dict[int, asyncio.Queue] = {}
        self.workers: dict[int, asyncio.Task] = {}

    def tz(self, user_id: int) -> ZoneInfo:
        """The person's own zone: what they're shown and how what they write is read."""
        return tz_of(self.store, self.settings, user_id)

    def now(self) -> int:
        return int(self.clock())

    async def run(self) -> None:
        offset = 0
        try:
            while True:
                try:
                    updates = await self.tg.updates(offset)
                except TelegramError as e:
                    log.warning("getUpdates failed: %s", e)
                    await asyncio.sleep(5)
                    continue
                self.last_ok = self.now()
                for update in updates:
                    offset = update["update_id"] + 1
                    await self.dispatch(update)
        finally:
            for worker in self.workers.values():
                worker.cancel()
            self.queues.clear()
            self.workers.clear()

    async def dispatch(self, update: dict) -> None:
        """Into the sender's queue (their worker starts on their first update);
        one without a sender we may answer is handled right here."""
        user_id = sender(update)
        if user_id is None or user_id not in self.settings.allowed:
            await self.handle_safely(update)
            return
        if user_id not in self.queues:
            self.queues[user_id] = asyncio.Queue()
            self.workers[user_id] = asyncio.create_task(self.work(self.queues[user_id]))
        self.queues[user_id].put_nowait(update)

    async def work(self, queue: asyncio.Queue) -> None:
        while True:
            update = await queue.get()
            try:
                await self.handle_safely(update)
            finally:
                queue.task_done()

    async def handle_safely(self, update: dict) -> None:
        """One broken update is logged, not the end of anyone's worker."""
        try:
            await self.handle(update)
        except Exception:
            log.exception("Update %s failed", update.get("update_id"))

    async def handle(self, update: dict) -> None:
        if "message" in update:
            await self.on_message(update["message"])
        elif "callback_query" in update:
            await self.on_button(update["callback_query"])

    # --- messages ---------------------------------------------------------

    async def on_message(self, message: dict) -> None:
        sender = message.get("from") or {}
        user_id = sender.get("id")
        if message.get("chat", {}).get("type") != "private":
            return
        if not isinstance(user_id, int) or user_id not in self.settings.allowed:
            log.info("Ignored a stranger: id=%s @%s", user_id, sender.get("username"))
            return
        reply_to = (message.get("reply_to_message") or {}).get("message_id")
        voice = message.get("voice") or message.get("audio")
        if voice:
            text = await self.hear(user_id, voice)
            if text:
                await self.on_text(user_id, text, reply_to)
            return
        # A photo or a forwarded file: its caption is the task.
        text = (message.get("text") or message.get("caption") or "").strip()
        if not text:
            await self.tg.send(user_id, "Пока понимаю только текст или подпись к фото.")
            return
        if text.startswith("/"):
            self.waiting.pop(user_id, None)
            command, _, arg = text.partition(" ")
            command = command.split("@")[0].lower()
            if command == "/start" and arg.startswith("login_"):
                # The web app's "Войти через Telegram" opens the bot like this.
                code = arg.removeprefix("login_")
                await self.tg.send(user_id, views.login_question(code), views.login_buttons(code))
            elif command == "/list":
                await self.send_list(user_id)
            elif command == "/review":
                await self.start_review(user_id)
            elif command == "/lists":
                lists = self.store.lists_of(user_id, self.now())
                counts = self.store.list_counts(user_id)
                await self.tg.send(user_id, views.lists_view(lists, counts, user_id, self.settings.allowed))
            elif command == "/settings":
                text, buttons = views.settings_view(prefs_of(self.store, self.settings, user_id))
                await self.tg.send(user_id, text, buttons)
            elif command == "/tz":
                await self.set_tz(user_id, arg.strip())
            elif command == "/errors" and user_id == self.settings.admin:
                rows = self.store.latest_errors(ERRORS_SHOWN)
                await self.tg.send(user_id, views.errors_view(rows, self.tz(user_id), self.now()))
            elif command == "/calendar":
                await self.send_calendar(user_id, new=arg.strip() == "new")
            elif command in ("/share", "/unshare"):
                await self.share(user_id, arg, command == "/share")
            elif command == "/newlist":
                made = self.store.add_list(user_id, arg, self.now()) if arg.strip() else None
                await self.tg.send(user_id, f"🗂 Список «{views.esc(made['name'])}» есть." if made else "Напиши так: /newlist Название")
            elif command == "/logout":
                count = self.store.end_sessions_of(user_id)
                await self.tg.send(user_id, f"Вышел из приложения на всех устройствах ({count}).")
            else:
                await self.tg.send(user_id, views.help_text(self.settings.web_url))
            return
        await self.on_text(user_id, text, reply_to)

    async def hear(self, user_id: int, voice: dict) -> str | None:
        """A voice note as text, or None after saying why not."""
        if not self.voice:
            await self.tg.send(user_id, views.VOICE_OFF)
            return None
        seconds = int(voice.get("duration") or 0)
        if seconds > self.settings.voice_max_seconds:
            await self.tg.send(user_id, views.VOICE_TOO_LONG.format(seconds=self.settings.voice_max_seconds))
            return None
        day = datetime.datetime.fromtimestamp(self.now(), self.tz(user_id)).date().isoformat()
        if self.store.voice_notes(user_id, day) >= self.settings.voice_daily_per_user:
            await self.tg.send(user_id, views.VOICE_LIMIT)
            return None
        await self.tg.typing(user_id)
        try:
            # ~16 KB per second of Opus is plenty of room; Groq takes up to 25 MB.
            audio = await self.tg.download(voice["file_id"], max_bytes=self.settings.voice_max_seconds * 32_000 + 100_000)
            text = await self.voice.transcribe(audio)
        except (TelegramError, VoiceError, KeyError):
            await self.tg.send(user_id, views.VOICE_FAILED)
            return None
        self.store.add_voice(user_id, day, seconds)
        if not text:
            await self.tg.send(user_id, views.VOICE_EMPTY)
            return None
        await self.tg.send(user_id, views.heard(text))
        return text

    def remember(self, user_id: int, message_id: int, task_id: int) -> None:
        self.messages[(user_id, message_id)] = task_id
        while len(self.messages) > REMEMBERED_MESSAGES:
            self.messages.popitem(last=False)

    def task_replied_to(self, user_id: int, message_id: int) -> Task | None:
        task_id = self.messages.get((user_id, message_id))
        task = self.store.get(task_id) if task_id else self.store.by_reminder(user_id, message_id)
        if task and task.status == OPEN and self.store.can_touch(user_id, task):
            return task
        return None

    async def on_text(self, user_id: int, text: str, reply_to: int | None = None) -> None:
        now = self.now()
        await self.tg.typing(user_id)

        # A reply to the bot's message about a task: a new time for it.
        replied = self.task_replied_to(user_id, reply_to) if reply_to else None
        if replied:
            self.waiting.pop(user_id, None)
            await self.retime(user_id, replied, text, now, sure=True)
            return

        waiting = self.waiting.pop(user_id, None)
        if waiting and waiting.until > now:
            task = self.store.get(waiting.task_id)
            if task and task.status == OPEN and await self.retime(user_id, task, text, now, sure=False):
                return

        try:
            result = await read_message(self.store, self.parser, self.settings, user_id, text, now)
        except (LimitReached, ParseError) as e:
            await self.save_as_is(user_id, text, now, limit=isinstance(e, LimitReached))
            return
        if result.command:
            await self.run_command(user_id, text, now)
            return
        if not result.is_task:
            await self.tg.send(
                user_id, "Не понял, что напомнить. Например: <i>завтра в 10 позвонить в банк</i>.",
            )
            return
        # "купить молоко, в 6 позвонить маме": the others came in the same answer.
        tasks = [self.add(user_id, r, now) for r in [result, *result.others]]
        await created_all(self.tg, self.settings, tasks, now, self.store)
        quick_ids = self.store.quick_list_ids()
        # Items of a quick list without a time: no "when?", one answer for them all.
        items: dict[int, list[Task]] = {}
        for task in tasks:
            if task.due_at is None and task.list_id in quick_ids:
                items.setdefault(task.list_id, []).append(task)
            elif task.due_at is None and not task.someday:
                await self.ask_when(user_id, task, now)
            else:
                await self.send_planned(user_id, task.id, now)
        for in_list, group in items.items():
            await self.tg.send(user_id, views.quick_added(self.store.list_name(in_list) or "?", [t.text for t in group]))

    def add(self, user_id: int, result, now: int) -> Task:
        return self.store.add(
            user_id, assignee_id(self.settings, user_id, result.assignee), result.text, result.due_at, now, result.repeat,
            list_id(self.store, user_id, result.list_name, self.settings.allowed), result.someday, result.important,
            result.every, result.remind_before, result.repeat_mask,
        )

    async def retime(self, user_id: int, task: Task, text: str, now: int, sure: bool) -> bool:
        """A new time for the task from a message. sure: it was a reply to the
        task's message, so it can only be about this task — without a time
        it's a command about it ("переименуй в …"). Otherwise it counts only
        if it's just a time; False: it's something else, a new task."""
        try:
            result = await read_message(self.store, self.parser, self.settings, user_id, text, now, task.text)
        except (LimitReached, ParseError) as e:
            if not sure:
                # Without the AI we can't tell a time from a new task: keep the question open.
                self.waiting[user_id] = Waiting(task.id, now + WHEN_WAIT_SECONDS)
            await self.tg.send(user_id, views.LIMIT_REACHED if isinstance(e, LimitReached) else views.PICK_WITH_BUTTONS)
            return True
        if result.due_at is None or not (sure or same_task(result.text, task.text)):
            if sure:
                await self.run_command(user_id, text, now, only=task)
            return sure
        self.store.set_due(task.id, result.due_at, now)
        await retimed(self.store, self.tg, self.settings, task, user_id, now)
        if result.repeat:
            self.store.set_repeat(task.id, result.repeat, result.every, result.repeat_mask)
        if result.remind_before:
            self.store.set_remind_before(task.id, result.remind_before, now)
        await self.send_planned(user_id, task.id, now)
        return True

    async def run_command(self, user_id: int, text: str, now: int, only: Task | None = None) -> None:
        """"перенеси всё рабочее на понедельник": the plan, then "✅ Сделать".
        only: about this one task (a reply to its message)."""
        await self.tg.typing(user_id)
        try:
            plan = await plan_for(self.store, self.parser, self.settings, user_id, text, now, only=only)
        except LimitReached:
            await self.tg.send(user_id, views.LIMIT_REACHED)
            return
        except ParseError:
            await self.tg.send(user_id, views.AI_DOWN)
            return
        if not plan.steps:
            await self.tg.send(user_id, views.esc(plan.answer))
            return
        token = self.plans.put(user_id, plan.steps, now)
        await self.tg.send(user_id, "🤖 " + views.esc(plan.answer), [[("✅ Сделать", f"cmd:{token}:yes"), ("Отмена", f"cmd:{token}:no")]])

    async def save_as_is(self, user_id: int, text: str, now: int, limit: bool) -> None:
        """The AI is down or today's budget is spent: keep the text, ask when."""
        task = self.store.add(user_id, user_id, " ".join(text.split())[:MAX_TEXT_CHARS], None, now)
        await self.tg.send(user_id, views.LIMIT_SAVED if limit else views.AI_DOWN_SAVED)
        await self.ask_when(user_id, task, now)

    async def ask_when(self, user_id: int, task: Task, now: int) -> None:
        self.waiting[user_id] = Waiting(task.id, now + WHEN_WAIT_SECONDS)
        text, buttons = views.ask_when(task, self.tz(user_id), now)
        self.remember(user_id, await self.tg.send(user_id, text, buttons), task.id)

    async def send_planned(self, user_id: int, task_id: int, now: int) -> None:
        task = self.store.get(task_id)
        if task:
            text, buttons = views.planned(task, self.tz(user_id), now, self.settings.allowed, self.store.list_name(task.list_id))
            self.remember(user_id, await self.tg.send(user_id, text, buttons), task.id)

    def list_view(self, user_id: int):
        return views.task_list(
            self.store.open_for(user_id), self.store.open_asked_by(user_id), self.tz(user_id), self.now(),
            self.settings.allowed, self.store.list_names(), self.store.open_shared(user_id), self.store.quick_list_ids(),
        )

    async def set_tz(self, user_id: int, name: str) -> None:
        """/tz shows the zone, /tz Asia/Tbilisi changes it (stored times stay: they're unix seconds)."""
        if not name:
            await self.tg.send(user_id, views.tz_view(self.tz(user_id), self.now()))
            return
        zone = zone_name(name)
        if zone is None:
            await self.tg.send(user_id, views.TZ_UNKNOWN)
            return
        self.store.set_user_settings(user_id, tz=zone)
        await self.tg.send(user_id, views.tz_view(self.tz(user_id), self.now(), changed=True))

    async def send_calendar(self, user_id: int, new: bool) -> None:
        if not self.settings.web_url:
            await self.tg.send(user_id, "Календарь работает, когда у приложения есть адрес (WEB_URL).")
            return
        token = self.store.calendar_token(user_id, new=new)
        url = f"{self.settings.web_url.rstrip('/')}/cal/{token}.ics"
        await self.tg.send(user_id, views.calendar_help(url, new))

    async def share(self, user_id: int, arg: str, on: bool) -> None:
        """/share Покупки Лена: the last word is the person, the rest the list."""
        list_part, _, person = arg.strip().rpartition(" ")
        whom = next((uid for uid, name in self.settings.allowed.items() if name.casefold() == person.casefold()), None)
        lst = next(
            (lst for lst in self.store.lists_of(user_id, self.now())
             if lst["name"].casefold() == " ".join(list_part.split()).casefold()),
            None,
        )
        usage = "Напиши так: /share Покупки Лена" if on else "Напиши так: /unshare Покупки Лена"
        if not lst or whom is None or whom == user_id:
            await self.tg.send(user_id, usage)
            return
        if on and lst["owner_id"] != user_id:
            await self.tg.send(user_id, "Открыть список может только тот, кто его создал.")
            return
        name, who = views.esc(lst["name"]), views.esc(self.settings.allowed[whom])
        if on:
            if self.store.share_list(lst["id"], user_id, whom):
                await tell(self.tg, whom, views.shared_list(lst["name"], self.settings.allowed[user_id]))
            await self.tg.send(user_id, f"🗂 Список «{name}» открыт: {who} теперь видит его задачи.")
        elif self.store.unshare_list(lst["id"], user_id, whom):
            await self.tg.send(user_id, f"🗂 {who} больше не видит список «{name}».")
        else:
            await self.tg.send(user_id, usage)

    async def send_list(self, user_id: int) -> None:
        text, buttons = self.list_view(user_id)
        await self.tg.send(user_id, text, buttons)

    # --- buttons ----------------------------------------------------------

    async def on_button(self, query: dict) -> None:
        """Every inline button: first those that carry no task, then a task's own behind one common guard."""
        user_id = query.get("from", {}).get("id")
        message = query.get("message")
        action, _, rest = (query.get("data") or "").partition(":")
        task_id, _, arg = rest.partition(":")
        if user_id not in self.settings.allowed or not message:
            await self.tg.answer(query["id"])
            return
        if action in ("login", "nologin"):
            await self.on_login(query["id"], user_id, action == "login", rest, message)
            return
        if action == "cmd":
            await self.on_plan(query["id"], user_id, task_id, arg, message)
            return
        if action == "st":
            await self.on_setting(query["id"], user_id, arg, message)
            return
        if action == "rv":
            await self.on_review(query["id"], user_id, task_id, arg, message)
            return
        if action == "ev":
            await self.on_evening(query["id"], user_id, message)
            return
        if not task_id.isdigit():
            await self.tg.answer(query["id"])
            return
        task = self.store.get(int(task_id))
        if not task or not self.store.can_touch(user_id, task):
            await self.tg.answer(query["id"], "Задача не найдена")
            return

        chat_id, message_id, now = message["chat"]["id"], message["message_id"], self.now()
        from_list = arg == "l"
        if action == "undo":
            # The only action that works on a closed task.
            await self.on_undo(query["id"], task, chat_id, message_id, now)
            return
        if task.status != OPEN:
            await self.answer_closed(query["id"], user_id, task, from_list, chat_id, message_id)
            return

        if action in ("done", "del"):
            await self.on_close(query["id"], user_id, task, action == "done", from_list, chat_id, message_id, now)
        elif action in ("snz", "tmr"):
            await self.on_snooze(query["id"], user_id, task, action == "tmr", arg, chat_id, message_id, now)
        elif action == "edit":
            await self.tg.answer(query["id"])
            await self.ask_when(user_id, task, now)
        elif action == "sd":
            await self.on_someday(query["id"], user_id, task, chat_id, message_id, now)
        elif action == "at":
            await self.on_pick(query["id"], user_id, task, arg, chat_id, message_id, now)
        else:
            await self.tg.answer(query["id"])

    async def on_plan(self, query_id: str, user_id: int, plan_id: str, arg: str, message: dict) -> None:
        """"✅ Сделать" / "Отмена" under a plan the AI made from a command."""
        chat_id, message_id = message["chat"]["id"], message["message_id"]
        steps = self.plans.take(plan_id, user_id, self.now())
        await self.tg.answer(query_id)
        if arg != "yes":
            await self.tg.edit(chat_id, message_id, "Отменено.")
        elif steps is None:
            await self.tg.edit(chat_id, message_id, "Этот план устарел — напиши ещё раз.")
        else:
            done = await apply_steps(self.store, self.tg, self.settings, user_id, steps, self.now())
            await self.tg.edit(chat_id, message_id, done)

    async def on_setting(self, query_id: str, user_id: int, what: str, message: dict) -> None:
        """A settings row pressed: step it to the next choice and redraw the settings."""
        p = prefs_of(self.store, self.settings, user_id)
        if what == "digest":
            self.store.set_user_settings(user_id, digest_hour=next_choice(DIGEST_CHOICES, p.digest_hour))
        elif what == "review":
            self.store.set_user_settings(user_id, review_hour=next_choice(REVIEW_CHOICES, p.review_hour))
        elif what == "evening":
            self.store.set_user_settings(user_id, evening_hour=next_choice(EVENING_CHOICES, p.evening_hour))
        elif what == "quiet":
            start, end = next_choice(QUIET_CHOICES, (p.quiet_start, p.quiet_end))
            self.store.set_user_settings(user_id, quiet_start=start, quiet_end=end)
        elif what == "channel":
            self.store.set_user_settings(user_id, channel=next_choice(CHANNELS, p.channel))
        await self.tg.answer(query_id)
        text, buttons = views.settings_view(prefs_of(self.store, self.settings, user_id))
        await self.tg.edit(message["chat"]["id"], message["message_id"], text, buttons)

    async def on_evening(self, query_id: str, user_id: int, message: dict) -> None:
        """"➡️ Всё на завтра" under the evening wrap-up."""
        moved = await move_left_to_tomorrow(self.store, self.tg, self.settings, user_id, self.now())
        await self.tg.answer(query_id)
        await self.tg.edit(message["chat"]["id"], message["message_id"], views.moved_to_tomorrow(moved))

    async def on_undo(self, query_id: str, task: Task, chat_id: int, message_id: int, now: int) -> None:
        """"Вернуть" under a closed task: reopen it, or take back a done time of a repeating one."""
        p = prefs_of(self.store, self.settings, task.assignee_id)
        nag_at = after_quiet_hours(now + 1800, p.tz, p.quiet_start, p.quiet_end)
        if task.copy_of is not None:
            # A done time of a repeating task: the task itself goes back to it.
            original = self.store.undo_advance(task.id, now, nag_at)
            if original is None:
                await self.tg.answer(query_id, "Эту отметку уже не вернуть")
                await self.tg.edit(chat_id, message_id, views.done(task))
                return
            await self.tg.answer(query_id, "Вернул")
            await self.edit_planned(chat_id, message_id, original, now)
            return
        if self.store.reopen(task.id, now, nag_at):
            await self.tg.answer(query_id, "Вернул")
        else:
            await self.tg.answer(query_id)
        await self.edit_planned(chat_id, message_id, task.id, now)

    async def answer_closed(
        self, query_id: str, user_id: int, task: Task, from_list: bool, chat_id: int, message_id: int,
    ) -> None:
        """A button of a task closed elsewhere: say so and show what it is now."""
        await self.tg.answer(query_id, "Эта задача уже закрыта")
        if from_list:
            await self.redraw_list(user_id, chat_id, message_id)
        else:
            await self.tg.edit(chat_id, message_id, views.done(task) if task.status == DONE else views.deleted(task))

    async def on_close(
        self, query_id: str, user_id: int, task: Task, done: bool, from_list: bool, chat_id: int, message_id: int, now: int,
    ) -> None:
        """"Готово" or "Удалить": close the task and offer to undo it."""
        status = DONE if done else CANCELLED
        # Message ids are per chat: the live reminder is in the assignee's.
        skip = message_id if user_id == task.assignee_id else None
        closed = await close_task(self.store, self.tg, self.settings, task, status, now, by=user_id, skip_msg=skip)
        await self.tg.answer(query_id, "Готово 👍" if status == DONE else "Удалено")
        if from_list:
            await self.redraw_list(user_id, chat_id, message_id)
        elif closed:
            await self.tg.edit(chat_id, message_id, closed.view, views.undo_button(closed.undo_id))

    async def on_snooze(
        self, query_id: str, user_id: int, task: Task, tomorrow: bool, arg: str, chat_id: int, message_id: int, now: int,
    ) -> None:
        """"Отложить на N минут" or "Завтра"."""
        skip = message_id if user_id == task.assignee_id else None
        if tomorrow:
            until = await postpone_tomorrow(self.store, self.tg, self.settings, task, user_id, now, skip_msg=skip)
        elif arg.isdigit() and 0 < int(arg) <= MAX_SNOOZE_MINUTES:
            until = await snooze_task(self.store, self.tg, self.settings, task, int(arg), now, skip_msg=skip)
        else:
            await self.tg.answer(query_id)
            return
        await self.tg.answer(query_id, "Отложено")
        # "Завтра" moves a one-off task itself, so show where it went.
        moved = self.store.get(task.id) if tomorrow and not task.repeat else None
        if moved:
            await self.tg.edit(chat_id, message_id, views.moved(moved, self.tz(user_id), now))
        else:
            await self.tg.edit(chat_id, message_id, views.snoozed(task, until, self.tz(user_id), now))

    async def on_someday(self, query_id: str, user_id: int, task: Task, chat_id: int, message_id: int, now: int) -> None:
        """"Когда-нибудь": no reminders, and no longer waiting for a time."""
        self.store.set_someday(task.id, True)
        if (w := self.waiting.get(user_id)) and w.task_id == task.id:
            del self.waiting[user_id]
        await self.tg.answer(query_id, "💭")
        await self.edit_planned(chat_id, message_id, task.id, now)

    async def on_pick(
        self, query_id: str, user_id: int, task: Task, arg: str, chat_id: int, message_id: int, now: int,
    ) -> None:
        """A quick-pick under "when?": a time, or 0 for none."""
        if not arg.isdigit():
            await self.tg.answer(query_id)
            return
        due_at = int(arg) or None
        if due_at is not None and due_at < now:
            # "Через час" pressed hours after the question: ask again.
            await self.tg.answer(query_id, "Это время уже прошло, выбери снова")
            text, buttons = views.ask_when(task, self.tz(user_id), now)
            await self.tg.edit(chat_id, message_id, text, buttons)
            return
        self.store.set_due(task.id, due_at, now)
        await retimed(self.store, self.tg, self.settings, task, user_id, now, skip_msg=message_id)
        if due_at is None:
            self.store.set_someday(task.id, False)  # "Без времени": the inbox
        if (w := self.waiting.get(user_id)) and w.task_id == task.id:
            del self.waiting[user_id]
        await self.tg.answer(query_id)
        await self.edit_planned(chat_id, message_id, task.id, now)

    async def edit_planned(self, chat_id: int, message_id: int, task_id: int, now: int) -> None:
        """chat_id is a private chat: the person's own id, and so their zone."""
        task = self.store.get(task_id)
        if task:
            text, buttons = views.planned(task, self.tz(chat_id), now, self.settings.allowed, self.store.list_name(task.list_id))
            await self.tg.edit(chat_id, message_id, text, buttons)

    # --- the weekly review ------------------------------------------------

    async def start_review(self, user_id: int, chat_id: int | None = None, message_id: int | None = None) -> None:
        """One card per task, edited in place: the inbox, long-overdue, "когда-нибудь"."""
        queue = [t.id for t in self.store.to_review(user_id, self.now())]
        if not queue:
            self.reviews.pop(user_id, None)
            if message_id is None:
                await self.tg.send(user_id, views.NOTHING_TO_REVIEW)
            else:
                await self.tg.edit(chat_id or user_id, message_id, views.NOTHING_TO_REVIEW)
            return
        self.reviews[user_id] = queue
        if message_id is None:
            message_id = await self.tg.send(user_id, "🗂 Разбор…")
            chat_id = user_id
        await self.show_review(user_id, chat_id or user_id, message_id)

    async def show_review(self, user_id: int, chat_id: int, message_id: int) -> None:
        queue = self.reviews.get(user_id, [])
        while queue:
            task = self.store.get(queue[0])
            if task and task.status == OPEN and task.assignee_id == user_id:
                tz = self.tz(user_id)
                text, buttons = views.review_card(task, len(queue), tz, self.now(), self.store.list_name(task.list_id))
                await self.tg.edit(chat_id, message_id, text, buttons)
                return
            queue.pop(0)
        self.reviews.pop(user_id, None)
        await self.tg.edit(chat_id, message_id, views.REVIEW_DONE)

    async def on_review(self, query_id: str, user_id: int, task_id: str, what: str, message: dict) -> None:
        chat_id, message_id, now = message["chat"]["id"], message["message_id"], self.now()
        if what == "start":
            await self.tg.answer(query_id)
            await self.start_review(user_id, chat_id, message_id)
            return
        if what == "end":
            self.reviews.pop(user_id, None)
            await self.tg.answer(query_id)
            await self.tg.edit(chat_id, message_id, views.REVIEW_STOPPED)
            return
        queue = self.reviews.get(user_id)
        task = self.store.get(int(task_id)) if task_id.isdigit() else None
        if queue is None or not task or task.assignee_id != user_id or not queue or queue[0] != task.id:
            # An old card (after a restart, or pressed twice): start over.
            await self.tg.answer(query_id, "Начинаю разбор заново")
            await self.start_review(user_id, chat_id, message_id)
            return
        if what in ("tmr", "mon"):
            tz = self.tz(user_id)
            due = at_hour(now, tz, MORNING_HOUR, days=1) if what == "tmr" else next_weekday_at(now, tz, 0, MORNING_HOUR)
            self.store.set_due(task.id, due, now)
            await retimed(self.store, self.tg, self.settings, task, user_id, now)
        elif what == "sd":
            if task.due_at is not None:
                self.store.set_due(task.id, None, now)
            self.store.set_someday(task.id, True)
        elif what in ("done", "del"):
            await close_task(self.store, self.tg, self.settings, task, DONE if what == "done" else CANCELLED, now, by=user_id)
        elif what == "when":
            await self.ask_when(user_id, task, now)
        queue.pop(0)
        await self.tg.answer(query_id)
        await self.show_review(user_id, chat_id, message_id)

    async def on_login(self, query_id: str, user_id: int, confirmed: bool, code: str, message: dict) -> None:
        chat_id, message_id = message["chat"]["id"], message["message_id"]
        if not confirmed:
            await self.tg.answer(query_id)
            await self.tg.edit(chat_id, message_id, "Вход отменён.")
        elif self.store.confirm_login(code, user_id, self.now()):
            await self.tg.answer(query_id, "Готово")
            await self.tg.edit(chat_id, message_id, "✅ Вход подтверждён, вернись в приложение.")
        else:
            await self.tg.answer(query_id)
            await self.tg.edit(chat_id, message_id, "Ссылка для входа устарела, нажми «Войти» в приложении ещё раз.")

    async def redraw_list(self, user_id: int, chat_id: int, message_id: int) -> None:
        text, buttons = self.list_view(user_id)
        await self.tg.edit(chat_id, message_id, text, buttons)
