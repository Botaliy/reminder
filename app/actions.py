"""What the bot and the web app both do: read a message with the AI (within
the daily budget), create a task (telling the person it's for), and close one
(a repeating task moves on, the live reminder in Telegram follows, the person
who asked hears it's done).

Times are read and shown in each person's own zone (app.prefs.tz_of): a
message in the writer's, what someone is shown in theirs, and a task's own
arithmetic (the next time of a repeat, "same time tomorrow") in the zone of
the person it's for.
"""

import datetime
import logging
import secrets
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from app import views
from app.config import Settings
from app.db import CANCELLED, DONE, OPEN, Store, Task
from app.parse import MAX_TEXT_CHARS, Parser, PlanResult, Result, Step, plan_command
from app.prefs import tz_of
from app.telegram import Telegram, TelegramError
from app.times import before_label, local, next_occurrence, same_time_tomorrow, show, to_ts

log = logging.getLogger("reminders.actions")


class LimitReached(Exception):
    """The person used up today's AI requests."""


async def read_message(
    store: Store, parser: Parser, settings: Settings, user_id: int, text: str, now: int,
    task_for_when: str | None = None,
) -> Result:
    """Raises LimitReached, or ParseError when the AI doesn't answer."""
    tz = tz_of(store, settings, user_id)
    day = datetime.datetime.fromtimestamp(now, tz).date().isoformat()
    if store.ai_requests(user_id, day) >= settings.ai_daily_per_user:
        raise LimitReached
    others = [name for uid, name in settings.allowed.items() if uid != user_id]
    choices = list_choices(store, user_id, settings.allowed, now)
    quick_ids = store.quick_list_ids()
    lists = [label for label, _ in choices]
    quick = [label for label, i in choices if i in quick_ids]
    result = await parser.parse(text, tz, now, task_for_when, people=others, lists=lists, quick_lists=quick)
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


async def created(tg: Telegram, settings: Settings, task: Task, now: int, store: Store, shared: bool = True) -> None:
    await created_all(tg, settings, [task], now, store, shared)


async def created_all(
    tg: Telegram, settings: Settings, tasks: list[Task], now: int, store: Store, shared: bool = True,
) -> None:
    """Tasks from one message (or request): one set for someone else, they
    hear about it right away. Ones added to a shared list (unless not shared:
    an old task given to someone else): everyone else in it hears too, once
    per list ("🗂 Лена → «Покупки»: молоко, хлеб")."""
    for task in tasks:
        if task.owner_id != task.assignee_id:
            tz = tz_of(store, settings, task.assignee_id)
            text, buttons = views.assigned(task, settings.allowed.get(task.owner_id, "?"), tz, now)
            await tell(tg, task.assignee_id, text, buttons)
    by_list: dict[int, list[Task]] = {}
    for task in tasks:
        if shared and task.list_id is not None:
            by_list.setdefault(task.list_id, []).append(task)
    for in_list, group in by_list.items():
        members = store.list_members(in_list)
        if len(members) < 2:
            continue
        # The ones it was set for heard already; the writer knows.
        skip = {t.owner_id for t in group} | {t.assignee_id for t in group}
        who = settings.allowed.get(group[0].owner_id, "?")
        text = views.added_to_shared([t.text for t in group], store.list_name(in_list) or "?", who)
        for member in members:
            if member not in skip and member in settings.allowed:
                await tell(tg, member, text)


@dataclass
class Closed:
    view: str  # what the task's message should now say
    undo_id: int  # what "↩️ Вернуть" undoes: the done copy of a repeating task, else the task


async def close_task(
    store: Store, tg: Telegram, settings: Settings, task: Task, status: str, now: int, by: int,
    skip_msg: int | None = None,
) -> Closed | None:
    """Done or deleted, by `by`. A repeating task that's done moves to its
    next time instead. None if it was closed already.

    The reminder message in the chat (unless it's skip_msg, the one the button
    was pressed on) loses its buttons; if someone else asked for the task,
    they're told."""
    undo_id = task.id
    tz = tz_of(store, settings, task.assignee_id)
    if status == DONE and task.repeat and task.due_at is not None:
        day = task.repeat_day or local(task.due_at, tz).day
        next_due = next_occurrence(task.due_at, task.repeat, tz, now, day, task.repeat_every, task.repeat_mask)
        copy_id = store.advance(task.id, next_due, now, day if task.repeat in ("monthly", "yearly") else None, by=by)
        if copy_id is None:
            return None
        undo_id = copy_id
        moved = store.get(task.id)
        streak = streak_of(store, moved, tz, now)[0] if moved else 0
        # The live reminder is in the assignee's chat, the button may be in someone else's.
        assignee_view = views.done_repeating(task, next_due, tz, now, streak)
        view = views.done_repeating(task, next_due, tz_of(store, settings, by), now, streak)
    else:
        if not store.finish(task.id, status, now, by=by):
            return None
        view = assignee_view = views.done(task) if status == DONE else views.deleted(task)

    if task.msg_id and task.msg_id != skip_msg:
        await tg.edit(task.assignee_id, task.msg_id, assignee_view)
    # Whoever asked for it or was to do it, if it wasn't them.
    who = settings.allowed.get(by, "?")
    for person in dict.fromkeys((task.owner_id, task.assignee_id)):
        if person != by:
            await tell(tg, person, views.closed_by(task, who, status))
    return Closed(view, undo_id)


async def snooze_task(
    store: Store, tg: Telegram, settings: Settings, task: Task, minutes: int, now: int, skip_msg: int | None = None,
) -> int:
    """Remind again in `minutes`; the task keeps its time. Returns that moment."""
    return await _snooze_until(store, tg, settings, task, now + minutes * 60, now, skip_msg)


async def _snooze_until(
    store: Store, tg: Telegram, settings: Settings, task: Task, until: int, now: int, skip_msg: int | None,
) -> int:
    """The live reminder (unless it's skip_msg, where the button was pressed) says when."""
    store.snooze(task.id, until)
    if task.msg_id and task.msg_id != skip_msg:
        await tg.edit(task.assignee_id, task.msg_id, views.snoozed(task, until, tz_of(store, settings, task.assignee_id), now))
    return until


async def postpone_tomorrow(
    store: Store, tg: Telegram, settings: Settings, task: Task, by: int, now: int, skip_msg: int | None = None,
) -> int:
    """"Завтра": a one-off task really moves to this time tomorrow (it's no
    longer overdue, the asker isn't told); a repeating one is only snoozed, so
    the series keeps its time. Returns the new time."""
    until = same_time_tomorrow(now, tz_of(store, settings, task.assignee_id))
    if task.repeat:
        return await _snooze_until(store, tg, settings, task, until, now, skip_msg)
    store.set_due(task.id, until, now)
    await retimed(store, tg, settings, task, by, now, skip_msg)
    return until


async def retimed(
    store: Store, tg: Telegram, settings: Settings, before: Task, by: int, now: int, skip_msg: int | None = None,
) -> None:
    """After a task's time changed: its live reminder stops offering stale
    buttons, and the person it's for hears if someone else moved it."""
    task = store.get(before.id)
    if not task or task.due_at == before.due_at:
        return
    if before.msg_id and before.msg_id != skip_msg:
        await tg.edit(before.assignee_id, before.msg_id, views.moved(task, tz_of(store, settings, before.assignee_id), now))
    if by != task.assignee_id:
        tz = tz_of(store, settings, task.assignee_id)
        await tell(tg, task.assignee_id, views.moved_by(task, settings.allowed.get(by, "?"), tz, now))


async def move_left_to_tomorrow(store: Store, tg: Telegram, settings: Settings, user_id: int, now: int) -> int:
    """The evening's "➡️ Всё на завтра": what's left today (worked out again
    now, so an old message still does the right thing) moves to tomorrow — a
    timed task to its own clock time, a planned one to tomorrow's date.
    Returns how many moved."""
    tz = tz_of(store, settings, user_id)
    today = local(now, tz).date()
    tomorrow = today + datetime.timedelta(days=1)
    moved = 0
    for task in store.left_today(user_id, now, today.isoformat()):
        if task.due_at is not None:
            due = to_ts(datetime.datetime.combine(tomorrow, local(task.due_at, tz).time(), tz))
            if store.set_due(task.id, due, now):
                await retimed(store, tg, settings, task, user_id, now)
                moved += 1
        elif store.set_fields(task.id, planned_on=tomorrow.isoformat()):
            moved += 1
    return moved


# --- streaks of repeating tasks -------------------------------------------------

STREAK_WINDOW = 30 * 24 * 3600


def streak_of(store: Store, task: Task, tz: ZoneInfo, now: int) -> tuple[int, int]:
    """(streak, done in the last 30 days) of a repeating task. The streak is
    how many of the latest times in a row were done: each done copy's next
    time must be the next newer copy's time (the task's own for the newest),
    the first gap ends it."""
    if not task.repeat or task.copy_of is not None or task.status != OPEN:
        return 0, 0
    copies = store.copies_of(task.id)
    expected, streak = task.due_at, 0
    for copy in copies:
        assert copy.due_at is not None
        day = copy.repeat_day or local(copy.due_at, tz).day
        if next_occurrence(copy.due_at, task.repeat, tz, copy.due_at, day, task.repeat_every, task.repeat_mask) != expected:
            break
        streak += 1
        expected = copy.due_at
    recent = sum(1 for c in copies if c.done_at is not None and c.done_at >= now - STREAK_WINDOW)
    return streak, recent


# --- commands about existing tasks --------------------------------------------

MAX_CONTEXT_TASKS = 100
PLAN_SECONDS = 600


def task_line(task: Task, settings: Settings, now: int, list_names: dict[int, str], user_id: int, tz: ZoneInfo) -> str:
    """One line of <tasks> for the AI: id | text | when (in the asker's zone) | list | marks."""
    if task.due_at is not None:
        when = show(task.due_at, tz, now)
    else:
        when = "когда-нибудь" if task.someday else ("в плане на " + task.planned_on if task.planned_on else "без времени")
    marks = []
    if task.important:
        marks.append("важно")
    if task.repeat:
        marks.append("повтор")
    if task.remind_before and task.due_at is not None:
        marks.append("напомнить " + before_label(task.remind_before))
    if task.assignee_id != user_id:
        marks.append("для " + settings.allowed.get(task.assignee_id, "?"))
    if task.owner_id != user_id:
        marks.append("от " + settings.allowed.get(task.owner_id, "?"))
    text = " ".join(task.text.split())
    return f"{task.id} | {text} | {when} | {list_names.get(task.list_id, '') if task.list_id else ''} | {', '.join(marks)}"


async def plan_for(
    store: Store, parser: Parser, settings: Settings, user_id: int, text: str, now: int, only: Task | None = None,
) -> PlanResult:
    """The AI's plan for a command, over the tasks this person can touch (or
    just `only`: a reply to the message about it). Raises LimitReached or
    ParseError like read_message."""
    tz = tz_of(store, settings, user_id)
    day = datetime.datetime.fromtimestamp(now, tz).date().isoformat()
    if store.ai_requests(user_id, day) >= settings.ai_daily_per_user:
        raise LimitReached
    if only:
        tasks = [only]
    else:
        tasks = list({t.id: t for t in store.open_for(user_id) + store.open_asked_by(user_id) + store.open_shared(user_id)}.values())
        tasks = tasks[:MAX_CONTEXT_TASKS]
    names = store.list_names()
    lines = [task_line(t, settings, now, names, user_id, tz) for t in tasks]
    lists = [label for label, _ in list_choices(store, user_id, settings.allowed, now)]
    result = await plan_command(parser, text, lines, {t.id for t in tasks}, lists, tz, now)
    store.add_ai_usage(user_id, day, result.input_tokens, result.output_tokens)
    return result


async def apply_steps(store: Store, tg: Telegram, settings: Settings, user_id: int, steps: list[Step], now: int) -> str:
    """Carries out a confirmed plan; each task is checked again (it may have
    changed meanwhile). Returns what was done, for the person."""
    counts: dict[str, int] = {}
    for step in steps:
        for task_id in step.task_ids:
            task = store.get(task_id)
            if not task or task.status != OPEN or not store.can_touch(user_id, task):
                continue
            ok = False
            if step.kind == "move":
                ok = store.set_due(task.id, step.due_at, now)
                if ok:
                    await retimed(store, tg, settings, task, user_id, now)
            elif step.kind in ("done", "delete"):
                ok = await close_task(store, tg, settings, task, DONE if step.kind == "done" else CANCELLED, now, by=user_id) is not None
            elif step.kind == "list":
                ok = store.set_list(task.id, list_id(store, user_id, step.list_name, settings.allowed))
            elif step.kind == "star":
                ok = store.set_fields(task.id, important=1)
            elif step.kind == "someday":
                ok = (task.due_at is None or store.set_due(task.id, None, now)) and store.set_someday(task.id, True)
            elif step.kind == "rename":
                text = " ".join((step.text or "").split())[:MAX_TEXT_CHARS]
                ok = bool(text) and store.set_text(task.id, text)
            if ok:
                counts[step.kind] = counts.get(step.kind, 0) + 1
    labels = {"move": "перенесено", "done": "сделано", "delete": "удалено", "list": "переложено",
              "star": "отмечено важным", "someday": "в «когда-нибудь»", "rename": "переименовано"}
    done = [f"{labels[k]}: {n}" for k, n in counts.items()]
    return "✅ Готово — " + ", ".join(done) + "." if done else "Ничего не изменилось: задачи уже другие."


class PendingPlans:
    """Plans waiting for "✅ Сделать": token -> (person, steps, until)."""

    def __init__(self):
        self.plans: dict[str, tuple[int, list[Step], int]] = {}

    def put(self, user_id: int, steps: list[Step], now: int) -> str:
        self.plans = {k: v for k, v in self.plans.items() if v[2] > now}
        token = secrets.token_urlsafe(6)
        self.plans[token] = (user_id, steps, now + PLAN_SECONDS)
        return token

    def take(self, token: str, user_id: int, now: int) -> list[Step] | None:
        plan = self.plans.get(token)
        if not plan or plan[0] != user_id or plan[2] <= now:
            return None
        del self.plans[token]
        return plan[1]
