"""User settings, stored as JSON values in the ``settings`` table."""

from __future__ import annotations

import json
import os
import sqlite3

from claude_backlog import db

__all__ = ["DEFAULTS", "PROMPT_TEMPLATE", "get", "get_all", "update"]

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
<Choices Claude may make alone, choices to leave for you, what to do if blocked.>
"""

DEFAULTS = {
    # Ceilings and budgets (design section 4). The common ceilings, for the
    # whole account's usage: no task works above them. The week's ("never
    # above", nightshift -t) and the 5-hour window's (--window-threshold; 100
    # is none).
    "threshold": 90.0,
    "window_limit": 80.0,
    # How many points before each the tasks stop: usage is read with a delay
    # (--week-margin, --window-margin).
    "week_margin": 1.0,
    "window_margin": 3.0,
    # The share of the week kept for me, released as the week goes by
    # (--reserve).
    "reserve": 50.0,
    # What a task may spend of the week (--task-budget) and of each 5-hour
    # window (--window-budget; 0 is none) when it has no budget of its own.
    "budget": 15.0,
    "window_budget": 0.0,
    # Never above and keep for me for Codex's own weekly pool (design section 15).
    "codex_threshold": 90.0,
    "codex_reserve": 50.0,
    # Who does a task whose agent is not set: claude, codex, or either
    # (whichever pool has room).
    "default_agent": "claude",
    # Start the queue when the screensaver has been on this long.
    "away_enabled": True,
    "away_minutes": 15,
    # When I come back to a run that started because I was away:
    # "stop" (stop now) or "finish" (let the current task finish).
    "on_return": "stop",
    # Task defaults; empty means Claude's own default.
    "model": "",
    "effort": "",
    "max_windows": "2",
    "max_attempts": 3,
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
    "port": 8765,
}

CHOICES = {
    "on_return": {"stop", "finish"},
    "default_agent": {"claude", "codex", "either"},
    "effort": {"", "low", "medium", "high", "xhigh", "max"},
    "draft_model": {"", "sonnet", "haiku", "opus"},
    "draft_effort": {"", "low", "medium", "high", "xhigh", "max"},
}


def _validate(key, value):
    if key not in DEFAULTS:
        raise ValueError(f"unknown setting {key!r}")
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
    elif isinstance(default, (int, float)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a number")
        if key in ("threshold", "codex_threshold") and not 1 <= value <= 100:
            raise ValueError(f"{key} must be between 1 and 100")
        if key in ("reserve", "codex_reserve") and not 0 <= value <= 100:
            raise ValueError(f"{key} must be between 0 and 100")
        if key == "budget" and not 0 < value <= 100:
            raise ValueError("budget must be more than 0 and at most 100")
        if key == "window_budget" and not 0 <= value <= 100:
            raise ValueError("window_budget must be between 0 (none) and 100")
        if key in ("window_margin", "week_margin") and not 0 <= value <= 50:
            raise ValueError(f"{key} must be between 0 and 50")
        if key == "window_limit" and not 0 < value <= 100:
            raise ValueError("window_limit must be more than 0 and at most 100")
        if key in ("away_minutes", "max_attempts", "parallel") and value < 1:
            raise ValueError(f"{key} must be at least 1")
        value = type(default)(value)
    elif isinstance(default, list):
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"{key} must be a list of folders")
    else:
        if not isinstance(value, str):
            raise ValueError(f"{key} must be text")
        value = value.strip()
        if key == "max_windows" and value and value != "auto" and not value.isdigit():
            raise ValueError("max_windows must be a number or 'auto'")
    if key in CHOICES and value not in CHOICES[key]:
        raise ValueError(f"{key} must be one of {sorted(CHOICES[key])}")
    return value


def get_all(conn: sqlite3.Connection) -> dict:
    values = dict(DEFAULTS)
    for row in conn.execute("SELECT key, value FROM settings"):
        if row["key"] in DEFAULTS:
            values[row["key"]] = json.loads(row["value"])
    return values


def get(conn: sqlite3.Connection, key: str):
    return get_all(conn)[key]


def update(conn: sqlite3.Connection, changes: dict) -> dict:
    """Validate and store ``changes``; returns all settings."""
    clean = {key: _validate(key, value) for key, value in changes.items()}
    with db.transaction(conn):
        for key, value in clean.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
    return get_all(conn)
