"""Current usage for the board, read through ``claude-nightshift --usage-json``.

The board only shows it. Decisions about the weekly limit are nightshift's.
"""

from __future__ import annotations

import datetime
import functools
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time

__all__ = ["NIGHTSHIFT_ENV", "nightshift_command", "missing_options", "SESSION_OPTIONS",
           "knows_options", "read_runs", "read_wait", "RunsCache", "UsageCache"]

NIGHTSHIFT_ENV = "CLAUDE_BACKLOG_NIGHTSHIFT"


def nightshift_command() -> list[str]:
    """How to run nightshift: ``$CLAUDE_BACKLOG_NIGHTSHIFT``, else the installed module."""
    override = os.environ.get(NIGHTSHIFT_ENV)
    if override:
        return shlex.split(override)
    return [sys.executable, "-m", "claude_nightshift"]


# The nightshift options the runner passes that older nightshift versions lack.
NEEDED_OPTIONS = ("--task-key", "--task-budget", "--use-leftover", "--reserve",
                  "--window-threshold", "--limits-file", "--status-file", "--run-id")


# Options the runner passes only when nightshift knows them: an attempt
# continues the previous attempt's Claude session (design section 6,
# "Continuing the session"). Without them each attempt starts fresh.
SESSION_OPTIONS = ("--resume-session", "--session-file")


@functools.cache
def _help(command: tuple[str, ...]) -> str | None:
    """nightshift's ``--help``, or None when it cannot be read. Cached: a new
    nightshift comes with a restart of the service."""
    try:
        result = subprocess.run([*command, "--help"],
                                capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or "usage:" not in result.stdout:
        return None
    return result.stdout


def _lacks(text: str, options) -> tuple[str, ...]:
    return tuple(o for o in options if not re.search(re.escape(o) + r"\b", text))


def missing_options(command: tuple[str, ...] | None = None) -> tuple[str, ...]:
    """The options in ``NEEDED_OPTIONS`` that the nightshift the board runs
    does not know (it is older than this board), from its ``--help``. Empty
    when nightshift cannot tell, so an unreadable help never blocks a run."""
    text = _help(tuple(command or nightshift_command()))
    return _lacks(text, NEEDED_OPTIONS) if text is not None else ()


def knows_options(options, command: tuple[str, ...] | None = None) -> bool:
    """Does the nightshift the board runs know all of ``options``? False when
    its ``--help`` cannot be read: an option it may not know is not passed."""
    text = _help(tuple(command or nightshift_command()))
    return text is not None and not _lacks(text, options)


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


_STAMP = r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)"
# The lines nightshift logs just before it sleeps, with the time it wakes up,
# or how many minutes after the line's own time.
_WAIT_AT = [
    (re.compile(r"waiting for the weekly reset at " + _STAMP), "weekly"),
    (re.compile(r"5-hour limit reached\. Resuming at " + _STAMP), "5-hour"),
    (re.compile(r"5-hour window limit reached\. Resuming at " + _STAMP), "window-limit"),
    (re.compile(r"window limit is .*Waiting for it to reset at " + _STAMP),
     "window-limit"),
    (re.compile(r"Waiting for it to reset at " + _STAMP), "5-hour"),
    (re.compile(r"kept for you .*Looking again at " + _STAMP), "reserve"),
]
_WAIT_FOR = [
    (re.compile(r"\((?:HTTP 429|network)\)\. Asking again in ~(\d+) minutes"),
     "usage-endpoint"),
    (re.compile(r"Waiting (\d+) minutes as fallback"), "5-hour"),
]
_LINE_STAMP = re.compile("^" + _STAMP)
# Lines nightshift may log while it sleeps, after the wait line: it reads the
# limits file again when the board changes it. They do not end the wait.
_ASIDE = re.compile(_STAMP + r",\d+ - \w+ - \[limits\] ")
_TAIL_BYTES = 8192


def _epoch(stamp) -> float:
    return datetime.datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").timestamp()


def read_wait(log_path) -> dict | None:
    """Is nightshift waiting out a limit? From the last line of an attempt's log,
    which is the wait line while it sleeps (``[limits]`` lines after it do not
    count): ``{until, reason, line}`` or None.
    ``reason`` is ``weekly``, ``5-hour``, ``window-limit``, ``reserve`` or
    ``usage-endpoint``."""
    try:
        with open(log_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - _TAIL_BYTES))
            tail = f.read().decode("utf-8", errors="replace")
    except (OSError, TypeError):
        return None
    lines = [line for line in tail.splitlines() if line.strip()]
    while lines and _ASIDE.match(lines[-1]):
        lines.pop()
    if not lines:
        return None
    line = lines[-1]
    for pattern, reason in _WAIT_AT:
        match = pattern.search(line)
        if match:
            return {"until": _epoch(match.group(1)), "reason": reason, "line": line}
    stamp = _LINE_STAMP.match(line)
    for pattern, reason in _WAIT_FOR:
        match = pattern.search(line)
        if match and stamp:
            until = _epoch(stamp.group(1)) + int(match.group(1)) * 60
            return {"until": until, "reason": reason, "line": line}
    return None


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
            if time.time() - self.read_at > self.max_age:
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
        # Returns more nightshift arguments (-t, --reserve), so --usage-json
        # also says how the week is shared.
        self.extra_args = extra_args or (lambda: [])
        self.value = None
        self.error = None
        self.read_at = 0.0
        self._lock = threading.Lock()

    def get(self, force=False) -> dict:
        with self._lock:
            if force or time.time() - self.read_at > self.max_age:
                self._read()
            return {"usage": self.value, "error": self.error, "read_at": self.read_at}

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
