"""What the tasks cost and how the limits were used (design section 3,
"Statistics"): sums over the attempts and the recorded 5-hour windows, worked out
when they are asked for. Only shown: nothing is decided from them.
"""

from __future__ import annotations

import datetime
import statistics
import time

from claude_backlog import extra, projects, week
from claude_backlog.runner import RUN_BUDGET

__all__ = ["collect", "of_tasks", "spend"]

# Longer periods are shown by week.
MOST_DAYS = 90
TOP_TASKS = 10
# How many recorded windows the page draws.
MOST_WINDOWS = 120


def _midnight(day: datetime.date) -> float:
    """The start of a local day, also around a change of the clock."""
    return datetime.datetime.combine(day, datetime.time()).timestamp()


def _day(ts) -> datetime.date:
    return datetime.datetime.fromtimestamp(ts).date()


def _attempts(conn, live, now) -> list[dict]:
    """Every attempt with what it cost and worked, known or None. The running ones
    have the figures of ``live`` (run id -> weight, worked) and count at ``now``."""
    rows = conn.execute(
        "SELECT runs.id, runs.task_id, runs.started_at, runs.ended_at, runs.exit_code, "
        "runs.result, runs.agent, runs.model, runs.effort, runs.weight AS cost, "
        "runs.worked, tasks.title, tasks.status, tasks.project_dir FROM runs "
        "JOIN tasks ON tasks.id = runs.task_id ORDER BY runs.started_at, runs.id")
    found = []
    for row in rows:
        run = dict(row)
        run["agent"] = run["agent"] or "claude"
        if run["ended_at"] is None:
            run.update(result="running", at=now, **live.get(run["id"], {}))
        else:
            # An end that is still to come is from when the clock was wrong.
            run["at"] = min(run["ended_at"], now)
        out_of_windows = run["result"] == "attention" and run["exit_code"] == RUN_BUDGET
        run["outcome"] = "windows" if out_of_windows else run["result"]
        found.append(run)
    return found


def _exact(run) -> bool:
    """Claude gives the cost of a session that ended by itself; everything else is
    worked out from the tokens (design section 5, "The history of the usage")."""
    return run["agent"] == "claude" and run["result"] == "done"


def _sum(runs) -> dict:
    """The sums of what is known, and how many attempts are not in them."""
    cost = [r["cost"] for r in runs if r["cost"] is not None]
    worked = [r["worked"] for r in runs if r["worked"] is not None]
    return {"cost": sum(cost), "worked": sum(worked), "attempts": len(runs),
            "cost_missing": len(runs) - len(cost),
            "worked_missing": len(runs) - len(worked),
            "estimated": sum(r["cost"] is not None and not _exact(r) for r in runs)}


def _groups(runs, *keys) -> list[dict]:
    """The sums of the attempts with the same ``keys``, the most expensive first."""
    groups: dict[tuple, list] = {}
    for run in runs:
        groups.setdefault(tuple(run[k] for k in keys), []).append(run)
    found = [{**dict(zip(keys, key, strict=True)), **_sum(own),
              "tasks": len({r["task_id"] for r in own})} for key, own in groups.items()]
    return sorted(found, key=lambda g: (-g["cost"], -g["worked"], -g["attempts"]))


def _finished(runs) -> dict[str, float]:
    """The tasks that were done, and when they last were."""
    return {r["task_id"]: r["at"] for r in runs if r["result"] == "done"}


def _totals(runs, everything) -> dict:
    """The sums, the finished tasks, and what one of them cost: the median of all
    that it ever cost, also before this period."""
    done = _finished(runs)
    each: dict[str, list] = {task_id: [] for task_id in done}
    for run in everything:
        if run["task_id"] in each:
            each[run["task_id"]].append(run["cost"])
    known = [sum(costs) for costs in each.values() if None not in costs]
    return {**_sum(runs), "finished": len(done),
            "cost_per_task": statistics.median(known) if known else None}


def _series(runs, first, last, weekly) -> list[dict]:
    """The sums of every day (or week, from Monday) from ``first`` to ``last``."""
    def start(day):
        return day - datetime.timedelta(days=day.weekday()) if weekly else day

    step = datetime.timedelta(days=7 if weekly else 1)
    found = {}
    day = start(first)
    while day <= last:
        found[day] = []
        day += step
    for run in runs:
        found[start(_day(run["at"]))].append(run)
    done: dict[datetime.date, int] = {}
    for at in _finished(runs).values():
        done[start(_day(at))] = done.get(start(_day(at)), 0) + 1
    return [{"date": day.isoformat(), **_sum(own), "finished": done.get(day, 0)}
            for day, own in found.items()]


def _windows(conn, since) -> list[dict]:
    rows = conn.execute(
        "SELECT agent, resets_at, five_hour_pct, window_limit, could_start, "
        "could_start_code, minutes_worked, minutes_waited, minutes_idle, "
        "minutes_unknown FROM windows WHERE closed_at IS NOT NULL AND resets_at >= ? "
        "ORDER BY resets_at DESC LIMIT ?", (since, MOST_WINDOWS))
    return [dict(r) for r in rows][::-1]


def collect(conn, days=None, project=None, live=None, now=None) -> dict:
    """The figures for the last ``days`` local days with today (None: since the
    first attempt), of one project or of all. ``live``: the cost and the time
    worked so far of the running attempts, by run id."""
    now = time.time() if now is None else now
    everything = _attempts(conn, live or {}, now)
    if project:
        everything = [r for r in everything if r["project_dir"] == project]
    today = _day(now)
    if days:
        first = today - datetime.timedelta(days=days - 1)
    else:
        first = min((_day(r["at"]) for r in everything), default=today)
    since = _midnight(first)
    runs = [r for r in everything if r["at"] >= since]
    before = None
    if days:
        earlier = _midnight(first - datetime.timedelta(days=days))
        old = [r for r in everything if earlier <= r["at"] < since]
        before = _totals(old, everything) if old else None
    weekly = (today - first).days >= MOST_DAYS
    known = {p["dir"]: p for p in projects.describe(conn)}
    top = [t for t in _groups(runs, "task_id", "title", "status", "project_dir")
           if t["cost"]][:TOP_TASKS]
    return {
        "days": days, "project": project, "from": since, "to": now,
        "unit": "week" if weekly else "day",
        "totals": _totals(runs, everything), "before": before,
        "series": _series(runs, first, today, weekly),
        "projects": [{**g, "name": known[g["project_dir"]]["name"],
                      "color": known[g["project_dir"]]["color"]}
                     for g in _groups(runs, "project_dir")],
        "models": _groups(runs, "agent", "model"),
        "agents": _groups(runs, "agent"),
        "outcomes": _groups(runs, "outcome"),
        "tasks": top,
        # The limits are common to all projects.
        "windows": _windows(conn, since if days else 0),
        # These are of everything I do, and of no period: this week and those before.
        "weeks": week.summary(conn, now),
        "extra": extra.summary(conn, now),
    }


def of_tasks(conn, live=None) -> dict[str, dict]:
    """What each task cost and worked so far, over all its attempts, for its card.
    ``exact``: no part of the cost is an estimate."""
    each: dict[str, list] = {}
    for run in _attempts(conn, live or {}, 0):
        each.setdefault(run["task_id"], []).append(run)
    found = {}
    for task_id, runs in each.items():
        total = _sum(runs)
        found[task_id] = {
            "cost": total["cost"] if total["cost_missing"] < len(runs) else None,
            "cost_missing": total["cost_missing"], "cost_exact": not total["estimated"],
            "worked": total["worked"] if total["worked_missing"] < len(runs) else None,
            "worked_missing": total["worked_missing"],
            "last_model": runs[-1]["model"], "last_agent": runs[-1]["agent"],
            "last_effort": runs[-1]["effort"],
            "last_outcome": runs[-1]["outcome"]}
    return found


def spend(conn, live=None, now=None) -> dict:
    """What the attempts cost today and in the last 7 days, today with them."""
    now = time.time() if now is None else now
    today = _day(now)
    week = _midnight(today - datetime.timedelta(days=6))
    runs = [r for r in _attempts(conn, live or {}, now) if r["at"] >= week]
    return {"today": _sum([r for r in runs if r["at"] >= _midnight(today)])["cost"],
            "week": _sum(runs)["cost"]}
