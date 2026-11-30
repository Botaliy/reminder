"""Lists shared between people: who sees what, who may do what, who hears."""

import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from app.actions import close_task, list_choices
from app.bot import Bot
from app.db import DONE
from app.parse import Parser
from app.web import build_app
from tests.conftest import ME, STRANGER, WIFE, Clock, FakeMessages, FakeTelegram, parsed, ts
from tests.test_web import NOW, tma


def shop(store, user=ME):
    return next(lst for lst in store.lists_of(user) if lst["name"] == "Покупки")


def make_bot(store, settings, *replies, user=ME):
    messages = FakeMessages()
    messages.replies = list(replies)
    tg = FakeTelegram()
    return Bot(tg, store, Parser(SimpleNamespace(messages=messages), "m"), settings, clock=Clock(NOW)), tg, messages


def say(bot, text, user=ME):
    asyncio.run(bot.handle({"update_id": 1, "message": {"from": {"id": user}, "chat": {"id": user, "type": "private"}, "text": text}}))


def test_sharing_rules(store):
    lst = shop(store)
    assert store.share_list(lst["id"], ME, WIFE)
    assert not store.share_list(lst["id"], ME, WIFE)  # already
    assert not store.share_list(lst["id"], WIFE, STRANGER)  # only the owner shares
    assert store.list_members(lst["id"]) == [ME, WIFE]
    assert [x["id"] for x in store.lists_of(WIFE) if x["owner_id"] == ME] == [lst["id"]]
    assert store.list_of(WIFE, lst["id"])

    task = store.add(ME, ME, "молоко", None, NOW, list_id=lst["id"])
    assert store.can_touch(WIFE, task)
    assert [t.id for t in store.open_shared(WIFE)] == [task.id]
    assert store.open_shared(ME) == []  # my own task isn't "someone else's"

    assert not store.unshare_list(lst["id"], STRANGER, WIFE)
    assert store.unshare_list(lst["id"], WIFE, WIFE)  # she can leave
    assert not store.can_touch(WIFE, store.get(task.id))


def test_a_private_list_stays_private(store):
    task = store.add(ME, ME, "секрет", None, NOW, list_id=shop(store)["id"])
    assert not store.can_touch(WIFE, task)
    assert store.open_shared(WIFE) == []


def test_share_from_the_bot_and_add_to_it(store, settings):
    bot, tg, _messages = make_bot(store, settings, parsed(True, "молоко", None, list="Покупки"))
    say(bot, "/share Покупки Лена")
    assert any(m["chat_id"] == WIFE and "открыл(а) тебе список «Покупки»" in m["text"] for m in tg.sent)
    assert shop(store)["members"] == [WIFE]

    say(bot, "купить молоко")
    to_wife = [m["text"] for m in tg.sent if m["chat_id"] == WIFE]
    assert to_wife[-1] == "🗂 Я → «Покупки»: молоко"

    say(bot, "/unshare Покупки Лена")
    assert shop(store)["members"] == []


def test_she_ticks_it_off_and_i_hear(store, settings):
    lst = shop(store)
    store.share_list(lst["id"], ME, WIFE)
    task = store.add(ME, ME, "молоко", None, NOW, list_id=lst["id"])
    bot, tg, _ = make_bot(store, settings)
    asyncio.run(bot.handle({"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": WIFE}, "data": f"done:{task.id}", "message": {"message_id": 5, "chat": {"id": WIFE}},
    }}))
    assert store.get(task.id).status == DONE
    assert tg.sent[-1]["chat_id"] == ME and tg.sent[-1]["text"] == "✅ Лена: сделано — молоко"


def test_closing_my_own_task_tells_no_one(store, settings):
    task = store.add(ME, ME, "x", None, NOW)
    tg = FakeTelegram()
    asyncio.run(close_task(store, tg, settings, task, DONE, NOW, by=ME))
    assert tg.sent == []


def test_same_name_is_told_apart_for_the_ai(store, settings):
    her = shop(store, WIFE)
    store.share_list(her["id"], WIFE, ME)
    labels = [label for label, _ in list_choices(store, ME, settings.allowed)]
    assert "Покупки" in labels and "Покупки (Лена)" in labels


def test_web_sharing_and_visibility(store, settings):
    lst = shop(store)
    task = store.add(ME, ME, "молоко", None, NOW, list_id=lst["id"])

    async def scenario(client):
        share = f"/api/lists/{lst['id']}/share"
        response = await client.post(share, json={"user_id": WIFE, "on": True}, headers=tma(ME))
        assert next(x for x in (await response.json())["lists"] if x["id"] == lst["id"])["members"] == [WIFE]

        seen = (await (await client.get("/api/tasks", headers=tma(WIFE))).json())["tasks"]
        assert [t["id"] for t in seen] == [task.id]
        assert (await client.post(f"/api/tasks/{task.id}/done", json={}, headers=tma(WIFE))).status == 200

        # Only the owner opens it to others; she can leave.
        assert (await client.post(share, json={"user_id": STRANGER, "on": True}, headers=tma(WIFE))).status == 400
        her_lists = (await (await client.post(share, json={"user_id": WIFE, "on": False}, headers=tma(WIFE))).json())["lists"]
        assert lst["id"] not in [x["id"] for x in her_lists]

    app = build_app(store, Parser(SimpleNamespace(messages=FakeMessages()), "m"), FakeTelegram(), settings, "b",
                    clock=Clock(NOW), dist=SimpleNamespace())

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(go())


def test_reminders_still_go_to_the_assignee_only(store, settings):
    from app.scheduler import Scheduler
    lst = shop(store)
    store.share_list(lst["id"], ME, WIFE)
    store.add(ME, ME, "молоко", ts("2026-11-30 13:00"), NOW, list_id=lst["id"])
    tg = FakeTelegram()
    asyncio.run(Scheduler(store, tg, settings, clock=Clock(NOW)).tick())
    assert [m["chat_id"] for m in tg.sent] == [ME]
