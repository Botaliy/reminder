"""Voice notes: heard by Whisper, then read like a typed message."""

import asyncio
from types import SimpleNamespace

from app.bot import Bot
from app.parse import Parser
from app.voice import VoiceError
from tests.conftest import ME, Clock, FakeMessages, FakeTelegram, parsed
from tests.test_web import NOW


class FakeVoice:
    def __init__(self, text="завтра в 10 позвонить в банк", fail=False):
        self.text, self.fail, self.heard = text, fail, []

    async def transcribe(self, audio, filename="voice.ogg"):
        self.heard.append(audio)
        if self.fail:
            raise VoiceError
        return self.text


def make_bot(store, settings, voice, *replies):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    bot = Bot(tg, store, Parser(SimpleNamespace(messages=messages), "m"), settings, clock=Clock(NOW), voice=voice)
    return bot, tg, messages


def speak(bot, seconds=5):
    asyncio.run(bot.handle({"update_id": 1, "message": {
        "from": {"id": ME}, "chat": {"id": ME, "type": "private"}, "voice": {"file_id": "f1", "duration": seconds},
    }}))


def test_voice_becomes_a_task(store, settings):
    voice = FakeVoice()
    bot, tg, messages = make_bot(store, settings, voice, parsed(True, "позвонить в банк", "2026-12-01T10:00"))
    speak(bot)
    assert voice.heard == [b"OggS-fake-audio"]
    assert tg.sent[0]["text"] == "🎙 <i>завтра в 10 позвонить в банк</i>"
    assert "<message>завтра в 10 позвонить в банк</message>" in messages.calls[0]["messages"][0]["content"]
    assert [t.text for t in store.open_for(ME)] == ["позвонить в банк"]


def test_too_long(store, settings):
    voice = FakeVoice()
    bot, tg, _ = make_bot(store, settings, voice)
    speak(bot, seconds=settings.voice_max_seconds + 1)
    assert voice.heard == [] and "длинновато" in tg.sent[-1]["text"]


def test_daily_limit(store, settings):
    settings.voice_daily_per_user = 1
    voice = FakeVoice()
    bot, tg, _ = make_bot(store, settings, voice, parsed(True, "x", "2026-12-01T10:00"))
    speak(bot)
    speak(bot)
    assert len(voice.heard) == 1 and "лимит голосовых" in tg.sent[-1]["text"]


def test_groq_fails(store, settings):
    bot, tg, _ = make_bot(store, settings, FakeVoice(fail=True))
    speak(bot)
    assert "Не получилось распознать" in tg.sent[-1]["text"] and store.open_for(ME) == []


def test_voice_off(store, settings):
    bot, tg, _ = make_bot(store, settings, None)
    speak(bot)
    assert "не включены" in tg.sent[-1]["text"]
