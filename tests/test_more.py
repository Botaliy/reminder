"""Per-person update queues, the error journal, the evening wrap-up, streaks,
quick lists («перечни»), each person's own time zone and live updates."""

import asyncio
import logging
import sqlite3
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from app import views
from app.actions import close_task, streak_of
from app.bot import Bot
from app.db import DONE, Store
from app.errors import Journal
from app.live import MAX_STREAMS_PER_USER, Hub
from app.parse import Parser
from app.scheduler import Scheduler
from app.web import HUB, build_app
from tests.conftest import ME, STRANGER, TZ, WIFE, Clock, FakeMessages, FakeTelegram, item, parsed, ts
from tests.test_web import NOW, tma

TBILISI = "Asia/Tbilisi"  # three hours ahead of Berlin in winter


def make_bot(store, settings, *replies, now=NOW):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    bot = Bot(tg, store, Parser(SimpleNamespace(messages=messages), "m"), settings, clock=Clock(now))
    return bot, tg, messages


def message(text, user=ME, update_id=1):
    return {"update_id": update_id, "message": {"from": {"id": user}, "chat": {"id": user, "type": "private"}, "text": text}}


def say(bot, text, user=ME):
    asyncio.run(bot.handle(message(text, user)))


def press(bot, data, user=ME, message_id=500):
    asyncio.run(bot.handle({"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": user}, "data": data, "message": {"message_id": message_id, "chat": {"id": user}},
    }}))


def shop(store, user=ME):
    return next(lst for lst in store.lists_of(user) if lst["name"] == "Покупки")


def web(store, settings, scenario, *replies, tg=None):
    """Runs scenario(client, app) against the web app."""
    messages = FakeMessages()
    messages.replies = list(replies)
    app = build_app(store, Parser(SimpleNamespace(messages=messages), "m"), tg or FakeTelegram(), settings, "b",
                    clock=Clock(NOW), dist=SimpleNamespace())

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client, app)

    asyncio.run(go())


# --- 1. one person's slow update doesn't hold up another's ----------------------


def test_updates_queue_per_person(store, settings, caplog):
    bot, _, _ = make_bot(store, settings)
    gate, handled = asyncio.Event(), []

    async def handle(update):
        if update["update_id"] == 1:
            await gate.wait()  # a slow AI request
        if update["update_id"] == 3:
            raise RuntimeError("broken")
        handled.append(update["update_id"])

    bot.handle = handle

    async def go():
        for update_id, user in ((1, ME), (2, ME), (3, WIFE), (4, WIFE)):
            await bot.dispatch(message("x", user, update_id))
        await bot.queues[WIFE].join()
        assert handled == [4]  # hers went through, and the broken one didn't stop her worker
        gate.set()
        await bot.queues[ME].join()
        assert handled == [4, 1, 2]  # mine, in order
        await bot.dispatch(message("x", STRANGER, 5))  # a stranger: right away, no worker of their own
        assert handled == [4, 1, 2, 5] and STRANGER not in bot.queues
        for worker in bot.workers.values():
            worker.cancel()

    asyncio.run(go())
    assert "Update 3 failed" in caplog.text


# --- 2. the error journal ------------------------------------------------------


def test_journal_writes_errors_and_never_raises(store):
    logger = logging.getLogger("reminders.test")
    journal = Journal(store, clock=Clock(NOW))
    logger.addHandler(journal)
    try:
        logger.warning("not an error")
        try:
            raise ValueError("bad value")
        except ValueError:
            logger.exception("Tick failed")
        [row] = store.latest_errors(5)
        assert (row["at"], row["source"]) == (NOW, "reminders.test")
        assert row["summary"] == "Tick failed — ValueError: bad value"
        assert "Traceback" in row["detail"] and "bad value" in row["detail"]

        # A write that fails is dropped; one that logs an error itself doesn't loop.
        def broken(*args):
            logger.error("inside the journal")
            raise sqlite3.OperationalError("disk full")

        store.add_error = broken
        logger.error("again")
    finally:
        logger.removeHandler(journal)


def test_journal_is_cut_and_cleaned(store):
    store.add_error(NOW, "reminders.x", "s" * 1000, "d" * 10_000)
    [row] = store.latest_errors(1)
    assert (len(row["summary"]), len(row["detail"])) == (300, 4000)
    for i in range(250):
        store.add_error(NOW + i, "reminders.x", f"e{i}")
    store.cleanup(NOW, "2026-11-30")
    assert store.db.execute("SELECT COUNT(*) FROM errors").fetchone()[0] == 200
    assert store.latest_errors(1)[0]["summary"] == "e249"
    assert store.errors_since(NOW + 240) == 10


def test_an_api_crash_is_json_500_and_journaled(store, settings):
    journal = Journal(store, clock=Clock(NOW))
    logging.getLogger("reminders").addHandler(journal)

    def boom(user_id):
        raise RuntimeError("boom")

    store.open_for = boom

    async def scenario(client, app):
        response = await client.get("/api/tasks", headers=tma(ME))
        assert response.status == 500 and await response.json() == {"error": "Что-то сломалось"}
        response = await client.post("/api/tasks/999999/done", json={}, headers=tma(ME))
        assert response.status == 404 and (await response.json())["error"] == "Задача не найдена"  # HTTP errors pass through

    try:
        web(store, settings, scenario)
    finally:
        logging.getLogger("reminders").removeHandler(journal)
    [row] = store.latest_errors(5)
    assert row["source"] == "reminders.web" and row["summary"] == "API GET /api/tasks failed — RuntimeError: boom"


def test_errors_command_is_for_the_admin(store, settings):
    store.add_error(ts("2026-11-30 13:05"), "reminders.web", "API <b>GET</b> failed")
    bot, tg, _ = make_bot(store, settings)
    say(bot, "/errors")
    assert tg.sent[-1]["text"] == "🕐 сегодня в 13:05 · web — API &lt;b&gt;GET&lt;/b&gt; failed"
    say(bot, "/errors", user=WIFE)
    assert tg.sent[-1]["chat_id"] == WIFE and tg.sent[-1]["text"].startswith("Напиши, что и когда напомнить")
    store.db.execute("DELETE FROM errors")
    say(bot, "/errors")
    assert tg.sent[-1]["text"] == "Ошибок не было."


def test_admin_hears_about_errors_once_a_day(store, settings):
    tg, clock = FakeTelegram(), Clock(ts("2026-11-30 07:00"))
    scheduler = Scheduler(store, tg, settings, clock=clock)
    store.add_error(ts("2026-11-30 03:00"), "reminders.scheduler", "Tick failed")
    store.add_error(ts("2026-11-30 04:00"), "reminders.scheduler", "Tick failed")
    asyncio.run(scheduler.tick())
    assert tg.sent == []  # the admin's quiet hours

    clock.now = ts("2026-11-30 09:00")
    asyncio.run(scheduler.tick())
    assert [(m["chat_id"], m["text"]) for m in tg.sent] == [(ME, "⚠️ Ошибок за сутки: 2 — /errors")]

    store.add_error(ts("2026-11-30 12:00"), "reminders.bot", "Update failed")
    clock.now = ts("2026-11-30 12:01")
    asyncio.run(scheduler.tick())
    assert len(tg.sent) == 1  # once a day

    clock.now = ts("2026-12-01 09:00")
    asyncio.run(scheduler.tick())
    assert tg.sent[-1]["text"] == "⚠️ Ошибок за сутки: 1 — /errors"  # only what's new
    clock.now = ts("2026-12-02 09:00")
    asyncio.run(scheduler.tick())
    assert len(tg.sent) == 2  # nothing new, nothing said


def test_cleanup_drops_old_prefixed_marks(store):
    for day in ("evening-2026-01-01", "errors-2026-01-01", "evening-2026-11-29", "2026-11-29"):
        store.mark_digest(ME, day)
    store.cleanup(NOW, "2026-11-30")
    assert sorted(r[0] for r in store.db.execute("SELECT day FROM digests")) == ["2026-11-29", "evening-2026-11-29"]


# --- 3. the evening wrap-up ----------------------------------------------------


def evening_tasks(store):
    overdue = store.add(ME, ME, "позвонить в банк", ts("2026-11-30 10:00"), ts("2026-11-29 20:00"))
    planned = store.add(ME, ME, "разобрать почту", None, NOW)
    store.set_fields(planned.id, planned_on="2026-11-30")
    store.add(ME, ME, "таблетки", ts("2026-11-30 09:00"), NOW, repeat="daily")  # comes back by itself
    store.add(ME, ME, "молоко", None, NOW, list_id=shop(store)["id"])  # a quick list's item
    store.add(ME, ME, "попозже", ts("2026-11-30 22:00"), NOW)  # its time is still ahead
    store.add(ME, ME, "входящая", None, NOW)  # not planned for a day
    store.add(ME, WIFE, "её", ts("2026-11-30 10:00"), NOW)  # someone else's
    return overdue, planned


def evenings(tg):
    """The wrap-ups among what was sent (the reminders that came due go out too)."""
    return [m for m in tg.sent if m["text"].startswith("🌙")]


def test_evening_wrap_up_and_all_to_tomorrow(store, settings):
    settings.evening_hour, settings.web_url = 21, "https://app.example"
    overdue, planned = evening_tasks(store)
    tg, clock = FakeTelegram(), Clock(ts("2026-11-30 20:59"))
    scheduler = Scheduler(store, tg, settings, clock=clock)
    asyncio.run(scheduler.tick())
    assert evenings(tg) == []
    clock.now = ts("2026-11-30 21:00")
    asyncio.run(scheduler.tick())
    asyncio.run(scheduler.tick())
    wrap, hers = evenings(tg)
    assert (wrap["chat_id"], hers["chat_id"], hers["text"]) == (ME, WIFE, "🌙 На сегодня осталось 1:\n• её")
    assert wrap["text"] == "🌙 На сегодня осталось 2:\n• позвонить в банк\n• разобрать почту"
    assert wrap["buttons"] == [[("➡️ Всё на завтра", "ev:0:all")], [("📋 Открыть задачи", "webapp:https://app.example")]]

    bot, tg, _ = make_bot(store, settings, now=ts("2026-11-30 21:30"))
    press(bot, "ev:0:all")
    assert store.get(overdue.id).due_at == ts("2026-12-01 10:00")  # its own time, tomorrow
    assert store.get(planned.id).planned_on == "2026-12-01"
    assert tg.edited[-1]["text"] == "➡️ Перенёс на завтра: 2"
    press(bot, "ev:0:all")
    assert tg.edited[-1]["text"] == "Переносить уже нечего."


def test_evening_is_more_than_eight(store, settings):
    tasks = [store.add(ME, ME, f"дело {i}", ts("2026-11-30 10:00"), NOW) for i in range(10)]
    text, _ = views.evening(tasks)
    assert text.splitlines()[0] == "🌙 На сегодня осталось 10:" and text.endswith("• дело 7\n…и ещё 2")


def test_evening_setting_in_the_bot_and_api(store, settings):
    bot, tg, _ = make_bot(store, settings)
    say(bot, "/settings")
    assert ("🌆 Итог вечера: выкл.", "st:0:evening") in [b for row in tg.sent[-1]["buttons"] for b in row]
    assert "Часовой пояс: Europe/Berlin" in tg.sent[-1]["text"]
    press(bot, "st:0:evening")
    assert store.user_settings(ME)["evening_hour"] == 21

    async def scenario(client, app):
        got = await (await client.get("/api/settings", headers=tma(ME))).json()
        assert (got["evening_hour"], got["tz"]) == (21, "Europe/Berlin")
        response = await client.patch("/api/settings", json={"evening_hour": -1, "tz": "asia/tbilisi"}, headers=tma(ME))
        got = await response.json()
        assert (got["evening_hour"], got["tz"]) == (-1, TBILISI)
        response = await client.patch("/api/settings", json={"tz": "Mars/Base"}, headers=tma(ME))
        assert response.status == 400 and (await response.json())["error"] == "Нет такого часового пояса"
        assert (await client.patch("/api/settings", json={"evening_hour": 24}, headers=tma(ME))).status == 400

    web(store, settings, scenario)


# --- 4. streaks ------------------------------------------------------------------


def test_streak_of_a_repeating_task(store, settings):
    task = store.add(ME, ME, "зарядка", ts("2026-11-27 09:00"), ts("2026-11-26 20:00"), repeat="daily")
    tg = FakeTelegram()
    for day in ("27", "28", "29"):
        closed = asyncio.run(close_task(store, tg, settings, store.get(task.id), DONE, ts(f"2026-11-{day} 09:05"), by=ME))
    assert streak_of(store, store.get(task.id), TZ, NOW) == (3, 3)
    assert closed.view.splitlines()[1] == "🔁 Следующий раз завтра в 09:00 · 🔥 3 подряд"

    # The 30th is skipped: done on the 1st, its next time jumps past the 1st's.
    asyncio.run(close_task(store, tg, settings, store.get(task.id), DONE, ts("2026-12-01 10:00"), by=ME))
    assert streak_of(store, store.get(task.id), TZ, ts("2026-12-01 10:00")) == (0, 4)
    assert streak_of(store, store.add(ME, ME, "раз", None, NOW), TZ, NOW) == (0, 0)


def test_two_in_a_row_is_not_shown(store, settings):
    task = store.add(ME, ME, "зарядка", ts("2026-11-29 09:00"), ts("2026-11-28 20:00"), repeat="daily")
    asyncio.run(close_task(store, FakeTelegram(), settings, store.get(task.id), DONE, ts("2026-11-29 09:05"), by=ME))
    closed = asyncio.run(close_task(store, FakeTelegram(), settings, store.get(task.id), DONE, NOW, by=ME))
    assert "🔥" not in closed.view


def test_streak_in_the_api(store, settings):
    task = store.add(ME, ME, "зарядка", ts("2026-11-28 09:00"), ts("2026-11-27 20:00"), repeat="daily")
    for day in ("28", "29"):
        asyncio.run(close_task(store, FakeTelegram(), settings, store.get(task.id), DONE, ts(f"2026-11-{day} 09:05"), by=ME))
    once = store.add(ME, ME, "раз", None, NOW)

    async def scenario(client, app):
        tasks = (await (await client.get("/api/tasks", headers=tma(ME))).json())["tasks"]
        by_id = {t["id"]: t for t in tasks}
        assert (by_id[task.id]["streak"], by_id[task.id]["done_30d"]) == (2, 2)
        assert (by_id[once.id]["streak"], by_id[once.id]["done_30d"]) == (0, 0)
        done = (await (await client.get("/api/tasks?status=done", headers=tma(ME))).json())["tasks"]
        assert {t["streak"] for t in done} == {0}

    web(store, settings, scenario)


# --- 5. quick lists ----------------------------------------------------------------


def test_quick_lists_in_the_store(store):
    lists = {lst["name"]: lst for lst in store.lists_of(ME)}
    assert lists["Покупки"]["quick"] is True and lists["Дом"]["quick"] is False
    assert store.add_list(ME, "Аптека", NOW)["quick"] is False
    assert not store.set_list_quick(lists["Дом"]["id"], WIFE, True)  # only the owner
    assert store.set_list_quick(lists["Дом"]["id"], ME, True)
    assert store.quick_list_ids() == {lists["Покупки"]["id"], lists["Дом"]["id"]}


def test_the_migration_makes_old_shopping_lists_quick(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE lists (id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, name TEXT NOT NULL, created_at INTEGER NOT NULL)")
    db.executemany("INSERT INTO lists (owner_id, name, created_at) VALUES (?, ?, 0)", [(ME, "ПОКУПКИ"), (ME, "Работа")])
    db.execute("CREATE TABLE user_settings (user_id INTEGER PRIMARY KEY, quiet_start INTEGER)")
    db.commit()
    db.close()
    store = Store(path)
    assert {lst["name"]: lst["quick"] for lst in store.lists_of(ME)} == {"ПОКУПКИ": True, "Работа": False}
    store.set_user_settings(ME, tz=TBILISI, evening_hour=20)


def test_several_items_for_a_quick_list_are_one_answer(store, settings):
    store.share_list(shop(store)["id"], ME, WIFE)
    bot, tg, messages = make_bot(
        store, settings,
        parsed(True, "молоко", None, list="Покупки", others=[
            item("хлеб", None, list="Покупки"), item("сыр", None, list="Покупки"),
            item("позвонить маме", "2026-11-30T18:00"), item("подарок", "2026-12-04T09:00", list="Покупки"),
        ]),
    )
    say(bot, "купить молоко, хлеб и сыр, в 6 позвонить маме, до пятницы купить подарок")
    assert "Перечни (каждый пункт — отдельное дело без времени): Покупки." in messages.calls[0]["messages"][0]["content"]
    mine = [m["text"] for m in tg.sent if m["chat_id"] == ME]
    assert mine == [
        "⏰ Напомню сегодня в 18:00: позвонить маме",
        "⏰ Напомню пт, 4 дек в 09:00: подарок <i>· Покупки</i>",
        "🛒 Покупки: молоко, хлеб, сыр",
    ]
    assert bot.waiting == {}  # no "when?" for the items
    assert [m["text"] for m in tg.sent if m["chat_id"] == WIFE] == ["🗂 Я → «Покупки»: молоко, хлеб, сыр, подарок"]


def test_quick_items_are_not_the_inbox(store, settings):
    store.add(ME, ME, "молоко", None, NOW, list_id=shop(store)["id"])
    assert store.to_review(ME, NOW) == []
    assert views.digest(store.open_for(ME), TZ, NOW, NOW + 3600, "2026-11-30", quick=store.quick_list_ids()) is None
    bot, tg, _ = make_bot(store, settings)
    say(bot, "/list")
    assert "🛒 <b>Перечни</b>\n1. молоко" in tg.sent[-1]["text"] and "Входящие" not in tg.sent[-1]["text"]
    say(bot, "/lists")
    assert "• 🛒 Покупки — 1" in tg.sent[-1]["text"]


def test_quick_and_items_in_the_api(store, settings):
    mine = shop(store)
    store.share_list(mine["id"], ME, WIFE)
    home = next(lst for lst in store.lists_of(ME) if lst["name"] == "Дом")
    hers = shop(store, WIFE)
    tg = FakeTelegram()

    async def scenario(client, app):
        response = await client.post(f"/api/lists/{home['id']}/quick", json={"on": True}, headers=tma(ME))
        assert next(x for x in (await response.json())["lists"] if x["id"] == home["id"])["quick"] is True
        response = await client.post(f"/api/lists/{mine['id']}/quick", json={"on": False}, headers=tma(WIFE))
        assert response.status == 403 and (await response.json())["error"] == "Менять список может только тот, кто его создал"
        response = await client.post(f"/api/lists/{hers['id']}/quick", json={"on": True}, headers=tma(ME))
        assert response.status == 404 and (await response.json())["error"] == "Нет такого списка"
        assert (await client.post(f"/api/lists/{home['id']}/quick", json={}, headers=tma(ME))).status == 400

        url = f"/api/lists/{mine['id']}/items"
        response = await client.post(url, json={"texts": ["молоко", "  свежий   хлеб ", " "]}, headers=tma(WIFE))
        assert response.status == 201
        tasks = (await response.json())["tasks"]
        assert [(t["text"], t["due_at"], t["list_id"], t["assignee_id"]) for t in tasks] == [
            ("молоко", None, mine["id"], WIFE), ("свежий хлеб", None, mine["id"], WIFE),
        ]
        for bad in ({"texts": []}, {"texts": "молоко"}, {"texts": [" "]}, {"texts": [1]}, {"texts": ["x"] * 31}):
            response = await client.post(url, json=bad, headers=tma(ME))
            assert response.status == 400 and (await response.json())["error"] == "Пустой список"
        assert (await client.post(f"/api/lists/{hers['id']}/items", json={"texts": ["x"]}, headers=tma(ME))).status == 404

    web(store, settings, scenario, tg=tg)
    assert [(m["chat_id"], m["text"]) for m in tg.sent] == [(ME, "🗂 Лена → «Покупки»: молоко, свежий хлеб")]


# --- 6. each person's own time zone -------------------------------------------------


def test_tz_command(store, settings):
    bot, tg, _ = make_bot(store, settings)
    say(bot, "/tz")
    assert "Europe/Berlin" in tg.sent[-1]["text"] and "у тебя сейчас 14:00" in tg.sent[-1]["text"]
    say(bot, "/tz asia/tbilisi")
    assert store.user_settings(ME)["tz"] == TBILISI
    assert tg.sent[-1]["text"] == "🌍 Часовой пояс: Asia/Tbilisi, у тебя сейчас 17:00."
    say(bot, "/tz Mars/Base")
    assert tg.sent[-1]["text"] == "Не знаю такого пояса. Например: /tz Europe/Berlin"
    assert store.user_settings(ME)["tz"] == TBILISI
    say(bot, "/help")
    assert "/tz" in tg.sent[-1]["text"]


def test_a_message_is_read_in_the_writers_zone(store, settings):
    store.set_user_settings(ME, tz=TBILISI)
    bot, tg, messages = make_bot(store, settings, parsed(True, "позвонить", "2026-11-30T19:00"))
    say(bot, "в 19 позвонить")
    assert "Сейчас 2026-11-30 17:00, понедельник." in messages.calls[0]["messages"][0]["content"]
    [task] = store.open_for(ME)
    assert task.due_at == ts("2026-11-30 16:00")  # 19:00 in Tbilisi
    assert tg.sent[-1]["text"].startswith("⏰ Напомню сегодня в 19:00")
    assert store.ai_requests(ME, "2026-11-30") == 1


def test_reminders_and_quiet_hours_in_the_recipients_zone(store, settings):
    store.set_user_settings(WIFE, tz=TBILISI)
    task = store.add(ME, WIFE, "созвон", ts("2026-11-30 15:00"), ts("2026-11-30 12:00"), remind_before=60)
    tg = FakeTelegram()
    scheduler = Scheduler(store, tg, settings, clock=Clock(ts("2026-11-30 14:00")))
    asyncio.run(scheduler.tick())
    assert tg.sent[-1]["chat_id"] == WIFE and tg.sent[-1]["text"].startswith("⏰ Сегодня в 18:00: созвон")
    # 21:00 in Berlin is midnight in Tbilisi: her next nag waits for 8:00 there (5:00 in Berlin).
    assert scheduler.next_nag(ts("2026-11-30 21:00"), 1, scheduler.prefs(WIFE)) == ts("2026-12-01 05:00")
    assert store.get(task.id).nags == 0  # the early one doesn't count


def test_digest_and_evening_at_the_persons_own_hour(store, settings):
    settings.evening_hour = 21
    store.set_user_settings(ME, tz=TBILISI)
    store.add(ME, ME, "позвонить в банк", ts("2026-11-30 10:00"), NOW)
    tg, clock = FakeTelegram(), Clock(ts("2026-11-30 17:59"))
    scheduler = Scheduler(store, tg, settings, clock=clock)
    asyncio.run(scheduler.tick())
    assert evenings(tg) == []
    clock.now = ts("2026-11-30 18:00")  # 21:00 in Tbilisi
    asyncio.run(scheduler.tick())
    assert evenings(tg)[0]["text"].startswith("🌙 На сегодня осталось 1:")
    assert store.digest_sent(ME, "evening-2026-11-30")


def test_the_calendar_and_done_today_in_the_owners_zone(store, settings):
    store.set_user_settings(ME, tz=TBILISI)
    token = store.calendar_token(ME)
    late = store.add(ME, ME, "вчера по-берлински", None, NOW)
    store.finish(late.id, DONE, ts("2026-11-29 22:30"), by=ME)  # already the 30th in Tbilisi

    async def scenario(client, app):
        assert "X-WR-TIMEZONE:Asia/Tbilisi" in await (await client.get(f"/cal/{token}.ics")).text()
        assert (await (await client.get("/api/tasks", headers=tma(ME))).json())["done_today"] == 1

    web(store, settings, scenario)


# --- 7. live updates -----------------------------------------------------------------


def test_live_updates_stream(store, settings):
    async def scenario(client, app):
        assert (await client.get("/api/events")).status == 401
        response = await client.get("/api/events", headers=tma(ME))
        assert response.status == 200
        assert response.headers["Content-Type"].startswith("text/event-stream")
        assert (response.headers["Cache-Control"], response.headers["X-Accel-Buffering"]) == ("no-store", "no")
        assert await response.content.readuntil(b"\n\n") == b": ok\n\n"

        hub = app[HUB]
        hub.poll()
        store.add(ME, ME, "молоко", None, NOW)
        store.add(ME, ME, "хлеб", None, NOW)
        hub.poll()
        assert await asyncio.wait_for(response.content.readuntil(b"\n\n"), 2) == b"event: changed\ndata: {}\n\n"
        assert len(hub.streams) == 1
        hub.close_all()  # the server stops: the stream ends cleanly
        assert await asyncio.wait_for(response.content.read(), 2) == b""

    web(store, settings, scenario)


def test_a_stream_ends_when_the_page_goes_away(store, settings):
    async def scenario(client, app):
        response = await client.get("/api/events", headers=tma(ME))
        assert await response.content.readuntil(b"\n\n") == b": ok\n\n"
        response.close()
        await asyncio.sleep(0.05)
        store.add(ME, ME, "молоко", None, NOW)
        app[HUB].poll()
        for _ in range(50):
            if not app[HUB].streams:
                break
            await asyncio.sleep(0.02)
        assert app[HUB].streams == []

    web(store, settings, scenario)


def test_the_hub_coalesces_and_caps(store):
    hub = Hub(store)
    streams = [hub.open(ME) for _ in range(MAX_STREAMS_PER_USER + 1)]
    hers = hub.open(WIFE)
    assert streams[0].closed and not streams[1].closed  # the oldest one went
    assert len(hub.streams) == MAX_STREAMS_PER_USER + 1
    assert not hub.poll()
    store.add(ME, ME, "x", None, NOW)
    store.add(ME, ME, "y", None, NOW)
    assert hub.poll() and not hub.poll()
    assert hers.wake.is_set() and streams[-1].wake.is_set()
    hub.close_all()
    assert hub.streams == [] and hers.closed
