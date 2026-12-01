import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.config import Settings
from app.db import Store
from app.parse import Item, Parsed

TZ = ZoneInfo("Europe/Berlin")
ME, WIFE, STRANGER = 111, 222, 999


def ts(text: str) -> int:
    """"2026-11-30 14:00" in Berlin as unix time."""
    return int(datetime.datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp())


class Clock:
    def __init__(self, now: int):
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeTelegram:
    """Records what the bot sends; message ids count up."""

    def __init__(self):
        self.sent: list[dict] = []
        self.edited: list[dict] = []
        self.deleted: list[int] = []
        self.answers: list[str | None] = []
        self.fail = False
        self._next_id = 100

    async def send(self, chat_id, text, buttons=None):
        if self.fail:
            from app.telegram import TelegramError
            raise TelegramError("sendMessage", 403, "Forbidden: bot was blocked by the user")
        self._next_id += 1
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons or [], "id": self._next_id})
        return self._next_id

    async def edit(self, chat_id, message_id, text, buttons=None):
        self.edited.append({"chat_id": chat_id, "id": message_id, "text": text, "buttons": buttons or []})

    async def typing(self, chat_id):
        pass

    async def download(self, file_id, max_bytes):
        return b"OggS-fake-audio"

    async def delete(self, chat_id, message_id):
        self.deleted.append(message_id)

    async def answer(self, callback_id, text=None):
        self.answers.append(text)


class FakeMessages:
    """Stands in for api.messages: answers with the next queued Parsed."""

    def __init__(self):
        self.replies: list[Parsed | Exception] = []
        self.calls: list[dict] = []

    async def parse(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(
            parsed_output=reply, stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=300, output_tokens=40),
        )


def item(
    text: str, due: str | None, repeat: str | None = None, assignee: str | None = None, list: str | None = None,
    someday: bool = False, important: bool = False, every: int = 1, weekdays: list[int] | None = None,
    remind_before: int = 0,
) -> Item:
    return Item(  # type: ignore[arg-type]
        text=text, due=due, repeat=repeat, assignee=assignee, list=list, someday=someday, important=important,
        every=every, weekdays=weekdays or [], remind_before=remind_before,
    )


def parsed(
    is_task: bool, text: str, due: str | None, repeat: str | None = None, assignee: str | None = None,
    list: str | None = None, someday: bool = False, important: bool = False, command: bool = False,
    others: list[Item] | None = None, every: int = 1, weekdays: list[int] | None = None, remind_before: int = 0,
) -> Parsed:
    return Parsed(  # type: ignore[arg-type]
        is_task=is_task, text=text, due=due, repeat=repeat, assignee=assignee, list=list, someday=someday,
        important=important, command=command, others=others or [], every=every, weekdays=weekdays or [],
        remind_before=remind_before,
    )


@pytest.fixture
def settings():
    return Settings(
        bot_token="t", anthropic_api_key="k", users=f"{ME}:Я,{WIFE}:Лена", timezone="Europe/Berlin", digest_hour=-1, review_hour=-1,
        evening_hour=-1,
    )


@pytest.fixture
def store():
    return Store(":memory:")
