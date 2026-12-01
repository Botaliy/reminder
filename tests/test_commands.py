"""Commands about existing tasks: "перенеси всё рабочее на понедельник"."""

import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from app.bot import Bot
from app.db import CANCELLED, DONE, OPEN
from app.parse import Action, Parser, Plan
from app.web import build_app
from tests.conftest import ME, STRANGER, WIFE, Clock, FakeMessages, FakeTelegram, parsed, ts
from tests.test_web import NOW, tma


def plan(answer, *actions):
    return Plan(answer=answer, actions=[Action(**{"due": None, "list": None, "text": None, **a}) for a in actions])


def make_bot(store, settings, *replies):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    return Bot(tg, store, Parser(SimpleNamespace(messages=messages), "m"), settings, clock=Clock(NOW)), tg, messages


def say(bot, text):
    asyncio.run(bot.handle({"update_id": 1, "message": {"from": {"id": ME}, "chat": {"id": ME, "type": "private"}, "text": text}}))


def press(bot, data):
    asyncio.run(bot.handle({"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": ME}, "data": data, "message": {"message_id": 9, "chat": {"id": ME}},
    }}))


def test_move_after_confirming(store, settings):
    work = next(lst["id"] for lst in store.lists_of(ME) if lst["name"] == "Работа")
    a = store.add(ME, ME, "отчёт", ts("2026-11-30 15:00"), NOW, list_id=work)
    b = store.add(ME, ME, "созвон", ts("2026-12-01 11:00"), NOW, list_id=work)
    other = store.add(WIFE, WIFE, "её задача", None, NOW)
    bot, tg, messages = make_bot(
        store, settings,
        parsed(False, "", None, command=True),
        plan("Перенесу 2 задачи на пн, 7 дек, 9:00", {"kind": "move", "task_ids": [a.id, b.id, other.id, 999], "due": "2026-12-07T09:00"}),
    )
    say(bot, "перенеси всё рабочее на понедельник")
    tasks_sent = messages.calls[1]["messages"][0]["content"]
    assert f"{a.id} | отчёт |" in tasks_sent and "её задача" not in tasks_sent
    assert store.get(a.id).due_at == ts("2026-11-30 15:00")  # nothing yet
    text, buttons = tg.sent[-1]["text"], tg.sent[-1]["buttons"]
    assert "Перенесу 2 задачи" in text and buttons[0][0][0] == "✅ Сделать"

    press(bot, buttons[0][0][1])
    assert store.get(a.id).due_at == store.get(b.id).due_at == ts("2026-12-07 09:00")
    assert store.get(other.id).due_at is None  # not hers to move, even if the AI says so
    assert "перенесено: 2" in tg.edited[-1]["text"]

    press(bot, buttons[0][0][1])  # pressed again: spent
    assert "устарел" in tg.edited[-1]["text"]


def test_question_gets_an_answer(store, settings):
    store.add(ME, ME, "позвонить", ts("2026-12-01 10:00"), NOW)
    bot, tg, _ = make_bot(store, settings, parsed(False, "", None, command=True), plan("Завтра в 10:00 — позвонить."))
    say(bot, "что у меня завтра?")
    assert tg.sent[-1]["text"] == "Завтра в 10:00 — позвонить." and tg.sent[-1]["buttons"] == []


def test_cancel(store, settings):
    task = store.add(ME, ME, "x", None, NOW)
    bot, tg, _ = make_bot(store, settings, parsed(False, "", None, command=True), plan("Удалю x", {"kind": "delete", "task_ids": [task.id]}))
    say(bot, "удали x")
    token = tg.sent[-1]["buttons"][0][1][1]
    press(bot, token)
    assert store.get(task.id).status == OPEN and tg.edited[-1]["text"] == "Отменено."


def test_done_delete_star_someday_list(store, settings):
    shop = next(lst["id"] for lst in store.lists_of(ME) if lst["name"] == "Покупки")
    t = [store.add(ME, ME, f"t{i}", ts("2026-12-01 10:00"), NOW) for i in range(5)]
    bot, tg, _ = make_bot(store, settings, parsed(False, "", None, command=True), plan(
        "Сделаю всё",
        {"kind": "done", "task_ids": [t[0].id]},
        {"kind": "delete", "task_ids": [t[1].id]},
        {"kind": "star", "task_ids": [t[2].id]},
        {"kind": "someday", "task_ids": [t[3].id]},
        {"kind": "list", "task_ids": [t[4].id], "list": "Покупки"},
        {"kind": "list", "task_ids": [t[4].id], "list": "Нет такого"},
        {"kind": "move", "task_ids": [t[4].id], "due": "вчера"},
    ))
    say(bot, "разбери всё")
    press(bot, tg.sent[-1]["buttons"][0][0][1])
    assert store.get(t[0].id).status == DONE and store.get(t[1].id).status == CANCELLED
    assert store.get(t[2].id).important == 1
    fresh = store.get(t[3].id)
    assert (fresh.due_at, fresh.someday) == (None, 1)
    assert store.get(t[4].id).list_id == shop and store.get(t[4].id).due_at == ts("2026-12-01 10:00")


def test_someone_else_cannot_run_my_plan(store, settings):
    task = store.add(ME, ME, "x", None, NOW)
    bot, tg, _ = make_bot(store, settings, parsed(False, "", None, command=True), plan("Удалю", {"kind": "delete", "task_ids": [task.id]}))
    say(bot, "удали x")
    data = tg.sent[-1]["buttons"][0][0][1]
    asyncio.run(bot.handle({"update_id": 3, "callback_query": {
        "id": "cb", "from": {"id": WIFE}, "data": data, "message": {"message_id": 9, "chat": {"id": WIFE}},
    }}))
    assert store.get(task.id).status == OPEN


def test_web_command(store, settings):
    task = store.add(ME, ME, "x", None, NOW)
    messages = FakeMessages()
    messages.replies = [parsed(False, "", None, command=True), plan("Отмечу x", {"kind": "done", "task_ids": [task.id]})]
    app = build_app(store, Parser(SimpleNamespace(messages=messages), "m"), FakeTelegram(), settings, "b",
                    clock=Clock(NOW), dist=SimpleNamespace())

    async def scenario(client):
        command = (await (await client.post("/api/tasks", json={"text": "отметь x"}, headers=tma(ME))).json())["command"]
        assert command["answer"] == "Отмечу x" and command["token"]
        assert (await client.post(f"/api/commands/{command['token']}", json={}, headers=tma(STRANGER))).status == 401
        assert (await client.post(f"/api/commands/{command['token']}", json={}, headers=tma(WIFE))).status == 410
        response = await client.post(f"/api/commands/{command['token']}", json={}, headers=tma(ME))
        assert "сделано: 1" in (await response.json())["answer"]
        assert store.get(task.id).status == DONE

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(go())
