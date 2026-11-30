"""Each person's own settings: quiet hours, digest and review hours, and
where reminders go. Unset ones follow the server's defaults from .env."""

from dataclasses import dataclass

from app.config import Settings
from app.db import Store

# Where reminders go: both channels, or one (push falls back to Telegram when
# no browser is subscribed, so a reminder is never lost).
CHANNELS = ("both", "telegram", "push")
CHANNEL_LABELS = {"both": "Telegram и push", "telegram": "только Telegram", "push": "только push"}
# What the bot's /settings buttons cycle through.
DIGEST_CHOICES = (7, 8, 9, 6, -1)
REVIEW_CHOICES = (19, 20, 18, 10, -1)
QUIET_CHOICES = ((23, 8), (22, 7), (0, 9), (0, 0))


@dataclass
class Prefs:
    quiet_start: int
    quiet_end: int
    digest_hour: int
    review_hour: int
    channel: str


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
    )


def next_choice(choices: tuple, current):
    """The one after current in a cycle (the first if current isn't there)."""
    return choices[(choices.index(current) + 1) % len(choices)] if current in choices else choices[0]
