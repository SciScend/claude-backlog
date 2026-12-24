"""Current usage for the board, read through ``claude-nightshift --usage-json``.

The board only shows it. Decisions about the weekly limit are nightshift's.
"""

from __future__ import annotations

import functools
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

__all__ = ["NIGHTSHIFT_ENV", "PROTOCOL", "agent_available", "nightshift_command",
           "protocol_problem",
           "ask_usage", "events_path", "read_events", "read_runs", "read_wait",
           "resume_failed", "tail_events", "worked_seconds", "RunsCache", "UsageCache"]

NIGHTSHIFT_ENV = "CLAUDE_BACKLOG_NIGHTSHIFT"


def nightshift_command() -> list[str]:
    """How to run nightshift: ``$CLAUDE_BACKLOG_NIGHTSHIFT``, else the installed module."""
    override = os.environ.get(NIGHTSHIFT_ENV)
    if override:
        return shlex.split(override)
    return [sys.executable, "-m", "claude_nightshift"]


# The protocol of nightshift's options, exit codes, files and JSON output
# that this board is written for (claude_nightshift.events.PROTOCOL). Both
# packages raise it together (design section 2, "The contract").
PROTOCOL = 8


@functools.cache
def _capabilities(command: tuple[str, ...]) -> dict | None:
    """nightshift's ``--capabilities``, or None when it cannot be read (a
    nightshift older than protocol 1 rejects the option). Cached: a new
    nightshift comes with a restart of the service."""
    try:
        result = subprocess.run([*command, "--capabilities"],
                                capture_output=True, text=True, timeout=20)
        data = json.loads(result.stdout or "null")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return data if result.returncode == 0 and isinstance(data, dict) else None


def protocol_problem(command: tuple[str, ...] | None = None) -> str | None:
    """Why the nightshift the board runs does not belong with this board, or
    None when it speaks the board's protocol."""
    caps = _capabilities(tuple(command or nightshift_command()))
    if caps is None:
        return ("claude-nightshift does not answer --capabilities, so it is older "
                "than this board")
    if caps.get("protocol") != PROTOCOL:
        return (f"claude-nightshift {caps.get('version', '?')} speaks protocol "
                f"{caps.get('protocol')}, this board needs protocol {PROTOCOL}")
    return None


def agent_available(agent: str, command: tuple[str, ...] | None = None) -> bool:
    """Does nightshift say that ``agent``'s CLI is installed here
    (``--capabilities``, design section 15)? Claude is assumed to be."""
    if agent == "claude":
        return True
    caps = _capabilities(tuple(command or nightshift_command())) or {}
    info = (caps.get("agents") or {}).get(agent) or {}
    return bool(info.get("cli"))


def read_runs(timeout=20) -> dict:
    """What each nightshift run spent of the weekly pool and its budget, from
    ``claude-nightshift --runs-json``: ``{run_id: {spent, cap, active, finished}}``.
    Empty when nightshift cannot tell."""
    try:
        result = subprocess.run([*nightshift_command(), "--runs-json"],
                                capture_output=True, text=True, timeout=timeout)
        data = json.loads(result.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}
    return data if result.returncode == 0 and isinstance(data, dict) else {}


def ask_usage(args, timeout=30) -> dict | None:
    """What ``--usage-json`` with ``args`` prints, also when it says that there
    is no figure (``error``), or None when it could not be run."""
    try:
        result = subprocess.run([*nightshift_command(), "--usage-json", *args],
                                capture_output=True, text=True, timeout=timeout)
        data = json.loads(result.stdout or "null")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# The reasons nightshift gives for a wait (claude_nightshift.events).
WAIT_REASONS = ("5-hour", "window-limit", "weekly", "reserve", "usage-endpoint")
_TAIL_BYTES = 8192


def events_path(log_path) -> Path:
    """The events file of the attempt whose log is ``log_path``:
    ``logs/<run>.log`` -> ``logs/<run>.events.jsonl``."""
    return Path(log_path).with_suffix(".events.jsonl")


# What nightshift itself does. The events of a session (its actions and what it
# says, claude_backlog.activity) are many more.
_OF_THE_SESSION = ('"event": "action', '"event": "say"')


def read_events(log_path, tail=None) -> list[dict]:
    """The events nightshift wrote for the attempt whose log is ``log_path``,
    without what its session did; with ``tail``, all in the last ``tail`` bytes.
    Lines that are not whole JSON objects (one being written) are skipped."""
    if not log_path:
        return []
    try:
        with open(events_path(log_path), "rb") as f:
            if tail:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - tail))
            data = f.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    found = []
    for line in data.splitlines():
        if not tail and any(mark in line for mark in _OF_THE_SESSION):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and "event" in event:
            found.append(event)
    return found


def tail_events(log_path) -> list[dict]:
    """The last events of the attempt, whatever they are."""
    return read_events(log_path, tail=_TAIL_BYTES)


def read_wait(log_path) -> dict | None:
    """Is nightshift waiting out a limit? Yes when the last event of the
    attempt whose log is ``log_path`` is a ``wait``: ``{until, reason, line}``
    or None. ``reason`` is one of ``WAIT_REASONS``."""
    found = tail_events(log_path)
    if not found or found[-1]["event"] != "wait":
        return None
    last = found[-1]
    try:
        until = float(last["until"])
    except (KeyError, TypeError, ValueError):
        return None
    reason = last.get("reason")
    return {"until": until, "reason": reason if reason in WAIT_REASONS else "5-hour",
            "line": str(last.get("message") or "")}


def worked_seconds(log_path, start, end) -> float:
    """How long the attempt whose log is ``log_path`` worked between ``start``
    and ``end`` (now, or when it ended): the time minus the waits in its
    events file. A wait runs from a ``wait`` event to the next ``wait-end``,
    or to ``end`` when none followed yet; each wait counts only inside
    ``start`` .. ``end``. Without a readable events file nothing is taken
    off."""
    waited = 0.0
    since = None  # the start of the wait going on
    for event in read_events(log_path):
        try:
            at = float(event["time"])
        except (KeyError, TypeError, ValueError):
            continue
        if event["event"] == "wait" and since is None:
            since = at
        elif event["event"] == "wait-end" and since is not None:
            waited += max(0.0, min(at, end) - max(since, start))
            since = None
    if since is not None:
        waited += max(0.0, end - max(since, start))
    return max(0.0, end - start - waited)


def resume_failed(log_path) -> bool:
    """Did nightshift say it could not resume the given session (and started
    the task afresh)?"""
    return any(e["event"] == "resume-failed" for e in read_events(log_path))


class RunsCache:
    """Reads what the nightshift runs spent at most every ``max_age`` seconds.
    ``version`` changes when the figures do."""

    def __init__(self, max_age=60, reader=None):
        self.max_age = max_age
        self.reader = reader or read_runs
        self.value = {}
        self.read_at = 0.0
        self.version = 0
        self._lock = threading.Lock()

    def get(self) -> dict:
        with self._lock:
            if not 0 <= time.time() - self.read_at <= self.max_age:
                self.read_at = time.time()
                value = self.reader()
                if value != self.value:
                    self.value = value
                    self.version += 1
            return self.value


class UsageCache:
    """Reads usage at most every ``max_age`` seconds."""

    def __init__(self, max_age=300, extra_args=None):
        self.max_age = max_age
        # Returns more nightshift arguments (-t, --keep), so --usage-json
        # also says how the week is shared.
        self.extra_args = extra_args or (lambda: [])
        self.value = None
        self.error = None
        self.read_at = 0.0
        self._lock = threading.Lock()

    def get(self, force=False) -> dict:
        with self._lock:
            now = time.time()
            # A time still to come is from when the clock was wrong.
            fresh = 0 <= now - self.read_at <= self.max_age
            if force or not fresh or self._changed(now):
                self._read()
            return {"usage": self.value, "error": self.error, "read_at": self.read_at}

    def _changed(self, now) -> bool:
        """Does nightshift keep another part of the week now than when this was
        read (a new day of its plan, or a new week)?"""
        at = ((self.value or {}).get("shares") or {}).get("changes_at")
        return bool(at) and self.read_at < at <= now

    def expire(self) -> None:
        """The next ``get`` reads again."""
        with self._lock:
            self.read_at = 0.0

    def _read(self) -> None:
        self.read_at = time.time()
        try:
            result = subprocess.run(
                [*nightshift_command(), "--usage-json", *self.extra_args()],
                capture_output=True, text=True, timeout=60,
            )
            data = json.loads(result.stdout or "{}")
        except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
            self.error = f"could not run claude-nightshift: {exc}"
            return
        if result.returncode == 0 and "weekly_pct" in data:
            self.value = data
            self.error = None
        else:
            fallback = f"claude-nightshift exit {result.returncode}"
            self.error = data.get("error") or result.stderr.strip()[-300:] or fallback
