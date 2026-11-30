"""What the bot's messages say and which buttons they carry.

Callback data is "action:task_id[:arg]", well under Telegram's 64 bytes.
"""

from zoneinfo import ZoneInfo

from app.db import Task
from app.telegram import Buttons, esc
from app.times import REPEAT_LABELS, quick_picks, show

HELP = (
    "Напиши, что и когда напомнить, обычными словами:\n"
    "• <i>завтра в 10 позвонить в банк</i>\n"
    "• <i>через 20 минут выключить духовку</i>\n"
    "• <i>в пятницу вечером оплатить интернет</i>\n"
    "• <i>каждый понедельник в 9 вынести мусор</i>\n"
    "• <i>напомни Лене в 18 забрать посылку</i>\n\n"
    "В нужное время придёт напоминание и будет повторяться, пока не нажмёшь «✅ Готово».\n\n"
    "Чтобы перенести, ответь на сообщение о задаче: <i>через 2 часа</i>, <i>в субботу</i>.\n\n"
    "/list — что сейчас запланировано"
)
LIMIT_REACHED = "На сегодня лимит разборов исчерпан, завтра снова заработает. Время можно выбрать кнопками."
PICK_WITH_BUTTONS = "ИИ сейчас не отвечает, не могу разобрать время. Выбери кнопкой выше или попробуй через минуту."
AI_DOWN_SAVED = "🤖 ИИ сейчас не отвечает — записал как есть."
LIMIT_SAVED = "🤖 Лимит разборов на сегодня исчерпан — записал как есть."
NO_TIME_HEARD = "Не понял время. Например: <i>завтра в 10</i>, <i>через 2 часа</i>, <i>в пятницу вечером</i>."
LOGIN_QUESTION = (
    "Войти в приложение «Напоминания» на устройстве, где ты только что нажал «Войти через Telegram»?\n\n"
    "Если это был не ты — нажми «Отмена»."
)


def help_text(web_url: str) -> str:
    if not web_url:
        return HELP
    return HELP + f"\n\nПриложение: {esc(web_url)}\n/logout — выйти из приложения на всех устройствах"


def login_buttons(code: str) -> Buttons:
    return [[("✅ Войти", f"login:{code}"), ("Отмена", f"nologin:{code}")]]


def _repeat(task: Task) -> str:
    return f" 🔁 <i>{REPEAT_LABELS[task.repeat]}</i>" if task.repeat in REPEAT_LABELS else ""


def reminder(task: Task, names: dict[int, str]) -> tuple[str, Buttons]:
    again = " <i>(ещё раз)</i>" if task.nags else ""
    asker = f"\n<i>Просит {esc(names.get(task.owner_id, '?'))}</i>" if task.owner_id != task.assignee_id else ""
    return f"⏰ {esc(task.text)}{again}{asker}", [
        [("✅ Готово", f"done:{task.id}")],
        [("+15 мин", f"snz:{task.id}:15"), ("+1 час", f"snz:{task.id}:60"), ("Завтра", f"tmr:{task.id}")],
        [("🕐 Другое время", f"edit:{task.id}"), ("🗑 Удалить", f"del:{task.id}")],
    ]


def push_payload(task: Task, names: dict[int, str]) -> dict:
    """What the service worker shows (plain text, no HTML)."""
    body = "Напоминаю ещё раз" if task.nags else "Напоминание"
    if task.owner_id != task.assignee_id:
        body += f" · просит {names.get(task.owner_id, '?')}"
    return {"task_id": task.id, "title": f"⏰ {task.text}", "body": body, "tag": f"task-{task.id}"}


def planned(task: Task, tz: ZoneInfo, now: int, names: dict[int, str] | None = None) -> tuple[str, Buttons]:
    """The answer to a new task, or after its time changed."""
    whom = ""
    if task.owner_id != task.assignee_id:
        whom = f" → {esc((names or {}).get(task.assignee_id, '?'))}"
    if task.due_at is None:
        text = f"📝 Записал без времени{whom}: {esc(task.text)}"
    else:
        text = f"⏰ Напомню {show(task.due_at, tz, now)}{whom}: {esc(task.text)}{_repeat(task)}"
    return text, [[("🕐 Изменить время", f"edit:{task.id}"), ("🗑 Удалить", f"del:{task.id}")]]


def assigned(task: Task, owner: str, tz: ZoneInfo, now: int) -> tuple[str, Buttons]:
    """To the person a task was set for."""
    when = f" {show(task.due_at, tz, now)}" if task.due_at is not None else ""
    text = f"📌 {esc(owner)} просит напомнить тебе{when}: {esc(task.text)}{_repeat(task)}"
    return text, [[("🕐 Другое время", f"edit:{task.id}"), ("🗑 Удалить", f"del:{task.id}")]]


def closed_by(task: Task, who: str, status: str) -> str:
    """To the person who asked: the other one closed it."""
    what = "сделано" if status == "done" else "удалено"
    return f"{'✅' if status == 'done' else '🗑'} {esc(who)}: {what} — {esc(task.text)}"


def done_repeating(task: Task, next_due: int, tz: ZoneInfo, now: int) -> str:
    return f"✅ <s>{esc(task.text)}</s>\n🔁 Следующий раз {show(next_due, tz, now)}"


def ask_when(task: Task, tz: ZoneInfo, now: int) -> tuple[str, Buttons]:
    picks = [(label, f"at:{task.id}:{ts}") for label, ts in quick_picks(now, tz)]
    return (
        f"Когда напомнить: {esc(task.text)}?\nВыбери или напиши, например «в пятницу в 18».",
        [picks[:2], picks[2:] + [("Без времени", f"at:{task.id}:0")]],
    )


def done(task: Task) -> str:
    return f"✅ <s>{esc(task.text)}</s>"


def deleted(task: Task) -> str:
    return f"🗑 <s>{esc(task.text)}</s>"


def snoozed(task: Task, until: int, tz: ZoneInfo, now: int) -> str:
    return f"💤 Напомню {show(until, tz, now)}: {esc(task.text)}"


def task_list(
    tasks: list[Task], asked: list[Task], tz: ZoneInfo, now: int, names: dict[int, str],
) -> tuple[str, Buttons]:
    """Mine, then the ones I asked others for."""
    if not tasks and not asked:
        return "Ничего не запланировано. Напиши, что напомнить.", []
    lines, buttons = [], []
    for n, task in enumerate(tasks + asked, 1):
        if n == len(tasks) + 1:
            lines.append("\n<b>Попросил других:</b>")
        when = show(task.due_at, tz, now) if task.due_at is not None else "без времени"
        whom = f" → {esc(names.get(task.assignee_id, '?'))}" if task.assignee_id != task.owner_id and n > len(tasks) else ""
        asker = f" <i>(просит {esc(names.get(task.owner_id, '?'))})</i>" if task.owner_id != task.assignee_id and n <= len(tasks) else ""
        lines.append(f"{n}. {esc(task.text)}{whom}{asker} — <i>{when}</i>{_repeat(task)}")
        # ":l": pressed in the list, which then redraws itself.
        buttons.append([(f"✅ {n}", f"done:{task.id}:l"), (f"🕐 {n}", f"edit:{task.id}"), (f"🗑 {n}", f"del:{task.id}:l")])
    return "\n".join(lines), buttons


def digest(tasks: list[Task], tz: ZoneInfo, now: int, day_end: int) -> str | None:
    """The morning list: what's due today (and still hanging from before), and
    how many have no time. None when there's nothing to say."""
    today = [t for t in tasks if t.due_at is not None and t.due_at < day_end]
    untimed = sum(1 for t in tasks if t.due_at is None)
    if not today and not untimed:
        return None
    lines = ["☀️ <b>На сегодня</b>"]
    for task in today:
        when = show(task.due_at, tz, now) if task.due_at >= now else "уже пора"  # type: ignore[operator]
        lines.append(f"• {esc(task.text)} — <i>{when.removeprefix('сегодня в ')}</i>{_repeat(task)}")
    if untimed:
        lines.append(f"\nБез времени: {untimed}. /list — все задачи")
    return "\n".join(lines)
