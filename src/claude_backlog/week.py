"""How many 5-hour windows a week takes (design section 5, "The windows of the
week"): every window that was used, by the tasks or by me, with how full it got.
Only shown: nothing is decided from it.
"""

from __future__ import annotations

import time

__all__ = ["last_read", "note", "summary"]

FIVE_HOURS = 5 * 3600
WEEK = 7 * 86400
# Reset times of one window (or week) differ by seconds between readings.
SAME_SECONDS = 1800
# How many earlier weeks are given.
EARLIER_WEEKS = 8


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def note(conn, agent, data) -> bool:
    """Keep a reading of the usage (nightshift's --usage-json) with its window.
    A window that is still empty has not been used and gets no row."""
    data = data or {}
    pct, resets = _number(data.get("five_hour_pct")), _number(data.get("five_hour_resets"))
    at = _number(data.get("five_hour_at"))
    if not pct or resets is None or at is None:
        return False
    if not resets - FIVE_HOURS - 600 < at < resets:
        return False
    weekly, week = _number(data.get("weekly_pct")), _number(data.get("weekly_resets"))
    weekly_at = _number(data.get("weekly_at"))
    if None in (weekly, week, weekly_at) or weekly_at < resets - FIVE_HOURS - 600:
        weekly = week = None  # not of this window
    cost = _number(data.get("window_cost"))
    row = conn.execute("SELECT * FROM used_windows WHERE agent = ? "
                       "AND ABS(resets_at - ?) <= ?",
                       (agent, resets, SAME_SECONDS)).fetchone()
    if row is None:
        conn.execute("INSERT INTO used_windows (agent, resets_at, five_hour_pct, read_at, "
                     "weekly_resets, weekly_first, weekly_pct, window_cost) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (agent, resets, pct, at, week, weekly, weekly, cost))
        return True
    if at <= row["read_at"]:
        return False
    # A window belongs to the week it began in, also when that ends during it.
    if row["weekly_resets"] is not None and (
            week is None or abs(week - row["weekly_resets"]) > SAME_SECONDS):
        weekly = week = None
    # Usage only rises within a window; one source can lag the other.
    conn.execute("UPDATE used_windows SET five_hour_pct = MAX(five_hour_pct, ?), "
                 "read_at = ?, weekly_resets = COALESCE(weekly_resets, ?), "
                 "weekly_first = COALESCE(weekly_first, ?), "
                 "weekly_pct = MAX(COALESCE(weekly_pct, 0), COALESCE(?, weekly_pct, 0)), "
                 "window_cost = COALESCE(?, window_cost) WHERE id = ?",
                 (pct, at, week, weekly, weekly, cost, row["id"]))
    return True


def last_read(conn, agent):
    """The newest window of ``agent``, or None."""
    return conn.execute("SELECT * FROM used_windows WHERE agent = ? "
                        "ORDER BY resets_at DESC LIMIT 1", (agent,)).fetchone()


def _week(rows, now) -> dict:
    """The figures of the windows of one week, oldest first."""
    # The one that is open is not full yet: it counts, but not in the average.
    ended = [r["five_hour_pct"] for r in rows if r["resets_at"] <= now]
    first = rows[0]
    start = first["resets_at"] - FIVE_HOURS
    # Windows from before the first one here are missing: the week was already in use
    # when it was first read, or it is not known whether it was.
    if first["weekly_first"] is None:
        partial = start > first["weekly_resets"] - WEEK + SAME_SECONDS
    else:
        partial = first["weekly_first"] > first["five_hour_pct"]
    return {
        "resets_at": rows[-1]["weekly_resets"],
        "weekly_pct": max((r["weekly_pct"] for r in rows if r["weekly_pct"] is not None),
                          default=None),
        "count": len(rows),
        "average": sum(ended) / len(ended) if ended else None,
        "since": start if partial else None,
    }


def summary(conn, now=None) -> list[dict]:
    """For each agent with a window in the week that goes on: its windows, how
    many fit in a week, and the weeks before."""
    now = time.time() if now is None else now
    found = []
    for agent in ("claude", "codex"):
        weeks: list[list] = []
        for row in conn.execute("SELECT * FROM used_windows WHERE agent = ? AND "
                                "weekly_resets IS NOT NULL ORDER BY resets_at", (agent,)):
            resets = row["weekly_resets"]
            if weeks and abs(weeks[-1][0]["weekly_resets"] - resets) <= SAME_SECONDS:
                weeks[-1].append(row)
            else:
                weeks.append([row])
        if not weeks or weeks[-1][0]["weekly_resets"] <= now:
            continue
        rows = weeks.pop()
        this = _week(rows, now)
        cost = next((r["window_cost"] for r in reversed(rows) if r["window_cost"]), None)
        average, used = this["average"], this["weekly_pct"]
        # The page draws the last 7 days, and all of this week.
        drawn = conn.execute("SELECT * FROM used_windows WHERE agent = ? AND "
                             "resets_at > ? ORDER BY resets_at",
                             (agent, min(now - WEEK, rows[0]["resets_at"] - 1)))
        found.append({
            **this, "agent": agent, "window_cost": cost,
            "full": used / cost if cost and used is not None else None,
            "fit_full": 100 / cost if cost else None,
            "fit_average": 100 / (cost * average / 100) if cost and average else None,
            "windows": [{"resets_at": r["resets_at"], "five_hour_pct": r["five_hour_pct"],
                         "weekly_pct": r["weekly_pct"], "open": r["resets_at"] > now}
                        for r in drawn],
            "earlier": [_week(w, now) for w in weeks[-EARLIER_WEEKS:]][::-1],
        })
    return found
