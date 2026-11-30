"""One process: the bot reading Telegram and the scheduler sending reminders,
on one event loop and one SQLite connection."""

import asyncio
import logging
import signal

import aiohttp
import anthropic

from app.bot import Bot
from app.config import Settings
from app.db import Store
from app.parse import Parser
from app.scheduler import Scheduler
from app.telegram import Telegram, TelegramError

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
        try:
            await tg.call("setMyCommands", commands=COMMANDS)
        except TelegramError as e:
            log.warning("setMyCommands failed: %s", e)

        bot = Bot(tg, store, Parser(api, settings.ai_model), settings)
        scheduler = Scheduler(store, tg, settings)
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
    await api.close()


if __name__ == "__main__":
    asyncio.run(main())
