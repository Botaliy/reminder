"""Voice messages to text with Groq's Whisper: the bot downloads the voice
note from Telegram, sends the audio here, and treats the text like a typed
message ("завтра в 10 позвонить в банк", or a command).

Only the audio goes to Groq; Telegram's file address (it has the bot token
in it) never leaves this process.
"""

import logging

import aiohttp

log = logging.getLogger("reminders.voice")

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
MAX_TEXT = 1000


class VoiceError(Exception):
    """Groq didn't answer or didn't understand."""


class Transcriber:
    def __init__(self, session: aiohttp.ClientSession, api_key: str, model: str):
        self.session = session
        self.api_key = api_key
        self.model = model

    async def transcribe(self, audio: bytes, filename: str = "voice.ogg") -> str:
        form = aiohttp.FormData()
        form.add_field("file", audio, filename=filename, content_type="audio/ogg")
        form.add_field("model", self.model)
        form.add_field("language", "ru")
        form.add_field("response_format", "json")
        try:
            async with self.session.post(
                URL, data=form, headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                data = await resp.json(content_type=None)
                if resp.status != 200:
                    log.warning("Groq said %s: %s", resp.status, str(data)[:200])
                    raise VoiceError
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            log.warning("Groq failed: %s", type(e).__name__)
            raise VoiceError from None
        return " ".join(str(data.get("text", "")).split())[:MAX_TEXT]
