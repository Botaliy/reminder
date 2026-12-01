from functools import cached_property
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # The bot from @BotFather that people write their tasks to.
    bot_token: str
    # Who may use the bot: "telegram_id:name,telegram_id:name". Everyone else
    # is ignored (their id goes to the log, so it's easy to add someone).
    users: str = ""

    anthropic_api_key: str
    # Voice messages: a key from console.groq.com; empty = the bot asks for text.
    groq_api_key: str = ""
    voice_model: str = "whisper-large-v3-turbo"
    voice_max_seconds: int = 90
    voice_daily_per_user: int = 50
    ai_model: str = "claude-haiku-5-5"
    # Requests to the AI per person per day: a flood can't run up the bill.
    ai_daily_per_user: int = 100

    timezone: str = "Europe/Berlin"
    # Repeated reminders don't come between these hours (local time): one that
    # falls there waits until quiet_end. A reminder set for 23:30 still comes.
    quiet_start: int = 23
    quiet_end: int = 8

    # The morning list of the day's tasks, at this local hour; -1 = none.
    digest_hour: int = 9
    # The weekly review invite: weekday (0 = Monday, 6 = Sunday) and local hour; -1 = none.
    review_weekday: int = 6
    review_hour: int = 19
    # The evening wrap-up ("на сегодня осталось …"), at this local hour; -1 = none.
    evening_hour: int = 21

    data_dir: Path = Path("data")

    # Pinged every 5 minutes while the app is healthy (e.g. a check on
    # https://healthchecks.io), which tells you when the pings stop. Empty = off.
    healthcheck_url: str = ""

    # The web app: its public https address (the bot's menu button opens it as a
    # Mini App); empty = no menu button. The port it listens on inside docker.
    web_url: str = ""
    web_port: int = 8080
    # Secure cookies need https; false only for trying it out on localhost.
    cookie_secure: bool = True

    @cached_property
    def allowed(self) -> dict[int, str]:
        """Telegram id -> name."""
        people = {}
        for item in self.users.split(","):
            user_id, _, name = item.strip().partition(":")
            if user_id.strip():
                people[int(user_id)] = name.strip() or user_id.strip()
        return people

    @property
    def admin(self) -> int | None:
        """The first person in USERS: sees the error journal (/errors)."""
        return next(iter(self.allowed), None)

    @cached_property
    def tz(self) -> ZoneInfo:
        """The server's zone: the default for anyone who hasn't picked their own (/tz)."""
        return ZoneInfo(self.timezone)
