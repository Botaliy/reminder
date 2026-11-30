"""The Telegram side: people write tasks, press buttons, ask for /list.

Only the people in USERS get answers; anyone else is ignored without a word
(their id goes to the log, to add them if they're meant to be there). Every
button checks that the task belongs to whoever pressed it.

Updates are handled one at a time: with a few people that's plenty, and the
"when?" state below never races itself.
"""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from app import views
from app.actions import LimitReached, assignee_id, close_task, created, read_message
from app.config import Settings
from app.db import CANCELLED, DONE, OPEN, Store, Task
from app.parse import ParseError, Parser, Result
from app.telegram import Telegram, TelegramError
from app.times import same_time_tomorrow

log = logging.getLogger("reminders.bot")

# The bot asked "when?" and waits this long for a typed answer.
WHEN_WAIT_SECONDS = 600
MAX_SNOOZE_MINUTES = 24 * 60


@dataclass
class Waiting:
    task_id: int
    until: int


class Bot:
    def __init__(
        self, tg: Telegram, store: Store, parser: Parser, settings: Settings,
        clock: Callable[[], float] = time.time,
    ):
        self.tg = tg
        self.store = store
        self.parser = parser
        self.settings = settings
        self.clock = clock
        # Who was asked "when?" about which task: their next message is the answer.
        self.waiting: dict[int, Waiting] = {}

    @property
    def tz(self):
        return self.settings.tz

    def now(self) -> int:
        return int(self.clock())

    async def run(self) -> None:
        offset = 0
        while True:
            try:
                updates = await self.tg.updates(offset)
            except TelegramError as e:
                log.warning("getUpdates failed: %s", e)
                await asyncio.sleep(5)
                continue
            for update in updates:
                offset = update["update_id"] + 1
                try:
                    await self.handle(update)
                except Exception:
                    log.exception("Update %s failed", update["update_id"])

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
        text = (message.get("text") or "").strip()
        if not text:
            await self.tg.send(user_id, "Пока понимаю только текст.")
            return
        if text.startswith("/"):
            self.waiting.pop(user_id, None)
            command, _, arg = text.partition(" ")
            command = command.split("@")[0].lower()
            if command == "/start" and arg.startswith("login_"):
                # The web app's "Войти через Telegram" opens the bot like this.
                await self.tg.send(user_id, views.LOGIN_QUESTION, views.login_buttons(arg.removeprefix("login_")))
            elif command == "/list":
                await self.send_list(user_id)
            elif command == "/logout":
                count = self.store.end_sessions_of(user_id)
                await self.tg.send(user_id, f"Вышел из приложения на всех устройствах ({count}).")
            else:
                await self.tg.send(user_id, views.help_text(self.settings.web_url))
            return
        await self.on_text(user_id, text)

    async def on_text(self, user_id: int, text: str) -> None:
        now = self.now()
        waiting = self.waiting.pop(user_id, None)
        if waiting and waiting.until > now:
            task = self.store.get(waiting.task_id)
            if task and task.status == OPEN:
                result = await self.parse(user_id, text, now, task_for_when=task.text)
                if result is None:
                    return
                if result.due_at is not None:
                    self.store.set_due(task.id, result.due_at)
                    if result.repeat:
                        self.store.set_repeat(task.id, result.repeat)
                    await self.send_planned(user_id, task.id, now)
                    return
                # No time in the answer: it's not an answer, it's a new task.

        result = await self.parse(user_id, text, now)
        if result is None:
            return
        if not result.is_task:
            await self.tg.send(
                user_id, "Не понял, что напомнить. Например: <i>завтра в 10 позвонить в банк</i>.",
            )
            return
        for_whom = assignee_id(self.settings, user_id, result.assignee)
        task = self.store.add(user_id, for_whom, result.text, result.due_at, now, result.repeat)
        await created(self.tg, self.settings, task, now)
        if task.due_at is None:
            await self.ask_when(user_id, task, now)
        else:
            await self.send_planned(user_id, task.id, now)

    async def parse(self, user_id: int, text: str, now: int, task_for_when: str | None = None) -> Result | None:
        """The AI's reading of a message, or None after telling the person why not."""
        try:
            return await read_message(self.store, self.parser, self.settings, user_id, text, now, task_for_when)
        except LimitReached:
            await self.tg.send(user_id, views.LIMIT_REACHED)
        except ParseError:
            await self.tg.send(user_id, views.PARSE_FAILED)
        return None

    async def ask_when(self, user_id: int, task: Task, now: int) -> None:
        self.waiting[user_id] = Waiting(task.id, now + WHEN_WAIT_SECONDS)
        text, buttons = views.ask_when(task, self.tz, now)
        await self.tg.send(user_id, text, buttons)

    async def send_planned(self, user_id: int, task_id: int, now: int) -> None:
        task = self.store.get(task_id)
        if task:
            text, buttons = views.planned(task, self.tz, now, self.settings.allowed)
            await self.tg.send(user_id, text, buttons)

    def list_view(self, user_id: int):
        return views.task_list(
            self.store.open_for(user_id), self.store.open_asked_by(user_id), self.tz, self.now(), self.settings.allowed,
        )

    async def send_list(self, user_id: int) -> None:
        text, buttons = self.list_view(user_id)
        await self.tg.send(user_id, text, buttons)

    # --- buttons ----------------------------------------------------------

    async def on_button(self, query: dict) -> None:
        user_id = query.get("from", {}).get("id")
        message = query.get("message")
        action, _, rest = (query.get("data") or "").partition(":")
        task_id, _, arg = rest.partition(":")
        if action in ("login", "nologin") and user_id in self.settings.allowed and message:
            await self.on_login(query["id"], user_id, action == "login", rest, message)
            return
        if user_id not in self.settings.allowed or not message or not task_id.isdigit():
            await self.tg.answer(query["id"])
            return
        task = self.store.get(int(task_id))
        if not task or user_id not in (task.owner_id, task.assignee_id):
            await self.tg.answer(query["id"], "Задача не найдена")
            return

        chat_id, message_id, now = message["chat"]["id"], message["message_id"], self.now()
        from_list = arg == "l"
        if task.status != OPEN:
            await self.tg.answer(query["id"], "Эта задача уже закрыта")
            if from_list:
                await self.redraw_list(user_id, chat_id, message_id)
            else:
                await self.tg.edit(chat_id, message_id, views.done(task) if task.status == DONE else views.deleted(task))
            return

        if action in ("done", "del"):
            status = DONE if action == "done" else CANCELLED
            # Message ids are per chat: the live reminder is in the assignee's.
            skip = message_id if user_id == task.assignee_id else None
            view = await close_task(self.store, self.tg, self.settings, task, status, now, by=user_id, skip_msg=skip)
            await self.tg.answer(query["id"], "Готово 👍" if status == DONE else "Удалено")
            if from_list:
                await self.redraw_list(user_id, chat_id, message_id)
            elif view:
                await self.tg.edit(chat_id, message_id, view)
        elif action in ("snz", "tmr"):
            if action == "tmr":
                until = same_time_tomorrow(now, self.tz)
            elif arg.isdigit() and 0 < int(arg) <= MAX_SNOOZE_MINUTES:
                until = now + int(arg) * 60
            else:
                await self.tg.answer(query["id"])
                return
            self.store.snooze(task.id, until)
            await self.tg.answer(query["id"], "Отложено")
            await self.tg.edit(chat_id, message_id, views.snoozed(task, until, self.tz, now))
        elif action == "edit":
            await self.tg.answer(query["id"])
            await self.ask_when(user_id, task, now)
        elif action == "at":
            await self.on_pick(query["id"], user_id, task, arg, chat_id, message_id, now)
        else:
            await self.tg.answer(query["id"])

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
            text, buttons = views.ask_when(task, self.tz, now)
            await self.tg.edit(chat_id, message_id, text, buttons)
            return
        self.store.set_due(task.id, due_at)
        if (w := self.waiting.get(user_id)) and w.task_id == task.id:
            del self.waiting[user_id]
        await self.tg.answer(query_id)
        updated = self.store.get(task.id)
        if updated:
            text, buttons = views.planned(updated, self.tz, now, self.settings.allowed)
            await self.tg.edit(chat_id, message_id, text, buttons)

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
