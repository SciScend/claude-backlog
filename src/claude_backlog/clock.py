"""What nightshift says about a next task, for the runner (design section 4, "The clock of
the 5 hours").

nightshift calculates whether the 5-hour usage of a pool is ahead of the time; this only
asks it, at the right times and beside the loop of the runner, and keeps the answer.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from claude_backlog.usage import ask_usage

__all__ = ["AHEAD", "UNREADABLE", "Clocks"]

logger = logging.getLogger(__name__)

# How often the usage is read again while a task is held; nightshift also says a time.
LOOK_SECONDS = 300
# A reading of a run or of the board that is not older will do: no request for it.
READING_SECONDS = 120
# One answer that allows a start holds for all starts of so many seconds.
ANSWER_SECONDS = 30
# Usage that cannot be read is asked for again after RETRY_SECONDS, for PATIENCE_SECONDS:
# as long as nightshift itself waits for it in a run.
RETRY_SECONDS = 60
PATIENCE_SECONDS = 3600
ASK_TIMEOUT = 60

# Why a task is held: nightshift's code, and ours when there is no figure.
AHEAD = "ahead"
UNREADABLE = "unreadable"


@dataclass
class _Pool:
    reading: bool = False
    allowed: bool | None = None  # None: not known
    read_at: float = 0.0
    again_at: float = 0.0
    failing_since: float | None = None
    code: str | None = None
    starts_at: float | None = None
    used: float | None = None
    clock: float | None = None


class Clocks:
    """The answers for each agent's pool. ``on_answer`` is called after each, from
    another thread."""

    def __init__(self, ask=ask_usage, now=time.time, on_answer=lambda: None):
        self.ask = ask
        self.now = now
        self.on_answer = on_answer
        self._pools = {}
        self._lock = threading.Lock()

    def forget(self, agent=None) -> None:
        """The next question is asked anew, for one agent or for all."""
        with self._lock:
            if agent is None:
                self._pools = {}
            else:
                self._pools.pop(agent, None)

    def allows(self, agent) -> bool | None:
        """May a next task of ``agent`` start now? None while that is not known. Asks
        nightshift in the background when it is time to."""
        with self._lock:
            pool = self._pools.setdefault(agent, _Pool())
            now = self.now()
            if pool.allowed:
                if 0 <= now - pool.read_at < ANSWER_SECONDS:
                    return True
                pool.allowed = None  # that was then
            # Also when the clock of the computer was put back.
            if not pool.reading and (pool.allowed is None or now >= pool.again_at
                                     or now < pool.read_at):
                pool.reading = True
                threading.Thread(target=self._read, args=(agent, pool), daemon=True,
                                 name=f"backlog-clock-{agent}").start()
            return pool.allowed

    def held(self, agent) -> dict | None:
        """Why the next task of ``agent`` waits, or None when that is not known."""
        with self._lock:
            pool = self._pools.get(agent)
            if pool is None or pool.allowed is not False:
                return None
            return {"code": pool.code, "starts_at": pool.starts_at, "used": pool.used,
                    "clock": pool.clock}

    def given_up(self) -> list[str]:
        """The agents whose usage could not be read for PATIENCE_SECONDS."""
        with self._lock:
            return [agent for agent, pool in self._pools.items()
                    if pool.failing_since is not None
                    and pool.read_at - pool.failing_since >= PATIENCE_SECONDS]

    def _read(self, agent, pool) -> None:
        args = [] if agent == "claude" else ["--agent", agent]
        try:
            data = self.ask([*args, "--usage-request", "shared", "--usage-max-age",
                             str(READING_SECONDS)], timeout=ASK_TIMEOUT) or {}
        except Exception:
            logger.exception("could not ask for the usage of %s", agent)
            data = {}
        found = data.get("next_task") or {}
        with self._lock:
            now, before = self.now(), pool.read_at
            pool.reading, pool.read_at = False, now
            pool.used, pool.clock = data.get("five_hour_pct"), found.get("clock")
            if found.get("allowed"):
                pool.allowed, pool.code, pool.starts_at = True, None, None
                pool.failing_since = None
            elif found.get("code") == AHEAD and found.get("starts_at"):
                pool.allowed, pool.code = False, AHEAD
                pool.starts_at = found["starts_at"]
                pool.failing_since = None
                pool.again_at = min(now + LOOK_SECONDS, pool.starts_at)
            else:
                pool.allowed, pool.code, pool.starts_at = False, UNREADABLE, None
                # Failures with a long time between them, in which nobody asked, are not
                # one outage.
                if pool.failing_since is None or now - before > LOOK_SECONDS:
                    pool.failing_since = now
                pool.again_at = now + RETRY_SECONDS
        self.on_answer()
