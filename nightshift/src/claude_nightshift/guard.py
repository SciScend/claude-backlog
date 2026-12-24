"""Ends the agent when nightshift is gone.

The agent has a session of its own, so it would work on, without limits, when
nightshift is killed (``kill -9``, out of memory, a closed terminal). For each
agent session nightshift starts this file as a small process of its own and
holds its standard input open: when that ends, nightshift is gone.

It runs alone, by its path (``python -I guard.py``), so it imports nothing of
the package; nightshift uses :func:`end_agent` from here too.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
import time

__all__ = ["end_agent"]

# How long the agent gets to end by itself once nightshift is gone.
GRACE_SECONDS = 5
# How long to wait for processes that were killed.
KILL_SECONDS = 2


def _signal_group(pgid, sig) -> bool:
    """Signal the process group. False when nothing is left of it."""
    try:
        os.killpg(pgid, sig)
    except OSError:
        return False
    return True


def _wait_until(condition, seconds) -> bool:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)
    return True


def end_agent(pid, grace, ended) -> None:
    """End the agent ``pid`` and its process group: SIGTERM, and SIGKILL after
    ``grace`` seconds. ``ended()`` says whether the agent itself has ended."""
    if ended():
        return
    _signal_group(pid, signal.SIGTERM)
    if not _wait_until(ended, grace):
        _signal_group(pid, signal.SIGKILL)
        _wait_until(ended, KILL_SECONDS)


def main() -> None:
    line = sys.stdin.readline()
    sys.stdin.read()  # until nightshift is gone
    if not line.strip():
        return  # gone before it started the agent
    pid = int(line)

    def ended():
        with contextlib.suppress(OSError):
            os.kill(pid, 0)
            return False
        return True

    end_agent(pid, GRACE_SECONDS, ended)


if __name__ == "__main__":
    main()
