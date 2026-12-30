"""User settings, stored as JSON values in the ``settings`` table."""

from __future__ import annotations

import json
import os
import sqlite3
import time

from claude_backlog import asking, db, models, push

__all__ = ["DEFAULTS", "PROMPT_TEMPLATE", "WINDOW_CEILING", "end_keep", "get", "get_all",
           "update", "window_ceiling"]

# The common ceiling of the 5-hour window on automatic, in percent (design section 4).
WINDOW_CEILING = 80.0

PROMPT_TEMPLATE = """\
## Goal
<What should be true when this is done, and why it matters.>

## Context
<Where to start: files, docs, error messages, code to follow as a pattern, how to run it.>

## Constraints
<What must not change and what is out of scope: files, APIs, behavior, new dependencies.>

## Done when
<Observable results, each with the exact command or step that checks it.>

## Milestones
<For a long task: steps in order, each one checkable on its own. Delete for a short task.>

## When unsure
<Choices the task may make alone, choices to ask you about (if it may stop and ask), \
what to do if blocked.>
"""

DEFAULTS = {
    # Ceilings and budgets (design section 4). The common ceiling of the 5-hour
    # window, for the whole account's usage, when I set it by hand: no task works above
    # it (--window-threshold; 100 is none). None is automatic: WINDOW_CEILING, and the
    # next task waits while the usage is ahead of the clock.
    "window_limit": None,
    # How many points early the tasks stop, in the week and in the 5-hour
    # window: usage is read with a delay (--week-margin, --window-margin).
    "week_margin": 1.0,
    "window_margin": 3.0,
    # What of the week is kept for me, in percent, when I set it by hand; None is
    # automatic, by nightshift's daily plan (--keep). A value holds until the
    # reset of the week that went on at ``keep_since`` (unix time).
    "keep": None,
    "keep_since": None,
    # What a task may spend of the week (--task-budget) when it has no budget
    # of its own: a safety net against a task that goes round in circles.
    "budget": 25.0,
    # My share of Codex's own weekly pool, released as its week goes by
    # (--reserve; design section 15).
    "codex_reserve": 50.0,
    # Who does a task whose agent is not set: claude, codex, or either
    # (whichever pool has room).
    "default_agent": "claude",
    # Who decides in a task that does not say it: "auto", the task itself, or "ask",
    # it stops with a question (design section 6, "Deciding or asking").
    "decision_mode": asking.AUTO,
    # Start the queue when the screensaver has been on this long.
    "away_enabled": True,
    "away_minutes": 15,
    # When I come back to a run that started because I was away:
    # "stop" (stop now) or "finish" (let the current task finish).
    "on_return": "stop",
    # Task defaults; empty means Claude's own default.
    "model": "",
    "effort": "",
    # How many 5-hour windows a task may use in all (-w; design section 4, "How
    # long a task may work").
    "max_windows": 6,
    # How many tasks run at the same time.
    "parallel": 1,
    # An attempt of an unfinished task continues the Claude session the
    # previous attempt left, so its sub-agents can be continued too (design
    # section 6, "Continuing the session").
    "resume_session": True,
    # Writing a task's prompt with Claude, separate from the task model (which
    # is for runs only). Empty means Claude Code's own default.
    "draft_model": "sonnet",
    "draft_effort": "low",
    # Folders whose subfolders the new-task form offers as projects.
    "project_roots": [os.path.expanduser("~")],
    # What the new-task form puts in the prompt field. The lines in angle
    # brackets are hints; the form does not accept them unchanged.
    "prompt_template": PROMPT_TEMPLATE,
    # Phone access through tailscale serve: the Tailscale login allowed in.
    "tailscale_login": "",
    # Messages on the phone (design section 8): the address of the ntfy topic, none
    # without it, and what they are about (push.EVENTS).
    "push_url": "",
    "push_events": list(push.DEFAULT_EVENTS),
    # How many points before the tasks stop the messages "window_near" and "week_near"
    # come. At the usual pace of one task, 10 points of the 5 hours are about a quarter of
    # an hour, and 5 of the week over an hour.
    "window_near_points": 10.0,
    "week_near_points": 5.0,
    "port": 8765,
}

CHOICES = {
    "on_return": {"stop", "finish"},
    "default_agent": {"claude", "codex", "either"},
    "decision_mode": set(asking.MODES),
    "effort": {"", "low", "medium", "high", "xhigh", "max"},
    "draft_effort": {"", "low", "medium", "high", "xhigh", "max"},
}


def _gone(key) -> bool:
    """The weekly ceiling of a pool and Claude's permanent share of the week, which
    are no settings since 2026-12-23. A page that was open during the update still
    sends them: they have no effect."""
    return key == "reserve" or key.removeprefix("codex_") == "threshold"


def _validate(key, value):
    if key not in DEFAULTS or key == "keep_since":  # that one is set by update()
        raise ValueError(f"unknown setting {key!r}")
    if value is None:
        return None
    if key == "keep":
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not 0 <= value <= 100):
            raise ValueError("keep must be between 0 and 100, or null for automatic")
        return float(value)
    if key == "window_limit":
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not 0 < value <= 100):
            raise ValueError("window_limit must be more than 0 and at most 100, or null "
                             "for automatic")
        return float(value)
    if key == "push_events":
        if not isinstance(value, list) or not set(map(str, value)) <= set(push.EVENTS):
            raise ValueError(f"push_events must be a list of {', '.join(push.EVENTS)}")
        return [event for event in push.EVENTS if event in value]
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
    elif isinstance(default, (int, float)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a number")
        if key == "codex_reserve" and not 0 <= value <= 100:
            raise ValueError(f"{key} must be between 0 and 100")
        if key == "budget" and not 0 < value <= 100:
            raise ValueError("budget must be more than 0 and at most 100")
        if key in ("window_margin", "week_margin") and not 0 <= value <= 50:
            raise ValueError(f"{key} must be between 0 and 50")
        if key in ("window_near_points", "week_near_points") and not 1 <= value <= 50:
            raise ValueError(f"{key} must be between 1 and 50")
        if key in ("away_minutes", "max_windows", "parallel") and value < 1:
            raise ValueError(f"{key} must be at least 1")
        # Below 1024 only root may listen, and the phone port is the next one.
        if key == "port" and not 1024 <= value <= 65534:
            raise ValueError("port must be between 1024 and 65534")
        value = type(default)(value)
    elif isinstance(default, list):
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"{key} must be a list of folders")
    else:
        if not isinstance(value, str):
            raise ValueError(f"{key} must be text")
        value = value.strip()
        if key in ("model", "draft_model"):
            value = models.clean(value) or ""
        elif key == "push_url":
            value = push.clean_url(value)
    if key in CHOICES and value not in CHOICES[key]:
        raise ValueError(f"{key} must be one of {sorted(CHOICES[key])}")
    return value


def get_all(conn: sqlite3.Connection) -> dict:
    values = dict(DEFAULTS)
    for row in conn.execute("SELECT key, value FROM settings"):
        if row["key"] in DEFAULTS:
            values[row["key"]] = json.loads(row["value"])
    return values


def saved(conn: sqlite3.Connection) -> list[str]:
    """The settings with a value of their own in the database; the others follow
    DEFAULTS."""
    rows = conn.execute("SELECT key FROM settings ORDER BY key")
    return [row["key"] for row in rows if row["key"] in DEFAULTS]


def get(conn: sqlite3.Connection, key: str):
    return get_all(conn)[key]


def window_ceiling(conf: dict) -> float:
    """The ceiling of the 5-hour window that holds with the settings ``conf``."""
    limit = conf["window_limit"]
    return WINDOW_CEILING if limit is None else float(limit)


def update(conn: sqlite3.Connection, changes: dict) -> dict:
    """Validate and store ``changes``; returns all settings. None is no value of its
    own: nothing is stored for it, so the setting follows DEFAULTS, also when a new
    version changes them. The page shows the text of the default template in its field,
    so that text is no value of its own either."""
    clean = {key: _validate(key, value) for key, value in changes.items()
             if not _gone(key)}
    if clean.get("prompt_template") == PROMPT_TEMPLATE.strip():
        clean["prompt_template"] = None
    if "keep" in clean:
        clean["keep_since"] = None if clean["keep"] is None else time.time()
    with db.transaction(conn):
        for key, value in clean.items():
            if value is None:
                conn.execute("DELETE FROM settings WHERE key = ?", (key,))
                continue
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
    return get_all(conn)


def end_keep(conn: sqlite3.Connection, set_before: float) -> bool:
    """Go back to automatic "keep for me" if it was set by hand before
    ``set_before``. True when that changed something."""
    def over():
        conf = get_all(conn)
        return conf["keep"] is not None and (conf["keep_since"] or 0) < set_before

    if not over():  # nearly always: no write, which every open page would hear of
        return False
    with db.transaction(conn):
        ends = over()
        if ends:
            conn.execute("DELETE FROM settings WHERE key IN ('keep', 'keep_since')")
    return ends
