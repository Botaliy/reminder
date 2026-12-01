"""Undo in the bot, nags that slow down, the login limit, the CSP header."""

import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from app.bot import Bot
from app.db import OPEN
from app.parse import Parser
from app.scheduler import Scheduler
from app.web import build_app
from tests.conftest import ME, Clock, FakeMessages, FakeTelegram, ts

NOW = ts("2026-11-30 14:00")


def press(bot, data, message_id=500):
    asyncio.run(bot.handle({"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": ME}, "data": data, "message": {"message_id": message_id, "chat": {"id": ME}},
    }}))


def test_undo_in_the_bot(store, settings):
    task = store.add(ME, ME, "позвонить", ts("2026-11-30 10:00"), NOW)
    tg = FakeTelegram()
    bot = Bot(tg, store, Parser(SimpleNamespace(messages=FakeMessages()), "m"), settings, clock=Clock(NOW))
    press(bot, f"done:{task.id}")
    assert tg.edited[-1]["buttons"] == [[("↩️ Вернуть", f"undo:{task.id}")]]
    press(bot, f"undo:{task.id}")
    fresh = store.get(task.id)
    assert fresh.status == OPEN and fresh.next_at == NOW + 1800
    assert tg.answers[-1] == "Вернул"


def test_undo_for_a_repeating_task(store, settings):
    task = store.add(ME, ME, "мусор", ts("2026-11-30 10:00"), NOW, "weekly")
    tg = FakeTelegram()
    bot = Bot(tg, store, Parser(SimpleNamespace(messages=FakeMessages()), "m"), settings, clock=Clock(NOW))
    press(bot, f"done:{task.id}")
    [copy] = store.done_for(ME)
    assert tg.edited[-1]["buttons"] == [[("↩️ Вернуть", f"undo:{copy.id}")]]
    assert store.get(task.id).due_at == ts("2026-12-07 10:00")
    press(bot, f"undo:{copy.id}")
    fresh = store.get(task.id)
    # Back to the missed time, reminding again in half an hour; the copy is gone.
    assert (fresh.due_at, fresh.next_at, fresh.status) == (ts("2026-11-30 10:00"), NOW + 1800, OPEN)
    assert store.done_for(ME) == [] and tg.answers[-1] == "Вернул"
    assert tg.edited[-1]["text"].startswith("⏰ Напомню сегодня в 10:00: мусор")


def test_nags_slow_down_to_daily(store, settings):
    task = store.add(ME, ME, "оплатить", ts("2026-11-30 10:00"), NOW)
    tg, clock = FakeTelegram(), Clock(ts("2026-11-30 10:00"))
    scheduler = Scheduler(store, tg, settings, clock=clock)
    gaps = []
    for _ in range(7):
        asyncio.run(scheduler.tick())
        fresh = store.get(task.id)
        gaps.append((fresh.next_at - clock.now) // 60)
        clock.now = fresh.next_at
    # 30 min, 2 h, then 4 h; from the 6th reminder on, once a day (night shifts aside)
    assert gaps[:3] == [30, 120, 240]
    assert gaps[5] >= 24 * 60 - 1 and gaps[6] >= 24 * 60 - 1
    assert "ещё актуально?" in tg.sent[-1]["text"]


def run_web(store, settings, scenario):
    app = build_app(store, Parser(SimpleNamespace(messages=FakeMessages()), "m"), FakeTelegram(), settings, "b",
                    clock=Clock(NOW), dist=SimpleNamespace())

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(go())


def test_login_limit_per_address(store, settings):
    async def scenario(client):
        for _ in range(10):
            assert (await client.post("/api/login", json={}, headers={"X-Real-IP": "1.2.3.4"})).status == 200
        assert (await client.post("/api/login", json={}, headers={"X-Real-IP": "1.2.3.4"})).status == 429
        assert (await client.post("/api/login", json={}, headers={"X-Real-IP": "5.6.7.8"})).status == 200

    run_web(store, settings, scenario)


def test_csp_header(store, settings):
    async def scenario(client):
        csp = (await client.get("/health")).headers["Content-Security-Policy"]
        assert "script-src 'self' https://telegram.org" in csp and "frame-ancestors" in csp

    run_web(store, settings, scenario)
