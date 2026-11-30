"""The calendar feed for Apple and Google Calendar."""

import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from app.bot import Bot
from app.calendar import escape, feed, fold
from app.parse import Parser
from app.web import build_app
from tests.conftest import ME, TZ, WIFE, Clock, FakeMessages, FakeTelegram, ts
from tests.test_web import NOW, tma


def test_escape_and_fold():
    assert escape("a, b; c\\d\nновая") == "a\\, b\\; c\\\\d\\nновая"
    long = "SUMMARY:" + "ж" * 60  # 2 bytes each: past 75 octets
    folded = fold(long)
    assert all(len(part.encode()) <= 75 for part in folded.split("\r\n"))
    assert folded.replace("\r\n ", "") == long


def test_feed(store):
    timed = store.add(ME, ME, "позвонить, срочно", ts("2026-12-01 10:00"), NOW, important=True)
    weekly = store.add(ME, ME, "мусор", ts("2026-12-07 09:00"), NOW, "weekly")
    planned = store.add(ME, ME, "разобрать шкаф", None, NOW)
    store.set_fields(planned.id, planned_on="2026-12-02", notes="верхние полки", checklist='[{"text": "книги", "done": true}]')
    store.add(ME, ME, "без времени", None, NOW)  # not in a calendar
    text = feed(store.open_for(ME), TZ, "todo.example", NOW, "https://todo.example/")
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    assert text.count("BEGIN:VEVENT") == 3
    assert f"UID:task-{timed.id}@todo.example" in text
    assert "SUMMARY:⭐ позвонить\\, срочно" in text and "DTSTART:20261201T090000Z" in text
    assert "RRULE:FREQ=WEEKLY" in text and f"UID:task-{weekly.id}@" in text
    assert "DTSTART;VALUE=DATE:20261202" in text and "DTEND;VALUE=DATE:20261203" in text
    assert "DESCRIPTION:верхние полки\\n☑ книги" in text


def test_feed_endpoint_and_new_link(store, settings):
    store.add(ME, ME, "позвонить", ts("2026-12-01 10:00"), NOW)
    app = build_app(store, Parser(SimpleNamespace(messages=FakeMessages()), "m"), FakeTelegram(), settings, "b",
                    clock=Clock(NOW), dist=SimpleNamespace())

    async def scenario(client):
        links = await (await client.get("/api/calendar", headers=tma(ME))).json()
        assert links["webcal"].startswith("webcal://") and links["url"].endswith(".ics")
        path = "/" + links["url"].split("/", 3)[3]
        response = await client.get(path)
        assert response.status == 200 and response.content_type == "text/calendar"
        assert "позвонить" in await response.text()

        assert (await client.get("/cal/nope.ics")).status == 404
        fresh = await (await client.post("/api/calendar/new", json={}, headers=tma(ME))).json()
        assert fresh["url"] != links["url"]
        assert (await client.get(path)).status == 404  # the old link is dead

        # Hers is hers.
        hers = await (await client.get("/api/calendar", headers=tma(WIFE))).json()
        assert "позвонить" not in await (await client.get("/" + hers["url"].split("/", 3)[3])).text()

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(go())


def test_calendar_command(store, settings):
    settings.web_url = "https://todo.example/"
    tg = FakeTelegram()
    bot = Bot(tg, store, Parser(SimpleNamespace(messages=FakeMessages()), "m"), settings, clock=Clock(NOW))
    asyncio.run(bot.handle({"update_id": 1, "message": {"from": {"id": ME}, "chat": {"id": ME, "type": "private"}, "text": "/calendar"}}))
    token = store.calendar_token(ME)
    assert f"https://todo.example/cal/{token}.ics" in tg.sent[-1]["text"]
