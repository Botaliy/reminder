"""What the bot's messages say and which buttons they carry.

Callback data is "action:task_id[:arg]", well under Telegram's 64 bytes.
"""

from zoneinfo import ZoneInfo

from app.db import Task
from app.telegram import Buttons, esc
from app.times import quick_picks, show

HELP = (
    "Напиши, что и когда напомнить, обычными словами:\n"
    "• <i>завтра в 10 позвонить в банк</i>\n"
    "• <i>через 20 минут выключить духовку</i>\n"
    "• <i>в пятницу вечером оплатить интернет</i>\n\n"
    "В нужное время придёт напоминание и будет повторяться, пока не нажмёшь «✅ Готово».\n\n"
    "/list — что сейчас запланировано"
)
LIMIT_REACHED = "На сегодня лимит разборов исчерпан, завтра снова заработает."
PARSE_FAILED = "Не получилось разобрать, попробуй ещё раз через минуту."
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


def reminder(task: Task) -> tuple[str, Buttons]:
    again = " <i>(ещё раз)</i>" if task.nags else ""
    return f"⏰ {esc(task.text)}{again}", [
        [("✅ Готово", f"done:{task.id}")],
        [("+15 мин", f"snz:{task.id}:15"), ("+1 час", f"snz:{task.id}:60"), ("Завтра", f"tmr:{task.id}")],
        [("🕐 Другое время", f"edit:{task.id}"), ("🗑 Удалить", f"del:{task.id}")],
    ]


def planned(task: Task, tz: ZoneInfo, now: int) -> tuple[str, Buttons]:
    """The answer to a new task, or after its time changed."""
    if task.due_at is None:
        text = f"📝 Записал без времени: {esc(task.text)}"
    else:
        text = f"⏰ Напомню {show(task.due_at, tz, now)}: {esc(task.text)}"
    return text, [[("🕐 Изменить время", f"edit:{task.id}"), ("🗑 Удалить", f"del:{task.id}")]]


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


def task_list(tasks: list[Task], tz: ZoneInfo, now: int) -> tuple[str, Buttons]:
    if not tasks:
        return "Ничего не запланировано. Напиши, что напомнить.", []
    lines, buttons = [], []
    for n, task in enumerate(tasks, 1):
        when = show(task.due_at, tz, now) if task.due_at is not None else "без времени"
        lines.append(f"{n}. {esc(task.text)} — <i>{when}</i>")
        # ":l": pressed in the list, which then redraws itself.
        buttons.append([(f"✅ {n}", f"done:{task.id}:l"), (f"🕐 {n}", f"edit:{task.id}"), (f"🗑 {n}", f"del:{task.id}:l")])
    return "\n".join(lines), buttons
