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

Open pages hear about changes over GET /api/events (app.live).
"""

import asyncio
import datetime
import hashlib
import hmac
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

from app import views
from app.actions import (
    LimitReached,
    PendingPlans,
    apply_steps,
    assignee_id,
    close_task,
    created,
    created_all,
    list_id,
    plan_for,
    postpone_tomorrow,
    read_message,
    retimed,
    snooze_task,
    streak_of,
    tell,
)
from app.calendar import feed
from app.config import Settings
from app.db import (
    CANCELLED,
    DONE,
    MAX_CHECKLIST,
    MAX_ITEM,
    MAX_NOTES,
    MAX_REMIND_BEFORE,
    OPEN,
    REPEATS,
    Store,
    Task,
    repeat_fields,
)
from app.live import Hub
from app.parse import MAX_TEXT_CHARS, ParseError, Parser, Result
from app.prefs import CHANNELS, prefs_json, prefs_of, tz_of, zone_name
from app.push import Push, endpoint_ok, keys_ok
from app.telegram import Telegram
from app.times import after_quiet_hours, at_hour, mask_days, mask_of

log = logging.getLogger("reminders.web")

# Not "session": expense-tracker, on the same server, has one by that name.
COOKIE = "reminders_session"
MAX_INIT_DATA_AGE = 24 * 3600
MAX_AHEAD_SECONDS = 5 * 365 * 24 * 3600
MAX_SNOOZE_MINUTES = 24 * 60
# The "Сделано" tab loads this many at a time.
DONE_PAGE = 50
# Login codes per address in LOGIN_WINDOW: the endpoint needs no login, and
# the table of pending codes is capped, so one client mustn't fill it.
LOGINS_PER_ADDRESS = 10
LOGIN_WINDOW = 600
# Only our own files; Telegram's script for the Mini App; Telegram Web may frame us.
CSP = (
    "default-src 'self'; script-src 'self' https://telegram.org; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; manifest-src 'self'; worker-src 'self'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'self' https://web.telegram.org"
)
DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
# Items added to a list at once (POST /api/lists/{id}/items).
MAX_ITEMS_AT_ONCE = 30
# «Купленное» shows what was ticked off in the last day (until «Убрать купленное»);
# suggestions come from what went into the list in the last half year.
BOUGHT_SECONDS = 24 * 3600
SUGGEST_SECONDS = 180 * 24 * 3600
# Items added offline carry a key: sent again (the answer got lost), they aren't added twice.
ITEM_KEYS_SECONDS = 24 * 3600
MAX_ITEM_KEY = 64
# An open /api/events stream says this every so often: proxies drop idle connections.
PING_SECONDS = 25

USER = web.RequestKey("user", int)
HUB = web.AppKey("hub", Hub)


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


def task_json(task: Task, list_names: dict[int, str] | None = None, streak: tuple[int, int] = (0, 0)) -> dict:
    """streak: (in a row, done in 30 days) of a repeating task."""
    return {
        "streak": streak[0], "done_30d": streak[1],
        "list_id": task.list_id, "list_name": (list_names or {}).get(task.list_id) if task.list_id else None,
        "someday": bool(task.someday), "planned_on": task.planned_on, "important": bool(task.important),
        "notes": task.notes, "checklist": task.items(), "is_copy": task.copy_of is not None,
        "repeat_every": task.repeat_every, "done_by": task.done_by,
        "remind_before": task.remind_before, "next_at": task.next_at, "repeat_days": mask_days(task.repeat_mask),
        "id": task.id, "text": task.text, "due_at": task.due_at, "status": task.status,
        "nags": task.nags, "created_at": task.created_at, "done_at": task.done_at,
        "repeat": task.repeat, "owner_id": task.owner_id, "assignee_id": task.assignee_id,
    }


def error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


def build_app(
    store: Store, parser: Parser, tg: Telegram, settings: Settings, bot_username: str,
    clock: Callable[[], float] = time.time, dist: Path = DIST, push: Push | None = None,
    healthy: Callable[[], bool] = lambda: True,
) -> web.Application:
    def now() -> int:
        return int(clock())

    def tasks_json(tasks: list[Task]) -> list[dict]:
        """With the streaks of the repeating ones, each in its assignee's zone."""
        names, zones = store.list_names(), {}
        out = []
        for task in tasks:
            streak = (0, 0)
            if task.repeat and task.status == OPEN:
                if task.assignee_id not in zones:
                    zones[task.assignee_id] = tz_of(store, settings, task.assignee_id)
                streak = streak_of(store, task, zones[task.assignee_id], now())
            out.append(task_json(task, names, streak))
        return out

    def tj(task: Task | None) -> dict:
        assert task is not None
        return tasks_json([task])[0]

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
        try:
            response = await handler(request)
        except web.HTTPException:
            raise
        except Exception:
            # Not the path: it may carry a login code. The route's pattern says enough.
            resource = request.match_info.route.resource
            log.exception("API %s %s failed", request.method, resource.canonical if resource else "?")
            return error(500, "Что-то сломалось")
        if not response.prepared:  # a stream (/api/events) sent its own headers already
            response.headers["Cache-Control"] = "no-store"
        return response

    @web.middleware
    async def headers(request: web.Request, handler):
        response = await handler(request)
        if not response.prepared:
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("Referrer-Policy", "same-origin")
            response.headers.setdefault("Content-Security-Policy", CSP)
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
        if not task or not store.can_touch(request[USER], task):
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

    login_attempts: dict[str, list[int]] = {}
    plans = PendingPlans()

    async def login_start(request: web.Request) -> web.Response:
        # nginx in front puts the client's address here; without it, the peer's.
        address = request.headers.get("X-Real-IP") or request.remote or "?"
        current = now()
        recent = [t for t in login_attempts.get(address, []) if t > current - LOGIN_WINDOW]
        if len(recent) >= LOGINS_PER_ADDRESS:
            return error(429, "Слишком много попыток входа, попробуй через пару минут")
        login_attempts[address] = [*recent, current]
        if len(login_attempts) > 1000:  # forget the quiet ones
            for key in [k for k, v in login_attempts.items() if not v or v[-1] <= current - LOGIN_WINDOW]:
                del login_attempts[key]
        code = store.new_login(current)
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

    def valid_day(value: object, user_id: int) -> bool:
        """A local date "YYYY-MM-DD" within a year from today (the person's today)."""
        if not isinstance(value, str):
            return False
        try:
            day = datetime.date.fromisoformat(value)
        except ValueError:
            return False
        today = datetime.datetime.fromtimestamp(now(), tz_of(store, settings, user_id)).date()
        return abs((day - today).days) <= 366

    def clean_checklist(value: object) -> list[dict] | None:
        if not isinstance(value, list) or len(value) > MAX_CHECKLIST:
            return None
        items = []
        for item in value:
            if not isinstance(item, dict) or not isinstance(item.get("text"), str) or not isinstance(item.get("done", False), bool):
                return None
            text = " ".join(item["text"].split())[:MAX_ITEM]
            if text:
                items.append({"text": text, "done": item.get("done", False)})
        return items

    def valid_every(value: object) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 99

    def valid_repeat(value: object) -> bool:
        return value is None or value in REPEATS

    def valid_before(value: object) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_REMIND_BEFORE

    def valid_days(value: object) -> bool:
        """[1, 3]: distinct weekdays, 0 = Monday."""
        return isinstance(value, list) and all(
            isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in value
        ) and len(set(value)) == len(value)

    def valid_person(value: object) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value in settings.allowed

    async def me(request: web.Request) -> web.Response:
        return web.json_response({
            "id": request[USER], "name": settings.allowed[request[USER]], "bot": bot_username,
            "people": [{"id": uid, "name": name} for uid, name in settings.allowed.items()],
            "push_key": push.public_key if push else None,
            "lists": store.lists_of(request[USER], now()),
        })

    async def share_list(request: web.Request) -> web.Response:
        """{"user_id": ..., "on": true|false}: the owner opens or closes a list
        to someone; a member can leave ({"user_id": themselves, "on": false})."""
        user_id, data = request[USER], await body(request)
        list_id_ = request.match_info["list_id"]
        whom, on = data.get("user_id"), data.get("on")
        if not list_id_.isdigit() or not valid_person(whom) or not isinstance(on, bool):
            return error(400, "Непонятно, кому открыть список")
        lst = next((lst for lst in store.lists_of(user_id, now()) if lst["id"] == int(list_id_)), None)
        if lst is None:
            return error(404, "Нет такого списка")
        if on:
            if lst["owner_id"] != user_id:
                return error(403, "Открыть список может только тот, кто его создал")
            if store.share_list(lst["id"], user_id, whom):
                await tell(tg, whom, views.shared_list(lst["name"], settings.allowed[user_id]))
        elif not store.unshare_list(lst["id"], user_id, whom) and whom in lst["members"]:
            return error(403, "Закрыть список для другого может только тот, кто его создал")
        return web.json_response({"lists": store.lists_of(user_id, now())})

    async def add_list(request: web.Request) -> web.Response:
        data = await body(request)
        name = clean_text(data.get("name"))
        made = store.add_list(request[USER], name, now()) if name else None
        if made is None:
            return error(400, "Не получилось создать список")
        return web.json_response({"list": made, "lists": store.lists_of(request[USER], now())}, status=201)

    def my_list(request: web.Request) -> dict:
        """The list in the address, one of mine or shared with me."""
        list_id_ = request.match_info["list_id"]
        lst = next((lst for lst in store.lists_of(request[USER], now()) if str(lst["id"]) == list_id_), None)
        if lst is None:
            raise web.HTTPNotFound(text='{"error": "Нет такого списка"}', content_type="application/json")
        return lst

    async def quick_list(request: web.Request) -> web.Response:
        """{"on": true|false}: the owner makes a list a «перечень» or an ordinary one."""
        user_id, data = request[USER], await body(request)
        lst = my_list(request)
        if not isinstance(data.get("on"), bool):
            return error(400, "Непонятно, включить или выключить")
        if lst["owner_id"] != user_id:
            return error(403, "Менять список может только тот, кто его создал")
        store.set_list_quick(lst["id"], user_id, data["on"])
        return web.json_response({"lists": store.lists_of(user_id, now())})

    # (user, key) -> (list, the task ids, when): see ITEM_KEYS_SECONDS.
    item_keys: dict[tuple[int, str], tuple[int, list[int], int]] = {}

    async def add_items(request: web.Request) -> web.Response:
        """{"texts": ["молоко", "хлеб"]}: tasks without a time in this list, as
        they are (no AI); the others in a shared list hear once."""
        user_id, data = request[USER], await body(request)
        lst = my_list(request)
        texts = data.get("texts")
        if not isinstance(texts, list) or not 1 <= len(texts) <= MAX_ITEMS_AT_ONCE or not all(isinstance(t, str) for t in texts):
            return error(400, "Пустой список")
        cleaned = [text for text in map(clean_text, texts) if text]
        if not cleaned:
            return error(400, "Пустой список")
        key = data.get("key")
        if key is not None and (not isinstance(key, str) or not 0 < len(key) <= MAX_ITEM_KEY):
            return error(400, "Странный ключ")
        for old in [k for k, (_, _, at) in item_keys.items() if at < now() - ITEM_KEYS_SECONDS]:
            del item_keys[old]
        if key is not None and (user_id, key) in item_keys:
            # Sent again from the outbox: the same items, as they are now.
            ids = item_keys[(user_id, key)][1]
            again = [task for task in map(store.get, ids) if task is not None]
            return web.json_response({"tasks": tasks_json(again)}, status=200)
        tasks = [store.add(user_id, user_id, text, None, now(), list_id=lst["id"]) for text in cleaned]
        if key is not None:
            item_keys[(user_id, key)] = (lst["id"], [task.id for task in tasks], now())
        await created_all(tg, settings, tasks, now(), store)
        return web.json_response({"tasks": tasks_json(tasks)}, status=201)

    async def clear_bought(request: web.Request) -> web.Response:
        """«Убрать купленное»: what's ticked off so far leaves the list's «Купленное»."""
        await body(request)
        lst = my_list(request)
        store.clear_bought(lst["id"], now())
        return web.json_response({"ok": True})

    async def list_tasks(request: web.Request) -> web.Response:
        """Open: mine and the ones I asked others for; done: either."""
        user_id = request[USER]
        query = request.query.get("q", "").strip()
        if query:
            tasks = store.search(user_id, query[:100])
        elif request.query.get("status") == DONE:
            offset = request.query.get("offset", "")
            # One more than a page: whether there's more to load.
            tasks = store.done_for(user_id, DONE_PAGE + 1, int(offset) if offset.isdigit() else 0)
            return web.json_response({
                "tasks": tasks_json(tasks[:DONE_PAGE]), "now": now(), "more": len(tasks) > DONE_PAGE,
            })
        else:
            tasks = store.open_for(user_id) + store.open_asked_by(user_id) + store.open_shared(user_id)
            # For "Сделано N из M" in «Мой день»: the person's own today.
            done_today = store.done_since(user_id, at_hour(now(), tz_of(store, settings, user_id), 0))
            # The «перечни»: what's been ticked off lately, and what usually goes in.
            quick = [lst["id"] for lst in store.lists_of(user_id, now()) if lst["quick"]]
            return web.json_response({
                "tasks": tasks_json(tasks), "now": now(), "done_today": done_today,
                "bought": tasks_json(store.bought(quick, now() - BOUGHT_SECONDS)),
                "suggest": {str(list_id): store.frequent(list_id, now() - SUGGEST_SECONDS) for list_id in quick},
            })
        return web.json_response({"tasks": tasks_json(tasks), "now": now()})

    async def add_task(request: web.Request) -> web.Response:
        """{"text": "завтра в 10 позвонить"} is read by the AI; with a "due_at"
        key (a time or null) the text is taken as it is."""
        user_id, data = request[USER], await body(request)
        text = clean_text(data.get("text"))
        if text is None:
            return error(400, "Пустая задача")
        repeat, for_whom = data.get("repeat"), data.get("assignee_id", user_id)
        if not valid_repeat(repeat) or not valid_person(for_whom):
            return error(400, "Непонятно, кому или как повторять")
        in_list, someday, important = data.get("list_id"), data.get("someday") is True, data.get("important") is True
        others: list[Result] = []
        every = data.get("repeat_every", 1)
        if not valid_every(every):
            return error(400, "Непонятно, как часто повторять")
        before, days = data.get("remind_before", 0), data.get("repeat_days", [])
        if not valid_before(before):
            return error(400, "Непонятно, за сколько напомнить")
        if not valid_days(days):
            return error(400, "Непонятно, по каким дням повторять")
        mask = mask_of(days)
        if in_list is not None and not store.list_of(user_id, in_list):
            return error(400, "Нет такого списка")
        if "due_at" in data:
            ok, due_at = valid_due(data["due_at"])
            if not ok:
                return error(400, "Это время не подходит")
        else:
            try:
                result = await read_message(store, parser, settings, user_id, text, now())
            except (LimitReached, ParseError) as e:
                # Never lose a task to the AI: keep the text, the page asks when.
                task = store.add(user_id, user_id, text, None, now())
                note = "Лимит разборов на сегодня исчерпан" if isinstance(e, LimitReached) else "ИИ сейчас не отвечает"
                return web.json_response({"task": tj(task), "note": f"{note} — записал как есть"}, status=201)
            if result.command:
                # Not a new task but something about the existing ones.
                try:
                    plan = await plan_for(store, parser, settings, user_id, text, now())
                except LimitReached:
                    return error(429, "На сегодня лимит разборов исчерпан")
                except ParseError:
                    return error(503, "ИИ сейчас не отвечает, попробуй через минуту")
                token = plans.put(user_id, plan.steps, now()) if plan.steps else None
                return web.json_response({"command": {"answer": plan.answer, "token": token}})
            if not result.is_task:
                return error(422, "Не понял, что напомнить")
            text, due_at, repeat, every = result.text, result.due_at, result.repeat, result.every
            before, mask = result.remind_before, result.repeat_mask
            for_whom = assignee_id(settings, user_id, result.assignee)
            in_list, someday = list_id(store, user_id, result.list_name, settings.allowed), result.someday
            important = important or result.important
            others = result.others
        task = store.add(
            user_id, for_whom, text, due_at, now(), repeat if due_at is not None else None, in_list, someday, important,
            every, before, mask,
        )
        # "купить молоко, в 6 позвонить маме": the others came in the same answer.
        more = [
            store.add(
                user_id, assignee_id(settings, user_id, extra.assignee), extra.text, extra.due_at, now(), extra.repeat,
                list_id(store, user_id, extra.list_name, settings.allowed), extra.someday, extra.important,
                extra.every, extra.remind_before, extra.repeat_mask,
            )
            for extra in others
        ]
        await created_all(tg, settings, [task, *more], now(), store)
        return web.json_response({"task": tj(task), "more": tasks_json(more)}, status=201)

    async def edit_task(request: web.Request) -> web.Response:
        """Everything is checked first: a bad field changes nothing."""
        task, data = own_task(request), await body(request)
        if task.status != OPEN:
            return error(409, "Задача уже закрыта")
        text = clean_text(data["text"]) if "text" in data else task.text
        if text is None:
            return error(400, "Пустая задача")
        due_ok, due_at = valid_due(data["due_at"]) if "due_at" in data else (True, task.due_at)
        if not due_ok:
            return error(400, "Это время не подходит")
        repeat = data.get("repeat", task.repeat)
        if not valid_repeat(repeat):
            return error(400, "Непонятно, как повторять")
        every = data.get("repeat_every", task.repeat_every)
        if not valid_every(every):
            return error(400, "Непонятно, как часто повторять")
        days = data.get("repeat_days", mask_days(task.repeat_mask))
        if not valid_days(days):
            return error(400, "Непонятно, по каким дням повторять")
        before = data.get("remind_before", task.remind_before)
        if not valid_before(before):
            return error(400, "Непонятно, за сколько напомнить")
        assignee = data.get("assignee_id", task.assignee_id)
        if not valid_person(assignee):
            return error(400, "Нет такого человека")
        in_list = data.get("list_id", task.list_id)
        if in_list is not None and in_list != task.list_id and not store.list_of(request[USER], in_list):
            return error(400, "Нет такого списка")
        someday = data.get("someday", bool(task.someday))
        if not isinstance(someday, bool):
            return error(400, "Непонятно, когда-нибудь или нет")
        plain: dict[str, object] = {}
        if "important" in data:
            if not isinstance(data["important"], bool):
                return error(400, "Непонятно, важно или нет")
            plain["important"] = int(data["important"])
        if "planned_on" in data:
            if data["planned_on"] is not None and not valid_day(data["planned_on"], request[USER]):
                return error(400, "Непонятный день")
            plain["planned_on"] = data["planned_on"]
        if "notes" in data:
            if not isinstance(data["notes"], str) or len(data["notes"]) > MAX_NOTES:
                return error(400, "Заметка слишком длинная")
            plain["notes"] = data["notes"].strip()
        if "checklist" in data:
            items = clean_checklist(data["checklist"])
            if items is None:
                return error(400, "Странный чек-лист")
            plain["checklist"] = json.dumps(items, ensure_ascii=False)

        if text != task.text:
            store.set_text(task.id, text)
        if due_at != task.due_at:
            store.set_due(task.id, due_at, now())
            await retimed(store, tg, settings, task, request[USER], now())
        if "remind_before" in data:
            store.set_remind_before(task.id, before, now())
        # A repeat needs a time to repeat from.
        repeat = repeat if due_at is not None else None
        if (repeat, *repeat_fields(repeat, every, mask_of(days))) != (task.repeat, task.repeat_every, task.repeat_mask):
            store.set_repeat(task.id, repeat, every, mask_of(days))
        if plain:
            store.set_fields(task.id, **plain)
        if in_list != task.list_id:
            store.set_list(task.id, in_list)
        if due_at is None and someday != bool(task.someday):
            store.set_someday(task.id, someday)
        if assignee != task.assignee_id:
            store.set_assignee(task.id, assignee, now())
            moved = store.get(task.id)
            if moved:
                await created(tg, settings, moved, now(), store, shared=False)
        return web.json_response({"task": tj(store.get(task.id))})

    async def finish(request: web.Request, status: str) -> web.Response:
        """undo_id: what /reopen takes to undo it (for a repeating task that's
        done, the done copy; otherwise the task)."""
        task = own_task(request)
        closed = None
        if task.status == OPEN:
            closed = await close_task(store, tg, settings, task, status, now(), by=request[USER])
        return web.json_response({"task": tj(store.get(task.id)), "undo_id": closed.undo_id if closed else task.id})

    async def snooze(request: web.Request) -> web.Response:
        """{"minutes": 15} (the push notification's "+15 мин") or {"tomorrow": true}."""
        task, data = own_task(request), await body(request)
        minutes, tomorrow = data.get("minutes"), data.get("tomorrow") is True
        if not tomorrow and (
            not isinstance(minutes, int) or isinstance(minutes, bool) or not 0 < minutes <= MAX_SNOOZE_MINUTES
        ):
            return error(400, "Непонятно, на сколько отложить")
        if task.status != OPEN:
            return error(409, "Задача уже закрыта")
        if tomorrow:
            await postpone_tomorrow(store, tg, settings, task, request[USER], now())
        else:
            await snooze_task(store, tg, settings, task, minutes, now())
        return web.json_response({"task": tj(store.get(task.id))})

    # --- push -------------------------------------------------------------

    async def subscribe(request: web.Request) -> web.Response:
        """The browser's PushSubscription, as JSON."""
        data = await body(request)
        if push is None:
            return error(404, "Уведомления не настроены")
        if not endpoint_ok(data.get("endpoint")) or not keys_ok(data.get("keys")):
            return error(400, "Странная подписка")
        keys = data["keys"]
        if not store.add_subscription(request[USER], data["endpoint"], keys["p256dh"], keys["auth"], now()):
            return error(429, "Слишком много устройств с уведомлениями")
        return web.json_response({"ok": True})

    async def unsubscribe(request: web.Request) -> web.Response:
        data = await body(request)
        if isinstance(data.get("endpoint"), str):
            store.drop_subscription(data["endpoint"], request[USER])
        return web.json_response({"ok": True})

    async def run_plan(request: web.Request) -> web.Response:
        """The page confirmed a command's plan."""
        user_id = request[USER]
        await body(request)
        steps = plans.take(request.match_info["token"], user_id, now())
        if steps is None:
            return error(410, "Этот план устарел — напиши ещё раз")
        return web.json_response({"answer": await apply_steps(store, tg, settings, user_id, steps, now())})

    async def done(request: web.Request) -> web.Response:
        return await finish(request, DONE)

    async def delete(request: web.Request) -> web.Response:
        return await finish(request, CANCELLED)

    async def reopen(request: web.Request) -> web.Response:
        task = own_task(request)
        current = now()
        # Its time has passed: the reminders pick up in half an hour (not at night).
        p = prefs_of(store, settings, task.assignee_id)
        nag_at = after_quiet_hours(current + 1800, p.tz, p.quiet_start, p.quiet_end)
        if task.copy_of is not None:
            # A done time of a repeating task: the task itself goes back to it.
            original = store.undo_advance(task.id, current, nag_at)
            if original is None:
                return error(409, "Эту отметку уже не вернуть")
            return web.json_response({"task": tj(store.get(original))})
        store.reopen(task.id, current, nag_at)
        return web.json_response({"task": tj(store.get(task.id))})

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

    # --- the calendar feed ------------------------------------------------

    def base_url(request: web.Request) -> str:
        return settings.web_url.rstrip("/") if settings.web_url else f"{request.scheme}://{request.host}"

    def calendar_links(request: web.Request, token: str) -> dict:
        url = f"{base_url(request)}/cal/{token}.ics"
        return {"url": url, "webcal": "webcal://" + url.split("://", 1)[1]}

    # --- personal settings --------------------------------------------------

    async def get_settings(request: web.Request) -> web.Response:
        return web.json_response(prefs_json(prefs_of(store, settings, request[USER])))

    async def patch_settings(request: web.Request) -> web.Response:
        data, fields = await body(request), {}
        for key in ("quiet_start", "quiet_end", "digest_hour", "review_hour", "evening_hour"):
            if key in data:
                value = data[key]
                low = -1 if key in ("digest_hour", "review_hour", "evening_hour") else 0
                if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= 23:
                    return error(400, "Непонятный час")
                fields[key] = value
        if "channel" in data:
            if data["channel"] not in CHANNELS:
                return error(400, "Непонятно, куда присылать")
            fields["channel"] = data["channel"]
        if "tz" in data:
            name = zone_name(data["tz"])
            if name is None:
                return error(400, "Нет такого часового пояса")
            fields["tz"] = name
        if fields:
            store.set_user_settings(request[USER], **fields)
        return web.json_response(prefs_json(prefs_of(store, settings, request[USER])))

    async def calendar_info(request: web.Request) -> web.Response:
        return web.json_response(calendar_links(request, store.calendar_token(request[USER])))

    async def calendar_new(request: web.Request) -> web.Response:
        await body(request)
        return web.json_response(calendar_links(request, store.calendar_token(request[USER], new=True)))

    async def calendar_feed(request: web.Request) -> web.Response:
        """No login: the secret token in the address is the key (a new one kills the old)."""
        user_id = store.calendar_user(request.match_info["token"])
        if user_id is None or user_id not in settings.allowed:
            return web.Response(status=404, text="Not found")
        host = (settings.web_url.split("://", 1)[-1].split("/")[0]) or request.host
        body_text = feed(store.open_for(user_id), tz_of(store, settings, user_id), host, now(), settings.web_url)
        return web.Response(
            text=body_text, content_type="text/calendar", charset="utf-8",
            headers={"Cache-Control": "no-cache", "Referrer-Policy": "no-referrer"},
        )

    # --- live updates -------------------------------------------------------

    hub = Hub(store)

    async def events(request: web.Request) -> web.StreamResponse:
        """Server-sent events: "changed" whenever the database did (the page
        fetches again), a ping comment now and then. Ends when the page goes
        away (a write fails) or the server stops."""
        stream = hub.open(request[USER])
        response = web.StreamResponse(headers={
            "Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no",
            "X-Content-Type-Options": "nosniff",
        })
        try:
            await response.prepare(request)
            await response.write(b": ok\n\n")
            while not stream.closed:
                try:
                    await asyncio.wait_for(stream.wake.wait(), PING_SECONDS)
                except TimeoutError:
                    await response.write(b": ping\n\n")
                    continue
                stream.wake.clear()
                if not stream.closed:
                    await response.write(b"event: changed\ndata: {}\n\n")
        except ConnectionResetError:
            pass  # the page went away
        finally:
            hub.drop(stream)
        return response

    async def run_hub(app: web.Application):
        task = asyncio.create_task(hub.run())
        yield
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def close_streams(app: web.Application) -> None:
        hub.close_all()

    async def health(request: web.Request) -> web.Response:
        """503 when the bot or the scheduler has stopped working."""
        return web.Response(text="ok") if healthy() else web.Response(status=503, text="stuck")

    app = web.Application(middlewares=[headers, guard], client_max_size=64 * 1024)
    app[HUB] = hub
    app.cleanup_ctx.append(run_hub)
    app.on_shutdown.append(close_streams)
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
        web.post("/api/tasks/{task_id}/snooze", snooze),
        web.post("/api/commands/{token}", run_plan),
        web.get("/api/settings", get_settings),
        web.patch("/api/settings", patch_settings),
        web.get("/api/calendar", calendar_info),
        web.post("/api/calendar/new", calendar_new),
        web.get("/cal/{token}.ics", calendar_feed),
        web.post("/api/lists", add_list),
        web.post("/api/lists/{list_id}/share", share_list),
        web.post("/api/lists/{list_id}/quick", quick_list),
        web.post("/api/lists/{list_id}/items", add_items),
        web.post("/api/lists/{list_id}/clear", clear_bought),
        web.get("/api/events", events),
        web.post("/api/push/subscribe", subscribe),
        web.post("/api/push/unsubscribe", unsubscribe),
        web.get("/health", health),
        web.get("/{path:.*}", page),
    ])
    return app

