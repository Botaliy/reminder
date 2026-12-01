"""One process: the bot reading Telegram and the scheduler sending reminders,
on one event loop and one SQLite connection."""

import asyncio
import logging
import signal
import sys
import time
from collections.abc import Callable

import aiohttp
import anthropic
from aiohttp import web

from app.bot import Bot
from app.config import Settings
from app.db import Store
from app.errors import install as install_journal
from app.parse import Parser
from app.push import Push
from app.scheduler import Scheduler
from app.telegram import Telegram, TelegramError
from app.voice import Transcriber
from app.web import build_app

log = logging.getLogger("reminders")

# getUpdates long-polls for 50 s, the scheduler ticks every 15 s: well past
# these, something is stuck.
BOT_STALE_SECONDS = 180
SCHEDULER_STALE_SECONDS = 120
# Stuck this long: the process exits, and docker starts it again.
GIVE_UP_SECONDS = 600
PING_SECONDS = 300

COMMANDS = [
    {"command": "list", "description": "Что запланировано"},
    {"command": "help", "description": "Как пользоваться"},
]


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # aiohttp logs request URLs, and the URL carries the bot token.
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    settings = Settings()  # type: ignore[call-arg]  # filled from the environment
    if not settings.allowed:
        log.warning("USERS is empty: the bot answers no one. Strangers' ids show up in this log.")

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    store = Store(settings.data_dir / "reminders.db")
    # Errors also go to the database: /errors, and a daily notice to the admin.
    install_journal(store)
    # A short timeout and one retry: one person's updates are handled one at a
    # time, so a hung API must not hold up their buttons for minutes.
    api = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=20.0, max_retries=1)

    async with aiohttp.ClientSession() as session:
        tg = Telegram(session, settings.bot_token)
        bot_username = (await tg.call("getMe"))["username"]
        await setup_bot(tg, settings)

        parser = Parser(api, settings.ai_model)
        # Push needs the PWA, and the PWA needs its https address (also the VAPID contact).
        push = Push(store, session, settings.data_dir / "vapid.pem", settings.web_url) if settings.web_url else None
        voice = Transcriber(session, settings.groq_api_key, settings.voice_model) if settings.groq_api_key else None
        bot = Bot(tg, store, parser, settings, voice=voice)
        scheduler = Scheduler(store, tg, settings, push=push)
        def healthy() -> bool:
            now = time.time()
            return now - bot.last_ok < BOT_STALE_SECONDS and now - scheduler.last_tick < SCHEDULER_STALE_SECONDS

        app = build_app(store, parser, tg, settings, bot_username, push=push, healthy=healthy)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", settings.web_port).start()
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)

        tasks = [
            asyncio.create_task(bot.run()),
            asyncio.create_task(scheduler.run()),
            asyncio.create_task(watchdog(healthy, session, settings.healthcheck_url)),
        ]
        stopping = asyncio.create_task(stop.wait())
        log.info("Started for %d people", len(settings.allowed))
        # A loop that ended (it never should) or got stuck: exit, docker restarts us.
        done, _ = await asyncio.wait([stopping, *tasks], return_when=asyncio.FIRST_COMPLETED)
        failed = stopping not in done
        for task in [stopping, *tasks]:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        await runner.cleanup()
    await api.close()
    if failed:
        log.error("A loop stopped or got stuck (%s): exiting for a restart", results)
        sys.exit(1)


async def watchdog(healthy: Callable[[], bool], session: aiohttp.ClientSession, ping_url: str) -> None:
    """Pings ping_url while healthy; returns (ending the process) after
    GIVE_UP_SECONDS of not being healthy."""
    stuck_since: float | None = None
    last_ping = 0.0
    while True:
        await asyncio.sleep(60)
        now = time.time()
        if healthy():
            stuck_since = None
            if ping_url and now - last_ping >= PING_SECONDS:
                last_ping = now
                try:
                    async with session.get(ping_url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                        resp.release()
                except (aiohttp.ClientError, TimeoutError) as e:
                    log.warning("Healthcheck ping failed: %s", type(e).__name__)
            continue
        stuck_since = stuck_since or now
        log.warning("Not healthy for %d s", now - stuck_since)
        if now - stuck_since >= GIVE_UP_SECONDS:
            return


async def setup_bot(tg: Telegram, settings: Settings) -> None:
    """The command list, and the menu button that opens the web app."""
    try:
        await tg.call("setMyCommands", commands=COMMANDS)
        if settings.web_url:
            button = {"type": "web_app", "text": "Задачи", "web_app": {"url": settings.web_url}}
        else:
            button = {"type": "commands"}
        await tg.call("setChatMenuButton", menu_button=button)
    except TelegramError as e:
        log.warning("Bot setup failed: %s", e)


if __name__ == "__main__":
    asyncio.run(main())
