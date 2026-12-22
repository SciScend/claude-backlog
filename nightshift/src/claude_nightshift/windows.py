"""How many 5-hour windows a task has used (``-w N``).

A window counts only when the task got a fair part of it. The part is the
larger of two figures: how far the window's usage rose while the task was in
a session, of what the window limit allows; and the session time in the
window, of 5 hours. At least half counts as one window. Smaller parts are
added up, each as at least a tenth, and count as one when they make a whole
one, so a task that never gets a fair part stops too.

A window is judged when it is over for the task: at a limit, or when the
task goes on in a later one. Until then its state is kept in the ledger, so
the task's next run (``--windows-used``) goes on with it.
"""

from __future__ import annotations

import threading
import time

from claude_nightshift.ledger import RESET_DROP, SAME_WINDOW_SECONDS
from claude_nightshift.logsetup import get_logger

__all__ = ["FAIR_PART", "FIVE_HOURS", "MIN_WINDOW_SECONDS", "SMALLEST_PART",
           "WindowCount"]

logger = get_logger(__name__)

FIVE_HOURS = 5 * 3600
# A window counts as one when the task got at least this part of it.
FAIR_PART = 0.5
# What a smaller part adds at least.
SMALLEST_PART = 0.1
# A stay in a window that is shorter than this did not get a window - it got
# the tail of one that was already spent. It is the smallest part, whatever
# the usage says, and no cost sample.
MIN_WINDOW_SECONDS = 900


class WindowCount:
    """The windows a task has used: ``used`` in all, ``counted`` by this run.

    ``allowed`` returns the 5-hour usage in percent at which the run stops
    working in a window. ``save`` is called when the count changes or a
    session ends. The usage watcher and the run both call in.
    """

    def __init__(self, used=0, state=None, allowed=lambda: 100.0, clock=time.time,
                 save=lambda: None):
        state = state or {}
        self.before = self.used = used
        self.parts = float(state.get("parts") or 0.0)
        # The window the task worked in last, or None: its reset time, when the
        # task came to it, the points its usage rose and the seconds that went
        # by while the task was in a session, the last figure, whether the
        # figures are known, and whether it was judged already.
        self.window = state.get("window")
        # Session time that is not a whole window yet, for a pool without a
        # 5-hour window.
        self.block = self._carried = float(state.get("block") or 0.0)
        self._allowed = allowed
        self._clock = clock
        self._save = save
        self._lock = threading.RLock()
        self._since = None  # until when the running session's time is counted
        self._session = 0.0  # the seconds counted for the running session

    @property
    def counted(self) -> int:
        return self.used - self.before

    def state(self) -> dict:
        """What the task's next run needs to go on with the count."""
        with self._lock:
            return {"window": dict(self.window) if self.window else None,
                    "parts": round(self.parts, 4), "block": self.block}

    # --- a session ----------------------------------------------------------

    def enter(self, pct, resets) -> None:
        """A session starts, at this 5-hour usage."""
        with self._lock:
            self.turn(resets)
            now = self._clock()
            old = self.window
            if old and ((old["settled"] and not (resets and old["resets"]))
                        or (pct is not None and old["last"] is not None
                            and old["last"] - pct > RESET_DROP)):
                self._drop()  # its reset time is not known, but it is a new one
            if self.window is None:
                self._open(resets, now)
            self.window["last"] = pct
            self.window["known"] = self.window["known"] and pct is not None
            self._since, self._session = now, 0.0

    def look(self, pct, resets) -> None:
        """A reading during the session."""
        now = self._clock()
        with self._lock:
            window = self.window
            if window is None or self._since is None or pct is None or (
                    resets and resets <= now):
                return
            known = window["resets"]
            if known and resets:
                if resets < known - SAME_WINDOW_SECONDS:
                    return  # an older window
                new = resets - known > SAME_WINDOW_SECONDS
            else:
                new = bool(known and known <= now) or (
                    window["last"] is not None and window["last"] - pct > RESET_DROP)
            if new:
                # The session worked on over the reset: it was there from the
                # new window's start.
                reset = min(now, known or now)
                self._tick(reset)
                self._drop()
                self._open(resets, reset)
                self.window["last"] = 0.0
            self._tick(now)
            window = self.window
            window["resets"] = window["resets"] or resets
            if window["last"] is not None:
                window["rise"] += max(0.0, self._cap(pct) - self._cap(window["last"]))
                window["last"] = max(window["last"], pct)

    def leave(self, seconds=None) -> None:
        """The session is over; it took ``seconds``, when that is known better
        than by the clock."""
        with self._lock:
            if self._since is None:
                return
            self._tick(self._clock())
            if seconds:
                self.window["seconds"] += max(0.0, seconds - self._session)
            self._since = None
        self._save()

    # --- between sessions -----------------------------------------------------

    def turn(self, resets) -> None:
        """The current window resets at ``resets``: judge the one the task
        worked in when that is an earlier one."""
        with self._lock:
            window = self.window
            if window is None:
                return
            ends = window["resets"] or window["opened"] + FIVE_HOURS
            if ends <= self._clock() or (window["resets"] and resets and
                                         resets - ends > SAME_WINDOW_SECONDS):
                self._drop()

    def over(self, at_limit=False) -> None:
        """There is no room left in the current window: judge it now.
        ``at_limit``: the session that just ended worked until the limit."""
        with self._lock:
            window = self.window
            if window is None:
                return
            if at_limit and window["last"] is not None:
                window["rise"] += max(0.0, self._allowed() - self._cap(window["last"]))
                window["last"] = max(window["last"], self._allowed())
            self._judge(limit=True)

    def session_time(self, seconds) -> None:
        """A pool without a 5-hour window: this run's sessions took ``seconds``
        in all; every 5 hours are one window."""
        with self._lock:
            whole, self.block = divmod(self._carried + seconds, FIVE_HOURS)
            self.used = self.before + int(whole)
        self._save()

    def time_used(self, seconds) -> float:
        """The same pool: the session time of the whole count, in seconds,
        when this run's sessions took ``seconds``."""
        return self.before * FIVE_HOURS + self._carried + seconds

    # --- the rule --------------------------------------------------------------

    def _open(self, resets, now) -> None:
        self.window = {"resets": resets if resets and resets > now else None,
                       "opened": now, "rise": 0.0, "seconds": 0.0, "last": None,
                       "known": True, "settled": False}

    def _drop(self) -> None:
        self._judge()
        self.window = None

    def _cap(self, pct) -> float:
        return min(pct, self._allowed())

    def _tick(self, now) -> None:
        if self._since is not None and now > self._since:
            self.window["seconds"] += now - self._since
            self._session += now - self._since
            self._since = now

    def _part(self, limit) -> float:
        window = self.window
        if window["seconds"] < MIN_WINDOW_SECONDS:
            return 0.0
        by_time = window["seconds"] / FIVE_HOURS
        if not window["known"]:
            return 1.0 if limit else by_time
        return max(by_time, window["rise"] / max(1.0, self._allowed()))

    def _judge(self, limit=False) -> None:
        window = self.window
        if window["settled"]:
            return
        window["settled"] = True
        part = min(1.0, self._part(limit))
        if part >= FAIR_PART - 1e-9:
            self.used += 1
            logger.info(f"[windows] this 5-hour window counts: the task got "
                        f"{part * 100:.0f}% of it ({self.used} used)")
        else:
            self.parts += max(part, SMALLEST_PART)
            if self.parts >= 1 - 1e-9:
                self.parts = 0.0
                self.used += 1
                logger.info(f"[windows] the task got small parts of its last 5-hour "
                            f"windows; together they count as one ({self.used} used)")
            else:
                logger.info(f"[windows] this 5-hour window does not count: the task "
                            f"got only {part * 100:.0f}% of it (small parts so far: "
                            f"{self.parts * 100:.0f}% of a window)")
        self._save()
