"""What the bot and the web app both do: read a message with the AI (within
the daily budget) and close a task (the live reminder in Telegram follows)."""

import datetime
from collections.abc import Callable

from app import views
from app.config import Settings
from app.db import DONE, Store, Task
from app.parse import Parser, Result
from app.telegram import Telegram


class LimitReached(Exception):
    """The person used up today's AI requests."""


async def read_message(
    store: Store, parser: Parser, settings: Settings, user_id: int, text: str, now: int,
    task_for_when: str | None = None,
) -> Result:
    """Raises LimitReached, or ParseError when the AI doesn't answer."""
    day = datetime.datetime.fromtimestamp(now, settings.tz).date().isoformat()
    if store.ai_requests(user_id, day) >= settings.ai_daily_per_user:
        raise LimitReached
    result = await parser.parse(text, settings.tz, now, task_for_when)
    store.add_ai_usage(user_id, day, result.input_tokens, result.output_tokens)
    return result


def closed_view(status: str) -> Callable[[Task], str]:
    return views.done if status == DONE else views.deleted


async def close_task(store: Store, tg: Telegram, task: Task, status: str, now: int, skip_msg: int | None = None) -> bool:
    """Done or deleted; the reminder message in the chat loses its buttons
    (unless it's skip_msg, the message the button was pressed on)."""
    if not store.finish(task.id, status, now):
        return False
    if task.msg_id and task.msg_id != skip_msg:
        await tg.edit(task.assignee_id, task.msg_id, closed_view(status)(task))
    return True
