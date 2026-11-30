"""The few Bot API calls the app needs, over aiohttp: a whole Telegram library
would be most of the memory for four methods."""

import html
import logging
from typing import Any

import aiohttp

log = logging.getLogger("reminders.telegram")

# Rows of (label, callback data); data "webapp:<url>" opens a Mini App instead.
Buttons = list[list[tuple[str, str]]]


class TelegramError(Exception):
    def __init__(self, method: str, code: int | None, description: str):
        super().__init__(f"{method}: {code} {description}")
        self.code = code


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def keyboard(buttons: Buttons | None) -> dict | None:
    if not buttons:
        return None
    def button(text: str, data: str) -> dict:
        if data.startswith("webapp:"):
            return {"text": text, "web_app": {"url": data.removeprefix("webapp:")}}
        return {"text": text, "callback_data": data}

    return {"inline_keyboard": [[button(t, d) for t, d in row] for row in buttons]}


class Telegram:
    def __init__(self, session: aiohttp.ClientSession, token: str):
        self._session = session
        self._url = f"https://api.telegram.org/bot{token}/"

    async def call(self, method: str, **params) -> Any:
        params = {k: v for k, v in params.items() if v is not None}
        timeout = aiohttp.ClientTimeout(total=params.get("timeout", 0) + 20)
        try:
            async with self._session.post(self._url + method, json=params, timeout=timeout) as resp:
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            # Not str(e): aiohttp's errors carry the URL, and the URL the token.
            raise TelegramError(method, None, type(e).__name__) from None
        if not data.get("ok"):
            raise TelegramError(method, data.get("error_code"), data.get("description", ""))
        return data["result"]

    async def updates(self, offset: int, timeout: int = 50) -> list[dict]:
        return await self.call(
            "getUpdates", offset=offset, timeout=timeout, allowed_updates=["message", "callback_query"]
        )

    async def send(self, chat_id: int, text: str, buttons: Buttons | None = None) -> int:
        message = await self.call(
            "sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
            reply_markup=keyboard(buttons), link_preview_options={"is_disabled": True},
        )
        return message["message_id"]

    async def download(self, file_id: str, max_bytes: int) -> bytes:
        """A file someone sent (a voice note), up to max_bytes."""
        info = await self.call("getFile", file_id=file_id)
        if info.get("file_size", 0) > max_bytes or not info.get("file_path"):
            raise TelegramError("getFile", None, "too big or gone")
        url = self._url.replace("/bot", "/file/bot", 1) + info["file_path"]
        try:
            async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status != 200:
                    raise TelegramError("download", resp.status, "")
                return await resp.content.read(max_bytes + 1)
        except (aiohttp.ClientError, TimeoutError) as e:
            raise TelegramError("download", None, type(e).__name__) from None

    async def typing(self, chat_id: int) -> None:
        """"печатает…" while the AI reads; nice to have, so errors are ignored."""
        try:
            await self.call("sendChatAction", chat_id=chat_id, action="typing")
        except TelegramError:
            pass

    async def edit(self, chat_id: int, message_id: int, text: str, buttons: Buttons | None = None) -> None:
        """Without buttons the old ones go away."""
        try:
            await self.call(
                "editMessageText", chat_id=chat_id, message_id=message_id, text=text, parse_mode="HTML",
                reply_markup=keyboard(buttons), link_preview_options={"is_disabled": True},
            )
        except TelegramError as e:
            # Pressing a button twice edits to the same text: not an error.
            if "not modified" not in str(e):
                log.warning("Edit failed: %s", e)

    async def delete(self, chat_id: int, message_id: int) -> None:
        try:
            await self.call("deleteMessage", chat_id=chat_id, message_id=message_id)
        except TelegramError as e:
            # Older than 48 hours or gone already: the old one just stays.
            log.info("Delete failed: %s", e)

    async def answer(self, callback_id: str, text: str | None = None) -> None:
        try:
            await self.call("answerCallbackQuery", callback_query_id=callback_id, text=text)
        except TelegramError as e:
            log.info("Callback answer failed: %s", e)
