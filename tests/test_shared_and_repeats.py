"""Tasks for other people, repeating tasks, push and the morning digest."""

import asyncio
import sqlite3
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from app.bot import Bot
from app.db import DONE, OPEN, Store
from app.parse import Parser
from app.push import endpoint_ok
from app.scheduler import Scheduler
from app.times import next_occurrence
from app.web import build_app
from tests.conftest import ME, TZ, WIFE, Clock, FakeMessages, FakeTelegram, parsed, ts
from tests.test_web import tma

NOW = ts("2026-11-30 14:00")  # a Monday


def make_bot(store, settings, *replies):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    parser = Parser(SimpleNamespace(messages=messages), "claude-haiku-5-5")
    return Bot(tg, store, parser, settings, clock=Clock(NOW)), tg, messages


def say(bot, user_id, text):
    asyncio.run(bot.handle({"update_id": 1, "message": {
        "from": {"id": user_id}, "chat": {"id": user_id, "type": "private"}, "text": text,
    }}))


def press(bot, user_id, data, message_id=500):
    asyncio.run(bot.handle({"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": user_id}, "data": data, "message": {"message_id": message_id, "chat": {"id": user_id}},
    }}))


# --- repeats ---------------------------------------------------------------


def test_next_occurrence():
    assert next_occurrence(ts("2026-11-30 10:00"), "daily", TZ, ts("2026-11-30 10:05")) == ts("2026-12-01 10:00")
    # Friday -> Monday
    assert next_occurrence(ts("2026-11-27 10:00"), "weekdays", TZ, ts("2026-11-27 11:00")) == ts("2026-11-30 10:00")
    # Done late: skips the times already past
    assert next_occurrence(ts("2026-11-30 10:00"), "weekly", TZ, ts("2026-12-20 00:00")) == ts("2026-12-21 10:00")
    # The 31st in a 28-day month
    assert next_occurrence(ts("2026-01-31 09:00"), "monthly", TZ, ts("2026-01-31 10:00")) == ts("2026-02-28 09:00")
    # Across the clocks going back: still 10:00
    assert next_occurrence(ts("2026-10-24 10:00"), "daily", TZ, ts("2026-10-24 11:00")) == ts("2026-10-25 10:00")


def test_repeating_task_from_a_phrase_and_done(store, settings):
    bot, tg, _messages = make_bot(
        store, settings, parsed(True, "вынести мусор", "2026-12-07T09:00", repeat="weekly"),
    )
    say(bot, ME, "каждый понедельник в 9 вынести мусор")
    [task] = store.open_for(ME)
    assert task.repeat == "weekly"
    assert "🔁" in tg.sent[0]["text"]

    press(bot, ME, f"done:{task.id}")
    fresh = store.get(task.id)
    assert (fresh.status, fresh.due_at, fresh.next_at) == (OPEN, ts("2026-12-14 09:00"), ts("2026-12-14 09:00"))
    [history] = store.done_for(ME)
    assert history.text == "вынести мусор" and history.repeat is None
    assert "Следующий раз" in tg.edited[-1]["text"]

    press(bot, ME, f"del:{task.id}")  # deleting ends the series
    assert store.get(task.id).status == "cancelled"


def test_old_database_gets_the_new_column(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE tasks (id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, assignee_id INTEGER NOT NULL,
        text TEXT NOT NULL, due_at INTEGER, next_at INTEGER, nags INTEGER NOT NULL DEFAULT 0, msg_id INTEGER,
        status TEXT NOT NULL DEFAULT 'open', created_at INTEGER NOT NULL, done_at INTEGER)""")
    db.execute("INSERT INTO tasks (owner_id, assignee_id, text, created_at) VALUES (1, 1, 'старая', 0)")
    db.commit()
    db.close()
    store = Store(path)
    assert store.get(1).repeat is None
    assert store.add(1, 1, "новая", NOW, NOW, "daily").repeat == "daily"


# --- for other people ------------------------------------------------------


def test_task_for_someone_else(store, settings):
    bot, tg, messages = make_bot(
        store, settings, parsed(True, "забрать посылку", "2026-11-30T18:00", assignee="Лена"),
    )
    say(bot, ME, "напомни Лене в 18 забрать посылку")
    assert "Люди, кому можно поручить: Лена." in messages.calls[0]["messages"][0]["content"]
    [task] = store.open_for(WIFE)
    assert (task.owner_id, task.assignee_id) == (ME, WIFE)
    to_wife = [m for m in tg.sent if m["chat_id"] == WIFE]
    assert to_wife[0]["text"] == "📌 Я просит напомнить тебе сегодня в 18:00: забрать посылку"
    assert tg.sent[-1]["text"] == "⏰ Напомню сегодня в 18:00 → Лена: забрать посылку"

    say(bot, ME, "/list")
    assert "Попросил других" in tg.sent[-1]["text"]

    press(bot, WIFE, f"done:{task.id}")
    assert store.get(task.id).status == DONE
    assert tg.sent[-1] == {**tg.sent[-1], "chat_id": ME, "text": "✅ Лена: сделано — забрать посылку"}


def test_unknown_name_means_me(store, settings):
    bot, _tg, _ = make_bot(store, settings, parsed(True, "x", "2026-11-30T18:00", assignee="Пётр"))
    say(bot, ME, "напомни Петру x")
    assert store.open_for(ME)[0].assignee_id == ME


def test_reminder_says_who_asks(store, settings):
    task = store.add(ME, WIFE, "забрать посылку", ts("2026-11-30 18:00"), NOW)
    scheduler = Scheduler(store, FakeTelegram(), settings, clock=Clock(ts("2026-11-30 18:00")))
    asyncio.run(scheduler.tick())
    sent = scheduler.tg.sent[0]
    assert sent["chat_id"] == WIFE and "Просит Я" in sent["text"]
    assert store.get(task.id).nags == 1


# --- push ------------------------------------------------------------------


class FakePush:
    def __init__(self, delivered=1):
        self.delivered = delivered
        self.payloads = []
        self.public_key = "BPUBLIC"

    async def send(self, user_id, payload):
        self.payloads.append((user_id, payload))
        return self.delivered


def test_push_goes_with_the_reminder(store, settings):
    task = store.add(ME, ME, "позвонить", ts("2026-11-30 10:00"), NOW)
    push, tg = FakePush(), FakeTelegram()
    scheduler = Scheduler(store, tg, settings, push=push, clock=Clock(ts("2026-11-30 10:00")))
    asyncio.run(scheduler.tick())
    assert push.payloads == [(ME, {"task_id": task.id, "title": "⏰ позвонить", "body": "Напоминание", "tag": f"task-{task.id}"})]
    assert len(tg.sent) == 1


def test_push_alone_counts_when_telegram_is_down(store, settings):
    task = store.add(ME, ME, "позвонить", ts("2026-11-30 10:00"), NOW)
    tg = FakeTelegram()
    tg.fail = True
    scheduler = Scheduler(store, tg, settings, push=FakePush(), clock=Clock(ts("2026-11-30 10:00")))
    asyncio.run(scheduler.tick())
    fresh = store.get(task.id)
    assert fresh.nags == 1 and fresh.next_at == ts("2026-11-30 10:30")


def test_push_endpoints():
    assert endpoint_ok("https://fcm.googleapis.com/fcm/send/abc")
    assert endpoint_ok("https://web.push.apple.com/QABC")
    assert endpoint_ok("https://updates.push.services.mozilla.com/wpush/v2/x")
    assert not endpoint_ok("http://fcm.googleapis.com/fcm/send/abc")
    assert not endpoint_ok("https://evil.example/fcm.googleapis.com")
    assert not endpoint_ok("https://fcm.googleapis.com.evil.example/x")
    assert not endpoint_ok("https://169.254.169.254/latest")


def run_web(store, settings, scenario, push=None, *replies):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    parser = Parser(SimpleNamespace(messages=messages), "claude-haiku-5-5")
    app = build_app(store, parser, tg, settings, "remind_bot", clock=Clock(NOW), dist=SimpleNamespace(), push=push)

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client, tg)

    asyncio.run(go())


def test_web_subscribe_snooze_and_assign(store, settings):
    task = store.add(ME, ME, "полить цветы", ts("2026-11-30 13:00"), NOW)

    async def scenario(client, tg):
        me = await (await client.get("/api/me", headers=tma(ME))).json()
        assert me["push_key"] == "BPUBLIC" and {p["name"] for p in me["people"]} == {"Я", "Лена"}

        good = {"endpoint": "https://fcm.googleapis.com/fcm/send/x", "keys": {"p256dh": "k", "auth": "a"}}
        assert (await client.post("/api/push/subscribe", json=good, headers=tma(ME))).status == 200
        bad = {**good, "endpoint": "https://internal.example/x"}
        assert (await client.post("/api/push/subscribe", json=bad, headers=tma(ME))).status == 400
        assert [s["endpoint"] for s in store.subscriptions_of(ME)] == [good["endpoint"]]

        await client.post(f"/api/tasks/{task.id}/snooze", json={"minutes": 15}, headers=tma(ME))
        assert store.get(task.id).next_at == NOW + 15 * 60
        assert (await client.post(f"/api/tasks/{task.id}/snooze", json={"minutes": 0}, headers=tma(ME))).status == 400

        response = await client.patch(f"/api/tasks/{task.id}", json={"assignee_id": WIFE, "repeat": "daily"}, headers=tma(ME))
        saved = (await response.json())["task"]
        assert (saved["assignee_id"], saved["repeat"]) == (WIFE, "daily")
        assert tg.sent[-1]["chat_id"] == WIFE
        assert (await client.patch(f"/api/tasks/{task.id}", json={"assignee_id": 12345}, headers=tma(ME))).status == 400
        assert (await client.patch(f"/api/tasks/{task.id}", json={"repeat": "hourly"}, headers=tma(ME))).status == 400

        # She sees it, and so do I (as asked of others).
        assert [t["id"] for t in (await (await client.get("/api/tasks", headers=tma(WIFE))).json())["tasks"]] == [task.id]
        assert [t["id"] for t in (await (await client.get("/api/tasks", headers=tma(ME))).json())["tasks"]] == [task.id]

    run_web(store, settings, scenario, FakePush())


# --- the morning digest ----------------------------------------------------


def test_digest_once_a_morning(store, settings):
    settings.digest_hour = 9
    store.add(ME, ME, "позвонить в банк", ts("2026-11-30 11:00"), NOW)
    store.add(ME, ME, "завтрашнее", ts("2026-12-01 11:00"), NOW)
    store.add(ME, ME, "купить фильтр", None, NOW)
    tg, clock = FakeTelegram(), Clock(ts("2026-11-30 08:59"))
    scheduler = Scheduler(store, tg, settings, clock=clock)

    asyncio.run(scheduler.tick())
    assert tg.sent == []
    clock.now = ts("2026-11-30 09:00")
    asyncio.run(scheduler.tick())
    asyncio.run(scheduler.tick())
    [digest] = tg.sent  # once; Лена has nothing, so nothing for her
    assert digest["chat_id"] == ME
    assert "позвонить в банк — <i>11:00</i>" in digest["text"]
    assert "завтрашнее" not in digest["text"] and "Во входящих: 1" in digest["text"]
    assert digest["buttons"][0] == [("🗂 Разобрать входящие", "rv:0:start")]


def test_no_digest_late_in_the_day(store, settings):
    settings.digest_hour = 9
    store.add(ME, ME, "позвонить", ts("2026-11-30 18:00"), NOW)
    tg = FakeTelegram()
    asyncio.run(Scheduler(store, tg, settings, clock=Clock(ts("2026-11-30 14:00"))).tick())
    assert tg.sent == []
