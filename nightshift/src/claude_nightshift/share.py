"""Shares of the week: what is kept for the user and the tasks' weekly budgets.

The weekly pool is one for the whole account. Two rules say how much of it is
kept for the user; the tasks stop at the threshold less that.

``--keep`` follows a daily plan (``auto``): the week has 7 periods of 24 hours
that begin at its reset, and in the n-th one

    kept = max(10, 100 - n * 100 / 7), and 0 in the last 10 hours

so each day the tasks may use a seventh of the week more. What was not used is
carried over by itself, and who used it does not matter. Or it keeps exactly
the percent the user set (``manual``), until the reset of the week in which it
was set; then the plan holds again.

``--reserve R`` keeps R% of the week, but only the part the user may still need: with
``frac`` the share of the week that is left until the reset,

    kept     = min(R * frac, R - spent by the user)
    released = R - spent by the user - kept

so the kept part shrinks as the week goes by, and the part of the user's
share that was not used and is no longer needed is released for tasks
that may use it (``--use-leftover``). What the user spent is the week's
usage minus what the runs in the ledger spent this week. ``--keep`` wins when both
are given.

A task (``--task-key``) may spend ``--task-budget`` percent of the week
over all its runs. With ``--use-leftover`` it may go past it while the
released share is not used up by the tasks that went past their budgets; with
``--keep``, while there is room below the line where all tasks stop.

The account can spend only about one 5-hour window's cost per 5 hours, so
``max_by_reset`` says how much it can still spend before the reset.

Everything here is plain arithmetic on figures in weekly percent; reading
usage and the ledger is done by the callers.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["AUTO", "FIVE_HOURS", "MANUAL", "WEEK", "Keep", "Shares", "compute",
           "compute_keep", "keep_wait", "leftover_wait", "planned", "reserve_wait"]

WEEK = 7 * 24 * 3600
FIVE_HOURS = 5 * 3600
DAY = 24 * 3600

# The daily plan of ``--keep auto``.
DAYS = 7
LEAST_KEPT = 10.0
# Before the reset nothing is kept: time for two 5-hour windows, since the last
# 10% of the week do not fit in one.
FREE_AT_END = 10 * 3600

AUTO, MANUAL = "auto", "manual"

# Bounds on how long a run waits before it looks at the shares again: the
# user's own use changes them, so never more than an hour at a time.
MIN_WAIT = 600
MAX_WAIT = 3600
# The steps of --keep come at known times: only this much apart from now.
MIN_KEEP_WAIT = 60


@dataclass
class Shares:
    week_pct: float  # the week's usage
    tasks: float  # what the runs in the ledger spent this week
    mine: float  # what the user spent this week
    kept: float  # the part of the reserve still kept for the user
    released: float  # the part of the reserve released for the tasks
    overspent: float  # what tasks spent past their own budgets
    leftover: float  # released and not used yet
    ceiling: float  # the week's usage at which tasks stop: never above - kept
    max_by_reset: float | None  # what the account can still spend before the reset
    mode: str | None = None  # "auto", "manual" (--keep) or "reserve"
    changes_at: float | None = None  # when --keep changes what is kept, if known

    def as_dict(self) -> dict:
        return {k: (round(v, 2) if isinstance(v, float) else v)
                for k, v in self.__dict__.items()}


def week_left(resets, now) -> float:
    """The share of the week left until ``resets`` (0..1); 1 when unknown."""
    if not resets:
        return 1.0
    return min(1.0, max(0.0, (resets - now) / WEEK))


@dataclass(frozen=True)
class Keep:
    """What ``--keep`` asks for: the percent the user set (None: the daily
    plan) and when it was set (None: it holds every week)."""

    value: float | None = None
    since: float | None = None

    def mode(self, resets, now) -> str:
        """The plan, or the user's value while the week in which it was set goes
        on."""
        if self.value is None:
            return AUTO
        if self.since is None:
            return MANUAL
        if resets and now >= resets:
            return AUTO  # that week is over
        began = (resets or now) - WEEK
        return MANUAL if self.since >= began else AUTO

    def kept(self, resets, now) -> float:
        return self.value if self.mode(resets, now) == MANUAL else planned(resets, now)

    def next_change(self, resets, now) -> float | None:
        """When the kept part changes by itself: a unix time, or None when the
        reset is not known."""
        if not resets or resets <= now:
            return None
        if self.mode(resets, now) == MANUAL:
            return resets
        steps = [resets - WEEK + n * DAY for n in range(1, DAYS)]
        return min(at for at in (*steps, resets - FREE_AT_END, resets) if at > now)


def planned(resets, now) -> float:
    """What the daily plan keeps at ``now``: as on the first day when the reset
    is not known or has passed."""
    left = resets - now if resets else WEEK
    if left <= 0:
        left = WEEK
    if left <= FREE_AT_END:
        return 0.0
    day = min(DAYS, max(1, int((WEEK - left) // DAY) + 1))
    return max(LEAST_KEPT, 100.0 - day * 100.0 / DAYS)


def _max_by_reset(resets, now, window_cost):
    if not resets or not window_cost:
        return None
    return max(0.0, min(resets - now, WEEK) / FIVE_HOURS * window_cost)


def compute_keep(week_pct, resets, now, keep, cap, tasks_spent, overspent=0.0,
                 window_cost=None) -> Shares:
    """The shares of the week at ``now`` with ``--keep``."""
    kept = keep.kept(resets, now)
    ceiling = cap - kept
    return Shares(week_pct, tasks_spent, max(0.0, week_pct - tasks_spent), kept, 0.0,
                  overspent, max(0.0, ceiling - week_pct), ceiling,
                  _max_by_reset(resets, now, window_cost), keep.mode(resets, now),
                  keep.next_change(resets, now))


def keep_wait(week_pct, cap, keep, resets, now, margin=0.0) -> float:
    """Seconds until ``--keep`` leaves room for the week's usage plus ``margin``
    below the ceiling: until a step of the plan, or the weekly reset."""
    at = now
    while at := keep.next_change(resets, at):
        if at >= resets or week_pct + margin <= cap - keep.kept(resets, at):
            return max(MIN_KEEP_WAIT, at - now)
    return MAX_WAIT


def compute(week_pct, resets, now, reserve, cap, tasks_spent, overspent=0.0,
            window_cost=None) -> Shares:
    """The shares of the week at ``now``."""
    reserve = max(0.0, float(reserve or 0.0))
    mine = max(0.0, week_pct - tasks_spent)
    kept = max(0.0, min(reserve * week_left(resets, now), reserve - mine))
    released = max(0.0, reserve - mine - kept)
    leftover = max(0.0, released - overspent)
    return Shares(week_pct, tasks_spent, mine, kept, released, overspent, leftover,
                  cap - kept, _max_by_reset(resets, now, window_cost),
                  "reserve" if reserve else None)


def reserve_wait(week_pct, cap, reserve, resets, now, margin=0.0) -> float:
    """Seconds until the kept part has shrunk enough for the week's usage
    plus ``margin`` to be below the ceiling, bounded to MIN_WAIT..MAX_WAIT.

    Only time shrinks the kept part (``reserve * frac``); the user's own use
    can make the wait longer, which the next look will see.
    """
    if not reserve or not resets:
        return MAX_WAIT
    room = max(0.0, cap - week_pct - margin)
    target = resets - room / reserve * WEEK
    return min(MAX_WAIT, max(MIN_WAIT, target - now))


def leftover_wait(need, reserve, resets, now) -> float:
    """When about ``need`` percent more will be released (at the pace the
    reserve is released if the user spends nothing): a unix time, never
    after the reset and at least an hour away."""
    if not reserve:
        return resets or now + MAX_WAIT
    seconds = need / reserve * WEEK
    at = now + max(MAX_WAIT, seconds)
    return min(at, resets) if resets and resets > now else at
