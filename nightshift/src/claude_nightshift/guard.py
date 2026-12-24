"""Ends the agent when nightshift is gone.

The agent has a session of its own, so it would work on, without limits, when
nightshift is killed (``kill -9``, out of memory, a closed terminal). For each
agent session nightshift starts this file as a small process of its own and
holds its standard input open: when that ends, nightshift is gone.

It runs alone, by its path (``python -I guard.py``), so it imports nothing of
the package; nightshift uses :func:`end_agent` from here too.

What the agent started ends with it. Claude Code runs every shell command in a
session of its own, so the agent's process group is not enough: the agent gets a
mark in its environment (``MARK_ENV``), which all its processes inherit. Only
Linux (``/proc``) lets us find them by it; elsewhere it is the group alone.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
import time

__all__ = ["MARK_ENV", "end_agent"]

# The marks of the agent sessions a process belongs to, separated by ":"
# (nightshift can run inside a session of another nightshift).
MARK_ENV = "NIGHTSHIFT_SESSION"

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


def _marked(mark) -> list:
    """The ids of the running processes that have ``mark``."""
    found = []
    if not mark:
        return found
    with contextlib.suppress(OSError):
        for pid in filter(str.isdigit, os.listdir("/proc")):
            # Other users' processes cannot be read; one that has ended is empty.
            with contextlib.suppress(OSError), open(f"/proc/{pid}/environ", "rb") as f:
                if mark.encode() in f.read() and int(pid) != os.getpid():
                    found.append(int(pid))
    return found


def _signal_all(pgid, mark, sig) -> bool:
    """Signal the group and all that have the mark. False when nothing is left."""
    left = _signal_group(pgid, sig)
    for pid in _marked(mark):
        with contextlib.suppress(OSError):
            os.kill(pid, sig)
            left = True
    return left


def end_agent(pid, mark, grace, ended) -> None:
    """End the agent ``pid``, then all that it started and that still runs: its
    process group and the processes with its ``mark`` (None: only the group).

    Each gets SIGTERM, and SIGKILL after ``grace`` seconds. ``ended()`` says
    whether the agent itself has ended; it goes first, to end in good order.
    """
    if not ended():
        _signal_group(pid, signal.SIGTERM)
        if not _wait_until(ended, grace):
            _signal_group(pid, signal.SIGKILL)
            _wait_until(ended, KILL_SECONDS)
    if _signal_all(pid, mark, signal.SIGTERM) and not _wait_until(
            lambda: not _signal_all(pid, mark, 0), grace):
        _wait_until(lambda: not _signal_all(pid, mark, signal.SIGKILL), KILL_SECONDS)


def main() -> None:
    line = sys.stdin.readline()
    sys.stdin.read()  # until nightshift is gone
    if not line.strip():
        return  # gone before it started the agent
    pid, mark = line.split()
    pid = int(pid)

    def ended():
        with contextlib.suppress(OSError):
            os.kill(pid, 0)
            return False
        return True

    end_agent(pid, mark, GRACE_SECONDS, ended)


if __name__ == "__main__":
    main()
