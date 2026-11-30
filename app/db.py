"""Tasks in SQLite. Times are unix seconds (UTC); the local time zone matters
only when a time is shown or parsed.

The bot and the scheduler share one event loop and one connection: every call
here is synchronous, so nothing interleaves inside it. What can interleave is
the gap between reading a task and writing it back while a message is being
sent; the writes that matter check the state they expect (see sent()).
"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

OPEN, DONE, CANCELLED = "open", "done", "cancelled"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY,
    owner_id    INTEGER NOT NULL,           -- who wrote it
    assignee_id INTEGER NOT NULL,           -- who gets reminded
    text        TEXT    NOT NULL,
    due_at      INTEGER,                    -- when it was set for; NULL = no time
    next_at     INTEGER,                    -- when to remind next; NULL = nothing to send
    nags        INTEGER NOT NULL DEFAULT 0, -- reminders sent since due_at / the last snooze
    msg_id      INTEGER,                    -- the last reminder message, to tidy it up
    status      TEXT    NOT NULL DEFAULT 'open',
    created_at  INTEGER NOT NULL,
    done_at     INTEGER
);
CREATE INDEX IF NOT EXISTS tasks_due ON tasks (status, next_at);
CREATE INDEX IF NOT EXISTS tasks_assignee ON tasks (assignee_id, status);

CREATE TABLE IF NOT EXISTS ai_usage (
    user_id       INTEGER NOT NULL,
    day           TEXT    NOT NULL,
    requests      INTEGER NOT NULL DEFAULT 0,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);
"""


@dataclass
class Task:
    id: int
    owner_id: int
    assignee_id: int
    text: str
    due_at: int | None
    next_at: int | None
    nags: int
    msg_id: int | None
    status: str
    created_at: int
    done_at: int | None


class Store:
    def __init__(self, path: Path | str):
        # Autocommit: every statement here is a whole change on its own.
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    @staticmethod
    def _task(row: sqlite3.Row) -> Task:
        return Task(**dict(row))

    def add(self, owner_id: int, assignee_id: int, text: str, due_at: int | None, now: int) -> Task:
        cur = self.db.execute(
            "INSERT INTO tasks (owner_id, assignee_id, text, due_at, next_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (owner_id, assignee_id, text, due_at, due_at, now),
        )
        return self._task(self.db.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone())

    def get(self, task_id: int) -> Task | None:
        row = self.db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task(row) if row else None

    def open_for(self, user_id: int) -> list[Task]:
        """Open tasks someone gets reminded of: timed ones first, soonest first."""
        rows = self.db.execute(
            "SELECT * FROM tasks WHERE assignee_id = ? AND status = ? ORDER BY due_at IS NULL, due_at, id",
            (user_id, OPEN),
        )
        return [self._task(r) for r in rows]

    def due(self, now: int) -> list[Task]:
        rows = self.db.execute(
            "SELECT * FROM tasks WHERE status = ? AND next_at <= ? ORDER BY next_at", (OPEN, now)
        )
        return [self._task(r) for r in rows]

    def set_due(self, task_id: int, due_at: int | None) -> bool:
        """A new time for the task (None: no time); the reminders start over."""
        cur = self.db.execute(
            "UPDATE tasks SET due_at = ?, next_at = ?, nags = 0 WHERE id = ? AND status = ?",
            (due_at, due_at, task_id, OPEN),
        )
        return cur.rowcount > 0

    def snooze(self, task_id: int, until: int) -> bool:
        """Remind again at `until`; the task keeps its time, the nagging starts over."""
        cur = self.db.execute(
            "UPDATE tasks SET next_at = ?, nags = 0 WHERE id = ? AND status = ?", (until, task_id, OPEN)
        )
        return cur.rowcount > 0

    def sent(self, task_id: int, was_next_at: int, msg_id: int, next_at: int) -> bool:
        """A reminder went out: schedule the next one.

        Only if the task is still where the scheduler found it: someone may
        have pressed "done" or snoozed it (on an older message) while this one
        was being sent, and that must win, not be overwritten with a nag.
        """
        cur = self.db.execute(
            "UPDATE tasks SET nags = nags + 1, msg_id = ?, next_at = ? WHERE id = ? AND status = ? AND next_at = ?",
            (msg_id, next_at, task_id, OPEN, was_next_at),
        )
        return cur.rowcount > 0

    def retry_later(self, task_id: int, was_next_at: int, next_at: int) -> None:
        """Sending failed (Telegram down, the bot blocked): try again later."""
        self.db.execute(
            "UPDATE tasks SET next_at = ? WHERE id = ? AND status = ? AND next_at = ?",
            (next_at, task_id, OPEN, was_next_at),
        )

    def finish(self, task_id: int, status: str, now: int) -> bool:
        """Done or cancelled; False if it was finished already."""
        cur = self.db.execute(
            "UPDATE tasks SET status = ?, done_at = ?, next_at = NULL WHERE id = ? AND status = ?",
            (status, now, task_id, OPEN),
        )
        return cur.rowcount > 0

    def ai_requests(self, user_id: int, day: str) -> int:
        row = self.db.execute(
            "SELECT requests FROM ai_usage WHERE user_id = ? AND day = ?", (user_id, day)
        ).fetchone()
        return row[0] if row else 0

    def add_ai_usage(self, user_id: int, day: str, input_tokens: int, output_tokens: int) -> None:
        self.db.execute(
            """INSERT INTO ai_usage (user_id, day, requests, input_tokens, output_tokens) VALUES (?, ?, 1, ?, ?)
               ON CONFLICT (user_id, day) DO UPDATE SET requests = requests + 1,
                   input_tokens = input_tokens + excluded.input_tokens,
                   output_tokens = output_tokens + excluded.output_tokens""",
            (user_id, day, input_tokens, output_tokens),
        )
