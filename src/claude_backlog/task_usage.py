"""What one task used, for its Usage tab (design section 3, "The task's Usage
tab"). Only shown: nothing is decided from it.
"""

from __future__ import annotations

import time

from claude_backlog import forecast, tasks

__all__ = ["WEEK_SECONDS", "describe", "has_window", "last_reset"]

WEEK_SECONDS = 7 * 86400
# How many of an agent's last attempts say what its plan is like.
LAST_ATTEMPTS = 20


def has_window(conn, agent, reading=None) -> bool:
    """Has the agent's plan a 5-hour window? ``reading`` is what the board last
    read of its usage; without one, its last attempts say it."""
    if agent == "claude":
        return True
    if reading and reading.get("weekly_pct") is not None:
        return reading.get("five_hour_pct") is not None
    rows = conn.execute(
        "SELECT window_spent FROM runs WHERE agent = ? AND spent > 0 "
        "AND window_spent IS NOT NULL ORDER BY started_at DESC LIMIT ?",
        (agent, LAST_ATTEMPTS)).fetchall()
    return not rows or any(r["window_spent"] > 0 for r in rows)


def last_reset(resets, now) -> float | None:
    """When the week began, from the time of a weekly reset."""
    if not resets:
        return None
    while resets > now:
        resets -= WEEK_SECONDS
    return resets


def _total(runs, key) -> dict:
    """The sum of what is known, and whether an attempt is missing in it."""
    known = [r[key] for r in runs if r[key] is not None]
    return {"value": round(sum(known), 4) if known else None,
            "missing": len(known) < len(runs)}


def _expected(conn, task, runs, agents) -> dict | None:
    """What the task was expected to use when it first started, and whether the
    attempts up to the first ``done`` used that. None when nothing was stored, or
    when an agent worked that the forecast was not for."""
    kept = forecast.stored(conn, task["id"])
    if not kept or [a["agent"] for a in agents] != [kept["agent"]]:
        return None
    shown = forecast.shown_range(kept, agents[0]["has_window"])
    if not shown:
        return None
    first = sorted(runs, key=lambda r: (r["started_at"], r["id"]))
    done = next((i for i, r in enumerate(first) if r["result"] == "done"), None)
    if done is not None:
        first = first[:done + 1]
    used = _total(first, "window_spent" if agents[0]["has_window"] else "spent")
    return {**shown, "finished": done is not None, "later": len(first) < len(runs),
            "result": forecast.compare(shown, used["value"], used["missing"],
                                       done is not None)}


def describe(conn, task, runs, readings, conf, now=None) -> dict:
    """The figures of the tab for ``task`` and its ``runs`` (rows of the
    attempts; the running one with nightshift's figures so far). ``readings``:
    the last usage reading per agent; ``conf``: the settings."""
    now = time.time() if now is None else now
    limits_agent = tasks.working_agent(task, conf["default_agent"])
    agents = []
    for agent in dict.fromkeys(r["agent"] or "claude" for r in reversed(runs)):
        own = [r for r in runs if (r["agent"] or "claude") == agent]
        reading = readings.get(agent) or {}
        began = last_reset(reading.get("weekly_resets"), now)
        agents.append({
            "agent": agent,
            "window": _total(own, "window_spent"),
            "week": _total(own, "spent"),
            "has_window": has_window(conn, agent, reading),
            # Did all of it happen since the weekly reset? Then it is the same
            # figure as in the row of the weekly budget.
            "this_week": began is not None and all(r["started_at"] >= began
                                                   for r in own),
        })
    ended = [r for r in runs if r["ended_at"] is not None]
    running = [r for r in runs if r["ended_at"] is None]
    window = has_window(conn, limits_agent, readings.get(limits_agent))
    ahead = None
    if not runs and task["status"] != "archived":
        made = forecast.make(conn, task, conf, limits_agent)
        ahead = {"agent": limits_agent, "tasks": made["tasks"], "own": made["own"],
                 "needed": forecast.MIN_TASKS, "range": forecast.shown_range(made, window)}
    return {
        "agent": limits_agent,
        "has_window": window,
        # Before the first start, and what was forecast then.
        "forecast": ahead,
        "expected": _expected(conn, task, runs, agents),
        # Without the running attempt, whose time the board counts itself.
        "worked": _total(ended, "worked"),
        "windows": (task["windows_used"] or 0) + sum(r.get("windows") or 0
                                                     for r in running),
        "agents": agents,
    }
