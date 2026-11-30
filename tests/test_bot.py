import asyncio
from types import SimpleNamespace

from app.bot import Bot
from app.db import CANCELLED, DONE, OPEN
from app.parse import Parser
from tests.conftest import ME, STRANGER, WIFE, Clock, FakeMessages, FakeTelegram, parsed, ts

NOW = ts("2026-11-30 14:00")


def make(store, settings, *replies):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    parser = Parser(SimpleNamespace(messages=messages), "claude-haiku-5-5")
    return Bot(tg, store, parser, settings, clock=Clock(NOW)), tg, messages


def text_update(user_id, text):
    return {"update_id": 1, "message": {"from": {"id": user_id}, "chat": {"id": user_id, "type": "private"}, "text": text}}


def button_update(user_id, data, message_id=500):
    return {"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": user_id}, "data": data,
        "message": {"message_id": message_id, "chat": {"id": user_id}},
    }}


def say(bot, user_id, text):
    asyncio.run(bot.handle(text_update(user_id, text)))


def press(bot, user_id, data, message_id=500):
    asyncio.run(bot.handle(button_update(user_id, data, message_id)))


def test_strangers_get_nothing(store, settings):
    bot, tg, messages = make(store, settings)
    say(bot, STRANGER, "завтра в 10 позвонить")
    assert tg.sent == [] and messages.calls == []


def test_task_with_a_time(store, settings):
    bot, tg, _ = make(store, settings, parsed(is_task=True, text="позвонить в банк", due="2026-12-01T10:00"))
    say(bot, ME, "завтра в 10 позвонить в банк")
    [task] = store.open_for(ME)
    assert (task.text, task.due_at, task.next_at) == ("позвонить в банк", ts("2026-12-01 10:00"), ts("2026-12-01 10:00"))
    assert tg.sent[0]["text"] == "⏰ Напомню завтра в 10:00: позвонить в банк"


def test_task_without_a_time_asks_when_and_takes_a_typed_answer(store, settings):
    bot, tg, messages = make(
        store, settings,
        parsed(is_task=True, text="купить фильтр", due=None),
        parsed(is_task=True, text="купить фильтр", due="2026-12-04T18:00"),
    )
    say(bot, ME, "купить фильтр")
    assert tg.sent[0]["text"].startswith("Когда напомнить: купить фильтр?")
    say(bot, ME, "в пятницу в 18")
    [task] = store.open_for(ME)
    assert task.due_at == ts("2026-12-04 18:00")
    assert "купить фильтр" in messages.calls[1]["messages"][0]["content"]
    assert tg.sent[1]["text"] == "⏰ Напомню пт, 4 дек в 18:00: купить фильтр"


def test_an_answer_without_a_time_is_a_new_task(store, settings):
    bot, _tg, _ = make(
        store, settings,
        parsed(is_task=True, text="купить фильтр", due=None),
        parsed(is_task=False, text="купить фильтр", due=None),
        parsed(is_task=True, text="позвонить маме", due="2026-11-30T19:00"),
    )
    say(bot, ME, "купить фильтр")
    say(bot, ME, "вечером позвонить маме")
    assert [t.text for t in store.open_for(ME)] == ["позвонить маме", "купить фильтр"]


def test_quick_pick(store, settings):
    bot, tg, _ = make(store, settings)
    task = store.add(ME, ME, "купить фильтр", None, NOW)
    press(bot, ME, f"at:{task.id}:{ts('2026-11-30 19:00')}")
    assert store.get(task.id).next_at == ts("2026-11-30 19:00")
    assert tg.edited[-1]["text"] == "⏰ Напомню сегодня в 19:00: купить фильтр"


def test_stale_quick_pick_asks_again(store, settings):
    bot, tg, _ = make(store, settings)
    task = store.add(ME, ME, "купить фильтр", None, NOW)
    press(bot, ME, f"at:{task.id}:{ts('2026-11-30 11:00')}")
    assert store.get(task.id).next_at is None
    assert tg.edited[-1]["text"].startswith("Когда напомнить")


def test_done_and_pressing_again(store, settings):
    bot, tg, _ = make(store, settings)
    task = store.add(ME, ME, "оплатить интернет", ts("2026-11-30 10:00"), NOW)
    press(bot, ME, f"done:{task.id}")
    assert store.get(task.id).status == DONE
    assert tg.edited[-1]["text"] == "✅ <s>оплатить интернет</s>"
    press(bot, ME, f"del:{task.id}")
    assert store.get(task.id).status == DONE
    assert tg.answers[-1] == "Эта задача уже закрыта"


def test_done_in_the_list_clears_the_live_reminder(store, settings):
    bot, tg, _ = make(store, settings)
    task = store.add(ME, ME, "оплатить интернет", ts("2026-11-30 10:00"), NOW)
    store.sent(task.id, ts("2026-11-30 10:00"), 321, ts("2026-11-30 10:30"))
    press(bot, ME, f"del:{task.id}:l", message_id=700)
    assert store.get(task.id).status == CANCELLED
    assert {e["id"] for e in tg.edited} == {700, 321}


def test_someone_elses_task(store, settings):
    bot, tg, _ = make(store, settings)
    task = store.add(ME, ME, "секрет", ts("2026-11-30 10:00"), NOW)
    press(bot, WIFE, f"done:{task.id}")
    assert store.get(task.id).status == OPEN
    assert tg.answers == ["Задача не найдена"]


def test_snooze(store, settings):
    bot, _tg, _ = make(store, settings)
    task = store.add(ME, ME, "полить цветы", ts("2026-11-30 13:00"), NOW)
    press(bot, ME, f"snz:{task.id}:15")
    assert store.get(task.id).next_at == NOW + 15 * 60
    press(bot, ME, f"snz:{task.id}:99999")
    assert store.get(task.id).next_at == NOW + 15 * 60
    press(bot, ME, f"tmr:{task.id}")
    assert store.get(task.id).next_at == ts("2026-12-01 14:00")


def test_daily_limit(store, settings):
    settings.ai_daily_per_user = 1
    bot, tg, messages = make(store, settings, parsed(is_task=True, text="a", due="2026-12-01T10:00"))
    say(bot, ME, "завтра в 10 a")
    say(bot, ME, "завтра в 11 b")
    assert len(messages.calls) == 1
    # Not lost: saved as written, and the bot asks when.
    assert "Лимит" in tg.sent[-2]["text"] and tg.sent[-1]["text"].startswith("Когда напомнить: завтра в 11 b?")
    assert [t.text for t in store.open_for(ME)] == ["a", "завтра в 11 b"]


def test_list(store, settings):
    bot, tg, _ = make(store, settings)
    store.add(ME, ME, "без времени", None, NOW)
    store.add(ME, ME, "позвонить", ts("2026-12-01 10:00"), NOW)
    store.add(WIFE, WIFE, "чужое", ts("2026-12-01 09:00"), NOW)
    say(bot, ME, "/list")
    assert tg.sent[0]["text"] == (
        "⏰ <b>По времени</b>\n1. позвонить — <i>завтра в 10:00</i>\n\n📥 <b>Входящие</b>\n2. без времени"
    )
