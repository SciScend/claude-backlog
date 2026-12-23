"""What extra tasks near the end of a 5-hour window would save (design section
5, "Extra tasks near the end of a window").

The rule is only evaluated and logged: nothing here starts, stops, delays or
reorders a task. nightshift says whether the usage figures allow an extra
task; this adds what the queue knows, and sums the log up for the board.
"""

from __future__ import annotations

import math

__all__ = ["MINUTES", "evaluate", "gain", "summary"]

AGENTS = ("claude", "codex")
DAY = 24 * 3600

# Between these many minutes before the reset the rule can say yes
# (claude_nightshift.extra): the recorder looks only then.
MINUTES = (10, 45)
# nightshift's codes for a look just outside them.
OUTSIDE = ("no-window", "too-early", "too-late")

BACK_SECONDS = 30 * 60  # after the user came back
APART_SECONDS = 10 * 60  # from one extra task to the next
MOST_TASKS = 3  # the running tasks, with the extra ones

# The board sums up at most this many days.
SUMMARY_DAYS = 28


# --- the rule ---------------------------------------------------------------------


def evaluate(conn, runner, window, data, came_back_at, now) -> None:
    """Log whether an extra task would start now in ``window`` (its row), from
    nightshift's ``--usage-json`` (``data``). ``came_back_at``: when the user
    last came back, or None."""
    figures = data.get("extra_task")
    if not isinstance(figures, dict) or figures["code_any_week"] in OUTSIDE:
        return
    agent = window["agent"]
    running = runner.running_of(agent)
    if not running:
        return  # the queue starts one anyway
    code, task_id = figures["code_any_week"], None
    if code is None:
        code, task_id = _what_the_queue_says(conn, runner, agent, came_back_at, now)
    values = {
        "at": now, "code": code,
        # The rule with "loose", which comes before what the queue says.
        "code_loose": figures["code"] or code,
        "five_hour_pct": data.get("five_hour_pct"), "rate": figures["rate"],
        "spare": figures["spare"], "minutes_left": figures["minutes_left"],
        "loose": None if figures["loose"] is None else int(figures["loose"]),
        "task_id": task_id, "running": running,
    }
    if code is not None:  # one row per window says why not: the last look
        sets = ", ".join(f"{name} = ?" for name in values)
        if conn.execute(f"UPDATE extra_tasks SET {sets} WHERE window_id = ? "
                        "AND code IS NOT NULL",
                        (*values.values(), window["id"])).rowcount:
            return
    values = {"window_id": window["id"], "agent": agent, **values}
    conn.execute(f"INSERT INTO extra_tasks ({', '.join(values)}) VALUES "
                 f"({', '.join('?' * len(values))})", tuple(values.values()))


def _what_the_queue_says(conn, runner, agent, came_back_at, now):
    """The conditions of the rule that only backlog knows: ``(code, None)`` of
    the first that fails, or ``(None, task id)``."""
    if runner.waits_at_limit(agent):
        return "limit-wait", None
    if came_back_at is not None and now - came_back_at < BACK_SECONDS:
        return "came-back", None
    logged = _logged(conn, now)
    task, code = runner.extra_task(conn, agent, logged)
    if task is None:
        return code, None
    last = conn.execute("SELECT MAX(at) FROM extra_tasks WHERE agent = ? AND "
                        "code IS NULL", (agent,)).fetchone()[0]
    if last is not None and now - last < APART_SECONDS:
        return "recent-start", None
    if len({*runner.busy_ids(), *logged}) >= MOST_TASKS:
        return "too-many", None
    return None, task["id"]


def _logged(conn, now) -> list[str]:
    """The tasks logged as started in the windows still open. They count as
    running, unless the queue has really finished them since."""
    return [row["task_id"] for row in conn.execute(
        "SELECT DISTINCT e.task_id FROM extra_tasks e "
        "JOIN windows w ON w.id = e.window_id JOIN tasks t ON t.id = e.task_id "
        "WHERE e.code IS NULL AND w.resets_at > ? AND t.status IN "
        "('queued', 'running', 'hold')", (now,))]


# --- what it would have saved ----------------------------------------------------


def _left(window) -> float | None:
    """What was left below the ceiling at the reset, in percent of the window."""
    pct, limit = window["five_hour_pct"], window["window_limit"]
    if pct is None or limit is None:
        return None
    return (limit - (window["window_margin"] or 0) if limit < 100 else 100.0) - pct


def gain(window, starts) -> float | None:
    """What the extra tasks ``starts`` (their rows) would have used of what was
    left in ``window`` (its row), in percent of the week, or None when it is
    not known how the window ended."""
    left = _left(window)
    if left is None or window["window_cost"] is None:
        return None
    could_use = sum(s["rate"] / s["running"] * s["minutes_left"] for s in starts)
    return max(0.0, min(left, could_use)) * window["window_cost"] / 100


def summary(conn, now) -> list[dict]:
    """Per agent, for the last 28 days or since the log began: the windows in
    which tasks ran, and those in which extra tasks would have started.
    Claude is always there, Codex only when it has windows."""
    began = conn.execute("SELECT extra_since FROM meta").fetchone()[0]
    since = max(began, now - SUMMARY_DAYS * DAY)
    days = max(1, math.ceil((now - since) / DAY))
    found = []
    for agent in AGENTS:
        windows = conn.execute(
            "SELECT * FROM windows WHERE agent = ? AND closed_at IS NOT NULL AND "
            "resets_at > ? AND minutes_worked + minutes_waited > 0 "
            "ORDER BY resets_at DESC", (agent, since)).fetchall()
        if agent != "claude" and not windows:
            continue
        listed = [entry for w in windows if (entry := _entry(conn, w))]
        totals = {result: round(sum(e["gain"] for e in listed if e["result"] == result), 2)
                  for result in ("saved", "moved")}
        found.append({"agent": agent, "days": days, "windows": len(windows), **totals,
                      "unknown": sum(e["result"] == "unknown" for e in listed),
                      "list": listed})
    return found


def _entry(conn, window) -> dict | None:
    starts = conn.execute("SELECT * FROM extra_tasks WHERE window_id = ? AND "
                          "code IS NULL ORDER BY at", (window["id"],)).fetchall()
    if not starts:
        return None
    first, used, left = starts[0], gain(window, starts), _left(window)
    return {"at": first["at"], "usage": first["five_hour_pct"], "starts": len(starts),
            "left": None if left is None else max(0.0, left),
            "gain": None if used is None else round(used, 2),
            "result": "unknown" if used is None else
            "saved" if first["loose"] else "moved"}
