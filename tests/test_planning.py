"""My day, the star, notes and checklists, search, and the morning digest with buttons."""

import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from app import views
from app.actions import close_task
from app.bot import Bot
from app.db import DONE
from app.parse import Parser
from app.scheduler import Scheduler
from app.web import build_app
from tests.conftest import ME, TZ, Clock, FakeMessages, FakeTelegram, parsed, ts
from tests.test_web import NOW, tma


def run_web(store, settings, scenario):
    parser = Parser(SimpleNamespace(messages=FakeMessages()), "m")
    app = build_app(store, parser, FakeTelegram(), settings, "b", clock=Clock(NOW), dist=SimpleNamespace())

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(go())


def test_star_from_the_phrase(store, settings):
    messages = FakeMessages()
    messages.replies = [parsed(True, "оплатить налог", "2026-12-01T10:00", important=True)]
    bot = Bot(FakeTelegram(), store, Parser(SimpleNamespace(messages=messages), "m"), settings, clock=Clock(NOW))
    asyncio.run(bot.handle({"update_id": 1, "message": {
        "from": {"id": ME}, "chat": {"id": ME, "type": "private"}, "text": "срочно завтра в 10 оплатить налог",
    }}))
    assert store.open_for(ME)[0].important == 1


def test_web_fields(store, settings):
    task = store.add(ME, ME, "собраться в отпуск", None, NOW)

    async def scenario(client):
        body = {
            "important": True, "planned_on": "2026-11-30", "notes": "  паспорта в ящике ",
            "checklist": [{"text": "  паспорт ", "done": True}, {"text": "зарядки"}, {"text": "   "}],
        }
        saved = (await (await client.patch(f"/api/tasks/{task.id}", json=body, headers=tma(ME))).json())["task"]
        assert saved["important"] and saved["planned_on"] == "2026-11-30"
        assert saved["notes"] == "паспорта в ящике"
        assert saved["checklist"] == [{"text": "паспорт", "done": True}, {"text": "зарядки", "done": False}]

        for bad in ({"planned_on": "2030-01-01"}, {"planned_on": "завтра"}, {"important": "yes"},
                    {"checklist": [{"text": 1}]}, {"checklist": "x"}, {"notes": "x" * 5000}):
            assert (await client.patch(f"/api/tasks/{task.id}", json=bad, headers=tma(ME))).status == 400, bad

        found = (await (await client.get("/api/tasks?q=ПАСПОРТ", headers=tma(ME))).json())["tasks"]
        assert [t["id"] for t in found] == [task.id]

    run_web(store, settings, scenario)


def test_repeat_unticks_the_checklist(store, settings):
    task = store.add(ME, ME, "уборка", ts("2026-11-30 10:00"), NOW, "weekly")
    store.set_fields(task.id, checklist='[{"text": "пылесос", "done": true}]')
    asyncio.run(close_task(store, FakeTelegram(), settings, store.get(task.id), DONE, NOW, by=ME))
    assert store.get(task.id).items() == [{"text": "пылесос", "done": False}]
    [history] = store.done_for(ME)
    assert history.items() == [{"text": "пылесос", "done": True}]


def test_search_finds_done_too(store):
    open_task = store.add(ME, ME, "Купить сок", None, NOW)
    done_task = store.add(ME, ME, "купить хлеб", None, NOW)
    store.finish(done_task.id, DONE, NOW)
    gone = store.add(ME, ME, "купить зря", None, NOW)
    store.finish(gone.id, "cancelled", NOW)
    assert [t.id for t in store.search(ME, "купить")] == [open_task.id, done_task.id]


def test_reminder_shows_star_and_progress(store):
    task = store.add(ME, ME, "уборка", NOW, NOW, important=True)
    store.set_fields(task.id, checklist='[{"text": "a", "done": true}, {"text": "b", "done": false}]')
    text, _ = views.reminder(store.get(task.id), {ME: "Я"}, TZ, NOW)
    assert text.startswith("⏰ ⭐ уборка <i>☑ 1/2</i>")


def test_digest_with_my_day_and_buttons(store, settings):
    settings.digest_hour = 9
    settings.web_url = "https://todo.example/"
    store.add(ME, ME, "позвонить", ts("2026-11-30 11:00"), NOW)
    planned = store.add(ME, ME, "разобрать шкаф", None, NOW, important=True)
    store.set_fields(planned.id, planned_on="2026-11-30")
    store.add(ME, ME, "входящая", None, NOW)
    tg = FakeTelegram()
    asyncio.run(Scheduler(store, tg, settings, clock=Clock(ts("2026-11-30 09:00"))).tick())
    [digest] = tg.sent
    assert "⭐ разобрать шкаф" in digest["text"] and "позвонить" in digest["text"]
    assert "Во входящих: 1" in digest["text"]
    assert digest["buttons"] == [
        [("🗂 Разобрать входящие", "rv:0:start")],
        [("📋 Открыть задачи", "webapp:https://todo.example/")],
    ]


def test_webapp_button_markup():
    from app.telegram import keyboard
    assert keyboard([[("Open", "webapp:https://x/")]]) == {"inline_keyboard": [[{"text": "Open", "web_app": {"url": "https://x/"}}]]}


def test_digest_skips_when_nothing(store, settings):
    assert views.digest([], TZ, NOW, NOW + 3600, "2026-11-30") is None
