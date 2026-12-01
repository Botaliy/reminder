"""Each person's own settings: quiet hours, digest, review and evening hours,
where reminders go and their time zone. Unset ones follow the server's
defaults from .env."""

from dataclasses import dataclass
from functools import cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from app.config import Settings
from app.db import Store

# Where reminders go: both channels, or one (push falls back to Telegram when
# no browser is subscribed, so a reminder is never lost).
CHANNELS = ("both", "telegram", "push")
CHANNEL_LABELS = {"both": "Telegram и push", "telegram": "только Telegram", "push": "только push"}
# What the bot's /settings buttons cycle through.
DIGEST_CHOICES = (7, 8, 9, 6, -1)
REVIEW_CHOICES = (19, 20, 18, 10, -1)
EVENING_CHOICES = (21, 22, 20, 19, -1)
QUIET_CHOICES = ((23, 8), (22, 7), (0, 9), (0, 0))


@dataclass
class Prefs:
    quiet_start: int
    quiet_end: int
    digest_hour: int
    review_hour: int
    channel: str
    evening_hour: int
    tz: ZoneInfo


@cache
def _zone_names() -> dict[str, str]:
    """Every IANA zone by its casefolded name: "asia/tbilisi" -> "Asia/Tbilisi"."""
    return {name.casefold(): name for name in available_timezones()}


def zone_name(name: object) -> str | None:
    """The proper IANA name for what someone typed, or None if there's no such zone."""
    if not isinstance(name, str):
        return None
    return _zone_names().get(name.strip().casefold())


def _zone(name: str | None, default: ZoneInfo) -> ZoneInfo:
    try:
        return ZoneInfo(name) if name else default
    except (ZoneInfoNotFoundError, ValueError):
        return default


def prefs_of(store: Store, settings: Settings, user_id: int) -> Prefs:
    own = store.user_settings(user_id)

    def pick(key: str, default):
        return own[key] if own.get(key) is not None else default

    return Prefs(
        quiet_start=pick("quiet_start", settings.quiet_start),
        quiet_end=pick("quiet_end", settings.quiet_end),
        digest_hour=pick("digest_hour", settings.digest_hour),
        review_hour=pick("review_hour", settings.review_hour),
        channel=pick("channel", "both"),
        evening_hour=pick("evening_hour", settings.evening_hour),
        tz=_zone(own.get("tz"), settings.tz),
    )


def tz_of(store: Store, settings: Settings, user_id: int) -> ZoneInfo:
    """The person's own time zone (/tz), else the server's."""
    return _zone(store.user_settings(user_id).get("tz"), settings.tz)


def prefs_json(p: Prefs) -> dict:
    """For the API: the zone as its name."""
    return {**vars(p), "tz": p.tz.key}


def next_choice(choices: tuple, current):
    """The one after current in a cycle (the first if current isn't there)."""
    return choices[(choices.index(current) + 1) % len(choices)] if current in choices else choices[0]
