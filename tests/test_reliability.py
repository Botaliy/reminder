"""The fixes from the review: nothing lost to the AI, no hijacked "when?",
undo that keeps reminding, monthly repeats that stay on the 31st, all-or-nothing
edits, a scheduler that survives a bad task, an honest /health."""

import asyncio
from types import SimpleNamespace

import anthropic
from aiohttp.test_utils import TestClient, TestServer

from app.actions import close_task
from app.bot import Bot
from app.db import DONE, OPEN
from app.parse import ParseError, Parser
from app.scheduler import Scheduler
from app.web import build_app
from tests.conftest import ME, Clock, FakeMessages, FakeTelegram, parsed, ts
from tests.test_web import tma

NOW = ts("2026-11-30 14:00")


def make_bot(store, settings, *replies):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    parser = Parser(SimpleNamespace(messages=messages), "claude-haiku-5-5")
    return Bot(tg, store, parser, settings, clock=Clock(NOW)), tg, messages


def say(bot, text, reply_to=None, caption=False):
    message = {"from": {"id": ME}, "chat": {"id": ME, "type": "private"}}
    message["caption" if caption else "text"] = text
    if reply_to:
        message["reply_to_message"] = {"message_id": reply_to}
    asyncio.run(bot.handle({"update_id": 1, "message": message}))


def api_down():
    return anthropic.APIConnectionError(request=SimpleNamespace())  # type: ignore[arg-type]


# --- the AI ----------------------------------------------------------------


def test_ai_down_saves_the_text_and_asks_when(store, settings):
    bot, tg, _ = make_bot(store, settings, api_down())
    say(bot, "позвонить   в банк")
    [task] = store.open_for(ME)
    assert (task.text, task.due_at) == ("позвонить в банк", None)
    assert "записал как есть" in tg.sent[0]["text"]
    assert tg.sent[1]["text"].startswith("Когда напомнить: позвонить в банк?")


def test_parse_error_is_raised_for_a_dead_api(store, settings):
    _, _, messages = make_bot(store, settings, api_down())
    parser = Parser(SimpleNamespace(messages=messages), "m")
    try:
        asyncio.run(parser.parse("x", settings.tz, NOW))
    except ParseError:
        return
    raise AssertionError("no ParseError")


def test_caption_is_a_task(store, settings):
    bot, _tg, _ = make_bot(store, settings, parsed(True, "оплатить счёт", "2026-12-01T10:00"))
    say(bot, "завтра в 10 оплатить счёт", caption=True)
    assert [t.text for t in store.open_for(ME)] == ["оплатить счёт"]


# --- "when?" and replies ---------------------------------------------------


def test_new_task_right_after_when_is_not_its_answer(store, settings):
    bot, _tg, _messages = make_bot(
        store, settings,
        parsed(True, "купить фильтр", None),
        # Read as an answer about the filter, the AI names the other task:
        parsed(True, "позвонить в банк", "2026-12-01T10:00"),
        parsed(True, "позвонить в банк", "2026-12-01T10:00"),
    )
    say(bot, "купить фильтр")
    say(bot, "завтра в 10 позвонить в банк")
    tasks = {t.text: t for t in store.open_for(ME)}
    assert tasks["купить фильтр"].due_at is None
    assert tasks["позвонить в банк"].due_at == ts("2026-12-01 10:00")


def test_reply_to_a_reminder_moves_it(store, settings):
    task = store.add(ME, ME, "полить цветы", ts("2026-11-30 13:00"), NOW)
    store.sent(task.id, ts("2026-11-30 13:00"), 777, ts("2026-11-30 13:30"))
    bot, _tg, messages = make_bot(store, settings, parsed(True, "полить цветы", "2026-11-30T16:00"))
    say(bot, "через 2 часа", reply_to=777)
    fresh = store.get(task.id)
    assert (fresh.due_at, fresh.next_at, fresh.nags) == (ts("2026-11-30 16:00"), ts("2026-11-30 16:00"), 0)
    assert "полить цветы" in messages.calls[0]["messages"][0]["content"]


def test_reply_to_the_planned_message_moves_it(store, settings):
    bot, tg, _ = make_bot(
        store, settings,
        parsed(True, "позвонить", "2026-12-01T10:00"),
        parsed(True, "позвонить", "2026-12-02T11:00"),
    )
    say(bot, "завтра в 10 позвонить")
    say(bot, "нет, послезавтра в 11", reply_to=tg.sent[-1]["id"])
    [task] = store.open_for(ME)
    assert task.due_at == ts("2026-12-02 11:00")


def test_reply_without_a_time_is_a_command_about_that_task(store, settings):
    from app.parse import Action, Plan
    task = store.add(ME, ME, "полить цветы", ts("2026-11-30 13:00"), NOW)
    other = store.add(ME, ME, "купить молоко", None, NOW)
    store.sent(task.id, ts("2026-11-30 13:00"), 777, ts("2026-11-30 13:30"))
    bot, tg, messages = make_bot(
        store, settings, parsed(False, "полить цветы", None),
        Plan(answer="Переименую в «полить фикус»", actions=[
            Action(kind="rename", task_ids=[task.id], due=None, list=None, text="  полить   фикус "),
        ]),
    )
    say(bot, "переименуй в полить фикус", reply_to=777)
    tasks_sent = messages.calls[1]["messages"][0]["content"]
    assert f"{task.id} | полить цветы |" in tasks_sent and "купить молоко" not in tasks_sent
    assert tg.sent[-1]["buttons"][0][0][0] == "✅ Сделать"
    asyncio.run(bot.handle({"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": ME}, "data": tg.sent[-1]["buttons"][0][0][1],
        "message": {"message_id": 9, "chat": {"id": ME}},
    }}))
    assert store.get(task.id).text == "полить фикус" and store.get(other.id).text == "купить молоко"
    assert "переименовано: 1" in tg.edited[-1]["text"]
    assert len(store.open_for(ME)) == 2


def test_reply_without_a_time_when_the_ai_is_down(store, settings):
    task = store.add(ME, ME, "полить цветы", ts("2026-11-30 13:00"), NOW)
    store.sent(task.id, ts("2026-11-30 13:00"), 777, ts("2026-11-30 13:30"))
    bot, tg, _ = make_bot(store, settings, parsed(False, "полить цветы", None), api_down())
    say(bot, "ок", reply_to=777)
    assert "ИИ сейчас не отвечает" in tg.sent[-1]["text"]
    assert len(store.open_for(ME)) == 1


# --- undo, repeats, edits --------------------------------------------------


def test_undo_of_an_overdue_task_keeps_reminding(store, settings):
    task = store.add(ME, ME, "позвонить", ts("2026-11-30 10:00"), NOW)
    store.finish(task.id, DONE, NOW)
    store.reopen(task.id, NOW, NOW + 1800)
    assert store.get(task.id).next_at == NOW + 1800
    future = store.add(ME, ME, "потом", ts("2026-12-01 10:00"), NOW)
    store.finish(future.id, DONE, NOW)
    store.reopen(future.id, NOW, NOW + 1800)
    assert store.get(future.id).next_at == ts("2026-12-01 10:00")


def test_monthly_stays_on_the_31st(store, settings):
    task = store.add(ME, ME, "оплатить квартиру", ts("2027-01-31 09:00"), NOW, "monthly")
    seen = []
    for done_at in ("2027-01-31 10:00", "2027-02-28 10:00", "2027-03-31 10:00"):
        asyncio.run(close_task(store, FakeTelegram(), settings, store.get(task.id), DONE, ts(done_at), by=ME))
        seen.append(store.get(task.id).due_at)
    assert seen == [ts("2027-02-28 09:00"), ts("2027-03-31 09:00"), ts("2027-04-30 09:00")]


def run_web(store, settings, scenario, *replies, healthy=lambda: True):
    messages = FakeMessages()
    messages.replies = list(replies)
    parser = Parser(SimpleNamespace(messages=messages), "m")
    app = build_app(store, parser, FakeTelegram(), settings, "b", clock=Clock(NOW), dist=SimpleNamespace(), healthy=healthy)

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(go())


def test_bad_edit_changes_nothing(store, settings):
    task = store.add(ME, ME, "старый текст", ts("2026-12-01 10:00"), NOW)

    async def scenario(client):
        response = await client.patch(f"/api/tasks/{task.id}", json={"text": "новый", "due_at": NOW - 86400}, headers=tma(ME))
        assert response.status == 400
        assert store.get(task.id).text == "старый текст"

    run_web(store, settings, scenario)


def test_web_add_when_ai_is_down(store, settings):
    async def scenario(client):
        response = await client.post("/api/tasks", json={"text": "купить хлеб"}, headers=tma(ME))
        data = await response.json()
        assert response.status == 201 and data["task"]["due_at"] is None
        assert "записал как есть" in data["note"]

    run_web(store, settings, scenario, api_down())


def test_web_undo_overdue(store, settings):
    task = store.add(ME, ME, "позвонить", ts("2026-11-30 10:00"), NOW)
    store.finish(task.id, DONE, NOW)

    async def scenario(client):
        await client.post(f"/api/tasks/{task.id}/reopen", json={}, headers=tma(ME))
        fresh = store.get(task.id)
        assert fresh.status == OPEN and fresh.next_at == NOW + 1800

    run_web(store, settings, scenario)


def test_health(store, settings):
    async def scenario(client):
        assert (await client.get("/health")).status == 503

    run_web(store, settings, scenario, healthy=lambda: False)


# --- the scheduler ---------------------------------------------------------


def test_one_bad_task_does_not_stop_the_others(store, settings):
    bad = store.add(ME, ME, "плохая", ts("2026-11-30 10:00"), NOW)
    good = store.add(ME, ME, "хорошая", ts("2026-11-30 10:01"), NOW)
    tg = FakeTelegram()
    send = tg.send

    async def flaky(chat_id, text, buttons=None):
        if "плохая" in text:
            raise RuntimeError("boom")
        return await send(chat_id, text, buttons)

    tg.send = flaky
    scheduler = Scheduler(store, tg, settings, clock=Clock(ts("2026-11-30 10:05")))
    asyncio.run(scheduler.tick())
    assert store.get(good.id).nags == 1 and store.get(bad.id).nags == 0
    assert scheduler.last_tick == ts("2026-11-30 10:05")


def test_digest_retried_when_telegram_fails(store, settings):
    settings.digest_hour = 9
    store.add(ME, ME, "позвонить", ts("2026-11-30 11:00"), NOW)
    tg, clock = FakeTelegram(), Clock(ts("2026-11-30 09:00"))
    scheduler = Scheduler(store, tg, settings, clock=clock)
    tg.fail = True
    asyncio.run(scheduler.tick())
    tg.fail = False
    clock.now = ts("2026-11-30 09:01")
    asyncio.run(scheduler.tick())
    assert len(tg.sent) == 1 and "На сегодня" in tg.sent[0]["text"]
