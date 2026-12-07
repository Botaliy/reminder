"""Tasks in SQLite. Times are unix seconds (UTC); the local time zone matters
only when a time is shown or parsed.

The bot and the scheduler share one event loop and one connection: every call
here is synchronous, so nothing interleaves inside it. What can interleave is
the gap between reading a task and writing it back while a message is being
sent; the writes that matter check the state they expect (see sent()).
"""

import datetime
import hashlib
import json
import secrets
import sqlite3
from dataclasses import dataclass
from pathlib import Path

OPEN, DONE, CANCELLED = "open", "done", "cancelled"
# How a task comes back after "done" (app.times.next_occurrence); NULL = once.
REPEATS = ("daily", "weekdays", "weekly", "monthly", "yearly")
MAX_EVERY = 99
# "напомни за неделю" at most: the first reminder this many minutes before due_at.
MAX_REMIND_BEFORE = 7 * 24 * 60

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
    done_at     INTEGER,
    repeat      TEXT,                       -- one of REPEATS; NULL = once
    repeat_day  INTEGER,                    -- monthly: the day it was set for (31 stays 31 after a short month)
    list_id     INTEGER,                    -- one of the owner's lists; NULL = none
    someday     INTEGER NOT NULL DEFAULT 0, -- no time on purpose ("когда-нибудь"), not just unsorted
    planned_on  TEXT,                       -- a local date picked for it ("в мой день"), no time
    important   INTEGER NOT NULL DEFAULT 0, -- the star
    notes       TEXT    NOT NULL DEFAULT '',
    checklist   TEXT    NOT NULL DEFAULT '[]', -- JSON: [{"text": ..., "done": bool}]
    copy_of     INTEGER,                    -- a done time of a repeating task: the task it came from
    repeat_every INTEGER NOT NULL DEFAULT 1, -- "каждые 2 недели": 2
    asker_told  INTEGER NOT NULL DEFAULT 0, -- the asker heard it's still not done
    done_by     INTEGER,                    -- who ticked it off or deleted it
    remind_before INTEGER NOT NULL DEFAULT 0, -- minutes before due_at the first reminder goes out
    repeat_mask INTEGER NOT NULL DEFAULT 0  -- weekly on several days: bit i = weekday i (0 = Monday)
);
CREATE INDEX IF NOT EXISTS tasks_due ON tasks (status, next_at);
CREATE INDEX IF NOT EXISTS tasks_assignee ON tasks (assignee_id, status);

-- Each person's lists ("Работа", "Дом", ...): what a task is about.
CREATE TABLE IF NOT EXISTS lists (
    id         INTEGER PRIMARY KEY,
    owner_id   INTEGER NOT NULL,
    name       TEXT    NOT NULL,
    created_at INTEGER NOT NULL,
    quick      INTEGER NOT NULL DEFAULT 0,  -- a «перечень»: things to tick, no time, no "when?"
    cleared_at INTEGER NOT NULL DEFAULT 0,  -- «Убрать купленное»: items ticked before this aren't shown
    UNIQUE (owner_id, name COLLATE NOCASE)
);
-- Who else a list is shared with: they see its tasks and can tick them off.
CREATE TABLE IF NOT EXISTS list_members (
    list_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (list_id, user_id)
);

CREATE TABLE IF NOT EXISTS voice_usage (
    user_id INTEGER NOT NULL,
    day     TEXT    NOT NULL,
    notes   INTEGER NOT NULL DEFAULT 0,
    seconds INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);

CREATE TABLE IF NOT EXISTS ai_usage (
    user_id       INTEGER NOT NULL,
    day           TEXT    NOT NULL,
    requests      INTEGER NOT NULL DEFAULT 0,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);

-- The web app's logins: the page gets a code, the person confirms it in the
-- bot, the page trades it for a session. Only hashes of tokens are kept.
CREATE TABLE IF NOT EXISTS logins (
    code_hash  TEXT    PRIMARY KEY,
    user_id    INTEGER,                     -- NULL until confirmed in the bot
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT    PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);

-- Each person's own settings (app.prefs); NULL = the server's default.
CREATE TABLE IF NOT EXISTS user_settings (
    user_id     INTEGER PRIMARY KEY,
    quiet_start INTEGER,
    quiet_end   INTEGER,
    digest_hour INTEGER,
    review_hour INTEGER,
    channel     TEXT,
    evening_hour INTEGER,
    tz          TEXT                        -- an IANA zone name ("Asia/Tbilisi")
);

-- The secret address of each person's calendar feed (app.calendar).
CREATE TABLE IF NOT EXISTS calendar_feeds (
    user_id INTEGER PRIMARY KEY,
    token   TEXT    NOT NULL UNIQUE
);

-- Browsers that get reminders as push notifications (the PWA).
CREATE TABLE IF NOT EXISTS push_subscriptions (
    endpoint   TEXT    PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    p256dh     TEXT    NOT NULL,
    auth       TEXT    NOT NULL,
    created_at INTEGER NOT NULL
);

-- Whose morning digest went out which day; other once-a-day or once-a-week
-- messages by a prefixed key ("review-2026-W48", "evening-…", "errors-…").
CREATE TABLE IF NOT EXISTS digests (
    user_id INTEGER NOT NULL,
    day     TEXT    NOT NULL,
    PRIMARY KEY (user_id, day)
);

-- What went wrong (app.errors): the newest ones, for /errors.
CREATE TABLE IF NOT EXISTS errors (
    id      INTEGER PRIMARY KEY,
    at      INTEGER NOT NULL,
    source  TEXT    NOT NULL,                -- the logger's name
    summary TEXT    NOT NULL,
    detail  TEXT    NOT NULL DEFAULT '',     -- the traceback
    told    INTEGER NOT NULL DEFAULT 0       -- the admin got a notice that counted it
);
"""

# Columns added after the first release: (table, column, definition).
MIGRATIONS = [
    ("tasks", "repeat", "TEXT"),
    ("tasks", "repeat_day", "INTEGER"),
    ("tasks", "list_id", "INTEGER"),
    ("tasks", "someday", "INTEGER NOT NULL DEFAULT 0"),
    ("tasks", "planned_on", "TEXT"),
    ("tasks", "important", "INTEGER NOT NULL DEFAULT 0"),
    ("tasks", "notes", "TEXT NOT NULL DEFAULT ''"),
    ("tasks", "checklist", "TEXT NOT NULL DEFAULT '[]'"),
    ("tasks", "copy_of", "INTEGER"),
    ("tasks", "repeat_every", "INTEGER NOT NULL DEFAULT 1"),
    ("tasks", "asker_told", "INTEGER NOT NULL DEFAULT 0"),
    ("tasks", "done_by", "INTEGER"),
    ("tasks", "remind_before", "INTEGER NOT NULL DEFAULT 0"),
    ("tasks", "repeat_mask", "INTEGER NOT NULL DEFAULT 0"),
    ("lists", "quick", "INTEGER NOT NULL DEFAULT 0"),
    ("lists", "cleared_at", "INTEGER NOT NULL DEFAULT 0"),
    ("user_settings", "evening_hour", "INTEGER"),
    ("user_settings", "tz", "TEXT"),
]
MAX_NOTES = 4000
MAX_CHECKLIST = 50
MAX_ITEM = 200
# Everyone starts with these; more can be added from the bot or the app.
DEFAULT_LISTS = ("Работа", "Дом", "Покупки", "Личное")
# A list by this name starts as a «перечень» (quick: no time, no "when?").
QUICK_BY_DEFAULT = "покупки"
MAX_LISTS = 30
# «Купленное» under a «перечень» shows at most this many; suggestions, this many.
MAX_BOUGHT = 100
MAX_SUGGESTIONS = 40
MAX_LIST_NAME = 40
# The weekly review also brings up timed tasks this long overdue.
STALE_SECONDS = 24 * 3600
MAX_SUBSCRIPTIONS_PER_USER = 10

LOGIN_SECONDS = 10 * 60
SESSION_SECONDS = 180 * 24 * 3600
# Pending logins are created without signing in: a cap, so nobody can fill the table.
MAX_PENDING_LOGINS = 100
# The error journal keeps this many; a row's text is cut to these lengths.
KEEP_ERRORS = 200
MAX_ERROR_SUMMARY = 300
MAX_ERROR_DETAIL = 4000


# A WHERE part: the task isn't in a quick list («перечень»).
NOT_QUICK = "(list_id IS NULL OR list_id NOT IN (SELECT id FROM lists WHERE quick = 1))"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def first_at(due_at: int | None, before: int, now: int) -> int | None:
    """When the first reminder for due_at goes out: `before` minutes ahead if
    that is still to come, otherwise at the time itself (None: no time)."""
    if due_at is None:
        return None
    early = due_at - before * 60
    return early if before > 0 and early > now else due_at


def repeat_fields(repeat: str | None, every: int, mask: int) -> tuple[int, int]:
    """(repeat_every, repeat_mask) as they are stored. A mask means weekly on
    two days or more; with it, or with "weekdays", the step is always 1 (a
    stale "каждые 2" must not skip every other week of them)."""
    if not repeat:
        return 1, 0
    mask = mask & 0x7F if repeat == "weekly" else 0
    if mask.bit_count() < 2:
        mask = 0
    if repeat == "weekdays" or mask:
        return 1, mask
    return max(1, min(every, MAX_EVERY)), 0


def clamp_before(minutes: int, due_at: int | None) -> int:
    """Minutes ahead to remind: 0..MAX_REMIND_BEFORE, and 0 without a time."""
    return max(0, min(minutes, MAX_REMIND_BEFORE)) if due_at is not None else 0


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
    repeat: str | None = None
    repeat_day: int | None = None
    list_id: int | None = None
    someday: int = 0
    planned_on: str | None = None
    important: int = 0
    notes: str = ""
    checklist: str = "[]"
    copy_of: int | None = None
    repeat_every: int = 1
    asker_told: int = 0
    done_by: int | None = None
    remind_before: int = 0
    repeat_mask: int = 0

    def items(self) -> list[dict]:
        try:
            items = json.loads(self.checklist)
        except ValueError:
            return []
        return items if isinstance(items, list) else []


class Store:
    def __init__(self, path: Path | str):
        # Autocommit: every statement here is a whole change on its own.
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        # SQLite's LIKE ignores case for Latin only: search compares casefolded text.
        self.db.create_function("fold", 1, lambda v: v.casefold() if isinstance(v, str) else v, deterministic=True)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        for table, column, definition in MIGRATIONS:
            columns = {row["name"] for row in self.db.execute(f"PRAGMA table_info({table})")}
            if column not in columns:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                if (table, column) == ("lists", "quick"):
                    # Shopping lists that existed before quick lists did become ones.
                    self.db.execute("UPDATE lists SET quick = 1 WHERE fold(name) = ?", (QUICK_BY_DEFAULT,))

    @staticmethod
    def _task(row: sqlite3.Row) -> Task:
        return Task(**dict(row))

    def add(
        self, owner_id: int, assignee_id: int, text: str, due_at: int | None, now: int, repeat: str | None = None,
        list_id: int | None = None, someday: bool = False, important: bool = False, every: int = 1,
        remind_before: int = 0, repeat_mask: int = 0,
    ) -> Task:
        every, repeat_mask = repeat_fields(repeat, every, repeat_mask)
        before = clamp_before(remind_before, due_at)
        cur = self.db.execute(
            """INSERT INTO tasks (owner_id, assignee_id, text, due_at, next_at, created_at, repeat, list_id, someday, important,
                                  repeat_every, remind_before, repeat_mask)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (owner_id, assignee_id, text, due_at, first_at(due_at, before, now), now, repeat, list_id,
             int(someday and due_at is None), int(important), every, before, repeat_mask),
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

    def by_reminder(self, user_id: int, msg_id: int) -> Task | None:
        """The task whose live reminder is this message in this person's chat."""
        row = self.db.execute(
            "SELECT * FROM tasks WHERE assignee_id = ? AND msg_id = ? ORDER BY id DESC LIMIT 1", (user_id, msg_id)
        ).fetchone()
        return self._task(row) if row else None

    def open_asked_by(self, user_id: int) -> list[Task]:
        """Open tasks someone set for other people."""
        rows = self.db.execute(
            """SELECT * FROM tasks WHERE owner_id = ? AND assignee_id != ? AND status = ?
               ORDER BY due_at IS NULL, due_at, id""",
            (user_id, user_id, OPEN),
        )
        return [self._task(r) for r in rows]

    def due(self, now: int) -> list[Task]:
        rows = self.db.execute(
            "SELECT * FROM tasks WHERE status = ? AND next_at <= ? ORDER BY next_at", (OPEN, now)
        )
        return [self._task(r) for r in rows]

    def set_due(self, task_id: int, due_at: int | None, now: int) -> bool:
        """A new time for the task (None: no time, and nothing to remind ahead
        of); the reminders start over."""
        task = self.get(task_id)
        if not task or task.status != OPEN:
            return False
        before = clamp_before(task.remind_before, due_at)
        cur = self.db.execute(
            """UPDATE tasks SET due_at = ?, next_at = ?, nags = 0, repeat_day = NULL, asker_told = 0, remind_before = ?,
                   someday = CASE WHEN ? IS NULL THEN someday ELSE 0 END
               WHERE id = ? AND status = ?""",
            (due_at, first_at(due_at, before, now), before, due_at, task_id, OPEN),
        )
        return cur.rowcount > 0

    def set_remind_before(self, task_id: int, minutes: int, now: int) -> bool:
        """How long ahead to remind. The next reminder moves only while none
        went out for this time yet: a task already nagging keeps nagging."""
        task = self.get(task_id)
        if not task or task.status != OPEN:
            return False
        before = clamp_before(minutes, task.due_at)
        next_at = task.next_at
        if task.due_at is not None and task.due_at > now and task.nags == 0:
            next_at = first_at(task.due_at, before, now)
        cur = self.db.execute(
            "UPDATE tasks SET remind_before = ?, next_at = ? WHERE id = ? AND status = ?", (before, next_at, task_id, OPEN),
        )
        return cur.rowcount > 0

    def snooze(self, task_id: int, until: int) -> bool:
        """Remind again at `until`; the task keeps its time, the nagging starts over."""
        cur = self.db.execute(
            "UPDATE tasks SET next_at = ?, nags = 0 WHERE id = ? AND status = ?", (until, task_id, OPEN)
        )
        return cur.rowcount > 0

    def sent(self, task_id: int, was_next_at: int, msg_id: int | None, next_at: int, count: bool = True) -> bool:
        """A reminder went out: schedule the next one. count=False: an early
        one ("встреча через час"), the nagging hasn't started.

        Only if the task is still where the scheduler found it: someone may
        have pressed "done" or snoozed it (on an older message) while this one
        was being sent, and that must win, not be overwritten with a nag.
        """
        cur = self.db.execute(
            # msg_id None: it went out as a push only, the last Telegram message stays.
            """UPDATE tasks SET nags = nags + ?, msg_id = COALESCE(?, msg_id), next_at = ?
               WHERE id = ? AND status = ? AND next_at = ?""",
            (int(count), msg_id, next_at, task_id, OPEN, was_next_at),
        )
        return cur.rowcount > 0

    def retry_later(self, task_id: int, was_next_at: int, next_at: int) -> None:
        """Sending failed (Telegram down, the bot blocked): try again later."""
        self.db.execute(
            "UPDATE tasks SET next_at = ? WHERE id = ? AND status = ? AND next_at = ?",
            (next_at, task_id, OPEN, was_next_at),
        )

    def finish(self, task_id: int, status: str, now: int, by: int | None = None) -> bool:
        """Done or cancelled (by whom); False if it was finished already."""
        cur = self.db.execute(
            "UPDATE tasks SET status = ?, done_at = ?, next_at = NULL, done_by = ? WHERE id = ? AND status = ?",
            (status, now, by, task_id, OPEN),
        )
        return cur.rowcount > 0

    def _mine_or_shared(self, user_id: int) -> tuple[str, list]:
        """A WHERE part: tasks I do, asked for, or that sit in a list shared with me."""
        shared = sorted(self.shared_list_ids(user_id))
        marks = ", ".join("?" * len(shared)) or "NULL"
        return f"(assignee_id = ? OR owner_id = ? OR list_id IN ({marks}))", [user_id, user_id, *shared]

    def done_for(self, user_id: int, limit: int = 50, offset: int = 0) -> list[Task]:
        """Finished tasks someone did or asked for (or in a shared list), latest first."""
        where, args = self._mine_or_shared(user_id)
        rows = self.db.execute(
            f"SELECT * FROM tasks WHERE {where} AND status = ? ORDER BY done_at DESC, id DESC LIMIT ? OFFSET ?",
            (*args, DONE, limit, offset),
        )
        return [self._task(r) for r in rows]

    def done_since(self, user_id: int, since: int) -> int:
        """How many of someone's tasks were done since then; each done time of a repeating one counts."""
        row = self.db.execute(
            "SELECT COUNT(*) FROM tasks WHERE assignee_id = ? AND status = ? AND done_at >= ?", (user_id, DONE, since),
        ).fetchone()
        return row[0]

    def open_shared(self, user_id: int) -> list[Task]:
        """Other people's open tasks in lists shared with me (or that I share)."""
        shared = sorted(self.shared_list_ids(user_id))
        if not shared:
            return []
        rows = self.db.execute(
            f"""SELECT * FROM tasks WHERE status = ? AND assignee_id != ? AND owner_id != ?
                    AND list_id IN ({", ".join("?" * len(shared))})
                ORDER BY due_at IS NULL, due_at, id""",
            (OPEN, user_id, user_id, *shared),
        )
        return [self._task(r) for r in rows]

    def can_touch(self, user_id: int, task: Task) -> bool:
        """Mine, asked by me, or in a list shared with me."""
        return user_id in (task.owner_id, task.assignee_id) or (
            task.list_id is not None and task.list_id in self.shared_list_ids(user_id)
        )

    def set_repeat(self, task_id: int, repeat: str | None, every: int = 1, mask: int = 0) -> bool:
        every, mask = repeat_fields(repeat, every, mask)
        cur = self.db.execute(
            "UPDATE tasks SET repeat = ?, repeat_every = ?, repeat_mask = ?, repeat_day = NULL WHERE id = ? AND status = ?",
            (repeat, every, mask, task_id, OPEN),
        )
        return cur.rowcount > 0

    def set_assignee(self, task_id: int, assignee_id: int, now: int) -> bool:
        """Someone else gets the reminders now, from the start; the old reminder
        message is in the previous person's chat, so it's forgotten."""
        task = self.get(task_id)
        if not task or task.status != OPEN:
            return False
        cur = self.db.execute(
            "UPDATE tasks SET assignee_id = ?, next_at = ?, nags = 0, msg_id = NULL WHERE id = ? AND status = ?",
            (assignee_id, first_at(task.due_at, task.remind_before, now), task_id, OPEN),
        )
        return cur.rowcount > 0

    def advance(
        self, task_id: int, next_due: int, now: int, repeat_day: int | None = None, by: int | None = None,
    ) -> int | None:
        """A repeating task is done this time: a done copy goes to history and
        the task itself moves to its next time. Returns the copy's id (to undo
        it with), None if the task wasn't open."""
        self.db.execute("BEGIN")
        try:
            cur = self.db.execute(
                """INSERT INTO tasks (owner_id, assignee_id, text, due_at, nags, status, created_at, done_at, list_id,
                                      important, notes, checklist, copy_of, done_by, repeat_day)
                   SELECT owner_id, assignee_id, text, due_at, nags, ?, created_at, ?, list_id,
                          important, notes, checklist, id, ?, repeat_day FROM tasks
                   WHERE id = ? AND status = ? AND repeat IS NOT NULL""",
                (DONE, now, by, task_id, OPEN),
            )
            copy_id = cur.lastrowid if cur.rowcount else None
            if copy_id:
                task = Task(**dict(self.db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()))
                # The next time starts with the checklist unticked, and the asker may hear about it again.
                items = [{**i, "done": False} for i in task.items()]
                self.db.execute(
                    """UPDATE tasks SET due_at = ?, next_at = ?, nags = 0, repeat_day = ?, checklist = ?, asker_told = 0
                       WHERE id = ?""",
                    (next_due, first_at(next_due, task.remind_before, now), repeat_day,
                     json.dumps(items, ensure_ascii=False), task_id),
                )
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return copy_id

    def undo_advance(self, copy_id: int, now: int, nag_at: int) -> int | None:
        """Undo "done" on a repeating task: the task goes back to the time the
        copy was done for, and the copy leaves the history. Only the latest
        copy, and only while the task is still open and repeating. Returns the
        task's id, None if it can't be undone."""
        self.db.execute("BEGIN")
        try:
            copy = self.get(copy_id)
            task = self.get(copy.copy_of) if copy and copy.copy_of is not None and copy.status == DONE else None
            latest = self.db.execute("SELECT MAX(id) FROM tasks WHERE copy_of = ?", (task.id,)).fetchone()[0] if task else None
            if not copy or not task or task.status != OPEN or not task.repeat or latest != copy.id or copy.due_at is None:
                self.db.execute("ROLLBACK")
                return None
            first = first_at(copy.due_at, task.remind_before, now)
            self.db.execute(
                """UPDATE tasks SET due_at = ?, repeat_day = ?, checklist = ?, nags = 0, asker_told = 0, next_at = ?
                   WHERE id = ?""",
                (copy.due_at, copy.repeat_day, copy.checklist, first if first and first > now else nag_at, task.id),
            )
            self.db.execute("DELETE FROM tasks WHERE id = ?", (copy.id,))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return task.id

    def set_text(self, task_id: int, text: str) -> bool:
        cur = self.db.execute("UPDATE tasks SET text = ? WHERE id = ? AND status = ?", (text, task_id, OPEN))
        return cur.rowcount > 0

    def reopen(self, task_id: int, now: int, nag_at: int) -> bool:
        """Undo "done" or "delete": reminders come back — at its time if that's
        still ahead, at nag_at if it has passed (undoing a missed tap must not
        silence the task for good)."""
        task = self.get(task_id)
        if not task or task.status == OPEN or task.copy_of is not None:
            return False
        first = first_at(task.due_at, task.remind_before, now)
        cur = self.db.execute(
            "UPDATE tasks SET status = ?, done_at = NULL, nags = 0, next_at = ? WHERE id = ? AND status != ? AND copy_of IS NULL",
            (OPEN, None if first is None else first if first > now else nag_at, task_id, OPEN),
        )
        return cur.rowcount > 0

    def set_list(self, task_id: int, list_id: int | None) -> bool:
        cur = self.db.execute("UPDATE tasks SET list_id = ? WHERE id = ? AND status = ?", (list_id, task_id, OPEN))
        return cur.rowcount > 0

    def set_fields(self, task_id: int, **fields: object) -> bool:
        """planned_on, important, notes, checklist: plain values, no side effects."""
        allowed = {"planned_on", "important", "notes", "checklist"}
        assert fields and set(fields) <= allowed
        sets = ", ".join(f"{k} = ?" for k in fields)
        cur = self.db.execute(
            f"UPDATE tasks SET {sets} WHERE id = ? AND status = ?", (*fields.values(), task_id, OPEN)
        )
        return cur.rowcount > 0

    def search(self, user_id: int, query: str, limit: int = 50) -> list[Task]:
        """Mine, asked by me or in a shared list, open or done, by text, notes or checklist."""
        like = "%" + query.casefold().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where, args = self._mine_or_shared(user_id)
        rows = self.db.execute(
            f"""SELECT * FROM tasks WHERE {where} AND status != ?
                   AND (fold(text) LIKE ? ESCAPE '\\' OR fold(notes) LIKE ? ESCAPE '\\'
                        OR fold(checklist) LIKE ? ESCAPE '\\')
               ORDER BY status = ? DESC, COALESCE(done_at, created_at) DESC LIMIT ?""",
            (*args, CANCELLED, like, like, like, OPEN, limit),
        )
        return [self._task(r) for r in rows]

    def set_someday(self, task_id: int, someday: bool) -> bool:
        """Only a task without a time can be "когда-нибудь"."""
        cur = self.db.execute(
            "UPDATE tasks SET someday = ? WHERE id = ? AND status = ? AND due_at IS NULL",
            (int(someday), task_id, OPEN),
        )
        return cur.rowcount > 0

    def to_review(self, user_id: int, now: int) -> list[Task]:
        """For the weekly review: the inbox first, then long-overdue, then "когда-нибудь".
        Items of quick lists aren't the inbox: they're ticked off, not sorted."""
        rows = self.db.execute(
            f"""SELECT * FROM tasks WHERE assignee_id = ? AND status = ? AND {NOT_QUICK}
                   AND (due_at IS NULL OR (due_at < ? AND repeat IS NULL))
               ORDER BY CASE WHEN due_at IS NOT NULL THEN 1 WHEN someday THEN 2 ELSE 0 END, created_at, id""",
            (user_id, OPEN, now - STALE_SECONDS),
        )
        return [self._task(r) for r in rows]

    def left_today(self, user_id: int, now: int, today: str) -> list[Task]:
        """For the evening wrap-up: one-off tasks whose time has passed, and
        ones planned for today or before, still open. Repeating ones come back
        by themselves, quick lists' items aren't for a day."""
        rows = self.db.execute(
            f"""SELECT * FROM tasks WHERE assignee_id = ? AND status = ? AND repeat IS NULL AND {NOT_QUICK}
                   AND ((due_at IS NOT NULL AND due_at < ?) OR (due_at IS NULL AND planned_on <= ?))
               ORDER BY due_at IS NULL, due_at, id""",
            (user_id, OPEN, now, today),
        )
        return [self._task(r) for r in rows]

    def copies_of(self, task_id: int) -> list[Task]:
        """The done times of a repeating task, the latest occurrence first."""
        rows = self.db.execute(
            "SELECT * FROM tasks WHERE copy_of = ? AND status = ? AND due_at IS NOT NULL ORDER BY due_at DESC, id DESC",
            (task_id, DONE),
        )
        return [self._task(r) for r in rows]

    # --- lists ------------------------------------------------------------

    def lists_of(self, user_id: int, now: int = 0) -> list[dict]:
        """The person's own lists (the default ones the first time), then the
        ones shared with them: {id, name, owner_id, members}."""
        if not self.db.execute("SELECT 1 FROM lists WHERE owner_id = ? LIMIT 1", (user_id,)).fetchone():
            for name in DEFAULT_LISTS:
                self.db.execute(
                    "INSERT OR IGNORE INTO lists (owner_id, name, created_at, quick) VALUES (?, ?, ?, ?)",
                    (user_id, name, now, int(name.casefold() == QUICK_BY_DEFAULT)),
                )
        rows = self.db.execute(
            """SELECT id, name, owner_id, quick FROM lists WHERE owner_id = ?
               UNION ALL
               SELECT l.id, l.name, l.owner_id, l.quick FROM lists l JOIN list_members m ON m.list_id = l.id
               WHERE m.user_id = ?""",
            (user_id, user_id),
        ).fetchall()
        members: dict[int, list[int]] = {}
        ids = [r["id"] for r in rows]
        if ids:
            for list_id, member in self.db.execute(
                f"SELECT list_id, user_id FROM list_members WHERE list_id IN ({', '.join('?' * len(ids))}) ORDER BY user_id", ids,
            ):
                members.setdefault(list_id, []).append(member)
        own = sorted((r for r in rows if r["owner_id"] == user_id), key=lambda r: r["id"])
        shared = sorted((r for r in rows if r["owner_id"] != user_id), key=lambda r: r["id"])
        return [{**dict(r), "quick": bool(r["quick"]), "members": members.get(r["id"], [])} for r in own + shared]

    def set_list_quick(self, list_id: int, by: int, on: bool) -> bool:
        """Only the owner makes a list a «перечень» or an ordinary one again."""
        cur = self.db.execute("UPDATE lists SET quick = ? WHERE id = ? AND owner_id = ?", (int(on), list_id, by))
        return cur.rowcount > 0

    def bought(self, list_ids: list[int], since: int) -> list[Task]:
        """Items ticked off in these «перечни» since then and since each list
        was last cleared, the latest first: «Купленное» under the list."""
        if not list_ids:
            return []
        rows = self.db.execute(
            f"""SELECT t.* FROM tasks t JOIN lists l ON l.id = t.list_id
                WHERE t.list_id IN ({", ".join("?" * len(list_ids))}) AND t.status = ? AND t.copy_of IS NULL
                    AND t.due_at IS NULL AND t.done_at >= ? AND t.done_at > l.cleared_at
                ORDER BY t.done_at DESC, t.id DESC LIMIT ?""",
            (*list_ids, DONE, since, MAX_BOUGHT),
        )
        return [self._task(r) for r in rows]

    def clear_bought(self, list_id: int, now: int) -> None:
        self.db.execute("UPDATE lists SET cleared_at = ? WHERE id = ?", (now, list_id))

    def frequent(self, list_id: int, since: int, limit: int = MAX_SUGGESTIONS) -> list[str]:
        """What goes into a «перечень» most often (ticked or still open, not
        deleted), the latest spelling of each: suggestions while typing."""
        rows = self.db.execute(
            """SELECT text FROM tasks WHERE list_id = ? AND status != ? AND due_at IS NULL AND created_at >= ?
               ORDER BY id DESC LIMIT 2000""",
            (list_id, CANCELLED, since),
        )
        counts: dict[str, int] = {}
        spelling: dict[str, str] = {}
        for (text,) in rows:
            key = text.casefold()
            counts[key] = counts.get(key, 0) + 1
            spelling.setdefault(key, text)
        top = sorted(counts, key=lambda k: -counts[k])[:limit]
        return [spelling[k] for k in top]

    def quick_list_ids(self) -> set[int]:
        return {row[0] for row in self.db.execute("SELECT id FROM lists WHERE quick = 1")}

    def shared_list_ids(self, user_id: int) -> set[int]:
        """Lists with more than one person in them, that this person is in."""
        rows = self.db.execute(
            """SELECT list_id FROM list_members WHERE user_id = ?
               UNION SELECT m.list_id FROM list_members m JOIN lists l ON l.id = m.list_id WHERE l.owner_id = ?""",
            (user_id, user_id),
        )
        return {row[0] for row in rows}

    def list_members(self, list_id: int) -> list[int]:
        """Everyone in a list: the owner first."""
        row = self.db.execute("SELECT owner_id FROM lists WHERE id = ?", (list_id,)).fetchone()
        if not row:
            return []
        others = [r[0] for r in self.db.execute("SELECT user_id FROM list_members WHERE list_id = ? ORDER BY user_id", (list_id,))]
        return [row[0], *others]

    def share_list(self, list_id: int, by: int, user_id: int) -> bool:
        """Only the owner shares; True if it's new for that person."""
        if user_id == by or not self.db.execute("SELECT 1 FROM lists WHERE id = ? AND owner_id = ?", (list_id, by)).fetchone():
            return False
        cur = self.db.execute("INSERT OR IGNORE INTO list_members (list_id, user_id) VALUES (?, ?)", (list_id, user_id))
        return cur.rowcount > 0

    def unshare_list(self, list_id: int, by: int, user_id: int) -> bool:
        """The owner removes anyone; a member can leave."""
        owner = self.db.execute("SELECT owner_id FROM lists WHERE id = ?", (list_id,)).fetchone()
        if not owner or by not in (owner[0], user_id):
            return False
        cur = self.db.execute("DELETE FROM list_members WHERE list_id = ? AND user_id = ?", (list_id, user_id))
        return cur.rowcount > 0

    def add_list(self, user_id: int, name: str, now: int) -> dict | None:
        """The new list, or the existing one by that name; None if there are too many."""
        name = " ".join(name.split())[:MAX_LIST_NAME]
        own = [lst for lst in self.lists_of(user_id, now) if lst["owner_id"] == user_id]
        existing = [lst for lst in own if lst["name"].casefold() == name.casefold()]
        if existing:
            return existing[0]
        if not name or len(own) >= MAX_LISTS:
            return None
        cur = self.db.execute("INSERT INTO lists (owner_id, name, created_at) VALUES (?, ?, ?)", (user_id, name, now))
        return {"id": cur.lastrowid, "name": name, "owner_id": user_id, "quick": False, "members": []}

    def list_name(self, list_id: int | None) -> str | None:
        if list_id is None:
            return None
        row = self.db.execute("SELECT name FROM lists WHERE id = ?", (list_id,)).fetchone()
        return row[0] if row else None

    def list_names(self) -> dict[int, str]:
        """Every list's name by id (a task for me can be in the asker's list)."""
        return {row[0]: row[1] for row in self.db.execute("SELECT id, name FROM lists")}

    def list_counts(self, user_id: int) -> dict[int, int]:
        rows = self.db.execute(
            "SELECT list_id, COUNT(*) FROM tasks WHERE assignee_id = ? AND status = ? AND list_id IS NOT NULL GROUP BY list_id",
            (user_id, OPEN),
        )
        return {row[0]: row[1] for row in rows}

    def list_of(self, user_id: int, list_id: object) -> bool:
        """Whether list_id is one of the person's lists, own or shared with them."""
        if not isinstance(list_id, int) or isinstance(list_id, bool):
            return False
        if self.db.execute("SELECT 1 FROM lists WHERE id = ? AND owner_id = ?", (list_id, user_id)).fetchone():
            return True
        return self.db.execute(
            "SELECT 1 FROM list_members WHERE list_id = ? AND user_id = ?", (list_id, user_id)
        ).fetchone() is not None

    # --- web logins -------------------------------------------------------

    def new_login(self, now: int) -> str | None:
        """A code for the page to show; None if too many are pending."""
        self.db.execute("DELETE FROM logins WHERE expires_at <= ?", (now,))
        if self.db.execute("SELECT COUNT(*) FROM logins").fetchone()[0] >= MAX_PENDING_LOGINS:
            return None
        code = secrets.token_urlsafe(16)
        self.db.execute("INSERT INTO logins (code_hash, expires_at) VALUES (?, ?)", (_hash(code), now + LOGIN_SECONDS))
        return code

    def confirm_login(self, code: str, user_id: int, now: int) -> bool:
        cur = self.db.execute(
            "UPDATE logins SET user_id = ? WHERE code_hash = ? AND user_id IS NULL AND expires_at > ?",
            (user_id, _hash(code), now),
        )
        return cur.rowcount > 0

    def login_state(self, code: str, now: int) -> str:
        """"pending", "gone" (expired or unknown) or a new session token."""
        row = self.db.execute(
            "SELECT user_id, expires_at FROM logins WHERE code_hash = ?", (_hash(code),)
        ).fetchone()
        if row is None or row["expires_at"] <= now:
            return "gone"
        if row["user_id"] is None:
            return "pending"
        # One code, one session: deleted before the session exists.
        cur = self.db.execute("DELETE FROM logins WHERE code_hash = ? AND user_id IS NOT NULL", (_hash(code),))
        if cur.rowcount == 0:
            return "gone"
        token = secrets.token_urlsafe(32)
        self.db.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (_hash(token), row["user_id"], now, now + SESSION_SECONDS),
        )
        return token

    def session_user(self, token: str, now: int) -> int | None:
        row = self.db.execute(
            "SELECT user_id FROM sessions WHERE token_hash = ? AND expires_at > ?", (_hash(token), now)
        ).fetchone()
        return row[0] if row else None

    def end_session(self, token: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token),))

    def end_sessions_of(self, user_id: int) -> int:
        return self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,)).rowcount

    # --- push subscriptions -----------------------------------------------

    def add_subscription(self, user_id: int, endpoint: str, p256dh: str, auth: str, now: int) -> bool:
        """False if the person has too many browsers subscribed already."""
        known = self.db.execute("SELECT 1 FROM push_subscriptions WHERE endpoint = ?", (endpoint,)).fetchone()
        count = self.db.execute("SELECT COUNT(*) FROM push_subscriptions WHERE user_id = ?", (user_id,)).fetchone()[0]
        if not known and count >= MAX_SUBSCRIPTIONS_PER_USER:
            return False
        self.db.execute(
            """INSERT INTO push_subscriptions (endpoint, user_id, p256dh, auth, created_at) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (endpoint) DO UPDATE SET user_id = excluded.user_id, p256dh = excluded.p256dh,
                   auth = excluded.auth""",
            (endpoint, user_id, p256dh, auth, now),
        )
        return True

    def subscriptions_of(self, user_id: int) -> list[dict]:
        rows = self.db.execute("SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE user_id = ?", (user_id,))
        return [dict(r) for r in rows]

    def drop_subscription(self, endpoint: str, user_id: int | None = None) -> None:
        if user_id is None:
            self.db.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
        else:
            self.db.execute("DELETE FROM push_subscriptions WHERE endpoint = ? AND user_id = ?", (endpoint, user_id))

    def digest_sent(self, user_id: int, day: str) -> bool:
        return self.db.execute("SELECT 1 FROM digests WHERE user_id = ? AND day = ?", (user_id, day)).fetchone() is not None

    def overdue_for_askers(self, before: int) -> list[Task]:
        """Tasks set for someone else, due before `before`, still open, the asker not told yet."""
        rows = self.db.execute(
            """SELECT * FROM tasks WHERE status = ? AND owner_id != assignee_id AND due_at < ? AND asker_told = 0
               ORDER BY due_at""",
            (OPEN, before),
        )
        return [self._task(r) for r in rows]

    def mark_asker_told(self, task_id: int) -> None:
        self.db.execute("UPDATE tasks SET asker_told = 1 WHERE id = ?", (task_id,))

    def cleanup(self, now: int, today: str) -> None:
        """Once a day: expired sessions and login codes, old digest marks and AI
        counters, all but the newest errors."""
        self.db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        self.db.execute("DELETE FROM logins WHERE expires_at <= ?", (now,))
        cutoff = (datetime.date.fromisoformat(today) - datetime.timedelta(days=60)).isoformat()
        year, week, _ = datetime.date.fromisoformat(cutoff).isocalendar()
        # A mark is a date, a prefixed date ("evening-2026-11-30") or a week ("review-2026-W48").
        self.db.execute(
            """DELETE FROM digests WHERE (day LIKE 'review-%' AND day < ?)
                   OR (day NOT LIKE 'review-%' AND substr(day, -10) < ?)""",
            (f"review-{year}-W{week:02d}", cutoff),
        )
        self.db.execute("DELETE FROM ai_usage WHERE day < ?", (cutoff,))
        self.db.execute("DELETE FROM voice_usage WHERE day < ?", (cutoff,))
        self.db.execute("DELETE FROM errors WHERE id NOT IN (SELECT id FROM errors ORDER BY id DESC LIMIT ?)", (KEEP_ERRORS,))

    def user_settings(self, user_id: int) -> dict:
        row = self.db.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else {}

    def set_user_settings(self, user_id: int, **fields: object) -> None:
        allowed = {"quiet_start", "quiet_end", "digest_hour", "review_hour", "channel", "evening_hour", "tz"}
        assert fields and set(fields) <= allowed
        self.db.execute("INSERT OR IGNORE INTO user_settings (user_id) VALUES (?)", (user_id,))
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE user_settings SET {sets} WHERE user_id = ?", (*fields.values(), user_id))

    def calendar_token(self, user_id: int, new: bool = False) -> str:
        """The person's calendar feed token; new: a fresh one (the old link dies)."""
        row = self.db.execute("SELECT token FROM calendar_feeds WHERE user_id = ?", (user_id,)).fetchone()
        if row and not new:
            return row[0]
        token = secrets.token_urlsafe(24)
        self.db.execute(
            "INSERT INTO calendar_feeds (user_id, token) VALUES (?, ?) ON CONFLICT (user_id) DO UPDATE SET token = excluded.token",
            (user_id, token),
        )
        return token

    def calendar_user(self, token: str) -> int | None:
        row = self.db.execute("SELECT user_id FROM calendar_feeds WHERE token = ?", (token,)).fetchone()
        return row[0] if row else None

    def mark_digest(self, user_id: int, day: str) -> bool:
        """True the first time for this person and day."""
        cur = self.db.execute("INSERT OR IGNORE INTO digests (user_id, day) VALUES (?, ?)", (user_id, day))
        return cur.rowcount > 0

    # --- AI usage ---------------------------------------------------------

    def voice_notes(self, user_id: int, day: str) -> int:
        row = self.db.execute("SELECT notes FROM voice_usage WHERE user_id = ? AND day = ?", (user_id, day)).fetchone()
        return row[0] if row else 0

    def add_voice(self, user_id: int, day: str, seconds: int) -> None:
        self.db.execute(
            """INSERT INTO voice_usage (user_id, day, notes, seconds) VALUES (?, ?, 1, ?)
               ON CONFLICT (user_id, day) DO UPDATE SET notes = notes + 1, seconds = seconds + excluded.seconds""",
            (user_id, day, seconds),
        )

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

    # --- the error journal ------------------------------------------------

    def add_error(self, at: int, source: str, summary: str, detail: str = "") -> None:
        """The traceback's end is kept: that's where it broke."""
        self.db.execute(
            "INSERT INTO errors (at, source, summary, detail) VALUES (?, ?, ?, ?)",
            (at, source, summary[:MAX_ERROR_SUMMARY], detail[-MAX_ERROR_DETAIL:]),
        )

    def latest_errors(self, limit: int) -> list[dict]:
        rows = self.db.execute("SELECT id, at, source, summary, detail FROM errors ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def errors_since(self, since: int) -> int:
        return self.db.execute("SELECT COUNT(*) FROM errors WHERE at >= ?", (since,)).fetchone()[0]

    def untold_errors(self) -> tuple[int, int]:
        """(how many, the newest id) of the errors no notice has counted yet."""
        row = self.db.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM errors WHERE told = 0").fetchone()
        return row[0], row[1]

    def errors_told(self, up_to_id: int) -> None:
        self.db.execute("UPDATE errors SET told = 1 WHERE id <= ? AND told = 0", (up_to_id,))
