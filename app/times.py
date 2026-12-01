"""Local time: showing it ("завтра в 10:00"), the quick-pick buttons and the
quiet hours. Everything takes unix seconds and a zone, nothing reads the clock."""

import datetime
from zoneinfo import ZoneInfo

WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
MONTHS = ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")

EVENING_HOUR = 19
MORNING_HOUR = 9


def local(ts: int, tz: ZoneInfo) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(ts, tz)


def to_ts(moment: datetime.datetime) -> int:
    return int(moment.timestamp())


def show(ts: int, tz: ZoneInfo, now: int) -> str:
    """"сегодня в 10:00", "завтра в 10:00", "пт, 4 дек в 10:00", "4 янв 2027 в 10:00"."""
    when, today = local(ts, tz), local(now, tz).date()
    clock = when.strftime("%H:%M")
    days = (when.date() - today).days
    if days == 0:
        return f"сегодня в {clock}"
    if days == 1:
        return f"завтра в {clock}"
    date = f"{when.day} {MONTHS[when.month - 1]}"
    if when.year != today.year:
        date += f" {when.year}"
    if 1 < days < 7:
        date = f"{WEEKDAYS[when.weekday()]}, {date}"
    return f"{date} в {clock}"


def at_hour(now: int, tz: ZoneInfo, hour: int, days: int = 0) -> int:
    day = local(now, tz).date() + datetime.timedelta(days=days)
    return to_ts(datetime.datetime.combine(day, datetime.time(hour), tz))


def next_weekday_at(now: int, tz: ZoneInfo, weekday: int, hour: int) -> int:
    """The next such weekday (0 = Monday) at hour, after today."""
    today = local(now, tz).date()
    days = (weekday - today.weekday()) % 7 or 7
    return at_hour(now, tz, hour, days=days)


def same_time_tomorrow(now: int, tz: ZoneInfo) -> int:
    moment = local(now, tz)
    tomorrow = datetime.datetime.combine(moment.date() + datetime.timedelta(days=1), moment.time(), tz)
    return to_ts(tomorrow.replace(second=0, microsecond=0))


def quick_picks(now: int, tz: ZoneInfo) -> list[tuple[str, int]]:
    """The "when?" buttons: label -> time."""
    picks = [("Через час", now + 3600)]
    evening = at_hour(now, tz, EVENING_HOUR)
    if evening - now > 3600:
        picks.append((f"Вечером, {EVENING_HOUR}:00", evening))
    picks.append((f"Завтра в {MORNING_HOUR}:00", at_hour(now, tz, MORNING_HOUR, days=1)))
    return picks


def in_quiet_hours(hour: int, start: int, end: int) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end  # across midnight, e.g. 23 -> 8


def after_quiet_hours(ts: int, tz: ZoneInfo, start: int, end: int) -> int:
    """ts itself, or the end of the quiet hours it falls into."""
    moment = local(ts, tz)
    if not in_quiet_hours(moment.hour, start, end):
        return ts
    wake = datetime.datetime.combine(moment.date(), datetime.time(end), tz)
    if wake <= moment:
        wake = datetime.datetime.combine(moment.date() + datetime.timedelta(days=1), datetime.time(end), tz)
    return to_ts(wake)


REPEAT_LABELS = {
    "daily": "каждый день",
    "weekdays": "по будням",
    "weekly": "каждую неделю",
    "monthly": "каждый месяц",
    "yearly": "каждый год",
}
# "каждые 2 недели": the unit after a number.
_UNITS = {"daily": ("день", "дня", "дней"), "weekly": ("неделю", "недели", "недель"),
          "monthly": ("месяц", "месяца", "месяцев"), "yearly": ("год", "года", "лет")}


def mask_of(days: list[int]) -> int:
    """Weekdays (0 = Monday) as bits: [1, 3] -> 0b1010."""
    return sum(1 << d for d in set(days) if 0 <= d <= 6)


def mask_days(mask: int) -> list[int]:
    return [d for d in range(7) if mask >> d & 1]


def before_label(minutes: int) -> str:
    """"за 10 мин", "за 1 ч 30 мин", "за 2 д" (days only when whole)."""
    if minutes >= 1440 and minutes % 1440 == 0:
        return f"за {minutes // 1440} д"
    hours, rest = divmod(minutes, 60)
    parts = ([f"{hours} ч"] if hours else []) + ([f"{rest} мин"] if rest else [])
    return "за " + " ".join(parts)


def repeat_label(repeat: str, every: int = 1, mask: int = 0) -> str:
    """"каждую неделю", "каждые 2 недели", "каждые 5 лет", "по вт, чт"."""
    if repeat == "weekly" and mask:
        return "по " + ", ".join(WEEKDAYS[d] for d in mask_days(mask))
    if every <= 1 or repeat not in _UNITS:
        return REPEAT_LABELS.get(repeat, "")
    one, few, many = _UNITS[repeat]
    form = few if every % 10 in (2, 3, 4) and every % 100 not in (12, 13, 14) else many
    if every % 10 == 1 and every % 100 != 11:
        form = one
    if form != one:
        return f"каждые {every} {form}"
    return f"{'каждую' if repeat == 'weekly' else 'каждый'} {every} {form}"


def _step(moment: datetime.datetime, repeat: str, anchor_day: int, mask: int = 0) -> datetime.datetime:
    if repeat == "weekly" and mask & 0x7F:
        # "по вторникам и четвергам": the next day that is one of them.
        moment += datetime.timedelta(days=1)
        while not mask >> moment.weekday() & 1:
            moment += datetime.timedelta(days=1)
        return moment
    if repeat == "daily":
        return moment + datetime.timedelta(days=1)
    if repeat == "weekdays":
        moment += datetime.timedelta(days=1)
        while moment.weekday() >= 5:
            moment += datetime.timedelta(days=1)
        return moment
    if repeat == "weekly":
        return moment + datetime.timedelta(days=7)
    if repeat == "yearly":
        # 29 February: the 28th in other years
        months = 12
    else:
        months = 1
    # monthly/yearly: the same day of the month, or the month's last day if it's shorter
    total = moment.year * 12 + moment.month - 1 + months
    year, month = divmod(total, 12)
    month += 1
    last = (datetime.date(year + (month == 12), month % 12 + 1, 1) - datetime.timedelta(days=1)).day
    return moment.replace(year=year, month=month, day=min(anchor_day, last))


def next_occurrence(
    due_at: int, repeat: str, tz: ZoneInfo, after: int, day: int | None = None, every: int = 1, mask: int = 0,
) -> int:
    """The repeat's first time later than `after`, at the same wall-clock time
    as due_at (10:00 stays 10:00 across daylight saving). day: for monthly,
    the day of the month it's meant for, when due_at was moved to a short
    month's last day. mask: weekly on these weekdays (bit 0 = Monday)."""
    start = local(due_at, tz)
    anchor = day or start.day
    # Wall time without the zone: stepping by days must not drift an hour at DST.
    moment = start.replace(tzinfo=None)
    for _ in range(5000):  # ~13 years of days: plenty, and never an endless loop
        for _ in range(1 if mask else max(1, every)):
            moment = _step(moment, repeat, anchor, mask)
        ts = to_ts(moment.replace(tzinfo=tz))
        if ts > after:
            return ts
    raise ValueError(f"No next time for {repeat!r} from {due_at}")
