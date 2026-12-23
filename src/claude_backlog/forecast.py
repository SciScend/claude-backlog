"""What a task will probably use, from what finished tasks used (design section
5, "The forecast").

For information only: nothing is started, ordered or stopped because of it.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

__all__ = ["MIN_TASKS", "compare", "make", "shown_range", "store", "stored"]

logger = logging.getLogger(__name__)

# Fewer finished tasks than this say too little; the same for stored forecasts
# to take the errors from.
MIN_TASKS = 10
# How much a group's parent counts in its mean: like this many tasks.
PARENT_TASKS = 5
# The range is between these parts of the errors.
LOW, HIGH = 0.2, 0.8
# From how many of the agent's last attempts a weight is turned into percent.
RATIO_ATTEMPTS = 20
FAMILIES = ("opus", "sonnet", "haiku", "fable")
COLUMNS = ("agent", "model", "effort", "mean", "weight_low", "weight_high",
           "window_low", "window_high", "week_low", "week_high", "tasks", "own")


@dataclass
class Finished:
    """A task to learn from."""

    log_weight: float
    kind: tuple  # model family and effort of its first attempt
    project: str
    forecast: float | None  # the mean that was forecast for it


def _family(model) -> str | None:
    """A task names a model by an alias, a session reports its full name."""
    name = (model or "").lower()
    return next((f for f in FAMILIES if f in name), name or None)


def _finished(conn, agent) -> list[Finished]:
    """The tasks with a ``done`` attempt in which every attempt up to the first
    one has a known weight and was done by ``agent``."""
    attempts = {}
    for row in conn.execute(
            "SELECT r.task_id, r.result, r.weight, COALESCE(r.agent, 'claude') AS agent, "
            "r.model, r.effort, t.project_dir, f.mean, f.agent AS forecast_agent "
            "FROM runs r JOIN tasks t ON t.id = r.task_id "
            "LEFT JOIN forecasts f ON f.task_id = r.task_id "
            "WHERE r.task_id IN (SELECT task_id FROM runs WHERE result = 'done') "
            "ORDER BY r.started_at, r.id"):
        own = attempts.setdefault(row["task_id"], [])
        if not own or own[-1]["result"] != "done":
            own.append(row)
    found = []
    for own in attempts.values():
        if any(r["weight"] is None or r["agent"] != agent for r in own):
            continue
        weight = sum(r["weight"] for r in own)
        if weight <= 0:
            continue
        first = own[0]
        found.append(Finished(
            math.log(weight), (_family(first["model"]), first["effort"] or None),
            first["project_dir"],
            first["mean"] if first["forecast_agent"] == agent else None))
    return found


def _mean(finished, kind, project) -> float:
    """The expected logarithm of a weight: each group is pulled towards the
    wider one, the more so the fewer tasks it has."""
    mean = sum(t.log_weight for t in finished) / len(finished)
    same_kind = [t for t in finished if t.kind == kind]
    for group in (same_kind, [t for t in same_kind if t.project == project]):
        mean = ((sum(t.log_weight for t in group) + PARENT_TASKS * mean)
                / (len(group) + PARENT_TASKS))
    return mean


def _errors(finished) -> list[float]:
    """How far the tasks were from what was, or would have been, expected."""
    errors = [t.log_weight - t.forecast for t in finished if t.forecast is not None]
    if len(errors) >= MIN_TASKS:
        return errors
    return [t.log_weight - _mean(finished[:i] + finished[i + 1:], t.kind, t.project)
            for i, t in enumerate(finished)]


def _point(values, part) -> float:
    """The value below which ``part`` of the ``values`` are."""
    values = sorted(values)
    at = part * (len(values) - 1)
    low = math.floor(at)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (at - low)


def _ratio(conn, agent, column) -> float | None:
    """How much weight is 1% (``window_spent`` or ``spent``), or None."""
    rows = conn.execute(
        f"SELECT weight, {column} AS pct FROM runs WHERE COALESCE(agent, 'claude') = ? "
        f"AND weight IS NOT NULL AND {column} > 0 ORDER BY started_at DESC LIMIT ?",
        (agent, RATIO_ATTEMPTS)).fetchall()
    weight = sum(r["weight"] for r in rows)
    return weight / sum(r["pct"] for r in rows) if weight > 0 else None


def _kind(conn, task, conf, agent) -> tuple:
    """Model and effort with which ``task`` would start."""
    model = task["model"] or conf["model"]
    if not model:  # the agent's own default: what it was the last time
        row = conn.execute(
            "SELECT r.model FROM runs r JOIN tasks t ON t.id = r.task_id "
            "WHERE COALESCE(r.agent, 'claude') = ? AND t.model IS NULL "
            "AND r.model IS NOT NULL ORDER BY r.started_at DESC LIMIT 1",
            (agent,)).fetchone()
        model = row["model"] if row else None
    return _family(model), task["effort"] or conf["effort"] or None


def make(conn, task, conf, agent) -> dict:
    """The forecast for ``task`` when ``agent`` starts it now: ``COLUMNS``.
    ``mean`` and the ranges are None when there is too little to learn from,
    a range in percent also when a weight cannot be turned into it."""
    finished = _finished(conn, agent)
    kind = model, effort = _kind(conn, task, conf, agent)
    made = dict.fromkeys(COLUMNS)
    made.update(agent=agent, model=model, effort=effort, tasks=len(finished),
                own=sum(t.kind == kind and t.project == task["project_dir"]
                        for t in finished))
    if len(finished) < MIN_TASKS:
        return made
    mean, errors = _mean(finished, kind, task["project_dir"]), _errors(finished)
    low, high = (math.exp(mean + _point(errors, part)) for part in (LOW, HIGH))
    made.update(mean=mean, weight_low=low, weight_high=high)
    for name, column in (("window", "window_spent"), ("week", "spent")):
        ratio = _ratio(conn, agent, column)
        if ratio:
            made[f"{name}_low"], made[f"{name}_high"] = low / ratio, high / ratio
    return made


def store(conn, task, conf, agent, now) -> None:
    """Keep the forecast of ``task``, whose first attempt was just added.
    Never raises, and never changes a stored one."""
    try:
        attempts = conn.execute("SELECT COUNT(*) FROM runs WHERE task_id = ?",
                                (task["id"],)).fetchone()[0]
        if attempts != 1:
            return
        made = make(conn, task, conf, agent)
        if made["window_low"] is None and made["week_low"] is None:
            return
        conn.execute(
            f"INSERT OR IGNORE INTO forecasts (task_id, at, {', '.join(COLUMNS)}) "
            f"VALUES (?, ?, {', '.join('?' * len(COLUMNS))})",
            (task["id"], now, *(made[c] for c in COLUMNS)))
    except Exception:
        logger.exception("could not store the forecast of %s", task["id"])


def stored(conn, task_id) -> dict | None:
    row = conn.execute("SELECT * FROM forecasts WHERE task_id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


# --- as it is shown ---------------------------------------------------------------


def _round(value, digits=0) -> float:
    """Half goes up, as in the board."""
    return math.floor(value * 10 ** digits + 0.5) / 10 ** digits


def _shown(value, unit) -> float:
    """A percent as the board writes it in ``unit``."""
    if unit == "windows":
        return _round(value / 100, 1)
    return _round(value, 1 if unit == "week" or value < 1 else 0)


def shown_range(forecast, has_window) -> dict | None:
    """The range in the numbers that are shown: percent of a 5-hour ``window``,
    above 100% full ``windows``, or percent of a ``week`` when the plan has no
    5-hour window. None when it is not known."""
    name = "window" if has_window else "week"
    low, high = forecast[f"{name}_low"], forecast[f"{name}_high"]
    if low is None or high is None:
        return None
    unit = "windows" if has_window and _shown(high, "window") > 100 else name
    return {"unit": unit, "low": _shown(low, unit), "high": _shown(high, unit)}


def compare(shown, used, missing, finished) -> str | None:
    """Is ``used`` percent ``less``, ``within`` or ``more`` than the range that is
    shown? ``missing``: an attempt is not in it. A task that is not ``finished``
    may still use more, so it is never less."""
    if used is None:
        return None
    value = _shown(used, shown["unit"])
    if value > shown["high"]:
        return "more"
    if missing:
        return None
    return "less" if finished and value < shown["low"] else "within"
