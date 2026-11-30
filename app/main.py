"""One process: the bot reading Telegram and the scheduler sending reminders,
on one event loop and one SQLite connection."""

import asyncio
import logging
import signal

import aiohttp
import anthropic
from aiohttp import web

from app.bot import Bot
from app.config import Settings
from app.db import Store
from app.parse import Parser
from app.push import Push
from app.scheduler import Scheduler
from app.telegram import Telegram, TelegramError
from app.web import build_app

log = logging.getLogger("reminders")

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
    api = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)

    async with aiohttp.ClientSession() as session:
        tg = Telegram(session, settings.bot_token)
        bot_username = (await tg.call("getMe"))["username"]
        await setup_bot(tg, settings)

        parser = Parser(api, settings.ai_model)
        # Push needs the PWA, and the PWA needs its https address (also the VAPID contact).
        push = Push(store, session, settings.data_dir / "vapid.pem", settings.web_url) if settings.web_url else None
        bot = Bot(tg, store, parser, settings)
        scheduler = Scheduler(store, tg, settings, push=push)
        app = build_app(store, parser, tg, settings, bot_username, push=push)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", settings.web_port).start()
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)

        tasks = [asyncio.create_task(bot.run()), asyncio.create_task(scheduler.run())]
        log.info("Started for %d people", len(settings.allowed))
        await stop.wait()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await runner.cleanup()
    await api.close()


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
