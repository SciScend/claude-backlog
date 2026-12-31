"""Current usage for the board, read through ``claude-nightshift --usage-json``.

The board only shows it. Decisions about the weekly limit are nightshift's.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

__all__ = ["NIGHTSHIFT_ENV", "PROTOCOL", "agent_available", "nightshift_command",
           "protocol_problem", "protocol_warning",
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
PROTOCOL = 12


class NoAnswer(RuntimeError):
    """nightshift said nothing about itself this time; it may the next time."""


class _Capabilities:
    """nightshift's ``--capabilities``. An answer is kept for the life of the
    service: a new nightshift comes with a restart of it. After a failure
    nightshift is asked again, but not at once, because every update of the page
    looks at this."""

    AGAIN_SECONDS = 10

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.cache_clear()

    def cache_clear(self) -> None:
        self.answers = {}
        self.failures = {}  # command -> (when, what _ask gave or raised)

    def __call__(self, command: tuple[str, ...]) -> dict | None:
        """The answer, or None from a nightshift older than protocol 1, which
        rejects the option. Raises NoAnswer."""
        with self.lock:  # one look serves all who wait for it
            if command in self.answers:
                return self.answers[command]
            at, failure = self.failures.get(command, (None, None))
            if at is None or self.clock() - at >= self.AGAIN_SECONDS:
                failure = None
                try:
                    found = self._ask(command)
                except NoAnswer as exc:
                    failure = exc
                else:
                    if found is not None:
                        self.answers[command] = found
                        return found
                self.failures[command] = (self.clock(), failure)
        if failure:
            raise NoAnswer(str(failure))
        return None

    @staticmethod
    def _ask(command) -> dict | None:
        try:
            result = subprocess.run([*command, "--capabilities"],
                                    capture_output=True, text=True, timeout=20)
        except subprocess.TimeoutExpired as exc:
            raise NoAnswer(f"no answer in {exc.timeout:.0f} seconds") from None
        except (OSError, subprocess.SubprocessError) as exc:
            raise NoAnswer(str(exc)) from None
        if result.returncode not in (0, 2):  # 2: argparse does not know the option
            raise NoAnswer(f"it ended with exit code {result.returncode}")
        try:
            data = json.loads(result.stdout or "null")
        except ValueError:
            return None
        return data if result.returncode == 0 and isinstance(data, dict) else None


_capabilities = _Capabilities()


def protocol_problem(command: tuple[str, ...] | None = None) -> str | None:
    """Why the nightshift the board runs does not belong with this board, or
    None when it speaks the board's protocol."""
    return _protocol_problem(command)[0]


def protocol_warning() -> str | None:
    """``protocol_problem`` for the top of the page, with what to do about it."""
    problem, passes = _protocol_problem()
    if problem is None:
        return None
    if passes:
        return f"Tasks cannot run now: {problem}."
    return (f"The installed {problem}, so tasks cannot run: install claude-backlog again "
            "(it brings the claude-nightshift that belongs to it) and restart the "
            "service.")


def _protocol_problem(command=None) -> tuple[str | None, bool]:
    """The problem, and whether it may pass by itself."""
    try:
        caps = _capabilities(tuple(command or nightshift_command()))
    except NoAnswer as exc:
        return (f"claude-nightshift could not be asked for its version ({exc}); it is "
                "asked again in a few seconds"), True
    if caps is None:
        return ("claude-nightshift does not answer --capabilities, so it is older "
                "than this board"), False
    if caps.get("protocol") != PROTOCOL:
        return (f"claude-nightshift {caps.get('version', '?')} speaks protocol "
                f"{caps.get('protocol')}, this board needs protocol {PROTOCOL}"), False
    return None, False


def agent_available(agent: str, command: tuple[str, ...] | None = None) -> bool:
    """Does nightshift say that ``agent``'s CLI is installed here
    (``--capabilities``, design section 15)? Claude is assumed to be."""
    if agent == "claude":
        return True
    try:
        caps = _capabilities(tuple(command or nightshift_command())) or {}
    except NoAnswer:
        return False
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
    """Reads usage at most every ``max_age`` seconds. ``look`` takes over what the
    runs have read since, without a request. ``version`` changes when either
    brought something.

    After an attempt that got no answer (no network) it tries again every
    ``RETRY_EVERY`` seconds, in the background: ``get`` does not wait for it."""

    LOOK_EVERY = 20
    RETRY_EVERY = 50  # an open page asks once a minute: each time it does

    def __init__(self, max_age=300, extra_args=None):
        self.max_age = max_age
        # Returns more nightshift arguments (-t, --keep), so --usage-json
        # also says how the week is shared.
        self.extra_args = extra_args or (lambda: [])
        self.value = None
        self.value_at = None  # when nightshift read the older of its figures
        self.error = None
        self.read_at = 0.0  # when it was last tried
        self.looked_at = 0.0
        self.unreachable = False  # the last attempt got no answer
        self._retrying = False
        self.version = 0
        self._lock = threading.Lock()

    def get(self) -> dict:
        with self._lock:
            now = time.time()
            # A time still to come is from when the clock was wrong.
            max_age = self.RETRY_EVERY if self.unreachable else self.max_age
            fresh = 0 <= now - self.read_at <= max_age
            if not fresh or self._changed(now):
                if self.unreachable and self.read_at:  # 0: expired, so wait for it
                    self._start_retry(now)
                else:
                    self._read()
            return {"usage": self.value, "error": self.error, "read_at": self.read_at,
                    "value_at": self.value_at}

    def look(self) -> None:
        """Take over the last reading of the runs when it is newer. Never asks
        Anthropic or OpenAI."""
        with self._lock:
            now = time.time()
            if any(0 <= now - at < self.LOOK_EVERY
                   for at in (self.read_at, self.looked_at)):
                return
            self.looked_at = now
            data = ask_usage([*self.extra_args(), "--usage-request", "never"])
            if data:
                self._take_newer(data)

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
        self._take(*self._ask(self.extra_args()))

    def _start_retry(self, now) -> None:
        if self._retrying:
            return
        # Here, because they come from the database, whose connections are per thread.
        args = self.extra_args()
        self._retrying = True
        self.read_at = now
        threading.Thread(target=self._retry, args=(now, args),
                         name="usage-retry", daemon=True).start()

    def _retry(self, started, args) -> None:
        """Ask without the lock, so that nobody waits for the answer."""
        try:
            data, error = self._ask(args)
            with self._lock:
                # Not when it was read, or has expired, in the meantime; and a run may
                # have read the figures while this got no answer.
                if self.read_at == started and not (
                        error and (self.value_at or 0) > started):
                    self._take(data, error)
        finally:
            self._retrying = False

    @staticmethod
    def _ask(args) -> tuple[dict, str | None]:
        """What nightshift answers, and why there are no figures in it, or None."""
        try:
            result = subprocess.run(
                [*nightshift_command(), "--usage-json", *args],
                capture_output=True, text=True, timeout=60,
            )
            data = json.loads(result.stdout or "{}")
        except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
            return {}, f"could not run claude-nightshift: {exc}"
        if result.returncode == 0 and "weekly_pct" in data:
            return data, None
        fallback = f"claude-nightshift exit {result.returncode}"
        return data, data.get("error") or result.stderr.strip()[-300:] or fallback

    def _take(self, data, error) -> None:
        self.error = error
        self.unreachable = bool(error and data.get("unreachable"))
        if not error:
            old = self.value or {}
            for name in ("weekly", "five_hour"):
                at = data.get(f"{name}_at")
                if at is not None and at < self._figure_at(name):
                    data.update(_figure(old, name))
            self._set(data)
        self.version += 1

    def _take_newer(self, data) -> None:
        """The figures of ``data`` that are newer than those kept. A reading
        may be of the 5-hour window alone, so each has its own time."""
        now = time.time()
        known = [name for name in ("weekly", "five_hour")
                 if data.get(f"{name}_pct") is not None
                 and (data.get(f"{name}_at") or now + 1) <= now]
        newer = [name for name in known if data[f"{name}_at"] > self._figure_at(name)]
        if not newer or (self.value is None and "weekly" not in newer):
            return
        value = dict(self.value or {})
        if "weekly" in known and data["weekly_at"] >= self._figure_at("weekly"):
            # The shares and the runs belong to the week's figure.
            value.update((key, found) for key, found in data.items()
                         if key != "next_task"
                         and not key.startswith(("weekly_", "five_hour_")))
        for name in newer:
            value.update(_figure(data, name))
        self._set(value)
        self.version += 1
        if self.value_at > self.read_at:  # the failed read is no longer the last word
            self.error = None
            self.unreachable = False

    def _figure_at(self, name) -> float:
        """When the figure that is kept was read; 0 without one, or when that
        time is still to come (the clock was wrong)."""
        at = (self.value or {}).get(f"{name}_at") or 0.0
        return at if at <= time.time() else 0.0

    def _set(self, value) -> None:
        self.value = value
        self.value_at = min((value[f"{name}_at"] for name in ("weekly", "five_hour")
                             if value.get(f"{name}_pct") is not None
                             and value.get(f"{name}_at")), default=self.read_at)


def _figure(data, name) -> dict:
    """The figure ``weekly`` or ``five_hour`` of a reading, with its times. What
    nightshift says about a next task belongs to the 5-hour figure."""
    found = {f"{name}_{part}": data.get(f"{name}_{part}")
             for part in ("pct", "resets", "at")}
    return {**found, "next_task": data.get("next_task")} if name == "five_hour" else found
