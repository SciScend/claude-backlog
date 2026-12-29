"""The events file (``--events-file``): what a run does, for a program to read.

One JSON object per line, appended as things happen, each with ``time``
(epoch seconds) and ``event``. A wrapper such as claude-backlog reads it
instead of the log, whose wording is for people and may change:

- ``wait``: the run sleeps. ``reason`` is ``5-hour``, ``window-limit``,
  ``weekly``, ``reserve`` or ``usage-endpoint``; ``window-limit`` is the
  ``--window-threshold`` ceiling, ``reserve`` the weekly line (``--threshold``
  less what ``--keep`` or ``--reserve`` keeps); ``until`` the epoch it wakes
  at; ``message`` the line it also logs; ``agent`` the agent whose pool it
  waits for (``claude`` or ``codex``).
- ``wait-end``: the sleep is over (time up, or a changed limits file).
- ``session``: a session of the agent starts.
- ``resume-failed``: the session given with ``--resume-session`` could not be
  continued; ``session`` is its id.
- ``action``: the agent starts a tool. ``id``, ``tool`` (its name) and
  ``target``, what it works on in one line of at most 300 characters (a file, a
  command, a pattern); ``agent`` is true when an agent that the session started
  does it. An action whose end is not written ended with its session.
- ``action-end``: the action ``id`` is over; ``failed`` says how.
- ``say``: ``text`` that the agent writes between its actions, at most 600
  characters; ``agent`` as above.

``PROTOCOL`` (also in ``--capabilities``) is raised whenever this file, an
option, an exit code or a JSON output changes in a way a wrapper relies on.
"""

from __future__ import annotations

import json
import time

from claude_nightshift.logsetup import get_logger

__all__ = ["PROTOCOL", "WAIT_REASONS", "emit", "set_events_file"]

logger = get_logger(__name__)

# The version of what a wrapper relies on: options, exit codes, the files and
# the JSON outputs. claude-backlog checks it through --capabilities.
PROTOCOL = 11

WAIT_REASONS = ("5-hour", "window-limit", "weekly", "reserve", "usage-endpoint")

_events_file = None


def set_events_file(path=None):
    """Append events to ``path`` (``None``: write none)."""
    global _events_file
    _events_file = path or None


def emit(event, **fields):
    """Append one event. A file that cannot be written is logged, never fatal."""
    if not _events_file:
        return
    line = json.dumps({"time": round(time.time(), 3), "event": event, **fields})
    try:
        with open(_events_file, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as exc:
        logger.warning(f"Could not write to the events file {_events_file}: {exc}")
