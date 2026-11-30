"""The web app's server: the built page (web/dist) and a small JSON API, in the
bot's own process, on its event loop and SQLite connection.

Who's asking:
- inside Telegram (Mini App) — initData signed with the bot token, sent as
  "Authorization: tma <initData>";
- in a browser (PWA) — a session cookie. To get one, the page asks for a login
  code and opens the bot with it; the person confirms in the bot, the page
  trades the confirmed code for a session (HttpOnly cookie).
Either way only the people in USERS get in, and every task call checks the
task is theirs.

Changes need "Content-Type: application/json": a page on another site can't
send that without CORS, which this server doesn't allow, so the cookie can't
be ridden by someone else's form (on top of SameSite=Lax).
"""

import hashlib
import hmac
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

from app.actions import LimitReached, close_task, read_message
from app.config import Settings
from app.db import CANCELLED, DONE, OPEN, Store, Task
from app.parse import MAX_TEXT_CHARS, ParseError, Parser
from app.telegram import Telegram

log = logging.getLogger("reminders.web")

COOKIE = "session"
MAX_INIT_DATA_AGE = 24 * 3600
MAX_AHEAD_SECONDS = 5 * 365 * 24 * 3600
DIST = Path(__file__).resolve().parent.parent / "web" / "dist"

USER = web.RequestKey("user", int)


def check_init_data(init_data: str, bot_token: str, allowed: dict[int, str], now: float) -> int | None:
    """The Telegram user id from a Mini App's initData, if it's genuine,
    fresh and someone allowed.

    https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
    """
    fields = dict(parse_qsl(init_data, keep_blank_values=True))
    received = fields.pop("hash", "")
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not received or not hmac.compare_digest(received, expected):
        return None
    try:
        age = now - int(fields.get("auth_date", "0"))
        user_id = json.loads(fields.get("user", "{}")).get("id")
    except ValueError:
        return None
    if 0 <= age <= MAX_INIT_DATA_AGE and user_id in allowed:
        return user_id
    return None


def task_json(task: Task) -> dict:
    return {
        "id": task.id, "text": task.text, "due_at": task.due_at, "status": task.status,
        "nags": task.nags, "created_at": task.created_at, "done_at": task.done_at,
    }


def error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


def build_app(
    store: Store, parser: Parser, tg: Telegram, settings: Settings, bot_username: str,
    clock: Callable[[], float] = time.time, dist: Path = DIST,
) -> web.Application:
    def now() -> int:
        return int(clock())

    def who(request: web.Request) -> int | None:
        scheme, _, init_data = request.headers.get("Authorization", "").partition(" ")
        if scheme == "tma":
            return check_init_data(init_data, settings.bot_token, settings.allowed, now())
        token = request.cookies.get(COOKIE)
        if token:
            user_id = store.session_user(token, now())
            if user_id in settings.allowed:
                return user_id
        return None

    @web.middleware
    async def guard(request: web.Request, handler):
        if not request.path.startswith("/api/"):
            return await handler(request)
        if request.method not in ("GET", "HEAD") and request.content_type != "application/json":
            return error(415, "Нужен JSON")
        if not request.path.startswith("/api/login"):
            user_id = who(request)
            if user_id is None:
                return error(401, "Нужно войти")
            request[USER] = user_id
        response = await handler(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @web.middleware
    async def headers(request: web.Request, handler):
        response = await handler(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    async def body(request: web.Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text='{"error": "Кривой JSON"}', content_type="application/json") from None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text='{"error": "Кривой JSON"}', content_type="application/json")
        return data

    def own_task(request: web.Request) -> Task:
        task_id = request.match_info["task_id"]
        task = store.get(int(task_id)) if task_id.isdigit() else None
        if not task or request[USER] not in (task.owner_id, task.assignee_id):
            raise web.HTTPNotFound(text='{"error": "Задача не найдена"}', content_type="application/json")
        return task

    def clean_text(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        text = " ".join(value.split())[:MAX_TEXT_CHARS]
        return text or None

    def valid_due(value: object) -> tuple[bool, int | None]:
        """(ok, due_at) for a due_at from the page: a unix time ahead, or null."""
        if value is None:
            return True, None
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False, None
        due = int(value)
        current = now()
        if due < current - 120 or due > current + MAX_AHEAD_SECONDS:
            return False, None
        return True, max(due, current)

    # --- login ------------------------------------------------------------

    async def login_start(request: web.Request) -> web.Response:
        code = store.new_login(now())
        if code is None:
            return error(429, "Слишком много попыток входа, попробуй через пару минут")
        return web.json_response({"code": code, "link": f"https://t.me/{bot_username}?start=login_{code}"})

    async def login_poll(request: web.Request) -> web.Response:
        state = store.login_state(request.match_info["code"], now())
        if state == "pending":
            return web.json_response({"state": "pending"})
        if state == "gone":
            return error(410, "Ссылка для входа устарела")
        response = web.json_response({"state": "ok"})
        response.set_cookie(
            COOKIE, state, max_age=180 * 24 * 3600, httponly=True, secure=settings.cookie_secure,
            samesite="Lax", path="/",
        )
        return response

    async def logout(request: web.Request) -> web.Response:
        token = request.cookies.get(COOKIE)
        if token:
            store.end_session(token)
        response = web.json_response({"ok": True})
        response.del_cookie(COOKIE, path="/")
        return response

    # --- tasks ------------------------------------------------------------

    async def me(request: web.Request) -> web.Response:
        return web.json_response({"id": request[USER], "name": settings.allowed[request[USER]], "bot": bot_username})

    async def list_tasks(request: web.Request) -> web.Response:
        user_id = request[USER]
        tasks = store.done_for(user_id) if request.query.get("status") == DONE else store.open_for(user_id)
        return web.json_response({"tasks": [task_json(t) for t in tasks], "now": now()})

    async def add_task(request: web.Request) -> web.Response:
        """{"text": "завтра в 10 позвонить"} is read by the AI; with a "due_at"
        key (a time or null) the text is taken as it is."""
        user_id, data = request[USER], await body(request)
        text = clean_text(data.get("text"))
        if text is None:
            return error(400, "Пустая задача")
        if "due_at" in data:
            ok, due_at = valid_due(data["due_at"])
            if not ok:
                return error(400, "Это время не подходит")
        else:
            try:
                result = await read_message(store, parser, settings, user_id, text, now())
            except LimitReached:
                return error(429, "На сегодня лимит разборов исчерпан")
            except ParseError:
                return error(503, "Не получилось разобрать, попробуй ещё раз")
            if not result.is_task:
                return error(422, "Не понял, что напомнить")
            text, due_at = result.text, result.due_at
        task = store.add(user_id, user_id, text, due_at, now())
        return web.json_response({"task": task_json(task)}, status=201)

    async def edit_task(request: web.Request) -> web.Response:
        task, data = own_task(request), await body(request)
        if task.status != OPEN:
            return error(409, "Задача уже закрыта")
        if "text" in data:
            text = clean_text(data["text"])
            if text is None:
                return error(400, "Пустая задача")
            store.set_text(task.id, text)
        if "due_at" in data:
            ok, due_at = valid_due(data["due_at"])
            if not ok:
                return error(400, "Это время не подходит")
            if due_at != task.due_at:
                store.set_due(task.id, due_at)
        return web.json_response({"task": task_json(store.get(task.id))})

    async def finish(request: web.Request, status: str) -> web.Response:
        task = own_task(request)
        if task.status == OPEN:
            await close_task(store, tg, task, status, now())
        return web.json_response({"task": task_json(store.get(task.id))})

    async def done(request: web.Request) -> web.Response:
        return await finish(request, DONE)

    async def delete(request: web.Request) -> web.Response:
        return await finish(request, CANCELLED)

    async def reopen(request: web.Request) -> web.Response:
        task = own_task(request)
        store.reopen(task.id, now())
        return web.json_response({"task": task_json(store.get(task.id))})

    # --- the page ---------------------------------------------------------

    async def page(request: web.Request) -> web.StreamResponse:
        """Files from web/dist; anything unknown gets index.html."""
        if request.match_info["path"].startswith("api/"):
            return error(404, "Нет такого метода")
        root = dist.resolve()
        path = (root / request.match_info["path"]).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            path = root / "index.html"
        if not path.is_file():
            return web.Response(status=503, text="The web app isn't built: cd web && npm run build")
        # Vite names assets by their content: those never change. The rest
        # (index.html, sw.js, the manifest) must be checked every time.
        immutable = path.parent.name == "assets"
        return web.FileResponse(path, headers={
            "Cache-Control": "public, max-age=31536000, immutable" if immutable else "no-cache",
        })

    async def health(request: web.Request) -> web.Response:
        return web.Response(text="ok")

    app = web.Application(middlewares=[headers, guard], client_max_size=64 * 1024)
    app.add_routes([
        web.post("/api/login", login_start),
        web.get("/api/login/{code}", login_poll),
        web.post("/api/logout", logout),
        web.get("/api/me", me),
        web.get("/api/tasks", list_tasks),
        web.post("/api/tasks", add_task),
        web.patch("/api/tasks/{task_id}", edit_task),
        web.post("/api/tasks/{task_id}/done", done),
        web.post("/api/tasks/{task_id}/delete", delete),
        web.post("/api/tasks/{task_id}/reopen", reopen),
        web.get("/health", health),
        web.get("/{path:.*}", page),
    ])
    return app

