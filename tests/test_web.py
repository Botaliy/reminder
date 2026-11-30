import asyncio
import hashlib
import hmac
import json
from types import SimpleNamespace
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

from app.bot import Bot
from app.db import CANCELLED, DONE, OPEN
from app.parse import Parser
from app.web import build_app, check_init_data
from tests.conftest import parsed, ME, STRANGER, WIFE, Clock, FakeMessages, FakeTelegram, ts

NOW = ts("2026-11-30 14:00")
JSON = {"Content-Type": "application/json"}


def init_data(user_id: int, token: str = "t", auth_date: int = NOW) -> str:
    fields = {"auth_date": str(auth_date), "user": json.dumps({"id": user_id}), "query_id": "q"}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def run(store, settings, scenario, *replies, tmp_path=None):
    """Runs scenario(client, ctx) against the app with fakes around it."""
    messages = FakeMessages()
    messages.replies = list(replies)
    tg, clock = FakeTelegram(), Clock(NOW)
    parser = Parser(SimpleNamespace(messages=messages), "claude-haiku-5-5")
    app = build_app(store, parser, tg, settings, "remind_bot", clock=clock, dist=tmp_path or SimpleNamespace())
    ctx = SimpleNamespace(tg=tg, messages=messages, clock=clock, parser=parser)

    async def go():
        async with TestClient(TestServer(app)) as client:
            await scenario(client, ctx)

    asyncio.run(go())


def tma(user_id: int) -> dict:
    return {"Authorization": f"tma {init_data(user_id)}", **JSON}


def test_init_data_check(settings):
    assert check_init_data(init_data(ME), "t", settings.allowed, NOW) == ME
    assert check_init_data(init_data(ME, token="other"), "t", settings.allowed, NOW) is None
    assert check_init_data(init_data(STRANGER), "t", settings.allowed, NOW) is None
    assert check_init_data(init_data(ME, auth_date=NOW - 2 * 86400), "t", settings.allowed, NOW) is None
    tampered = init_data(ME).replace(str(ME), str(WIFE))
    assert check_init_data(tampered, "t", settings.allowed, NOW) is None


def test_needs_a_login(store, settings):
    async def scenario(client, ctx):
        assert (await client.get("/api/tasks")).status == 401
        assert (await client.get("/api/tasks", headers=tma(STRANGER))).status == 401
        assert (await client.get("/api/tasks", headers={"Cookie": "reminders_session=nope"})).status == 401

    run(store, settings, scenario)


def test_changes_need_json(store, settings):
    task = store.add(ME, ME, "x", None, NOW)

    async def scenario(client, ctx):
        headers = {"Authorization": f"tma {init_data(ME)}", "Content-Type": "application/x-www-form-urlencoded"}
        response = await client.post(f"/api/tasks/{task.id}/done", data="a=1", headers=headers)
        assert response.status == 415
        assert store.get(task.id).status == OPEN

    run(store, settings, scenario)


def test_login_through_the_bot(store, settings):
    settings.cookie_secure = False  # the test client speaks plain http
    async def scenario(client, ctx):
        response = await client.post("/api/login", json={})
        start = await response.json()
        assert start["link"] == f"https://t.me/remind_bot?start=login_{start['code']}"
        assert (await (await client.get(f"/api/login/{start['code']}")).json())["state"] == "pending"

        # The person opens the bot and presses "Войти".
        bot = Bot(ctx.tg, store, ctx.parser, settings, clock=ctx.clock)
        await bot.handle({"update_id": 1, "message": {
            "from": {"id": ME}, "chat": {"id": ME, "type": "private"}, "text": f"/start login_{start['code']}",
        }})
        data = ctx.tg.sent[-1]["buttons"][0][0][1]
        await bot.handle({"update_id": 2, "callback_query": {
            "id": "cb", "from": {"id": ME}, "data": data, "message": {"message_id": 5, "chat": {"id": ME}},
        }})

        response = await client.get(f"/api/login/{start['code']}")
        assert (await response.json())["state"] == "ok"
        assert response.cookies["reminders_session"]["httponly"]
        assert response.cookies["reminders_session"]["samesite"] == "Lax"
        assert (await (await client.get("/api/me")).json())["name"] == "Я"
        # The code is spent.
        assert (await client.get(f"/api/login/{start['code']}")).status == 410

        await client.post("/api/logout", json={})
        assert (await client.get("/api/me")).status == 401

    run(store, settings, scenario)


def test_a_stranger_cannot_confirm_a_login(store, settings):
    async def scenario(client, ctx):
        code = (await (await client.post("/api/login", json={})).json())["code"]
        bot = Bot(ctx.tg, store, ctx.parser, settings, clock=ctx.clock)
        await bot.handle({"update_id": 2, "callback_query": {
            "id": "cb", "from": {"id": STRANGER}, "data": f"login:{code}",
            "message": {"message_id": 5, "chat": {"id": STRANGER}},
        }})
        assert (await (await client.get(f"/api/login/{code}")).json())["state"] == "pending"

    run(store, settings, scenario)


def test_add_with_ai_and_by_hand(store, settings):
    async def scenario(client, ctx):
        response = await client.post("/api/tasks", json={"text": "завтра в 10 позвонить в банк"}, headers=tma(ME))
        assert response.status == 201
        task = (await response.json())["task"]
        assert (task["text"], task["due_at"]) == ("позвонить в банк", ts("2026-12-01 10:00"))

        response = await client.post("/api/tasks", json={"text": "  купить   хлеб ", "due_at": None}, headers=tma(ME))
        assert (await response.json())["task"]["text"] == "купить хлеб"
        assert len(ctx.messages.calls) == 1  # by hand: no AI

        response = await client.post("/api/tasks", json={"text": "x", "due_at": NOW - 3600}, headers=tma(ME))
        assert response.status == 400

        response = await client.post("/api/tasks", json={"text": "привет"}, headers=tma(ME))
        assert response.status == 422

    run(
        store, settings, scenario,
        parsed(is_task=True, text="позвонить в банк", due="2026-12-01T10:00"),
        parsed(is_task=False, text="", due=None),
    )


def test_edit_done_and_undo(store, settings):
    task = store.add(ME, ME, "оплатить интернет", ts("2026-11-30 10:00"), NOW)
    store.sent(task.id, ts("2026-11-30 10:00"), 321, ts("2026-11-30 10:30"))

    async def scenario(client, ctx):
        response = await client.patch(
            f"/api/tasks/{task.id}", json={"text": "оплатить свет", "due_at": ts("2026-12-02 18:00")}, headers=tma(ME),
        )
        saved = (await response.json())["task"]
        assert (saved["text"], saved["due_at"], saved["nags"]) == ("оплатить свет", ts("2026-12-02 18:00"), 0)

        await client.post(f"/api/tasks/{task.id}/done", json={}, headers=tma(ME))
        assert store.get(task.id).status == DONE
        assert ctx.tg.edited[-1]["id"] == 321  # the reminder in the chat lost its buttons

        response = await client.get("/api/tasks?status=done", headers=tma(ME))
        assert [t["id"] for t in (await response.json())["tasks"]] == [task.id]

        await client.post(f"/api/tasks/{task.id}/reopen", json={}, headers=tma(ME))
        fresh = store.get(task.id)
        assert fresh.status == OPEN and fresh.next_at == ts("2026-12-02 18:00")

        await client.post(f"/api/tasks/{task.id}/delete", json={}, headers=tma(ME))
        assert store.get(task.id).status == CANCELLED

    run(store, settings, scenario)


def test_someone_elses_task(store, settings):
    task = store.add(ME, ME, "секрет", None, NOW)

    async def scenario(client, ctx):
        assert (await client.post(f"/api/tasks/{task.id}/done", json={}, headers=tma(WIFE))).status == 404
        assert (await client.patch(f"/api/tasks/{task.id}", json={"text": "x"}, headers=tma(WIFE))).status == 404
        listed = await (await client.get("/api/tasks", headers=tma(WIFE))).json()
        assert listed["tasks"] == []
        assert store.get(task.id).text == "секрет"

    run(store, settings, scenario)


def test_page_and_its_files(store, settings, tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app</html>")
    (tmp_path / "assets" / "app-1.js").write_text("js")
    (tmp_path.parent / "secret.txt").write_text("secret")

    async def scenario(client, ctx):
        response = await client.get("/")
        assert await response.text() == "<html>app</html>"
        assert response.headers["Cache-Control"] == "no-cache"
        response = await client.get("/assets/app-1.js")
        assert "immutable" in response.headers["Cache-Control"]
        assert await (await client.get("/%2e%2e/secret.txt")).text() == "<html>app</html>"
        assert (await client.get("/api/nothing", headers=tma(ME))).status == 404

    run(store, settings, scenario, tmp_path=tmp_path)
