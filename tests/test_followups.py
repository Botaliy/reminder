"""Undo of "done" on a repeating task, "Завтра" that really moves a task,
reminders ahead of time, weekly on several days, more of "Сделано", and the
asker hearing again about each time of a repeating task."""

import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from app import views
from app.actions import close_task
from app.bot import Bot
from app.calendar import feed
from app.db import DONE, OPEN, first_at
from app.parse import Parser
from app.scheduler import Scheduler
from app.times import before_label, mask_of, next_occurrence, repeat_label
from app.web import build_app
from tests.conftest import ME, TZ, WIFE, Clock, FakeMessages, FakeTelegram, parsed, ts
from tests.test_web import NOW, tma


def make_bot(store, settings, *replies, now=NOW):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    return Bot(tg, store, Parser(SimpleNamespace(messages=messages), "m"), settings, clock=Clock(now)), tg


def say(bot, text):
    asyncio.run(bot.handle({"update_id": 1, "message": {"from": {"id": ME}, "chat": {"id": ME, "type": "private"}, "text": text}}))


def press(bot, data, message_id=500):
    asyncio.run(bot.handle({"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": ME}, "data": data, "message": {"message_id": message_id, "chat": {"id": ME}},
    }}))


def run_web(store, settings, scenario, *replies):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    app = build_app(store, Parser(SimpleNamespace(messages=messages), "m"), tg, settings, "b",
                    clock=Clock(NOW), dist=SimpleNamespace())

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client, tg)

    asyncio.run(go())


def done(store, settings, task, at=NOW):
    return asyncio.run(close_task(store, FakeTelegram(), settings, store.get(task.id), DONE, at, by=ME))


# --- the asker, every time of a repeat ------------------------------------------


def test_asker_hears_about_each_time_of_a_repeating_task(store, settings):
    task = store.add(ME, WIFE, "полить цветы", ts("2026-11-30 10:00"), NOW, "daily")
    store.mark_asker_told(task.id)
    done(store, settings, task)
    assert store.get(task.id).asker_told == 0


def test_weekdays_always_step_by_one(store):
    task = store.add(ME, ME, "зарядка", ts("2026-12-01 08:00"), NOW, "weekdays", every=3)
    assert store.get(task.id).repeat_every == 1
    store.set_repeat(task.id, "weekly", 2)
    assert store.get(task.id).repeat_every == 2
    store.set_repeat(task.id, "weekdays", 2)
    assert store.get(task.id).repeat_every == 1


# --- undo on a repeating task ---------------------------------------------------


def test_undo_of_a_repeating_task(store, settings):
    task = store.add(ME, ME, "уборка", ts("2026-11-30 18:00"), NOW, "weekly", remind_before=60)
    store.set_fields(task.id, checklist='[{"text": "пылесос", "done": true}]')
    closed = done(store, settings, task)
    copy = store.get(closed.undo_id)
    assert copy.copy_of == task.id and store.get(task.id).due_at == ts("2026-12-07 18:00")
    assert store.undo_advance(copy.id, NOW, NOW + 1800) == task.id
    fresh = store.get(task.id)
    # Its time is still ahead: the reminder an hour before it is back.
    assert (fresh.due_at, fresh.next_at, fresh.nags) == (ts("2026-11-30 18:00"), ts("2026-11-30 17:00"), 0)
    assert fresh.items() == [{"text": "пылесос", "done": True}]
    assert store.get(copy.id) is None
    assert store.undo_advance(copy.id, NOW, NOW + 1800) is None


def test_only_the_latest_done_time_can_be_undone(store, settings):
    task = store.add(ME, ME, "мусор", ts("2026-11-30 10:00"), NOW, "daily")
    first = done(store, settings, task).undo_id
    second = done(store, settings, task, at=ts("2026-12-01 11:00")).undo_id
    assert store.undo_advance(first, NOW, NOW + 1800) is None
    assert store.undo_advance(second, NOW, NOW + 1800) == task.id
    # Deleted meanwhile: nothing to go back to.
    third = done(store, settings, task, at=ts("2026-12-01 11:00")).undo_id
    store.finish(task.id, "cancelled", NOW)
    assert store.undo_advance(third, NOW, NOW + 1800) is None


def test_web_undo_of_a_repeating_task(store, settings):
    task = store.add(ME, ME, "мусор", ts("2026-11-30 10:00"), NOW, "daily")
    once = store.add(ME, ME, "раз", None, NOW)

    async def scenario(client, tg):
        data = await (await client.post(f"/api/tasks/{task.id}/done", json={}, headers=tma(ME))).json()
        copy_id = data["undo_id"]
        assert copy_id != task.id and data["task"]["due_at"] == ts("2026-12-01 10:00")
        assert (await (await client.post(f"/api/tasks/{once.id}/done", json={}, headers=tma(ME))).json())["undo_id"] == once.id

        back = await (await client.post(f"/api/tasks/{copy_id}/reopen", json={}, headers=tma(ME))).json()
        assert back["task"]["id"] == task.id and back["task"]["due_at"] == ts("2026-11-30 10:00")
        assert back["task"]["next_at"] == NOW + 1800

        older = (await (await client.post(f"/api/tasks/{task.id}/done", json={}, headers=tma(ME))).json())["undo_id"]
        await client.post(f"/api/tasks/{task.id}/done", json={}, headers=tma(ME))
        response = await client.post(f"/api/tasks/{older}/reopen", json={}, headers=tma(ME))
        assert response.status == 409 and (await response.json())["error"] == "Эту отметку уже не вернуть"

    run_web(store, settings, scenario)


# --- "Завтра" -------------------------------------------------------------------


def test_tomorrow_moves_a_one_off_task(store, settings):
    task = store.add(ME, WIFE, "забрать посылку", ts("2026-11-30 10:00"), NOW)
    store.mark_asker_told(task.id)
    bot, tg = make_bot(store, settings)
    asyncio.run(bot.handle({"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": WIFE}, "data": f"tmr:{task.id}", "message": {"message_id": 500, "chat": {"id": WIFE}},
    }}))
    fresh = store.get(task.id)
    assert (fresh.due_at, fresh.next_at, fresh.asker_told) == (ts("2026-12-01 14:00"), ts("2026-12-01 14:00"), 0)
    assert tg.edited[-1]["text"] == "🕐 Перенесено на завтра в 14:00: забрать посылку"


def test_tomorrow_only_snoozes_a_repeating_task(store, settings):
    task = store.add(ME, ME, "таблетка", ts("2026-11-30 10:00"), NOW, "daily")
    bot, tg = make_bot(store, settings)
    press(bot, f"tmr:{task.id}")
    fresh = store.get(task.id)
    assert (fresh.due_at, fresh.next_at) == (ts("2026-11-30 10:00"), ts("2026-12-01 14:00"))
    assert tg.edited[-1]["text"].startswith("💤 Напомню завтра в 14:00")


def test_web_snooze_and_tomorrow(store, settings):
    task = store.add(ME, ME, "позвонить", ts("2026-11-30 10:00"), NOW)
    store.sent(task.id, ts("2026-11-30 10:00"), 321, ts("2026-11-30 10:30"))

    async def scenario(client, tg):
        saved = (await (await client.post(f"/api/tasks/{task.id}/snooze", json={"minutes": 15}, headers=tma(ME))).json())["task"]
        assert saved["next_at"] == NOW + 900 and saved["due_at"] == ts("2026-11-30 10:00")
        assert tg.edited[-1]["id"] == 321 and tg.edited[-1]["text"].startswith("💤 Напомню сегодня в 14:15")
        saved = (await (await client.post(f"/api/tasks/{task.id}/snooze", json={"tomorrow": True}, headers=tma(ME))).json())["task"]
        assert saved["due_at"] == ts("2026-12-01 14:00")
        assert (await client.post(f"/api/tasks/{task.id}/snooze", json={"minutes": 0}, headers=tma(ME))).status == 400
        await client.post(f"/api/tasks/{task.id}/done", json={}, headers=tma(ME))
        response = await client.post(f"/api/tasks/{task.id}/snooze", json={"minutes": 15}, headers=tma(ME))
        assert response.status == 409

    run_web(store, settings, scenario)


# --- reminders ahead of time ----------------------------------------------------


def test_first_at_and_labels():
    assert first_at(None, 60, NOW) is None
    assert first_at(NOW + 7200, 60, NOW) == NOW + 3600
    assert first_at(NOW + 1800, 60, NOW) == NOW + 1800  # too late for the early one
    assert first_at(NOW + 7200, 0, NOW) == NOW + 7200
    assert [before_label(m) for m in (10, 60, 90, 1440, 2880, 1500)] == [
        "за 10 мин", "за 1 ч", "за 1 ч 30 мин", "за 1 д", "за 2 д", "за 25 ч",
    ]


def test_early_reminder_then_the_usual_one(store, settings):
    bot, tg = make_bot(store, settings, parsed(True, "встреча", "2026-11-30T16:00", remind_before=60))
    say(bot, "встреча в 16, напомни за час")
    [task] = store.open_for(ME)
    assert (task.due_at, task.next_at, task.remind_before) == (ts("2026-11-30 16:00"), ts("2026-11-30 15:00"), 60)
    assert tg.sent[-1]["text"] == "⏰ Сегодня в 16:00: встреча <i>· напомню за 1 ч</i>"

    scheduler = Scheduler(store, tg, settings, clock=Clock(ts("2026-11-30 15:00")))
    asyncio.run(scheduler.tick())
    assert tg.sent[-1]["text"] == "⏰ Сегодня в 16:00: встреча"
    fresh = store.get(task.id)
    assert (fresh.nags, fresh.next_at) == (0, ts("2026-11-30 16:00"))

    scheduler.clock = Clock(ts("2026-11-30 16:00"))
    asyncio.run(scheduler.tick())
    assert tg.sent[-1]["text"] == "⏰ встреча"
    assert store.get(task.id).nags == 1 and tg.deleted[-1] == tg.sent[-2]["id"]


def test_early_push(store):
    task = store.add(ME, ME, "встреча", ts("2026-11-30 16:00"), NOW, remind_before=60)
    assert views.push_payload(task, {}, TZ, ts("2026-11-30 15:00"))["body"] == "Сегодня в 16:00"
    assert views.push_payload(task, {}, TZ, ts("2026-11-30 16:00"))["body"] == "Напоминание"


def test_remind_before_is_kept_for_the_next_time(store, settings):
    task = store.add(ME, ME, "тренировка", ts("2026-11-30 19:00"), NOW, "daily", remind_before=30)
    done(store, settings, task)
    assert store.get(task.id).next_at == ts("2026-12-01 18:30")


def test_set_remind_before(store):
    task = store.add(ME, ME, "встреча", ts("2026-12-01 10:00"), NOW)
    assert store.set_remind_before(task.id, 1440, NOW)
    # A day ahead has already passed: at the time itself.
    assert (store.get(task.id).remind_before, store.get(task.id).next_at) == (1440, ts("2026-12-01 10:00"))
    store.set_remind_before(task.id, 15, NOW)
    assert store.get(task.id).next_at == ts("2026-12-01 09:45")
    # Already nagging: the next reminder stays where it is.
    late = store.add(ME, ME, "звонок", ts("2026-11-30 13:00"), NOW)
    store.sent(late.id, ts("2026-11-30 13:00"), 1, ts("2026-11-30 14:30"))
    store.set_remind_before(late.id, 60, NOW)
    assert (store.get(late.id).next_at, store.get(late.id).remind_before) == (ts("2026-11-30 14:30"), 60)
    # No time: nothing to remind ahead of.
    inbox = store.add(ME, ME, "x", None, NOW)
    store.set_remind_before(inbox.id, 60, NOW)
    assert store.get(inbox.id).remind_before == 0


def test_parse_clamps_remind_before(store, settings):
    bot, _ = make_bot(
        store, settings,
        parsed(True, "отпуск", "2026-12-20T09:00", remind_before=99999),
        parsed(True, "купить хлеб", None, remind_before=60),
    )
    say(bot, "отпуск 20 декабря, напомни за месяц")
    say(bot, "купить хлеб, напомни за час")
    tasks = {t.text: t for t in store.open_for(ME)}
    assert tasks["отпуск"].remind_before == 7 * 24 * 60 and tasks["купить хлеб"].remind_before == 0


def test_web_remind_before(store, settings):
    task = store.add(ME, ME, "встреча", ts("2026-12-01 10:00"), NOW)

    async def scenario(client, tg):
        saved = (await (await client.patch(f"/api/tasks/{task.id}", json={"remind_before": 60}, headers=tma(ME))).json())["task"]
        assert (saved["remind_before"], saved["next_at"]) == (60, ts("2026-12-01 09:00"))
        saved = (await (await client.patch(
            f"/api/tasks/{task.id}", json={"due_at": ts("2026-12-02 10:00"), "remind_before": 30}, headers=tma(ME),
        )).json())["task"]
        assert saved["next_at"] == ts("2026-12-02 09:30")
        for bad in (-1, 10081, "60", True):
            response = await client.patch(f"/api/tasks/{task.id}", json={"remind_before": bad}, headers=tma(ME))
            assert response.status == 400 and (await response.json())["error"] == "Непонятно, за сколько напомнить"
        made = (await (await client.post(
            "/api/tasks", json={"text": "созвон", "due_at": ts("2026-12-01 12:00"), "remind_before": 15}, headers=tma(ME),
        )).json())["task"]
        assert (made["remind_before"], made["next_at"]) == (15, ts("2026-12-01 11:45"))
        made = (await (await client.post(
            "/api/tasks", json={"text": "без времени", "due_at": None, "remind_before": 15}, headers=tma(ME),
        )).json())["task"]
        assert made["remind_before"] == 0

    run_web(store, settings, scenario)


# --- weekly on several days -----------------------------------------------------


def test_several_weekdays():
    tue, thu = mask_of([1, 3]), mask_of([3, 1])
    assert tue == thu == 0b1010
    # Tue 1 Dec 19:00 -> Thu 3 Dec -> Tue 8 Dec
    assert next_occurrence(ts("2026-12-01 19:00"), "weekly", TZ, ts("2026-12-01 20:00"), mask=tue) == ts("2026-12-03 19:00")
    assert next_occurrence(ts("2026-12-03 19:00"), "weekly", TZ, ts("2026-12-03 20:00"), mask=tue) == ts("2026-12-08 19:00")
    assert repeat_label("weekly", 1, tue) == "по вт, чт"


def test_several_weekdays_from_the_phrase(store, settings):
    bot, tg = make_bot(store, settings, parsed(True, "бассейн", "2026-12-01T19:00", repeat="weekly", every=2, weekdays=[3, 1]))
    say(bot, "по вторникам и четвергам в 19 бассейн")
    [task] = store.open_for(ME)
    assert (task.repeat, task.repeat_mask, task.repeat_every) == ("weekly", 0b1010, 1)
    assert "🔁 <i>по вт, чт</i>" in tg.sent[-1]["text"]
    assert "RRULE:FREQ=WEEKLY;BYDAY=TU,TH" in feed([task], TZ, "x", NOW)
    done(store, settings, task, at=ts("2026-12-01 19:30"))
    assert store.get(task.id).due_at == ts("2026-12-03 19:00")


def test_one_weekday_is_no_mask(store):
    task = store.add(ME, ME, "x", ts("2026-12-01 19:00"), NOW, "weekly", repeat_mask=mask_of([1]))
    assert store.get(task.id).repeat_mask == 0
    store.set_repeat(task.id, "daily", 1, mask_of([1, 3]))
    assert store.get(task.id).repeat_mask == 0


def test_web_repeat_days(store, settings):
    task = store.add(ME, ME, "бассейн", ts("2026-12-01 19:00"), NOW, "weekly", every=2)

    async def scenario(client, tg):
        saved = (await (await client.patch(f"/api/tasks/{task.id}", json={"repeat_days": [3, 1]}, headers=tma(ME))).json())["task"]
        assert (saved["repeat_days"], saved["repeat_every"]) == ([1, 3], 1)
        for bad in ([7], [1, 1], "1,3", [True], [[1]]):
            response = await client.patch(f"/api/tasks/{task.id}", json={"repeat_days": bad}, headers=tma(ME))
            assert response.status == 400 and (await response.json())["error"] == "Непонятно, по каким дням повторять"
        saved = (await (await client.patch(f"/api/tasks/{task.id}", json={"repeat_days": []}, headers=tma(ME))).json())["task"]
        assert saved["repeat_days"] == []
        made = (await (await client.post("/api/tasks", json={
            "text": "йога", "due_at": ts("2026-12-01 08:00"), "repeat": "weekly", "repeat_days": [0, 2, 4],
        }, headers=tma(ME))).json())["task"]
        assert made["repeat_days"] == [0, 2, 4]

    run_web(store, settings, scenario)


# --- "Сделано" beyond 50 --------------------------------------------------------


def test_done_pages(store, settings):
    for i in range(53):
        task = store.add(ME, ME, f"t{i}", None, NOW)
        store.finish(task.id, DONE, NOW + i)

    async def scenario(client, tg):
        first = await (await client.get("/api/tasks?status=done", headers=tma(ME))).json()
        assert len(first["tasks"]) == 50 and first["more"] and first["tasks"][0]["text"] == "t52"
        rest = await (await client.get("/api/tasks?status=done&offset=50", headers=tma(ME))).json()
        assert [t["text"] for t in rest["tasks"]] == ["t2", "t1", "t0"] and not rest["more"]
        bad = await (await client.get("/api/tasks?status=done&offset=-5", headers=tma(ME))).json()
        assert bad["tasks"][0]["text"] == "t52"

    run_web(store, settings, scenario)


def test_task_json_has_the_new_fields(store, settings):
    store.add(ME, ME, "x", ts("2026-12-01 10:00"), NOW, remind_before=10)

    async def scenario(client, tg):
        [task] = (await (await client.get("/api/tasks", headers=tma(ME))).json())["tasks"]
        assert (task["remind_before"], task["next_at"], task["repeat_days"]) == (10, ts("2026-12-01 09:50"), [])
        assert task["status"] == OPEN

    run_web(store, settings, scenario)
