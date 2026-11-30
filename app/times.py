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
