"""The web app on localhost with made-up tasks: no Telegram, no AI, no .env.

    uv run python scripts/dev_web.py      # then open the printed link (PORT=... to change 8790)

A phrase with "завтра" becomes tomorrow 10:00, "через час" an hour from now,
anything else a task without a time. Nothing is saved.
"""

import asyncio
import datetime
import os
import re
import time

from aiohttp import web

from app.config import Settings
from app.db import Store
from app.parse import Result
from app.times import at_hour
from app.web import build_app

ME, WIFE = 1, 2


class FakeParser:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def parse(self, message, tz, now, task_for_when=None, **kwargs):
        text = re.sub(r"\b(завтра|через час|в \d+)\b", "", message).strip() or message
        due = None
        if "завтра" in message:
            due = at_hour(now, tz, 10, days=1)
        elif "через час" in message:
            due = now + 3600
        return Result(is_task=True, text=text, due_at=due, repeat="daily" if "каждый день" in message else None)


class FakeTelegram:
    async def edit(self, *args, **kwargs):
        pass

    async def send(self, *args, **kwargs):
        return 1


async def main() -> None:
    settings = Settings(bot_token="dev", anthropic_api_key="dev", users=f"{ME}:Я,{WIFE}:Лена", cookie_secure=False, _env_file=None)
    store = Store(":memory:")
    now = int(time.time())
    tz = settings.tz
    store.add(ME, ME, "Позвонить в банк насчёт карты", now - 1800, now - 86400)
    store.sent(1, now - 1800, 0, now + 600)
    store.add(ME, ME, "Забрать посылку на почте", at_hour(now, tz, 19), now)
    store.add(ME, ME, "Оплатить интернет", at_hour(now, tz, 10, days=1), now)
    store.add(ME, ME, "Записаться к стоматологу", at_hour(now, tz, 9, days=4), now)
    shop, home = (next(lst["id"] for lst in store.lists_of(ME, now) if lst["name"] == n) for n in ("Покупки", "Дом"))
    store.add(ME, ME, "Купить фильтр для воды", None, now, list_id=shop)
    for item in ("Молоко", "Хлеб"):
        store.add(ME, ME, item, None, now, list_id=shop)
    # Past trips: suggestions while typing; one bought this morning, in «Купленное».
    for days, items in ((9, ("Молоко", "Яйца", "Сыр", "Бананы")), (5, ("Молоко", "Яйца", "Кофе")), (2, ("Молоко", "Бананы"))):
        for item in items:
            old = store.add(ME, ME, item, None, now - days * 86400, list_id=shop)
            store.finish(old.id, "done", now - days * 86400 + 3600, by=ME)
    bought = store.add(ME, ME, "Огурцы", None, now - 7200, list_id=shop)
    store.finish(bought.id, "done", now - 3600, by=WIFE)
    store.add(ME, ME, "Научиться играть на гитаре", None, now, someday=True)
    store.add(ME, ME, "Починить кран", at_hour(now, tz, 18, days=2), now, list_id=home)
    store.share_list(shop, ME, WIFE)
    store.add(WIFE, WIFE, "Молоко и хлеб", None, now, list_id=shop)
    trip = store.add(ME, ME, "Собраться в отпуск", None, now, important=True)
    store.set_fields(
        trip.id, planned_on=datetime.datetime.fromtimestamp(now, tz).date().isoformat(), notes="Паспорта в верхнем ящике",
        checklist='[{"text": "паспорта", "done": true}, {"text": "зарядки", "done": false}, {"text": "аптечка", "done": false}]',
    )
    store.add(ME, ME, "Вынести мусор", at_hour(now, tz, 9, days=7), now, repeat="weekly")
    # Done three mornings in a row: a streak of 3.
    exercise = store.add(ME, ME, "Зарядка", at_hour(now, tz, 8, days=-3), now - 4 * 86400, repeat="daily")
    for days in (-3, -2, -1):
        store.advance(exercise.id, at_hour(now, tz, 8, days=days + 1), at_hour(now, tz, 8, days=days) + 600)
    store.add(ME, WIFE, "Забрать посылку", at_hour(now, tz, 18, days=1), now)
    store.add(WIFE, ME, "Купить молоко", at_hour(now, tz, 20), now)
    done = store.add(ME, ME, "Вынести мусор", None, now - 7200)
    store.finish(done.id, "done", now - 3600)

    code = store.new_login(now)
    assert code
    store.confirm_login(code, ME, now)
    token = store.login_state(code, now)

    app = build_app(store, FakeParser(settings), FakeTelegram(), settings, "dev_bot")  # type: ignore[arg-type]
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", "8790"))
    await web.TCPSite(runner, "127.0.0.1", port).start()
    print(f"http://localhost:{port}/  — cookie reminders_session={token}", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
