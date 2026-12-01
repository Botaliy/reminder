"""Tasks as a calendar people subscribe to (Apple Calendar, Google Calendar):
an iCalendar feed at a secret per-person address, read-only.

Timed tasks become 15-minute events (repeats as RRULE), tasks planned for a
day become all-day events. The calendar app polls the address, so changes
show up there by themselves; reminders keep coming from the bot, so the events
carry no alarms of their own.
"""

import datetime
from zoneinfo import ZoneInfo

from app.db import Task
from app.times import mask_days

RRULES = {
    "daily": "FREQ=DAILY",
    "weekdays": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
    "weekly": "FREQ=WEEKLY",
    "monthly": "FREQ=MONTHLY",
    "yearly": "FREQ=YEARLY",
}
BYDAY = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


def escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def fold(line: str) -> str:
    """RFC 5545: lines over 75 octets go on as continuation lines (a leading space)."""
    out, current = [], b""
    for char in line:
        encoded = char.encode()
        if len(current) + len(encoded) > (75 if not out else 74):
            out.append(current.decode())
            current = b""
        current += encoded
    out.append(current.decode())
    return "\r\n ".join(out)


def utc(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, datetime.UTC).strftime("%Y%m%dT%H%M%SZ")


def event(task: Task, host: str, now: int, web_url: str) -> list[str] | None:
    summary = ("⭐ " if task.important else "") + task.text
    details = [task.notes] if task.notes else []
    details += [("☑ " if item.get("done") else "☐ ") + str(item.get("text", "")) for item in task.items()]
    lines = [
        "BEGIN:VEVENT",
        f"UID:task-{task.id}@{host}",
        f"DTSTAMP:{utc(now)}",
        f"SUMMARY:{escape(summary)}",
    ]
    if task.due_at is not None:
        lines += [f"DTSTART:{utc(task.due_at)}", "DURATION:PT15M"]
        if task.repeat in RRULES:
            rule = RRULES[task.repeat]
            if task.repeat == "weekly" and task.repeat_mask:
                rule += ";BYDAY=" + ",".join(BYDAY[d] for d in mask_days(task.repeat_mask))
            elif task.repeat_every > 1:
                rule += f";INTERVAL={task.repeat_every}"
            if task.repeat == "monthly" and task.repeat_day:
                rule += f";BYMONTHDAY={task.repeat_day}"
            lines.append(f"RRULE:{rule}")
    elif task.planned_on:
        day = datetime.date.fromisoformat(task.planned_on)
        lines += [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + datetime.timedelta(days=1):%Y%m%d}"]
    else:
        return None
    if details:
        lines.append(f"DESCRIPTION:{escape(chr(10).join(details))}")
    if web_url:
        lines.append(f"URL:{web_url}")
    lines.append("END:VEVENT")
    return lines


def feed(tasks: list[Task], tz: ZoneInfo, host: str, now: int, web_url: str = "") -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//reminders//RU",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Напоминания",
        f"X-WR-TIMEZONE:{tz.key}",
        # How often calendar apps should look again (Apple reads one, Outlook the other).
        "REFRESH-INTERVAL;VALUE=DURATION:PT15M",
        "X-PUBLISHED-TTL:PT15M",
    ]
    for task in tasks:
        lines += event(task, host, now, web_url) or []
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"

