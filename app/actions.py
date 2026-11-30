"""What the bot and the web app both do: read a message with the AI (within
the daily budget), create a task (telling the person it's for), and close one
(a repeating task moves on, the live reminder in Telegram follows, the person
who asked hears it's done)."""

import datetime
import logging

from app import views
from app.config import Settings
from app.db import DONE, Store, Task
from app.parse import Parser, Result
from app.telegram import Telegram, TelegramError
from app.times import local, next_occurrence

log = logging.getLogger("reminders.actions")


class LimitReached(Exception):
    """The person used up today's AI requests."""


async def read_message(
    store: Store, parser: Parser, settings: Settings, user_id: int, text: str, now: int,
    task_for_when: str | None = None,
) -> Result:
    """Raises LimitReached, or ParseError when the AI doesn't answer."""
    day = datetime.datetime.fromtimestamp(now, settings.tz).date().isoformat()
    if store.ai_requests(user_id, day) >= settings.ai_daily_per_user:
        raise LimitReached
    others = [name for uid, name in settings.allowed.items() if uid != user_id]
    lists = [label for label, _ in list_choices(store, user_id, settings.allowed, now)]
    result = await parser.parse(text, settings.tz, now, task_for_when, people=others, lists=lists)
    store.add_ai_usage(user_id, day, result.input_tokens, result.output_tokens)
    return result


def list_choices(store: Store, user_id: int, names: dict[int, str], now: int = 0) -> list[tuple[str, int]]:
    """The lists the AI may pick from, by label: mine by name, a shared one by
    name too, or "Покупки (Лена)" when I have a list of that name myself."""
    lists = store.lists_of(user_id, now)
    own = {lst["name"].casefold() for lst in lists if lst["owner_id"] == user_id}
    choices = []
    for lst in lists:
        label = lst["name"]
        if lst["owner_id"] != user_id and label.casefold() in own:
            label = f"{label} ({names.get(lst['owner_id'], '?')})"
        choices.append((label, lst["id"]))
    return choices


def list_id(store: Store, user_id: int, label: str | None, names: dict[int, str]) -> int | None:
    """The id of the list the AI picked by label."""
    if not label:
        return None
    return next((i for known, i in list_choices(store, user_id, names) if known == label), None)


def assignee_id(settings: Settings, user_id: int, name: str | None) -> int:
    """The person a parsed name means; the writer when there's none."""
    if name:
        for uid, known in settings.allowed.items():
            if uid != user_id and known == name:
                return uid
    return user_id


async def tell(tg: Telegram, user_id: int, text: str, buttons=None) -> None:
    """A message that's nice to have: a failure is logged, not raised."""
    try:
        await tg.send(user_id, text, buttons)
    except TelegramError as e:
        log.warning("Couldn't tell %s: %s", user_id, e)


async def created(tg: Telegram, settings: Settings, task: Task, now: int, store: Store | None = None) -> None:
    """A task set for someone else: they hear about it right away. One added
    to a shared list: everyone else in it hears too ("в Покупки: молоко")."""
    if task.owner_id != task.assignee_id:
        text, buttons = views.assigned(task, settings.allowed.get(task.owner_id, "?"), settings.tz, now)
        await tell(tg, task.assignee_id, text, buttons)
    if store and task.list_id is not None:
        members = store.list_members(task.list_id)
        if len(members) > 1:
            text = views.added_to_shared(task, store.list_name(task.list_id) or "?", settings.allowed.get(task.owner_id, "?"))
            for member in members:
                if member not in (task.owner_id, task.assignee_id) and member in settings.allowed:
                    await tell(tg, member, text)


async def close_task(
    store: Store, tg: Telegram, settings: Settings, task: Task, status: str, now: int, by: int,
    skip_msg: int | None = None,
) -> str | None:
    """Done or deleted, by `by`. A repeating task that's done moves to its
    next time instead. Returns what the task's message should now say, or None
    if it was closed already.

    The reminder message in the chat (unless it's skip_msg, the one the button
    was pressed on) loses its buttons; if someone else asked for the task,
    they're told."""
    if status == DONE and task.repeat and task.due_at is not None:
        day = task.repeat_day or local(task.due_at, settings.tz).day
        next_due = next_occurrence(task.due_at, task.repeat, settings.tz, now, day)
        if not store.advance(task.id, next_due, now, day if task.repeat == "monthly" else None):
            return None
        view = views.done_repeating(task, next_due, settings.tz, now)
    else:
        if not store.finish(task.id, status, now):
            return None
        view = views.done(task) if status == DONE else views.deleted(task)

    if task.msg_id and task.msg_id != skip_msg:
        await tg.edit(task.assignee_id, task.msg_id, view)
    # Whoever asked for it or was to do it, if it wasn't them.
    who = settings.allowed.get(by, "?")
    for person in dict.fromkeys((task.owner_id, task.assignee_id)):
        if person != by:
            await tell(tg, person, views.closed_by(task, who, status))
    return view

