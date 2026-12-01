"""What the bot's messages say and which buttons they carry.

Callback data is "action:task_id[:arg]", well under Telegram's 64 bytes.
"""

from zoneinfo import ZoneInfo

from app.db import Task
from app.prefs import CHANNEL_LABELS, Prefs
from app.telegram import Buttons, esc
from app.times import REPEAT_LABELS, before_label, quick_picks, repeat_label, show

HELP = (
    "Напиши, что и когда напомнить, обычными словами:\n"
    "• <i>завтра в 10 позвонить в банк</i>\n"
    "• <i>через 20 минут выключить духовку</i>\n"
    "• <i>в пятницу вечером оплатить интернет</i>\n"
    "• <i>каждый понедельник в 9 вынести мусор</i>\n"
    "• <i>напомни Лене в 18 забрать посылку</i>\n"
    "• <i>встреча в 15:00, напомни за час</i>\n"
    "• <i>по вторникам и четвергам в 19 бассейн</i>\n\n"
    "В нужное время придёт напоминание и будет повторяться, пока не нажмёшь «✅ Готово».\n\n"
    "Чтобы перенести или переименовать, ответь на сообщение о задаче: <i>через 2 часа</i> или <i>переименуй в …</i>\n"
    "Можно и про много задач сразу: <i>перенеси всё рабочее на понедельник</i>, <i>что у меня завтра?</i>\n\n"
    "/list — все задачи по разделам\n"
    "/review — разобрать входящие и «когда-нибудь» (бот сам предложит в воскресенье)\n"
    "/lists — списки, /newlist Название — новый список\n"
    "/share Покупки Лена — открыть список, /unshare — закрыть\n"
    "/calendar — задачи в Календаре iPhone, Mac или Google\n"
    "/settings — время сводки, тихие часы, куда присылать напоминания\n"
    "/tz — часовой пояс, например /tz Asia/Tbilisi"
)
LIMIT_REACHED = "На сегодня лимит разборов исчерпан, завтра снова заработает. Время можно выбрать кнопками."
PICK_WITH_BUTTONS = "ИИ сейчас не отвечает, не могу разобрать время. Выбери кнопкой выше или попробуй через минуту."
VOICE_OFF = "Голосовые пока не включены — напиши текстом."
VOICE_TOO_LONG = "Голосовое длинновато — уложись в {seconds} секунд или напиши текстом."
VOICE_LIMIT = "На сегодня лимит голосовых исчерпан — напиши текстом."
VOICE_FAILED = "Не получилось распознать голосовое, попробуй ещё раз или напиши текстом."
VOICE_EMPTY = "Не расслышал — попробуй ещё раз."


def heard(text: str) -> str:
    return f"🎙 <i>{esc(text)}</i>"


AI_DOWN = "ИИ сейчас не отвечает, попробуй через минуту."
AI_DOWN_SAVED = "🤖 ИИ сейчас не отвечает — записал как есть."
LIMIT_SAVED = "🤖 Лимит разборов на сегодня исчерпан — записал как есть."
def login_question(code: str) -> str:
    """The page shows the same 4 characters: a login link someone else sent won't match."""
    return (
        "Войти в приложение «Напоминания» на устройстве, где ты только что нажал «Войти через Telegram»?\n\n"
        f"Код на странице должен быть <b>{esc(code[-4:].upper())}</b>. "
        "Если код другой или это был не ты — нажми «Отмена»."
    )


def help_text(web_url: str) -> str:
    if not web_url:
        return HELP
    return HELP + f"\n\nПриложение: {esc(web_url)}\n/logout — выйти из приложения на всех устройствах"


def login_buttons(code: str) -> Buttons:
    return [[("✅ Войти", f"login:{code}"), ("Отмена", f"nologin:{code}")]]


def _star(task: Task) -> str:
    return "⭐ " if task.important else ""


def _progress(task: Task) -> str:
    items = task.items()
    return f" <i>☑ {sum(1 for i in items if i.get('done'))}/{len(items)}</i>" if items else ""


def _tag(list_name: str | None) -> str:
    return f" <i>· {esc(list_name)}</i>" if list_name else ""


def _repeat(task: Task) -> str:
    if task.repeat not in REPEAT_LABELS:
        return ""
    return f" 🔁 <i>{repeat_label(task.repeat, task.repeat_every, task.repeat_mask)}</i>"


def _before(task: Task) -> str:
    return f" <i>· напомню {before_label(task.remind_before)}</i>" if task.remind_before and task.due_at is not None else ""


def _early(task: Task, now: int) -> bool:
    """The reminder ahead of the time itself ("напомни за час")."""
    return task.due_at is not None and now < task.due_at


def _when(task: Task, tz: ZoneInfo, now: int) -> str:
    """"Сегодня в 15:00": when the thing itself is."""
    when = show(task.due_at, tz, now) if task.due_at is not None else ""
    return when[:1].upper() + when[1:]


# From this reminder on they come daily: ask whether it still matters.
STILL_NEEDED_FROM = 6


def reminder(task: Task, names: dict[int, str], tz: ZoneInfo, now: int) -> tuple[str, Buttons]:
    again = " <i>(ещё раз)</i>" if task.nags else ""
    if task.nags >= STILL_NEEDED_FROM:
        again = "\n<i>Напоминаю уже несколько дней — ещё актуально? Если нет, удали.</i>"
    when = ""
    if _early(task, now):
        again, when = "", f"{_when(task, tz, now)}: "
    asker = f"\n<i>Просит {esc(names.get(task.owner_id, '?'))}</i>" if task.owner_id != task.assignee_id else ""
    return f"⏰ {when}{_star(task)}{esc(task.text)}{_progress(task)}{again}{asker}", [
        [("✅ Готово", f"done:{task.id}")],
        [("+15 мин", f"snz:{task.id}:15"), ("+1 час", f"snz:{task.id}:60"), ("Завтра", f"tmr:{task.id}")],
        [("🕐 Другое время", f"edit:{task.id}"), ("🗑 Удалить", f"del:{task.id}")],
    ]


def push_payload(task: Task, names: dict[int, str], tz: ZoneInfo, now: int) -> dict:
    """What the service worker shows (plain text, no HTML)."""
    body = "Напоминаю ещё раз" if task.nags else "Напоминание"
    if _early(task, now):
        body = _when(task, tz, now)
    if task.owner_id != task.assignee_id:
        body += f" · просит {names.get(task.owner_id, '?')}"
    return {"task_id": task.id, "title": f"⏰ {task.text}", "body": body, "tag": f"task-{task.id}"}


def planned(
    task: Task, tz: ZoneInfo, now: int, names: dict[int, str] | None = None, list_name: str | None = None,
) -> tuple[str, Buttons]:
    """The answer to a new task, or after its time changed."""
    whom = ""
    if task.owner_id != task.assignee_id:
        whom = f" → {esc((names or {}).get(task.assignee_id, '?'))}"
    if task.due_at is None and task.someday:
        text = f"💭 Когда-нибудь{whom}: {esc(task.text)}{_tag(list_name)}"
    elif task.due_at is None:
        text = f"📥 Во входящих{whom}: {esc(task.text)}{_tag(list_name)}"
    elif task.remind_before:
        # Not "Напомню в 15:00": the first reminder comes earlier.
        text = f"⏰ {_when(task, tz, now)}{whom}: {esc(task.text)}{_repeat(task)}{_before(task)}{_tag(list_name)}"
    else:
        text = f"⏰ Напомню {show(task.due_at, tz, now)}{whom}: {esc(task.text)}{_repeat(task)}{_tag(list_name)}"
    return text, [[("🕐 Изменить время", f"edit:{task.id}"), ("🗑 Удалить", f"del:{task.id}")]]


def assigned(task: Task, owner: str, tz: ZoneInfo, now: int) -> tuple[str, Buttons]:
    """To the person a task was set for."""
    when = f" {show(task.due_at, tz, now)}" if task.due_at is not None else ""
    text = f"📌 {esc(owner)} просит напомнить тебе{when}: {esc(task.text)}{_repeat(task)}{_before(task)}"
    return text, [[("🕐 Другое время", f"edit:{task.id}"), ("🗑 Удалить", f"del:{task.id}")]]


def calendar_help(url: str, new: bool) -> str:
    fresh = "Новая ссылка готова, старая больше не работает.\n\n" if new else ""
    return (
        f"📅 {fresh}Твои задачи как календарь — подпишись, и они появятся рядом с остальными делами:\n\n"
        f"<code>{esc(url)}</code>\n\n"
        "<b>iPhone:</b> Настройки → Приложения → Календарь → Учётные записи → Новая учётная запись → "
        "Другое → Подписной календарь → вставить ссылку.\n"
        "<b>Mac:</b> Календарь → Файл → Новая подписка на календарь.\n"
        "<b>Google:</b> calendar.google.com → «Другие календари» → ＋ → «По URL».\n\n"
        "Ссылка секретная: кто её знает, видит твои задачи. Сменить — /calendar new"
    )


def added_to_shared(texts: list[str], list_name: str, who: str) -> str:
    return f"🗂 {esc(who)} → «{esc(list_name)}»: {esc(', '.join(texts))}"


def quick_added(list_name: str, texts: list[str]) -> str:
    """The one answer for all the items a message put into a quick list."""
    return f"🛒 {esc(list_name)}: {esc(', '.join(texts))}"


def shared_list(list_name: str, owner: str) -> str:
    return f"🗂 {esc(owner)} открыл(а) тебе список «{esc(list_name)}»: его задачи теперь видны и тебе."


def closed_by(task: Task, who: str, status: str) -> str:
    """To the person who asked: the other one closed it."""
    what = "сделано" if status == "done" else "удалено"
    return f"{'✅' if status == 'done' else '🗑'} {esc(who)}: {what} — {esc(task.text)}"


# A streak this long is worth a word.
STREAK_SHOWN_FROM = 3


def done_repeating(task: Task, next_due: int, tz: ZoneInfo, now: int, streak: int = 0) -> str:
    fire = f" · 🔥 {streak} подряд" if streak >= STREAK_SHOWN_FROM else ""
    return f"✅ <s>{esc(task.text)}</s>\n🔁 Следующий раз {show(next_due, tz, now)}{fire}"


def ask_when(task: Task, tz: ZoneInfo, now: int) -> tuple[str, Buttons]:
    picks = [(label, f"at:{task.id}:{ts}") for label, ts in quick_picks(now, tz)]
    return (
        f"Когда напомнить: {esc(task.text)}?\nВыбери или напиши, например «в пятницу в 18».",
        [picks[:2], picks[2:], [("💭 Когда-нибудь", f"sd:{task.id}"), ("📥 Без времени", f"at:{task.id}:0")]],
    )


def moved(task: Task, tz: ZoneInfo, now: int) -> str:
    """The old reminder message, once the task got another time."""
    when = show(task.due_at, tz, now) if task.due_at is not None else ("когда-нибудь" if task.someday else "без времени")
    return f"🕐 Перенесено на {when}: {esc(task.text)}"


def moved_by(task: Task, who: str, tz: ZoneInfo, now: int) -> str:
    """To the person it's for, when someone else changed its time."""
    when = show(task.due_at, tz, now) if task.due_at is not None else "без времени"
    return f"🕐 {esc(who)} перенёс(ла) {when}: {esc(task.text)}"


def still_open(task: Task, who: str, tz: ZoneInfo, now: int) -> tuple[str, Buttons]:
    """To the asker: the other one hasn't ticked it off hours after its time."""
    when = show(task.due_at, tz, now) if task.due_at is not None else ""
    return (
        f"⏳ {esc(who)} ещё не отметил(а): {esc(task.text)} <i>(было {when})</i>",
        [[("✅ Уже сделано", f"done:{task.id}"), ("🕐 Перенести", f"edit:{task.id}")]],
    )


def settings_view(p: Prefs) -> tuple[str, Buttons]:
    """/settings: each button moves its setting to the next choice."""
    def hour(h: int) -> str:
        return "выкл." if h < 0 else f"{h}:00"

    quiet = "выкл." if p.quiet_start == p.quiet_end else f"{p.quiet_start}:00–{p.quiet_end}:00"
    return (
        (
            "⚙️ <b>Мои настройки</b>\nНажимай на кнопку — значение меняется по кругу.\n"
            f"🌍 Часовой пояс: {esc(p.tz.key)} — сменить: /tz"
        ),
        [
            [(f"☀️ Утренняя сводка: {hour(p.digest_hour)}", "st:0:digest")],
            [(f"🌆 Итог вечера: {hour(p.evening_hour)}", "st:0:evening")],
            [(f"🗂 Разбор недели (вс): {hour(p.review_hour)}", "st:0:review")],
            [(f"🌙 Тихие часы: {quiet}", "st:0:quiet")],
            [(f"📨 Напоминания: {CHANNEL_LABELS[p.channel]}", "st:0:channel")],
        ],
    )


def undo_button(task_id: int) -> Buttons:
    """Under "✅ …" / "🗑 …": a missed tap can be taken back. For a repeating
    task that's done, task_id is the done copy: undoing it moves the task back."""
    return [[("↩️ Вернуть", f"undo:{task_id}")]]


def done(task: Task) -> str:
    return f"✅ <s>{esc(task.text)}</s>"


def deleted(task: Task) -> str:
    return f"🗑 <s>{esc(task.text)}</s>"


def snoozed(task: Task, until: int, tz: ZoneInfo, now: int) -> str:
    return f"💤 Напомню {show(until, tz, now)}: {esc(task.text)}"


# A long list makes a message past Telegram's limits: the rest is in the app.
MAX_LISTED = 25


def task_list(
    tasks: list[Task], asked: list[Task], tz: ZoneInfo, now: int, names: dict[int, str],
    list_names: dict[int, str] | None = None, shared: list[Task] | None = None, quick: set[int] | None = None,
) -> tuple[str, Buttons]:
    """By section: timed, the inbox, "когда-нибудь", quick lists' items, asked
    of others, then other people's tasks in shared lists."""
    shared, quick = shared or [], quick or set()
    if not tasks and not asked and not shared:
        return "Ничего не запланировано. Напиши, что напомнить.", []
    list_names = list_names or {}
    untimed = [t for t in tasks if t.due_at is None and t.list_id not in quick]
    sections = [
        ("⏰ <b>По времени</b>", [t for t in tasks if t.due_at is not None]),
        ("📥 <b>Входящие</b>", [t for t in untimed if not t.someday]),
        ("💭 <b>Когда-нибудь</b>", [t for t in untimed if t.someday]),
        ("🛒 <b>Перечни</b>", [t for t in tasks if t.due_at is None and t.list_id in quick]),
        ("👥 <b>Попросил других</b>", asked),
        ("🗂 <b>В общих списках</b>", shared),
    ]
    lines: list[str] = []
    buttons: Buttons = []
    n = 0
    for title, section in sections:
        if not section:
            continue
        lines.append(("\n" if lines else "") + title)
        for task in section:
            n += 1
            if n > MAX_LISTED:
                break
            when = f" — <i>{show(task.due_at, tz, now)}</i>" if task.due_at is not None else ""
            whom = f" → {esc(names.get(task.assignee_id, '?'))}" if task in asked else ""
            asker = (
                f" <i>(просит {esc(names.get(task.owner_id, '?'))})</i>"
                if task.owner_id != task.assignee_id and task not in asked else ""
            )
            tag = _tag(list_names.get(task.list_id)) if task.list_id else ""
            lines.append(f"{n}. {_star(task)}{esc(task.text)}{_progress(task)}{whom}{asker}{when}{_repeat(task)}{tag}")
            # ":l": pressed in the list, which then redraws itself.
            buttons.append([(f"✅ {n}", f"done:{task.id}:l"), (f"🕐 {n}", f"edit:{task.id}"), (f"🗑 {n}", f"del:{task.id}:l")])
    total = len(tasks) + len(asked) + len(shared)
    if total > MAX_LISTED:
        lines.append(f"\n…и ещё {total - MAX_LISTED} — все в приложении.")
    return "\n".join(lines), buttons


def lists_view(lists: list[dict], counts: dict[int, int], user_id: int, names: dict[int, str]) -> str:
    lines = ["🗂 <b>Списки</b>"]
    for lst in lists:
        people = ""
        if lst["owner_id"] != user_id:
            people = f" <i>(список {esc(names.get(lst['owner_id'], '?'))})</i>"
        elif lst["members"]:
            people = " <i>(+ " + ", ".join(esc(names.get(m, "?")) for m in lst["members"]) + ")</i>"
        mark = "🛒 " if lst.get("quick") else ""
        lines.append(f"• {mark}{esc(lst['name'])}{people} — {counts.get(lst['id'], 0)}")
    lines.append(
        "\n🛒 — перечень: пункты без времени, бот не спрашивает «когда?»."
        "\nНовый: /newlist Название. Список подбирается сам по смыслу задачи."
        "\nОткрыть список: /share Покупки Лена, закрыть: /unshare Покупки Лена."
    )
    return "\n".join(lines)


# --- the weekly review: one card at a time, edited in place ------------------


def review_invite(inbox: int, someday: int, stale: int) -> tuple[str, Buttons]:
    parts = []
    if inbox:
        parts.append(f"во входящих — {inbox}")
    if stale:
        parts.append(f"давно просрочено — {stale}")
    if someday:
        parts.append(f"когда-нибудь — {someday}")
    return (
        "🗂 <b>Разбор недели</b>\n" + ", ".join(parts).capitalize() + ".\nРазложим за пару минут?",
        [[("▶️ Начать", "rv:0:start"), ("Не сейчас", "rv:0:end")]],
    )


def review_card(task: Task, left: int, tz: ZoneInfo, now: int, list_name: str | None) -> tuple[str, Buttons]:
    if task.due_at is not None:
        where = f"просрочено с {show(task.due_at, tz, now)}"
    else:
        where = "когда-нибудь" if task.someday else "во входящих"
    text = f"🗂 Разбор · осталось {left}\n\n<b>{esc(task.text)}</b>\n<i>{where}</i>{_tag(list_name)}"
    t = task.id
    return text, [
        [("Завтра 9:00", f"rv:{t}:tmr"), ("В пн 9:00", f"rv:{t}:mon"), ("🕐 Время", f"rv:{t}:when")],
        [("💭 Когда-нибудь", f"rv:{t}:sd"), ("⏭ Оставить", f"rv:{t}:skip")],
        [("✅ Сделано", f"rv:{t}:done"), ("🗑 Удалить", f"rv:{t}:del")],
        [("Закончить", f"rv:{t}:end")],
    ]


REVIEW_DONE = "✅ Разбор окончен — всё разложено."
REVIEW_STOPPED = "Разбор отложен. Продолжить — /review"
NOTHING_TO_REVIEW = "Разбирать нечего: входящие пусты, просроченного нет 👌"


def digest(
    tasks: list[Task], tz: ZoneInfo, now: int, day_end: int, today: str, web_url: str = "", quick: set[int] | None = None,
) -> tuple[str, Buttons] | None:
    """The morning list: what's due today (and still hanging from before), what
    was planned for today, and how many wait in the inbox (quick lists' items
    don't: they're not to sort); with buttons to sort the inbox and open the
    app. None when there's nothing to say."""
    quick = quick or set()
    timed = [t for t in tasks if t.due_at is not None and t.due_at < day_end]
    planned = [t for t in tasks if t.due_at is None and t.planned_on and t.planned_on <= today]
    inbox = sum(1 for t in tasks if t.due_at is None and not t.someday and not t.planned_on and t.list_id not in quick)
    if not timed and not planned and not inbox:
        return None
    lines = ["☀️ <b>На сегодня</b>"]
    for task in sorted(timed, key=lambda t: (not t.important, t.due_at)):
        when = show(task.due_at, tz, now) if task.due_at >= now else "уже пора"  # type: ignore[operator]
        lines.append(f"• {_star(task)}{esc(task.text)} — <i>{when.removeprefix('сегодня в ')}</i>{_repeat(task)}")
    for task in sorted(planned, key=lambda t: not t.important):
        lines.append(f"• {_star(task)}{esc(task.text)}{_progress(task)}")
    buttons: Buttons = []
    if inbox:
        lines.append(f"\n📥 Во входящих: {inbox}")
        buttons.append([("🗂 Разобрать входящие", "rv:0:start")])
    if web_url:
        buttons.append([("📋 Открыть задачи", f"webapp:{web_url}")])
    return "\n".join(lines), buttons


# --- the evening wrap-up ----------------------------------------------------

EVENING_LISTED = 8


def evening(tasks: list[Task], web_url: str = "") -> tuple[str, Buttons]:
    """What's left of today, with one button to move it all to tomorrow."""
    lines = [f"🌙 На сегодня осталось {len(tasks)}:"]
    lines += [f"• {esc(task.text)}" for task in tasks[:EVENING_LISTED]]
    if len(tasks) > EVENING_LISTED:
        lines.append(f"…и ещё {len(tasks) - EVENING_LISTED}")
    buttons: Buttons = [[("➡️ Всё на завтра", "ev:0:all")]]
    if web_url:
        buttons.append([("📋 Открыть задачи", f"webapp:{web_url}")])
    return "\n".join(lines), buttons


def moved_to_tomorrow(count: int) -> str:
    return f"➡️ Перенёс на завтра: {count}" if count else "Переносить уже нечего."


# --- time zones and the error journal ---------------------------------------

TZ_UNKNOWN = "Не знаю такого пояса. Например: /tz Europe/Berlin"


def tz_view(tz: ZoneInfo, now: int, changed: bool = False) -> str:
    clock = show(now, tz, now).removeprefix("сегодня в ")
    if changed:
        return f"🌍 Часовой пояс: {esc(tz.key)}, у тебя сейчас {clock}."
    return (
        f"🌍 Твой часовой пояс: {esc(tz.key)}, у тебя сейчас {clock}.\n"
        "Сменить: /tz Europe/Berlin (название пояса — как в списке IANA, например Asia/Tbilisi)."
    )


def errors_view(rows: list[dict], tz: ZoneInfo, now: int) -> str:
    """/errors for the admin: the latest first."""
    if not rows:
        return "Ошибок не было."
    lines = [
        f"🕐 {show(r['at'], tz, now)} · {esc(r['source'].removeprefix('reminders.'))} — {esc(r['summary'])}" for r in rows
    ]
    return "\n".join(lines)


def errors_notice(count: int) -> str:
    return f"⚠️ Ошибок за сутки: {count} — /errors"
