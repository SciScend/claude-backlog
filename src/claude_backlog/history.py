"""The history of the usage: what each attempt used and how each 5-hour window
ended (design section 5, "The history of the usage").

It is only recorded; nothing is decided from it. The same goes for the rule for
extra tasks near the end of a window (extra.py), which is evaluated here at each
new reading. The recorder is a thread of
the service, apart from the runner: an error in it is logged and the row stays
incomplete.
"""

from __future__ import annotations

import logging
import threading
import time

from claude_backlog import extra, settings, week
from claude_backlog.usage import (
    agent_available,
    ask_usage,
    read_events,
    tail_events,
    worked_seconds,
)

__all__ = ["Recorder", "figures", "last_seen", "slept_between"]

logger = logging.getLogger(__name__)

AGENTS = ("claude", "codex")
FIVE_HOURS = 5 * 3600
# Reset times of one window differ by seconds between sources; the resets of
# two windows are hours apart (as in nightshift's ledger).
SAME_WINDOW_SECONDS = 1800
# How often the recorder looks when nothing changes.
TICK_SECONDS = 30
# The last reading of a window must be from this long before its reset.
LAST_SECONDS = 300
# When there is none this long before the reset, the service asks itself.
ASK_SECONDS = 90
# One more look at the ledger this short before the reset.
FINAL_SECONDS = 5
# How often the ledger is read: for the end of a window, and while the window
# that the queue runs in is not known yet.
FOLLOW_EVERY = 25
DISCOVER_EVERY = 60
# How often it is read near the end of a window, for the rule for extra tasks.
CONSIDER_EVERY = 55
# For the windows of the week the usage is read at least this often, and once more
# this long before the reset of the window, also when no task runs.
WATCH_EVERY = 1200
WATCH_LAST = 120
# The clock ran this much further than the computer: it slept.
SLEPT_SECONDS = 60


def slept_between(wall, monotonic) -> bool:
    """Did the computer sleep, when ``wall`` seconds went by on the clock and
    ``monotonic`` on the one that stops during sleep?"""
    return wall - monotonic > SLEPT_SECONDS


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


# --- attempts ------------------------------------------------------------------


def figures(used, log_path, started, ended) -> dict:
    """What an attempt used, as columns of ``runs``: ``used`` is its run in nightshift's
    --runs-json. ``ended`` is until when it worked, or None when that is not known. The
    model that the session reported replaces the one asked for. Never raises."""
    try:
        # Without events it is not known whether and how long it waited.
        known = ended is not None and read_events(log_path)
        found = {"spent": _number(used.get("spent")), "weight": _number(used.get("weight")),
                 "window_spent": _number(used.get("window_total")),
                 "worked": round(worked_seconds(log_path, started, ended), 3)
                 if known else None}
        if isinstance(used.get("model"), str) and used["model"]:
            found["model"] = used["model"]
        return found
    except Exception:
        logger.exception("could not tell what the attempt of %s used", log_path)
        return {}


def last_seen(conn, run) -> tuple[float, bool]:
    """Until when an attempt worked that ran when the service died: the last time the
    service saw its agent work or wait, else its last event, else its start. And whether
    the computer slept meanwhile."""
    row = conn.execute(
        "SELECT MAX(CASE WHEN state IN ('work', 'wait') THEN ended_at END) AS last, "
        "SUM(state = 'slept') AS slept FROM activity WHERE agent = ? AND ended_at >= ?",
        (run["agent"] or "claude", run["started_at"])).fetchone()
    last = row["last"]
    if last is None:
        times = [_number(event.get("time")) for event in tail_events(run["log_path"])]
        last = max(filter(None, times), default=run["started_at"])
    return min(time.time(), max(last, run["started_at"])), bool(row["slept"])


# --- 5-hour windows ---------------------------------------------------------------


class Recorder:
    """Records the 5-hour windows in which the queue ran.

    ``conn`` gives a database connection for the calling thread. ``runner``
    says what its tasks do (``activity``) and whether one more could run
    (``could_start``). ``share_args`` gives nightshift's options for an agent's
    usage, ``cached`` what the board has read of it, which costs nothing, and
    ``came_back_at`` when the user last came back, or None. ``watch``: read the
    usage also when the queue is off, for the windows of the week. ``on_reading`` gets
    each reading of the usage, also one that it had before.
    """

    def __init__(self, conn, runner, share_args, cached=lambda agent: None,
                 ask=ask_usage, clock=time.time, monotonic=time.monotonic,
                 came_back_at=lambda: None, watch=False,
                 on_reading=lambda agent, data: None):
        self.conn = conn
        self.runner = runner
        self.share_args = share_args
        self.cached = cached
        self.ask = ask
        self.clock = clock
        self.monotonic = monotonic
        self.came_back_at = came_back_at
        self.watch = watch
        self.on_reading = on_reading
        self._watched = {}  # agent -> when the usage was last asked for the week
        self._current = {}  # agent -> (id, state) of its interval going on
        self._seen = None  # (clock, monotonic) of the last look
        self._looked = {}  # agent -> when the ledger was last read
        self._considered = {}  # agent -> the time of the last reading considered
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None

    # --- the thread ---------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="usage-history",
                                        daemon=True)
        self._thread.start()

    def wake(self) -> None:
        """The runner changed: look now."""
        self._wake.set()

    def stop(self, timeout=5) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.tick()
            self._wake.wait(self._pause())
            self._wake.clear()
        self._guarded(self._note_activity, self.clock())

    def _guarded(self, step, *args) -> None:
        try:
            step(*args)
        except Exception:
            logger.exception("could not record the usage history (%s)", step.__name__)

    def _pause(self) -> float:
        """Seconds until the next look: sooner near the end of a window."""
        pause = TICK_SECONDS
        try:
            now = self.clock()
            for row in self._open_windows():
                for at in (row["resets_at"] - ASK_SECONDS,
                           row["resets_at"] - FINAL_SECONDS, row["resets_at"] + 1):
                    if at > now:
                        pause = min(pause, at - now)
        except Exception:
            logger.exception("could not read the open 5-hour windows")
        return max(0.2, pause)

    def tick(self) -> None:
        """One look. The parts do not depend on each other's success."""
        self._guarded(self._note_activity, self.clock())
        for agent in AGENTS:
            self._guarded(self._discover, agent, self.clock())
            self._guarded(self._watch_week, agent, self.clock())
        try:
            rows = self._open_windows()
        except Exception:
            logger.exception("could not read the open 5-hour windows")
            return
        for row in rows:
            self._guarded(self._consider, row, self.clock())
            self._guarded(self._follow, row, self.clock())

    def _open_windows(self) -> list:
        return self.conn().execute(
            "SELECT * FROM windows WHERE closed_at IS NULL ORDER BY resets_at").fetchall()

    # --- what the queue does ----------------------------------------------------

    def _note_activity(self, now) -> None:
        """Extend each agent's interval to now, or begin one with a new state."""
        conn, monotonic = self.conn(), self.monotonic()
        before, self._seen = self._seen, (now, monotonic)
        slept = before and slept_between(now - before[0], monotonic - before[1])
        states = self.runner.activity(conn)
        for agent in sorted(set(states) | set(self._current)):
            row_id, state = self._current.get(agent, (None, None))
            if row_id and slept:
                self._begin(conn, agent, before[0], now, "slept")
                state = None
            elif row_id:
                conn.execute("UPDATE activity SET ended_at = MAX(ended_at, ?) "
                             "WHERE id = ?", (now, row_id))
            if agent not in states:
                del self._current[agent]
            elif states[agent] != state:
                self._current[agent] = (
                    self._begin(conn, agent, now, now, states[agent]), states[agent])

    @staticmethod
    def _begin(conn, agent, start, end, state) -> int:
        return conn.execute("INSERT INTO activity (agent, started_at, ended_at, state) "
                            "VALUES (?, ?, ?, ?)", (agent, start, end, state)).lastrowid

    # --- the windows of the week -------------------------------------------------

    def _watch_week(self, agent, now) -> None:
        """Keep what the board has read, and read the usage when that is old: I
        use the windows too, without a task and without the board open."""
        conn = self.conn()
        cached = self.cached(agent) or {}
        week.note(conn, agent, cached)
        self._guarded(self.on_reading, agent, cached)
        if not self.watch:
            return
        read = max(_number(cached.get("five_hour_at")) or 0, self._watched.get(agent, 0))
        due = read + WATCH_EVERY
        window = week.last_read(conn, agent)
        if window is not None and now < window["resets_at"]:
            last = window["resets_at"] - WATCH_LAST
            due = min(due, last) if read < last else window["resets_at"]
        if now < due or not agent_available(agent):
            return
        # Before the request: one that fails is not repeated at once.
        self._watched[agent] = now
        # A reading of a run or of the board that is fresh enough costs no request.
        ends = window is not None and 0 < window["resets_at"] - now <= WATCH_LAST
        data = self.ask([
            *self.share_args(agent), "--usage-request", "shared",
            "--usage-max-age", str(60 if ends else WATCH_EVERY)])
        week.note(conn, agent, data)
        self._guarded(self.on_reading, agent, data)

    # --- which window ---------------------------------------------------------

    def _discover(self, agent, now) -> None:
        """Open the row of the window that the queue runs in, once a run or the
        board has read its reset time."""
        # The last time the queue ran outside every window that is known.
        ran = self.conn().execute(
            "SELECT MAX(a.ended_at) FROM activity a WHERE a.agent = ? AND a.ended_at > ? "
            "AND NOT EXISTS (SELECT 1 FROM windows w WHERE w.agent = a.agent "
            "AND a.ended_at > w.resets_at - ? AND a.ended_at <= w.resets_at)",
            (agent, now - FIVE_HOURS, FIVE_HOURS)).fetchone()[0]
        if ran is None or self._open(agent, self.cached(agent), now):
            return
        looked = self._looked.get(agent, 0)
        if ran > looked and now - looked >= DISCOVER_EVERY:
            self._open(agent, self._last_reading(agent, now), now)

    def _open(self, agent, data, now) -> bool:
        data = data or {}
        resets = _number(data.get("five_hour_resets"))
        if (_number(data.get("five_hour_pct")) is None or resets is None
                or not now < resets <= now + FIVE_HOURS + 600):
            return False
        conn = self.conn()
        if not conn.execute("SELECT 1 FROM activity WHERE agent = ? AND ended_at > ?",
                            (agent, resets - FIVE_HOURS)).fetchone():
            return False  # the queue ran before this window
        conn.execute(
            "INSERT INTO windows (agent, resets_at) SELECT ?, ? WHERE NOT EXISTS "
            "(SELECT 1 FROM windows WHERE agent = ? AND ABS(resets_at - ?) <= ?)",
            (agent, resets, agent, resets, SAME_WINDOW_SECONDS))
        return True

    def _last_reading(self, agent, now) -> dict | None:
        """The last reading of the runs, from nightshift's ledger: no request."""
        self._looked[agent] = now
        return self.ask([*self.share_args(agent), "--usage-request", "never"])

    # --- extra tasks near its end ---------------------------------------------------

    def _consider(self, row, now) -> None:
        """Would an extra task start in this window, by the last reading? Only
        logged (extra.py). It costs no request, and is asked only while the
        answer can be yes."""
        agent, (least, most) = row["agent"], extra.MINUTES
        if (not least <= (row["resets_at"] - now) / 60 <= most
                or self._current.get(agent, (None, None))[1] not in ("work", "wait")
                or now - self._looked.get(agent, 0) < CONSIDER_EVERY):
            return
        data = self._last_reading(agent, now) or {}
        at = _number(data.get("five_hour_at"))
        resets = _number(data.get("five_hour_resets"))
        if (at is None or at == self._considered.get(agent) or resets is None
                or abs(resets - row["resets_at"]) > SAME_WINDOW_SECONDS):
            return
        self._considered[agent] = at
        extra.evaluate(self.conn(), self.runner, row, data, self.came_back_at(), now)

    # --- how it ends ----------------------------------------------------------------

    def _follow(self, row, now) -> None:
        end, agent = row["resets_at"], row["agent"]
        if now < end - LAST_SECONDS:
            return
        if now >= end:
            self._close(row, now)
            return
        conn = self.conn()
        if row["read_at"] is None:
            conf = settings.get_all(conn)
            conn.execute("UPDATE windows SET window_limit = ?, window_margin = ? "
                         "WHERE id = ?",
                         (settings.window_ceiling(conf), conf["window_margin"], row["id"]))
        self._take(row["id"], self.cached(agent))
        looked = self._looked.get(agent, 0)
        final = end - FINAL_SECONDS - 1
        if now - looked >= FOLLOW_EVERY or looked < final <= now:
            self._take(row["id"], self._last_reading(agent, now))
        if now >= end - ASK_SECONDS:
            self._ask(row["id"], now)

    def _ask(self, window_id, now) -> None:
        """No run read the usage in the last minutes: ask for it, once."""
        conn = self.conn()
        row = self._row(window_id)
        if row["read_at"] is not None or row["asked_at"] is not None:
            return
        # Before the request, so that a restart does not lead to a second one.
        conn.execute("UPDATE windows SET asked_at = ? WHERE id = ?", (now, window_id))
        left = row["resets_at"] - now
        data = self.ask([*self.share_args(row["agent"]), "--usage-request", "shared",
                         "--usage-max-age", str(int(max(0, LAST_SECONDS - left)))],
                        timeout=max(1.0, left))
        if data is not None and data.get("requested") is False:
            # A run has just read it, or has just asked: this was no request.
            conn.execute("UPDATE windows SET asked_at = NULL WHERE id = ?", (window_id,))
        self._take(window_id, data)

    def _row(self, window_id):
        return self.conn().execute("SELECT * FROM windows WHERE id = ?",
                                   (window_id,)).fetchone()

    def _take(self, window_id, data) -> None:
        """Keep a reading of this window from its last minutes, when it is newer
        than the one that is kept."""
        data = data or {}
        row = self._row(window_id)
        start, end = row["resets_at"] - LAST_SECONDS, row["resets_at"]
        pct, at = _number(data.get("five_hour_pct")), _number(data.get("five_hour_at"))
        resets = _number(data.get("five_hour_resets"))
        if (pct is None or at is None or resets is None or not start <= at < end
                or abs(resets - end) > SAME_WINDOW_SECONDS
                or (row["read_at"] is not None and at <= row["read_at"])):
            return
        conn = self.conn()
        weekly_at = _number(data.get("weekly_at"))
        week = dict.fromkeys(("pct", "resets", "line"))
        if weekly_at is not None and start <= weekly_at < end:
            week = {"pct": _number(data.get("weekly_pct")),
                    "resets": _number(data.get("weekly_resets")),
                    "line": _number((data.get("shares") or {}).get("ceiling"))}
        else:
            weekly_at = None  # an older reading of the week does not belong here
        try:
            could, code = self.runner.could_start(conn, row["agent"])
        except Exception:
            logger.exception("could not tell whether one more task could run")
            could, code = None, None
        conf = settings.get_all(conn)
        # Usage only rises within a window; one source can lag the other.
        conn.execute(
            "UPDATE windows SET five_hour_pct = MAX(COALESCE(five_hour_pct, 0), ?), "
            "read_at = ?, weekly_pct = ?, weekly_read_at = ?, weekly_resets = ?, "
            "weekly_line = ?, window_cost = ?, window_limit = ?, window_margin = ?, "
            "could_start = ?, could_start_code = ? WHERE id = ?",
            (pct, at, week["pct"], weekly_at, week["resets"], week["line"],
             _number(data.get("window_cost")), settings.window_ceiling(conf),
             conf["window_margin"], None if could is None else int(could), code,
             window_id))

    def _close(self, row, now) -> None:
        """The window is over: add up its minutes."""
        conn, end = self.conn(), row["resets_at"]
        start = end - FIVE_HOURS
        spent = dict.fromkeys(("work", "wait", "none", "slept"), 0.0)
        for part in conn.execute(
                "SELECT * FROM activity WHERE agent = ? AND ended_at > ? AND "
                "started_at < ?", (row["agent"], start, end)):
            spent[part["state"]] += (min(part["ended_at"], end)
                                     - max(part["started_at"], start))
        rest = max(0.0, FIVE_HOURS - spent["work"] - spent["wait"] - spent["slept"])
        conn.execute(
            "UPDATE windows SET minutes_worked = ?, minutes_waited = ?, "
            "minutes_idle = ?, minutes_unknown = ?, closed_at = ? WHERE id = ?",
            (*(round(s / 60, 2) for s in (spent["work"], spent["wait"], rest,
                                          spent["slept"])), now, row["id"]))
