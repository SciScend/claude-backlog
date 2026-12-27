"""May a next task start, by the clock of the 5-hour window?

A wrapper that starts one task after another can use up the 5-hour window long before
its reset. This says, from the usage figures alone, whether the usage is ahead of the
time (``next_task`` in ``--usage-json``); the wrapper acts on it. nightshift itself does
nothing with the answer: a run is not held because of the clock.

The clock is the percent of the window's 5 hours that has passed. A next task may start
when not more than that is used, or when less than ``LITTLE_USED`` is.
"""

from __future__ import annotations

from claude_nightshift.share import FIVE_HOURS

__all__ = ["LITTLE_USED", "figures"]

# Below this percent of the window the clock holds nothing: a new window does not begin
# with a wait.
LITTLE_USED = 20.0


def _answer(allowed, now, code=None, clock=None, starts_at=None) -> dict:
    return {"allowed": allowed, "code": code, "clock": clock, "clock_at": now,
            "starts_at": starts_at}


def figures(usage, now, *, has_window=True) -> dict:
    """The ``next_task`` object of ``--usage-json``.

    ``has_window``: the pool has a 5-hour window, so a missing figure is one that could
    not be read. Without one, or with none open, the clock holds nothing.
    """
    pct, resets = usage.five_hour_pct, usage.five_hour_resets
    if pct is None:
        return _answer(False, now, "no-figure") if has_window else _answer(True, now)
    if not resets:
        # The window has not begun; or it is not known when it did.
        return _answer(True, now) if pct < LITTLE_USED else _answer(False, now, "no-figure")
    if resets <= now:
        return _answer(True, now)
    began = resets - FIVE_HOURS
    clock = round(min(100.0, max(0.0, (now - began) / FIVE_HOURS * 100)), 2)
    # When the clock reaches the usage. Compared as times, so that asking again at this
    # very moment gives a yes.
    reaches = min(resets, began + pct / 100 * FIVE_HOURS)
    if pct < LITTLE_USED or now >= reaches:
        return _answer(True, now, clock=clock)
    return _answer(False, now, "ahead", clock, reaches)
