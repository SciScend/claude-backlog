"""SQLite storage: schema, migrations and a change counter.

Every process (the service, the runner thread, the CLI) opens its own
connection. WAL mode lets them read and write side by side. Each write bumps
``meta.revision``, which the board watches to know when to refresh.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from claude_backlog import paths

__all__ = ["SCHEMA_VERSION", "NewerDatabase", "connect", "is_newer", "why_not_open",
           "transaction", "revision", "now"]

SCHEMA_VERSION = 31
# How long a process waits for another one that writes.
BUSY_SECONDS = 30


class NewerDatabase(RuntimeError):
    """A newer version of the program has migrated the database."""


def _one_limit(conn) -> None:
    """Schema 17: "Max 5-hour windows" is the total for a task (design section
    4, "How long a task may work"). It was per attempt, next to a number of
    attempts (max_attempts, no longer used): their product is the total. A
    missing one counts with its default then; "auto" (and an empty setting,
    no limit) becomes the default. windows_used: what the attempts used since
    the count began, NULL for a new count, as for the tasks from before."""
    conn.execute("ALTER TABLE tasks ADD COLUMN windows_used INTEGER")
    saved = {key: json.loads(value) for key, value in conn.execute(
        "SELECT key, value FROM settings WHERE key IN ('max_windows', 'max_attempts')")}
    windows, attempts = saved.get("max_windows", "2"), saved.get("max_attempts", 3)

    def total(windows, attempts):
        windows = str(windows)
        return int(windows) * int(attempts) if windows.isdigit() and int(windows) else None

    for row in conn.execute("SELECT id, max_windows, max_attempts FROM tasks WHERE "
                            "max_windows IS NOT NULL OR max_attempts IS NOT NULL"
                            ).fetchall():
        conn.execute("UPDATE tasks SET max_windows = ? WHERE id = ?",
                     (total(row[1] or windows, row[2] or attempts), row[0]))
    conn.execute("DELETE FROM settings WHERE key IN ('max_windows', 'max_attempts')")
    both = total(windows, attempts)
    if saved and both:
        conn.execute("INSERT INTO settings (key, value) VALUES ('max_windows', ?)",
                     (json.dumps(both),))


def _history(conn) -> None:
    """Schema 18: the history of the usage (design section 5). An older attempt
    whose waits were recorded gets its working time; the others, and those cut
    short (no exit code, so their end is not known), have none."""
    for column in ("weight REAL", "window_spent REAL", "worked REAL", "model TEXT",
                   "effort TEXT"):
        conn.execute(f"ALTER TABLE runs ADD COLUMN {column}")
    conn.execute("UPDATE runs SET worked = MAX(0, ended_at - started_at - waited) "
                 "WHERE waited IS NOT NULL AND ended_at IS NOT NULL "
                 "AND exit_code IS NOT NULL")
    conn.execute("""
    CREATE TABLE windows (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        agent TEXT NOT NULL,
        resets_at REAL NOT NULL,
        five_hour_pct REAL,
        read_at REAL,
        weekly_pct REAL,
        weekly_read_at REAL,
        weekly_resets REAL,
        weekly_line REAL,
        window_cost REAL,
        window_limit REAL,
        window_margin REAL,
        could_start INTEGER,
        could_start_code TEXT,
        minutes_worked REAL,
        minutes_waited REAL,
        minutes_idle REAL,
        minutes_unknown REAL,
        asked_at REAL,
        closed_at REAL,
        UNIQUE (agent, resets_at)
    )""")
    conn.execute("""
    CREATE TABLE activity (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        agent TEXT NOT NULL,
        started_at REAL NOT NULL,
        ended_at REAL NOT NULL,
        state TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX activity_agent ON activity (agent, ended_at)")


def _extra_tasks(conn) -> None:
    """Schema 19: the log of the rule for extra tasks (design section 5, "Extra
    tasks near the end of a window"), and since when it is kept."""
    conn.execute("""
    CREATE TABLE extra_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        window_id INTEGER NOT NULL REFERENCES windows (id),
        agent TEXT NOT NULL,
        at REAL NOT NULL,
        code TEXT,
        code_loose TEXT,
        five_hour_pct REAL,
        rate REAL,
        spare REAL,
        minutes_left REAL,
        loose INTEGER,
        task_id TEXT,
        running INTEGER NOT NULL
    )""")
    conn.execute("CREATE INDEX extra_tasks_window ON extra_tasks (window_id)")
    conn.execute("ALTER TABLE meta ADD COLUMN extra_since REAL")
    conn.execute("UPDATE meta SET extra_since = ?", (time.time(),))


def _only_own_settings(conn) -> None:
    """Schema 26: the table has only values that differ from the default or were
    chosen (design section 3, "Settings"). The page used to save its whole form, so
    a setting nobody touched kept the default of that day. Those equal to the default
    now are removed, which changes nothing today; the others may have been chosen."""
    from claude_backlog.settings import DEFAULTS  # it imports this module

    for key, value in conn.execute("SELECT key, value FROM settings").fetchall():
        value, default = json.loads(value), DEFAULTS.get(key)
        if isinstance(default, str):  # texts are saved without the space around them
            default = default.strip()
        if key in DEFAULTS and value == default:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))


# Columns of tasks that nothing reads or writes any more.
DEAD_COLUMNS = ("threshold", "next_threshold", "spend", "max_attempts", "window_limit",
                "window_budget", "rest_for")


def _one_open_attempt(conn) -> None:
    """Schema 27 (design section 5, "Tables"): the dead columns go, whether I paused a
    task has a column of its own, and a task has at most one open attempt. Of several,
    which an error could leave, the last one stays open; when the others ended is not
    known."""
    if sqlite3.sqlite_version_info >= (3, 35):  # an older one cannot; they do no harm
        for column in DEAD_COLUMNS:
            conn.execute(f"ALTER TABLE tasks DROP COLUMN {column}")
    conn.execute("ALTER TABLE tasks ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
    conn.execute("UPDATE tasks SET paused = 1 WHERE status = 'hold' "
                 "AND note LIKE 'paused by you%'")
    conn.execute("UPDATE runs SET agent = 'claude' WHERE agent IS NULL")
    conn.execute("UPDATE runs SET ended_at = started_at, result = 'interrupted' "
                 "WHERE ended_at IS NULL AND id NOT IN "
                 "(SELECT MAX(id) FROM runs WHERE ended_at IS NULL GROUP BY task_id)")
    conn.execute("CREATE UNIQUE INDEX runs_open ON runs (task_id) WHERE ended_at IS NULL")


def _states(conn) -> None:
    """Schema 28 (design section 5, "Tables"): what a task was when it was archived; for
    those from before, its last attempt says whether it was done. The column paused is
    kept from now on, so it is filled once more from the notes of schema 27. And a
    finished task that went on hold kept its round of attempts, and with it its old
    report: it begins a new round."""
    conn.execute("ALTER TABLE tasks ADD COLUMN archived_from TEXT")
    conn.execute("UPDATE tasks SET archived_from = 'done' WHERE status = 'archived' AND "
                 "(SELECT result FROM runs WHERE task_id = tasks.id "
                 "ORDER BY started_at DESC, id DESC LIMIT 1) = 'done'")
    conn.execute("UPDATE tasks SET paused = (status = 'hold' "
                 "AND COALESCE(note, '') LIKE 'paused by you%')")
    conn.execute("UPDATE tasks SET attempts = 0, finished_at = NULL "
                 "WHERE status IN ('hold', 'queued') AND finished_at IS NOT NULL")


MIGRATIONS = {
    1: """
    CREATE TABLE meta (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        schema_version INTEGER NOT NULL,
        revision INTEGER NOT NULL DEFAULT 0,
        next_task_number INTEGER NOT NULL DEFAULT 1
    );
    INSERT INTO meta (id, schema_version) VALUES (1, 1);

    CREATE TABLE tasks (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        prompt TEXT NOT NULL,
        project_dir TEXT NOT NULL,
        repo_root TEXT,
        subdir TEXT,
        base_branch TEXT,
        base_commit TEXT,
        branch TEXT,
        worktree TEXT,
        status TEXT NOT NULL DEFAULT 'queued',
        priority INTEGER NOT NULL DEFAULT 2,
        position REAL NOT NULL DEFAULT 0,
        model TEXT,
        effort TEXT,
        max_windows TEXT,
        threshold REAL,
        max_attempts INTEGER,
        attempts INTEGER NOT NULL DEFAULT 0,
        note TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        finished_at REAL,
        seen_at REAL
    );
    CREATE INDEX tasks_status ON tasks (status, priority, position);

    CREATE TABLE runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id TEXT NOT NULL REFERENCES tasks (id) ON DELETE CASCADE,
        started_at REAL NOT NULL,
        ended_at REAL,
        exit_code INTEGER,
        result TEXT,
        log_path TEXT,
        trigger TEXT
    );
    CREATE INDEX runs_task ON runs (task_id, started_at);

    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    # A task can start after another task (section 6 of the design).
    2: """
    ALTER TABLE tasks ADD COLUMN after_task TEXT;
    """,
    # The branch the base commit was taken from, when it is not the base branch.
    3: """
    ALTER TABLE tasks ADD COLUMN base_ref TEXT;
    """,
    # Claude writes the prompt in the background from the description: where
    # the task goes afterwards, why the draft failed, and Claude's questions.
    4: """
    ALTER TABLE tasks ADD COLUMN description TEXT;
    ALTER TABLE tasks ADD COLUMN draft_target TEXT;
    ALTER TABLE tasks ADD COLUMN draft_error TEXT;
    ALTER TABLE tasks ADD COLUMN questions TEXT;
    """,
    # A task made to resolve a merge conflict: the branch it merges into its own.
    5: """
    ALTER TABLE tasks ADD COLUMN merge_ref TEXT;
    """,
    # When a draft stopped by a usage limit is tried again by itself.
    6: """
    ALTER TABLE tasks ADD COLUMN draft_retry_at REAL;
    """,
    # Several tasks at once: each attempt's budget of the weekly pool, and
    # what it spent of it.
    7: """
    ALTER TABLE tasks ADD COLUMN spend TEXT;
    ALTER TABLE runs ADD COLUMN spent REAL;
    """,
    # A task's own threshold for the next week (nightshift's --next-threshold).
    8: """
    ALTER TABLE tasks ADD COLUMN next_threshold REAL;
    """,
    # Budgets (design section 4): a weekly budget per task, whether it may
    # use what I leave unused, and when a task whose budget is spent may try
    # again. spend, threshold and next_threshold are no longer used.
    9: """
    ALTER TABLE tasks ADD COLUMN budget REAL;
    ALTER TABLE tasks ADD COLUMN use_leftover INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE tasks ADD COLUMN rest_until REAL;
    """,
    # The 5-hour window limit (design section 4, "Ceilings and budgets").
    10: """
    ALTER TABLE tasks ADD COLUMN window_limit REAL;
    """,
    # Whether an attempt continued the previous attempt's Claude session
    # (design section 6, "Continuing the session"): "continued" or "fresh",
    # and the session id it continued, or why it started fresh.
    11: """
    ALTER TABLE runs ADD COLUMN session TEXT;
    ALTER TABLE runs ADD COLUMN session_note TEXT;
    """,
    # A task's own "Continue the previous session": 1, 0, or NULL for the
    # setting (design section 6, "Continuing the session").
    12: """
    ALTER TABLE tasks ADD COLUMN resume_session INTEGER;
    """,
    # Other agents (design section 15): the task's agent (claude, codex,
    # either; NULL for the setting), the agent an "either" task uses now,
    # and the agent of each attempt.
    13: """
    ALTER TABLE tasks ADD COLUMN agent TEXT;
    ALTER TABLE tasks ADD COLUMN current_agent TEXT;
    ALTER TABLE runs ADD COLUMN agent TEXT;
    """,
    # How long an attempt waited out limits (nightshift's events file), so
    # its time is the time it worked; NULL for older attempts: none known.
    14: """
    ALTER TABLE runs ADD COLUMN waited REAL;
    """,
    # Ceilings and budgets (design section 4): a task's 5-hour budget ("how
    # much"), and which budget a resting task waits for: "week" or "window".
    # tasks.window_limit ("up to where") is no longer used and is not carried
    # over; the setting window_limit is now the common 5-hour ceiling.
    15: """
    ALTER TABLE tasks ADD COLUMN window_budget REAL;
    ALTER TABLE tasks ADD COLUMN rest_for TEXT;
    UPDATE tasks SET rest_for = 'week' WHERE rest_until IS NOT NULL;
    """,
    # A task has no 5-hour budget any more (design section 14, item 16):
    # window_budget and rest_for are no longer used. A task that rested for
    # its 5-hour budget may run again, and so may one that rested for the
    # default weekly budget, which this version raises.
    16: """
    UPDATE tasks SET rest_until = NULL WHERE rest_for = 'window';
    UPDATE tasks SET rest_until = NULL WHERE budget IS NULL
        AND NOT EXISTS (SELECT 1 FROM settings WHERE key = 'budget');
    UPDATE tasks SET rest_for = NULL;
    UPDATE tasks SET note = NULLIF(REPLACE(REPLACE(note,
        '5-hour budget spent; ', ''), '5-hour budget spent', ''), '')
        WHERE note LIKE '5-hour budget spent%';
    """,
    17: _one_limit,
    18: _history,
    19: _extra_tasks,
    # What a task was expected to use when it first started (design section 5,
    # "The forecast"). Tasks from before have none.
    20: """
    CREATE TABLE forecasts (
        task_id TEXT PRIMARY KEY REFERENCES tasks (id) ON DELETE CASCADE,
        at REAL NOT NULL,
        agent TEXT NOT NULL,
        model TEXT,
        effort TEXT,
        mean REAL NOT NULL,
        weight_low REAL NOT NULL,
        weight_high REAL NOT NULL,
        window_low REAL,
        window_high REAL,
        week_low REAL,
        week_high REAL,
        tasks INTEGER NOT NULL,
        own INTEGER NOT NULL
    );
    """,
    # Whether an attempt keeps its list of steps (design section 5, "The list
    # of steps"): [[time, ticked], ...] as JSON; NULL from before that rule.
    21: """
    ALTER TABLE runs ADD COLUMN steps_log TEXT;
    """,
    # The questions of a task's summary that I marked as settled (design section
    # 3, "The task's Choices tab"); key is a hash of the question's text.
    22: """
    CREATE TABLE settled_decisions (
        task_id TEXT NOT NULL REFERENCES tasks (id) ON DELETE CASCADE,
        key TEXT NOT NULL,
        at REAL NOT NULL,
        PRIMARY KEY (task_id, key)
    );
    """,
    # The colors of the projects on the board (design section 3, "Colours of the
    # projects"): active is 1 while the project has an unfinished task.
    23: """
    CREATE TABLE project_colors (
        project_dir TEXT PRIMARY KEY,
        color INTEGER NOT NULL,
        active INTEGER NOT NULL
    );
    """,
    # Every 5-hour window that was used, by the tasks or by me (design section 5,
    # "The windows of the week"). It starts with those in which the queue ran.
    24: """
    CREATE TABLE used_windows (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        agent TEXT NOT NULL,
        resets_at REAL NOT NULL,
        five_hour_pct REAL NOT NULL,
        read_at REAL NOT NULL,
        weekly_resets REAL,
        weekly_first REAL,
        weekly_pct REAL,
        window_cost REAL,
        UNIQUE (agent, resets_at)
    );
    INSERT INTO used_windows (agent, resets_at, five_hour_pct, read_at, weekly_resets,
                              weekly_pct, window_cost)
        SELECT agent, resets_at, five_hour_pct, read_at, weekly_resets, weekly_pct,
               window_cost
        FROM windows WHERE five_hour_pct > 0 AND read_at IS NOT NULL;
    """,
    # Who decides in a task (design section 6, "Deciding or asking"): "auto", "ask" or
    # NULL for the setting; and the mode of each attempt, NULL from before the modes.
    25: """
    ALTER TABLE tasks ADD COLUMN decision_mode TEXT;
    ALTER TABLE runs ADD COLUMN decision_mode TEXT;
    """,
    26: _only_own_settings,
    27: _one_open_attempt,
    28: _states,
    # Who wrote the prompt (design section 5, "Who wrote the prompt"). Of the older
    # ones it is known only that Claude's draft did, a task that resolves a conflict, or
    # the user after a failed draft; the others get tasks.UNKNOWN_AUTHOR.
    29: """
    ALTER TABLE tasks ADD COLUMN written_by TEXT;
    ALTER TABLE tasks ADD COLUMN written_effort TEXT;
    ALTER TABLE tasks ADD COLUMN prompt_edited INTEGER NOT NULL DEFAULT 0;
    UPDATE tasks SET written_by = 'claude' WHERE COALESCE(description, '') != ''
        AND TRIM(prompt) != '' AND questions IS NOT NULL;
    UPDATE tasks SET written_by = 'claude-backlog' WHERE merge_ref IS NOT NULL;
    UPDATE tasks SET written_by = 'unknown' WHERE written_by IS NULL
        AND TRIM(prompt) != '' AND COALESCE(description, '') = '';
    """,
    # The first and the last commit of a task's branch, for when it is deleted (design
    # section 6, "A deleted branch"). The service fills them: this may not need git.
    30: """
    ALTER TABLE tasks ADD COLUMN kept_base TEXT;
    ALTER TABLE tasks ADD COLUMN kept_tip TEXT;
    """,
    # The 5-hour ceiling has an automatic mode: everybody starts on it.
    31: "DELETE FROM settings WHERE key = 'window_limit'",
}


def now() -> float:
    return time.time()


def _version(conn: sqlite3.Connection) -> int:
    """The schema of the database, 0 for an empty one. Raises NewerDatabase when this
    version of the program does not know it."""
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
    ).fetchone()
    if not has_meta:
        return 0
    version = conn.execute("SELECT schema_version FROM meta").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise NewerDatabase(
            f"the backlog database has schema {version}, newer than this version "
            f"of claude-backlog understands ({SCHEMA_VERSION}); upgrade claude-backlog"
        )
    return version


def is_newer(conn: sqlite3.Connection) -> bool:
    """Has a newer version of the program migrated the database that is open here?"""
    try:
        _version(conn)
    except NewerDatabase:
        return True
    return False


def why_not_open(exc: Exception) -> str:
    """Why the running service cannot open the database, for the user."""
    if isinstance(exc, NewerDatabase):
        return "claude-backlog was updated: restart the service"
    return f"the database could not be opened: {exc}"


def _statements(script: str):
    """The statements of a script one by one: executescript() would commit first."""
    part = ""
    for line in script.splitlines(keepends=True):
        part += line
        if sqlite3.complete_statement(part):
            yield part
            part = ""
    if part.strip():
        yield part


def _back_up(path: Path, version: int) -> None:
    """Copy the database to "<name>.schema-<version>". The caller holds the write lock,
    so the copy is what is migrated, and no other process makes one."""
    target = path.with_name(f"{path.name}.schema-{version}")
    part = target.with_name(f"{target.name}.part")
    part.unlink(missing_ok=True)  # of a copy that was cut short
    source = sqlite3.connect(path, timeout=BUSY_SECONDS, isolation_level=None)
    try:
        source.execute("VACUUM INTO ?", (str(part),))
    finally:
        source.close()
    with open(part, "rb+") as copy:
        os.fsync(copy.fileno())  # VACUUM INTO does not
    part.replace(target)


def _migrate(conn: sqlite3.Connection, path: Path) -> None:
    """Bring the database to SCHEMA_VERSION, in one transaction: a process that dies in
    it leaves the database as it was, and of several processes one migrates. Foreign
    keys must be off: with them, a migration that rebuilds a table (DROP TABLE) would
    delete the rows that refer to it."""
    if _version(conn) == SCHEMA_VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = _version(conn)  # another process may have been faster
        if 0 < current < SCHEMA_VERSION:
            _back_up(path, current)
        # Rows that refer to nothing already are no reason not to open.
        orphans = len(conn.execute("PRAGMA foreign_key_check").fetchall())
        for version in range(current + 1, SCHEMA_VERSION + 1):
            step = MIGRATIONS[version]
            if callable(step):
                step(conn)
            else:
                for statement in _statements(step):
                    conn.execute(statement)
            conn.execute("UPDATE meta SET schema_version = ?", (version,))
        if len(conn.execute("PRAGMA foreign_key_check").fetchall()) > orphans:
            raise sqlite3.IntegrityError(
                f"the migration from schema {current} would leave rows that refer to "
                "nothing; the database is as it was")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:  # SQLite ends it itself when the disk is full
            conn.execute("ROLLBACK")
        raise


def _use_wal(conn: sqlite3.Connection) -> None:
    """Several processes that create the database at once: SQLite does not wait for
    the lock here, whatever the timeout."""
    deadline = time.monotonic() + BUSY_SECONDS
    while True:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() > deadline:
                raise
            time.sleep(0.02)


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open the database, creating and migrating it when needed."""
    if path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        path = paths.make_data_dir() / paths.db_path().name
    conn = sqlite3.connect(path, timeout=BUSY_SECONDS, isolation_level=None,
                           check_same_thread=False)
    try:
        conn.row_factory = sqlite3.Row
        _use_wal(conn)
        conn.execute("PRAGMA foreign_keys = OFF")  # see _migrate
        _migrate(conn, path)
        conn.execute("PRAGMA foreign_keys = ON")
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    """A write transaction that also bumps the change counter."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("UPDATE meta SET revision = revision + 1")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def revision(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT revision FROM meta").fetchone()[0]
