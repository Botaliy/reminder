"""Lists, the inbox and "когда-нибудь", and the weekly review."""

import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from app.bot import Bot
from app.db import DEFAULT_LISTS, DONE, OPEN
from app.parse import Parser
from app.scheduler import Scheduler
from app.web import build_app
from tests.conftest import ME, WIFE, Clock, FakeMessages, FakeTelegram, parsed, ts
from tests.test_web import NOW as WEB_NOW
from tests.test_web import tma

NOW = ts("2026-11-29 19:00")  # a Sunday evening


def make_bot(store, settings, *replies):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    parser = Parser(SimpleNamespace(messages=messages), "claude-haiku-5-5")
    return Bot(tg, store, parser, settings, clock=Clock(NOW)), tg, messages


def say(bot, text):
    asyncio.run(bot.handle({"update_id": 1, "message": {"from": {"id": ME}, "chat": {"id": ME, "type": "private"}, "text": text}}))


def press(bot, data, message_id=500):
    asyncio.run(bot.handle({"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": ME}, "data": data, "message": {"message_id": message_id, "chat": {"id": ME}},
    }}))


def list_id(store, name):
    return next(lst["id"] for lst in store.lists_of(ME) if lst["name"] == name)


# --- lists -----------------------------------------------------------------


def test_default_lists_and_adding(store):
    assert [lst["name"] for lst in store.lists_of(ME)] == list(DEFAULT_LISTS)
    made = store.add_list(ME, "  Отпуск ", NOW)
    assert made["name"] == "Отпуск"
    assert store.add_list(ME, "отпуск", NOW)["id"] == made["id"]  # no duplicates by case
    assert store.lists_of(WIFE)[0]["name"] == "Работа"  # her own copy
    assert not store.list_of(WIFE, made["id"])


def test_the_ai_picks_a_list(store, settings):
    bot, tg, messages = make_bot(store, settings, parsed(True, "купить фильтр", "2026-11-30T19:00", list="Покупки"))
    say(bot, "завтра вечером купить фильтр")
    assert "Списки: Работа, Дом, Покупки, Личное." in messages.calls[0]["messages"][0]["content"]
    [task] = store.open_for(ME)
    assert task.list_id == list_id(store, "Покупки")
    assert "· Покупки" in tg.sent[-1]["text"]


def test_an_unknown_list_is_none(store, settings):
    bot, _, _ = make_bot(store, settings, parsed(True, "x", "2026-11-30T19:00", list="Секретное"))
    say(bot, "x")
    assert store.open_for(ME)[0].list_id is None


def test_lists_commands(store, settings):
    bot, tg, _ = make_bot(store, settings)
    say(bot, "/newlist Отпуск")
    assert "Отпуск" in tg.sent[-1]["text"]
    say(bot, "/lists")
    assert "• Отпуск — 0" in tg.sent[-1]["text"]


# --- the inbox and "когда-нибудь" ------------------------------------------


def test_someday_from_the_phrase_does_not_ask_when(store, settings):
    bot, tg, _ = make_bot(store, settings, parsed(True, "почитать книгу", None, someday=True))
    say(bot, "когда-нибудь почитать книгу")
    [task] = store.open_for(ME)
    assert task.someday == 1 and task.due_at is None
    assert tg.sent[-1]["text"].startswith("💭 Когда-нибудь: почитать книгу")


def test_someday_button_and_inbox_button(store, settings):
    bot, tg, _ = make_bot(store, settings, parsed(True, "купить фильтр", None))
    say(bot, "купить фильтр")
    task = store.open_for(ME)[0]
    assert ("💭 Когда-нибудь", f"sd:{task.id}") in tg.sent[-1]["buttons"][-1]
    press(bot, f"sd:{task.id}")
    assert store.get(task.id).someday == 1
    press(bot, f"at:{task.id}:0")
    assert store.get(task.id).someday == 0  # "Без времени": back to the inbox


def test_a_time_clears_someday(store):
    task = store.add(ME, ME, "x", None, NOW, someday=True)
    store.set_due(task.id, ts("2026-12-01 10:00"), NOW)
    assert store.get(task.id).someday == 0


def test_list_sections(store, settings):
    bot, tg, _ = make_bot(store, settings)
    store.add(ME, ME, "по времени", ts("2026-11-30 10:00"), NOW)
    store.add(ME, ME, "входящая", None, NOW)
    store.add(ME, ME, "мечта", None, NOW, someday=True)
    say(bot, "/list")
    text = tg.sent[-1]["text"]
    assert text.index("По времени") < text.index("Входящие") < text.index("Когда-нибудь")


# --- the weekly review -----------------------------------------------------


def test_review_one_card_at_a_time(store, settings):
    inbox = store.add(ME, ME, "входящая", None, NOW - 100)
    stale = store.add(ME, ME, "просроченная", ts("2026-11-20 10:00"), NOW - 50)
    dream = store.add(ME, ME, "мечта", None, NOW, someday=True)
    store.add(ME, ME, "свежая", ts("2026-11-29 18:00"), NOW)  # overdue by an hour: not stale
    store.add(ME, ME, "будущая", ts("2026-12-01 10:00"), NOW)
    bot, tg, _ = make_bot(store, settings)

    say(bot, "/review")
    card = tg.edited[-1]
    assert "осталось 3" in card["text"] and "входящая" in card["text"]

    press(bot, f"rv:{inbox.id}:mon", message_id=card["id"])
    assert store.get(inbox.id).due_at == ts("2026-11-30 09:00")  # Monday 9:00
    assert "просроченная" in tg.edited[-1]["text"]

    press(bot, f"rv:{stale.id}:done", message_id=card["id"])
    assert store.get(stale.id).status == DONE
    assert "мечта" in tg.edited[-1]["text"]

    press(bot, f"rv:{dream.id}:skip", message_id=card["id"])
    assert store.get(dream.id).status == OPEN
    assert tg.edited[-1]["text"].startswith("✅ Разбор окончен")


def test_review_someday_and_stale_card(store, settings):
    stale = store.add(ME, ME, "старая", ts("2026-11-20 10:00"), NOW)
    bot, tg, _ = make_bot(store, settings)
    say(bot, "/review")
    press(bot, f"rv:{stale.id}:sd", message_id=tg.edited[-1]["id"])
    fresh = store.get(stale.id)
    assert (fresh.due_at, fresh.someday, fresh.next_at) == (None, 1, None)


def test_nothing_to_review(store, settings):
    bot, tg, _ = make_bot(store, settings)
    say(bot, "/review")
    assert "Разбирать нечего" in tg.sent[-1]["text"]


def test_an_old_card_starts_over(store, settings):
    task = store.add(ME, ME, "входящая", None, NOW)
    bot, tg, _ = make_bot(store, settings)
    press(bot, f"rv:{task.id}:done")  # no review in memory (e.g. after a restart)
    assert store.get(task.id).status == OPEN
    assert "входящая" in tg.edited[-1]["text"]


def test_review_invite_on_sunday_evening(store, settings):
    settings.review_hour = 19
    store.add(ME, ME, "входящая", None, NOW)
    tg, clock = FakeTelegram(), Clock(ts("2026-11-29 18:59"))
    scheduler = Scheduler(store, tg, settings, clock=clock)
    asyncio.run(scheduler.tick())
    assert tg.sent == []
    clock.now = ts("2026-11-29 19:00")
    asyncio.run(scheduler.tick())
    asyncio.run(scheduler.tick())
    [invite] = tg.sent
    assert "Во входящих — 1" in invite["text"] and invite["buttons"][0][0] == ("▶️ Начать", "rv:0:start")


# --- the web app -----------------------------------------------------------


def test_web_lists(store, settings):
    task = store.add(ME, ME, "купить фильтр", None, NOW)

    async def scenario(client):
        me = await (await client.get("/api/me", headers=tma(ME))).json()
        assert [lst["name"] for lst in me["lists"]] == list(DEFAULT_LISTS)
        made = (await (await client.post("/api/lists", json={"name": "Отпуск"}, headers=tma(ME))).json())["list"]

        response = await client.patch(f"/api/tasks/{task.id}", json={"list_id": made["id"], "someday": True}, headers=tma(ME))
        saved = (await response.json())["task"]
        assert (saved["list_id"], saved["list_name"], saved["someday"]) == (made["id"], "Отпуск", True)

        her_list = store.lists_of(WIFE)[0]["id"]
        assert (await client.patch(f"/api/tasks/{task.id}", json={"list_id": her_list}, headers=tma(ME))).status == 400

        response = await client.post("/api/tasks", json={"text": "сок", "due_at": None, "list_id": made["id"]}, headers=tma(ME))
        assert (await response.json())["task"]["list_name"] == "Отпуск"

    app = build_app(store, Parser(SimpleNamespace(messages=FakeMessages()), "m"), FakeTelegram(), settings, "b",
                    clock=Clock(WEB_NOW), dist=SimpleNamespace())

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(go())
