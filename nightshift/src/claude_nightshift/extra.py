"""May one more task start near the end of a 5-hour window?

Usage that is left at the reset is lost. This says, from the usage figures
alone, whether an extra task could use some of it (``extra_task`` in
``--usage-json``); whether there is such a task is for the wrapper to say.
nightshift itself does nothing with the answer.

``spare`` is what would be left below the ceiling at the reset if the usage
went on rising as in the last 20 minutes. The week is ``loose`` when more is
left of it than the windows after this one can use: only then would usage be
lost for good, and not just be used earlier.
"""

from __future__ import annotations

__all__ = ["DEFAULT_RATE", "RATE_SECONDS", "figures", "measured_rate"]

FIVE_HOURS = 5 * 3600

# The rate is the rise over this long, and until a task has worked that long
# DEFAULT_RATE, in percent of the window per minute.
RATE_SECONDS = 20 * 60
DEFAULT_RATE = 1.2

# An extra task may start between these many minutes before the reset ...
MOST_MINUTES = 45
LEAST_MINUTES = 10
# ... with this many points to spare, and a reading younger than this.
LEAST_SPARE = 10
READING_SECONDS = 300


def measured_rate(readings, busy_since):
    """The rise of the 5-hour percent per minute over the 20 minutes before
    the last of ``readings`` (``[at, percent]`` of the current window, oldest
    first), or None when sessions have not been going on that long
    (``busy_since``) or the readings do not go back that far."""
    if not readings or busy_since is None:
        return None
    end, last = readings[-1]
    start = end - RATE_SECONDS
    if busy_since > start or readings[0][0] > start:
        return None
    before = max((r for r in readings if r[0] <= start), key=lambda r: r[0])
    after = min((r for r in readings if r[0] > start), key=lambda r: r[0])
    # Between two readings the usage is taken to rise evenly.
    part = (start - before[0]) / (after[0] - before[0])
    base = before[1] + (after[1] - before[1]) * part
    return max(0.0, last - base) / (RATE_SECONDS / 60)


def _is_loose(weekly_pct, weekly_resets, five_hour_resets, stop, window_cost, usable):
    """Is more left of the week, up to ``stop``, than the windows after this
    one can use? None when the week's figures are not known."""
    if weekly_pct is None or not weekly_resets or stop is None:
        return None
    windows = max(0.0, (weekly_resets - five_hour_resets) / FIVE_HOURS)
    return stop - weekly_pct > windows * window_cost * usable / 100


def figures(usage, five_hour_at, now, *, readings, busy_since, ceiling, margin,
            week_stop, window_cost) -> dict:
    """The ``extra_task`` object of ``--usage-json``.

    ``ceiling`` and ``margin`` are those of the 5-hour window, ``week_stop``
    is where the week's usage stops the tasks, its margin taken off.
    """
    pct, resets = usage.five_hour_pct, usage.five_hour_resets
    if pct is None or not resets or resets <= now:
        return {"minutes_left": None, "rate": None, "rate_measured": False,
                "spare": None, "loose": None, "allowed": False, "code": "no-window",
                "allowed_any_week": False, "code_any_week": "no-window"}
    usable = ceiling - margin if ceiling < 100 else 100.0
    minutes = (resets - now) / 60
    measured = measured_rate(readings, busy_since)
    rate = DEFAULT_RATE if measured is None else measured
    spare = usable - pct - rate * minutes
    loose = _is_loose(usage.weekly_pct, usage.weekly_resets, resets, week_stop,
                      window_cost, usable)
    failed = [code for code, fails in (
        ("too-early", minutes > MOST_MINUTES),
        ("too-late", minutes < LEAST_MINUTES),
        ("no-spare", spare < LEAST_SPARE),
        ("not-loose", not loose),
        ("old-reading", five_hour_at is None or now - five_hour_at >= READING_SECONDS),
    ) if fails]
    any_week = [code for code in failed if code != "not-loose"]
    return {"minutes_left": round(minutes, 2), "rate": round(rate, 3),
            "rate_measured": measured is not None, "spare": round(spare, 2),
            "loose": loose, "allowed": not failed, "code": next(iter(failed), None),
            "allowed_any_week": not any_week, "code_any_week": next(iter(any_week), None)}
