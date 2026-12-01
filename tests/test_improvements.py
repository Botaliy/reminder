"""Moving a task tidies its old reminder, done copies can't be revived, cleanup,
several tasks in one message, yearly and every-N repeats, the asker hears about
an overdue task, and personal settings."""

import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from app.actions import close_task
from app.bot import Bot
from app.calendar import feed
from app.db import DONE
from app.parse import Parser
from app.scheduler import Scheduler
from app.times import repeat_label
from app.web import build_app
from tests.conftest import ME, TZ, WIFE, Clock, FakeMessages, FakeTelegram, item, parsed, ts
from tests.test_web import NOW, tma


def make_bot(store, settings, *replies, now=NOW):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    return Bot(tg, store, Parser(SimpleNamespace(messages=messages), "m"), settings, clock=Clock(now)), tg, messages


def say(bot, text, user=ME):
    asyncio.run(bot.handle({"update_id": 1, "message": {"from": {"id": user}, "chat": {"id": user, "type": "private"}, "text": text}}))


def press(bot, data, user=ME, message_id=500):
    asyncio.run(bot.handle({"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": user}, "data": data, "message": {"message_id": message_id, "chat": {"id": user}},
    }}))


def test_moving_tidies_the_old_reminder_and_tells_the_assignee(store, settings):
    task = store.add(ME, WIFE, "забрать посылку", ts("2026-11-30 13:00"), NOW)
    store.sent(task.id, ts("2026-11-30 13:00"), 321, ts("2026-11-30 13:30"))
    bot, tg, _ = make_bot(store, settings)
    press(bot, f"at:{task.id}:{ts('2026-12-01 18:00')}")
    old = next(e for e in tg.edited if e["id"] == 321)
    assert old["chat_id"] == WIFE and old["text"].startswith("🕐 Перенесено на завтра в 18:00") and old["buttons"] == []
    assert tg.sent[-1]["chat_id"] == WIFE and "перенёс(ла) завтра в 18:00" in tg.sent[-1]["text"]


def test_a_done_copy_cannot_be_revived(store, settings):
    task = store.add(ME, ME, "мусор", ts("2026-11-30 10:00"), NOW, "weekly")
    asyncio.run(close_task(store, FakeTelegram(), settings, task, DONE, NOW, by=ME))
    [copy] = store.done_for(ME)
    assert copy.copy_of == task.id
    assert not store.reopen(copy.id, NOW, NOW + 1800)


def test_cleanup(store):
    store.db.execute("INSERT INTO sessions VALUES ('h', 1, 0, 10)")
    store.mark_digest(ME, "2026-01-01")
    store.mark_digest(ME, "review-2026-W01")
    store.mark_digest(ME, "2026-11-29")
    store.add_ai_usage(ME, "2026-01-01", 1, 1)
    store.cleanup(NOW, "2026-11-30")
    assert store.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    assert [r[0] for r in store.db.execute("SELECT day FROM digests")] == ["2026-11-29"]
    assert store.ai_requests(ME, "2026-01-01") == 0


def test_several_tasks_in_one_message(store, settings):
    bot, _tg, messages = make_bot(
        store, settings,
        parsed(True, "купить молоко", None, others=[
            item("позвонить маме", "2026-11-30T18:00"), item("отчёт", "2026-12-01T09:00"), item("  ", None),
        ]),
    )
    say(bot, "купить молоко, в 6 позвонить маме, завтра отчёт")
    assert sorted(t.text for t in store.open_for(ME)) == ["купить молоко", "отчёт", "позвонить маме"]
    assert next(t for t in store.open_for(ME) if t.text == "отчёт").due_at == ts("2026-12-01 09:00")
    assert len(messages.calls) == 1  # one AI request for all of them


def test_web_several_tasks(store, settings):
    messages = FakeMessages()
    messages.replies = [parsed(True, "молоко", None, others=[item("позвонить маме", "2026-11-30T18:00")])]
    app = build_app(store, Parser(SimpleNamespace(messages=messages), "m"), FakeTelegram(), settings, "b",
                    clock=Clock(NOW), dist=SimpleNamespace())

    async def scenario(client):
        data = await (await client.post("/api/tasks", json={"text": "молоко, в 6 позвонить маме"}, headers=tma(ME))).json()
        assert data["task"]["text"] == "молоко" and [t["text"] for t in data["more"]] == ["позвонить маме"]

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(go())


def test_yearly_and_every_n(store, settings):
    bot, tg, _ = make_bot(store, settings, parsed(True, "поменять фильтр", "2026-12-01T09:00", repeat="monthly", every=3))
    say(bot, "раз в 3 месяца менять фильтр")
    task = store.open_for(ME)[0]
    assert (task.repeat, task.repeat_every) == ("monthly", 3)
    assert "каждые 3 месяца" in tg.sent[-1]["text"]
    asyncio.run(close_task(store, FakeTelegram(), settings, task, DONE, ts("2026-12-01 10:00"), by=ME))
    assert store.get(task.id).due_at == ts("2027-03-01 09:00")
    assert "RRULE:FREQ=MONTHLY;INTERVAL=3" in feed(store.open_for(ME), TZ, "x", NOW)
    assert repeat_label("yearly") == "каждый год" and repeat_label("weekly", 2) == "каждые 2 недели"


def test_asker_hears_once_when_overdue(store, settings):
    task = store.add(ME, WIFE, "забрать посылку", ts("2026-11-30 10:00"), NOW)
    tg, clock = FakeTelegram(), Clock(ts("2026-11-30 12:59"))
    scheduler = Scheduler(store, tg, settings, clock=clock)
    asyncio.run(scheduler.tell_askers(clock.now))
    assert tg.sent == []
    clock.now = ts("2026-11-30 13:01")
    asyncio.run(scheduler.tell_askers(clock.now))
    asyncio.run(scheduler.tell_askers(clock.now))
    [told] = tg.sent
    assert told["chat_id"] == ME and "Лена ещё не отметил(а): забрать посылку" in told["text"]
    store.set_due(task.id, ts("2026-11-30 14:00"), NOW)  # moved: may be told again later
    assert store.get(task.id).asker_told == 0


def test_settings_in_the_bot(store, settings):
    bot, tg, _ = make_bot(store, settings)
    say(bot, "/settings")
    assert tg.sent[-1]["buttons"][0][0] == ("☀️ Утренняя сводка: выкл.", "st:0:digest")
    press(bot, "st:0:digest")
    assert store.user_settings(ME)["digest_hour"] == 7
    press(bot, "st:0:quiet")
    assert (store.user_settings(ME)["quiet_start"], store.user_settings(ME)["quiet_end"]) == (22, 7)
    press(bot, "st:0:channel")
    assert store.user_settings(ME)["channel"] == "telegram"
    assert "Утренняя сводка: 7:00" in tg.edited[-1]["buttons"][0][0][0]


def test_personal_digest_hour(store, settings):
    store.set_user_settings(ME, digest_hour=7)  # the server default is off in tests
    store.add(ME, ME, "позвонить", ts("2026-11-30 11:00"), NOW)
    store.add(WIFE, WIFE, "её", ts("2026-11-30 11:00"), NOW)
    tg = FakeTelegram()
    asyncio.run(Scheduler(store, tg, settings, clock=Clock(ts("2026-11-30 07:00"))).tick())
    assert [m["chat_id"] for m in tg.sent] == [ME]


def test_only_push_skips_telegram_but_falls_back(store, settings):
    from tests.test_shared_and_repeats import FakePush
    store.set_user_settings(ME, channel="push")
    a = store.add(ME, ME, "a", ts("2026-11-30 10:00"), NOW)
    tg = FakeTelegram()
    asyncio.run(Scheduler(store, tg, settings, push=FakePush(1), clock=Clock(ts("2026-11-30 10:00"))).tick())
    assert tg.sent == [] and store.get(a.id).nags == 1
    b = store.add(ME, ME, "b", ts("2026-11-30 10:00"), NOW)
    asyncio.run(Scheduler(store, tg, settings, push=FakePush(0), clock=Clock(ts("2026-11-30 10:00"))).tick())
    assert [m["text"] for m in tg.sent] == ["⏰ b"] and store.get(b.id).nags == 1


def test_settings_api(store, settings):
    app = build_app(store, Parser(SimpleNamespace(messages=FakeMessages()), "m"), FakeTelegram(), settings, "b",
                    clock=Clock(NOW), dist=SimpleNamespace())

    async def scenario(client):
        p = await (await client.get("/api/settings", headers=tma(ME))).json()
        assert p["channel"] == "both" and p["quiet_start"] == 23
        p = await (await client.patch("/api/settings", json={"digest_hour": 7, "channel": "push"}, headers=tma(ME))).json()
        assert (p["digest_hour"], p["channel"]) == (7, "push")
        assert (await client.patch("/api/settings", json={"quiet_end": 30}, headers=tma(ME))).status == 400
        assert (await client.patch("/api/settings", json={"channel": "sms"}, headers=tma(ME))).status == 400

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(go())
